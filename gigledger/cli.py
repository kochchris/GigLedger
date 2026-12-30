"""Command line: add, week, list, edit, delete, tax, export."""
import argparse
import sqlite3
import sys
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from gigledger import checks, config, db, export, fuel, tax, vehicle
from gigledger import shifts as sh
from gigledger.config import Config
from gigledger.paths import ROOT, config_file, data_dir
from gigledger.shifts import Shift, Totals



def money(value: Decimal | None) -> str:
    if value is None:
        return "n/a"
    value = sh.cents(value)
    return f"-${-value:,.2f}" if value < 0 else f"${value:,.2f}"


def ask(prompt: str, parse, default: str = ""):
    """Prompt until parse accepts the answer. Enter means the default."""
    while True:
        try:
            return parse(input(f"{prompt} [{default}]: " if default else f"{prompt}: ").strip() or default)
        except ValueError as exc:
            print(f"  {exc}")


def span(s: Shift) -> str:
    return f"{s.start_time}-{s.end_time}" + (" (+1)" if s.ends_next_day else "")


def ask_end_time(start: str, default: str = "") -> str:
    while True:
        end = ask("End time", lambda t: sh.parse_end_time(t, start), default)
        if end > start or input(f"  {end} is before {start}. Ends next day? [Y/n]: ").strip().lower() in ("", "y", "yes"):
            return end


def prompt_shift(today: date, cfg: Config, old: Shift | None = None) -> Shift:
    """Ask for each field; when editing, Enter keeps what's there."""
    def was(name: str) -> str:
        return str(getattr(old, name)) if old else ""

    day = ask("Date", lambda t: sh.parse_date(t, today), was("date") or str(today))
    start = ask("Start time" if old else "Start time (e.g. 5:30pm)", sh.parse_time, was("start_time"))
    end = ask_end_time(start, was("end_time"))
    miles = ask("Miles", sh.parse_amount, was("miles"))
    gross = ask("Gross earnings $", sh.parse_amount, was("gross"))
    tolls = ask("Tolls/parking $ (optional)", tax.parse_tolls, was("tolls"))
    if old:
        notes = ask("Notes (- to clear)" if old.notes else "Notes (optional)", str, old.notes)
        return replace(old, date=day, start_time=start, end_time=end, miles=miles, gross=gross, tolls=tolls,
                       notes="" if notes == "-" else notes)
    return Shift(day, start, end, miles, gross, cfg.mpg, cfg.gas_price, notes=input("Notes (optional): ").strip(), tolls=tolls)


def true_line(shifts: list[Shift], item: Shift | Totals, cfg: Config) -> str:
    cost = vehicle.cost(shifts, cfg)
    return (f"True net {money(item.gross - cost)}   True $/hour {money(sh.ratio(item.gross - cost, item.hours))}   "
            f"(after {money(cost)} vehicle cost, gas included)")


def show_shift(s: Shift, cfg: Config) -> None:
    print(f"\n{s.date:%a %Y-%m-%d}  {span(s)}  {s.hours:.2f} h  {s.miles} mi"
          + (f"  ({', '.join(s.apps_used)})" if s.apps_used else ""))
    print(f"  Gross {money(s.gross)}   $/hour {money(s.per_hour)}   $/mile {money(s.per_mile)}")
    print(f"  Gas (est.) {money(s.gas)}   Net {money(s.net)}   Tax set-aside {money(s.tax)}")
    if s.tolls:
        print(f"  Tolls/parking {money(s.tolls)}")
    print(f"  {true_line([s], s, cfg)}")
    print(f"  Gas = {s.miles} mi x (${sh.price(s.gas_price)} / {s.mpg.normalize():f} mpg)")


def show_warnings(conn: sqlite3.Connection, s: Shift) -> None:
    odometer = db.odometer(conn, s.id) if s.id else (None, None)
    for text in checks.warnings(s, db.nearby_shifts(conn, s.date), odometer):
        print(f"  Check: {text}")


