"""Command line: add, week, list, edit, delete, export."""
import argparse
import csv
import sqlite3
import sys
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from gigledger import config, db, fuel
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
    if old:
        notes = ask("Notes (- to clear)" if old.notes else "Notes (optional)", str, old.notes)
        return replace(old, date=day, start_time=start, end_time=end, miles=miles, gross=gross,
                       notes="" if notes == "-" else notes)
    return Shift(day, start, end, miles, gross, cfg.mpg, cfg.gas_price, notes=input("Notes (optional): ").strip())


def show_shift(s: Shift) -> None:
    print(f"\n{s.date:%a %Y-%m-%d}  {span(s)}  {s.hours:.2f} h  {s.miles} mi"
          + (f"  ({', '.join(s.apps_used)})" if s.apps_used else ""))
    print(f"  Gross {money(s.gross)}   $/hour {money(s.per_hour)}   $/mile {money(s.per_mile)}")
    print(f"  Gas (est.) {money(s.gas)}   Net {money(s.net)}   Tax set-aside {money(s.tax)}")
    print(f"  Gas = {s.miles} mi x (${sh.price(s.gas_price)} / {s.mpg.normalize():f} mpg)")


def cmd_add(conn: sqlite3.Connection, cfg: Config, today: date) -> int:
    shift = prompt_shift(today, cfg)
    show_shift(shift)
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
    show_shift(shift)
    if input("Save changes? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
        print("Not saved.")
        return 1
    if not db.update_shift(conn, shift):
        print(f"Shift #{shift_id} was deleted in the meantime.", file=sys.stderr)
        return 1
    print(f"Saved shift #{shift_id}.")
    return 0


def cmd_delete(conn: sqlite3.Connection, shift_id: int) -> int:
    shift = find_shift(conn, shift_id)
    if shift is None:
        return 1
    show_shift(shift)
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


def cmd_week(conn: sqlite3.Connection, cfg: Config, day: date, mark: bool | None = None) -> int:
    monday, sunday = sh.week_bounds(day)
    shifts = db.shifts_between(conn, monday, sunday)
    combined = sh.total(shifts)
    if mark is not None:
        db.set_tax_moved(conn, monday, combined.tax if mark else None)

    print(f"Week of {monday:%a %Y-%m-%d} to {sunday:%a %Y-%m-%d}\n")
    if shifts:
        t = combined
        print_table(("Shifts", "Gross", "Gas (est.)", "Net", "Hours", "Miles", "$/hour", "$/mile"),
                    [(t.count, money(t.gross), money(t.gas), money(t.net), f"{t.hours:.2f}", t.miles,
                      money(t.per_hour), money(t.per_mile))])
    else:
        print("No shifts logged for this week.")

    left = cfg.target - combined.gross
    print(f"\nTarget:   {money(combined.gross)} of {money(cfg.target)} gross "
          f"({combined.gross / cfg.target:.0%}), "
          + (f"{money(left)} to go" if left > 0 else "target met") + (" [push week]" if cfg.push_week else ""))

    moved = db.tax_moved(conn, monday)
    print(f"Tax:      {money(combined.tax)} owed (20% of gross - est. gas)  "
          + ("[ ] not moved yet" if moved is None else f"[x] {money(moved)} moved"))
    if moved is not None and moved != combined.tax:
        diff = combined.tax - moved
        print(f"          {money(abs(diff))} " + ("still to move" if diff > 0 else "more than owed was moved"))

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


def cmd_export(conn: sqlite3.Connection, path: Path) -> int:
    shifts = db.shifts_between(conn, date.min, date.max)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(("id", "date", "start_time", "end_time", "ends_next_day", "hours", "miles", "gross", "mpg", "gas_price",
                      "gas_est", "net", "tax_set_aside", "apps_used", "notes"))
        for s in shifts:
            out.writerow((s.id, s.date, s.start_time, s.end_time, "yes" if s.ends_next_day else "no", f"{s.hours:.2f}", s.miles, f"{s.gross:.2f}",
                          s.mpg, s.gas_price, f"{s.gas:.2f}", f"{s.net:.2f}", f"{s.tax:.2f}",
                          " ".join(s.apps_used), s.notes))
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
    tick = week.add_mutually_exclusive_group()
    tick.add_argument("--tax-moved", dest="mark", action="store_true", default=None,
                      help="tick the box: the week's tax set-aside has been moved")
    tick.add_argument("--tax-not-moved", dest="mark", action="store_false", default=None,
                      help="untick the box")
    listing = commands.add_parser("list", help="recent shifts, newest first")
    listing.add_argument("-n", "--limit", type=positive_int, default=20, help="how many (default 20)")
    edit = commands.add_parser("edit", help="change a shift")
    edit.add_argument("id", type=positive_int, help="shift id, as shown by list")
    delete = commands.add_parser("delete", help="remove a shift, after confirming")
    delete.add_argument("id", type=positive_int, help="shift id, as shown by list")
    export = commands.add_parser("export", help="write all shifts to a CSV file")
    export.add_argument("path", nargs="?", type=Path, help="default: shifts-<today>.csv in the data folder")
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
            return cmd_week(conn, cfg, today - timedelta(days=7 if args.last else 0), args.mark)
        if args.command == "list":
            return cmd_list(conn, args.limit)
        if args.command == "edit":
            return cmd_edit(conn, cfg, args.id, today)
        if args.command == "delete":
            return cmd_delete(conn, args.id)
        return cmd_export(conn, args.path or data_dir(root) / f"shifts-{today}.csv")
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled, nothing changed.")
        return 1
    except (config.ConfigError, OSError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