def cmd_add(conn: sqlite3.Connection, cfg: Config, today: date) -> int:
    shift = prompt_shift(today, cfg)
    show_shift(shift, cfg)
    show_warnings(conn, shift)
    if input("Save? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
        print("Not saved.")
        return 1
    print(f"Saved as shift #{db.add_shift(conn, shift)}.")
    return 0


def find_shift(conn: sqlite3.Connection, shift_id: int) -> Shift | None:
    shift = db.get_shift(conn, shift_id)
    if shift is None:
        print(f"No shift #{shift_id}. Run list to see the ids.", file=sys.stderr)
    return shift


def cmd_edit(conn: sqlite3.Connection, cfg: Config, shift_id: int, today: date) -> int:
    old = find_shift(conn, shift_id)
    if old is None:
        return 1
    print(f"Editing shift #{shift_id}. Press Enter to keep a value.")
    shift = prompt_shift(today, cfg, old)
    if shift == old:
        print("Nothing changed.")
        return 0
    show_shift(shift, cfg)
    show_warnings(conn, shift)
    if input("Save changes? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
        print("Not saved.")
        return 1
    if not db.update_shift(conn, shift):
        print(f"Shift #{shift_id} was deleted in the meantime.", file=sys.stderr)
        return 1
    print(f"Saved shift #{shift_id}.")
    return 0


def cmd_delete(conn: sqlite3.Connection, cfg: Config, shift_id: int) -> int:
    shift = find_shift(conn, shift_id)
    if shift is None:
        return 1
    show_shift(shift, cfg)
    if shift.notes:
        print(f"  Notes: {shift.notes}")
    if input(f"Delete shift #{shift_id}? This can't be undone. [y/N]: ").strip().lower() not in ("y", "yes"):
        print("Not deleted.")
        return 1
    db.delete_shift(conn, shift_id)
    print(f"Deleted shift #{shift_id}.")
    return 0


LEFT_ALIGNED = ("ID", "Date", "Time", "Apps", "Notes")


def print_table(header: tuple, rows: list[tuple]) -> None:
    lines = [tuple(map(str, r)) for r in (header, *rows)]
    widths = [max(map(len, column)) for column in zip(*lines)]
    for line in lines:
        print("  ".join(c.ljust(w) if name in LEFT_ALIGNED else c.rjust(w)
                        for name, c, w in zip(header, line, widths)).rstrip())


def cmd_week(conn: sqlite3.Connection, cfg: Config, day: date) -> int:
    monday, sunday = sh.week_bounds(day)
    shifts = db.shifts_between(conn, monday, sunday)
    combined = sh.total(shifts)

    print(f"Week of {monday:%a %Y-%m-%d} to {sunday:%a %Y-%m-%d}\n")
    if shifts:
        t = combined
        print_table(("Shifts", "Gross", "Gas (est.)", "Net", "Hours", "Miles", "$/hour", "$/mile"),
                    [(t.count, money(t.gross), money(t.gas), money(t.net), f"{t.hours:.2f}", t.miles,
                      money(t.per_hour), money(t.per_mile))])
        print(true_line(shifts, t, cfg))
    else:
        print("No shifts logged for this week.")

    target = cfg.target_on(day)
    left = target - combined.gross
    print(f"\nTarget:   {money(combined.gross)} of {money(target)} gross "
          f"({combined.gross / target:.0%}), "
          + (f"{money(left)} to go" if left > 0 else "target met") + (f" [push week{f' ends {cfg.push_week_ends}' if cfg.push_week_ends else ''}]" if cfg.push_on(day) else ""))

    left = tax.owed(db.shifts_between(conn, date.min, date.max)) - tax.paid(db.tax_payments(conn))
    print(f"Tax:      {money(combined.tax)} owed for this week (20% of gross - est. gas)")
    print(f"          {left_to_move(left)}, all time" + ("  (record it: tax --moved)" if left > 0 else ""))

    if extremes := sh.best_and_worst(shifts):
        for label, s in zip(("Best:", "Worst:"), extremes):
            print(f"{label:<9} {money(s.per_hour)}/hour  {s.date:%a %Y-%m-%d} {span(s)}")
    return 0


def cmd_list(conn: sqlite3.Connection, limit: int) -> int:
    shifts = db.recent_shifts(conn, limit)
    if not shifts:
        print("No shifts logged yet.")
        return 0
    print_table(
        ("ID", "Date", "Time", "Hours", "Miles", "Gross", "Gas (est.)", "Net", "Tax", "$/hour", "$/mile", "Apps", "Notes"),
        [(s.id, f"{s.date:%a %Y-%m-%d}", span(s), f"{s.hours:.2f}", s.miles, money(s.gross),
          money(s.gas), money(s.net), money(s.tax), money(s.per_hour), money(s.per_mile), ", ".join(s.apps_used),
          s.notes) for s in shifts])
    return 0


def left_to_move(left: Decimal) -> str:
    return f"{money(left)} still to move" if left > 0 else f"{money(-left)} extra moved" if left < 0 else "Nothing left to move"


def cmd_tax(conn: sqlite3.Connection, cfg: Config, args: argparse.Namespace, today: date) -> int:
    shifts = db.shifts_between(conn, date.min, date.max)
    left = tax.owed(shifts) - tax.paid(db.tax_payments(conn))
    if args.undo:
        if not db.delete_tax_payment(conn, args.undo):
            print(f"No payment #{args.undo}. Run tax to see the ids.", file=sys.stderr)
            return 1
        print(f"Removed payment #{args.undo}.\n")
    elif args.moved is not None:
        if not args.moved and left <= 0:
            print("Nothing left to move.")
            return 1
        amount = tax.parse_payment(args.moved) if args.moved else left
        payment = tax.Payment(sh.parse_date(args.date or "", today), amount, " ".join((args.note or "").split()))
        print(f"Recorded {money(amount)} moved on {payment.date} as payment #{db.add_tax_payment(conn, payment)}.\n")
    payments = db.tax_payments(conn)
    year = tax.parse_year(args.year, today) if args.year else today.year
    for label, p in tax.periods(shifts, payments, year, today, cfg.irs_rate_2027):
        t = p.totals
        rates = " + ".join(f"{miles} mi x {cents.normalize():f}c" for cents, miles in p.miles_at)
        print(f"{label}  ({p.start} to {p.end})")
        print(f"  Gross {money(t.gross)}   Miles {t.miles}   Hours {t.hours:.2f}")
        print(f"  Mileage deduction (est.) {money(p.deduction)}" + (f"   {rates}" if rates else ""))
        if p.unrated_miles:
            print(f"  {p.unrated_miles} mi from before 2026 aren't in the deduction")
        if p.provisional:
            print("  The 2027 IRS rate isn't set, so the last known one is used. Add it in Settings.")
        print(f"  Tolls/parking {money(t.tolls)}   Taxable (est.) {money(p.taxable)}")
        print(f"  Set-aside owed {money(p.owed)}   Moved {money(p.moved)}\n")
    if mine := [p for p in payments if p.date.year == year]:
        print_table(("ID", "Date", "Moved", "Notes"), [(p.id, p.date, money(p.amount), p.note) for p in reversed(mine)])
        print()
    print(f"{left_to_move(tax.owed(shifts) - tax.paid(payments))}, all time")
    print("The 20% set-aside is a rule of thumb, not tax advice.")
    return 0


def cmd_export(conn: sqlite3.Connection, path: Path, year: int | None = None) -> int:
    shifts = [s for s in db.shifts_between(conn, date.min, date.max) if year in (None, s.date.year)]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        export.write(shifts, f)
    print(f"Exported {len(shifts)} shift(s) to {path}")
    return 0


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise ValueError
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gigledger", description="Delivery earnings tracker")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add", help="log a shift")
    week = commands.add_parser("week", help="this week's totals, Monday to Sunday")
    week.add_argument("--last", action="store_true", help="use the previous week instead")
    taxes = commands.add_parser("tax", help="this quarter and year for tax, and money moved toward it")
    taxes.add_argument("--year", help="show another year")
    change = taxes.add_mutually_exclusive_group()
    change.add_argument("--moved", nargs="?", const="", metavar="AMOUNT", help="record money moved (default: all that's still to move)")
    change.add_argument("--undo", type=positive_int, metavar="ID", help="remove a recorded payment")
    taxes.add_argument("--date", help="with --moved: when, YYYY-MM-DD (default today)")
    taxes.add_argument("--note", help="with --moved: a note")
    listing = commands.add_parser("list", help="recent shifts, newest first")
    listing.add_argument("-n", "--limit", type=positive_int, default=20, help="how many (default 20)")
    edit = commands.add_parser("edit", help="change a shift")
    edit.add_argument("id", type=positive_int, help="shift id, as shown by list")
    delete = commands.add_parser("delete", help="remove a shift, after confirming")
    delete.add_argument("id", type=positive_int, help="shift id, as shown by list")
    out = commands.add_parser("export", help="write all shifts to a CSV file")
    out.add_argument("path", nargs="?", type=Path, help="default: shifts-<today>.csv in the data folder")
    out.add_argument("--year", help="only this year's shifts")
    return parser


def main(argv: list[str] | None = None, root: Path = ROOT, today: date | None = None) -> int:
    args = build_parser().parse_args(argv)
    today = today or date.today()
    conn = None
    try:
        cfg = config.load(config_file(root))
        if args.command == "export" and args.path and args.path.exists():
            print(f"{args.path} already exists; choose another name.", file=sys.stderr)
            return 1
        conn = db.connect(data_dir(root) / "gigledger.db")
        if args.command == "add":
            return cmd_add(conn, fuel.in_effect(root, cfg), today)
        if args.command == "week":
            return cmd_week(conn, cfg, today - timedelta(days=7 if args.last else 0))
        if args.command == "list":
            return cmd_list(conn, args.limit)
        if args.command == "edit":
            return cmd_edit(conn, cfg, args.id, today)
        if args.command == "delete":
            return cmd_delete(conn, cfg, args.id)
        if args.command == "tax":
            return cmd_tax(conn, cfg, args, today)
        year = tax.parse_year(args.year, today) if args.year else None
        name = f"shifts-{year}-as-of-{today}.csv" if year else f"shifts-{today}.csv"
        return cmd_export(conn, args.path or data_dir(root) / name, year)
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled, nothing changed.")
        return 1
    except (config.ConfigError, OSError, ValueError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
