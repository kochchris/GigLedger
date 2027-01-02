"""Local web UI: a second front end to the database and settings the CLI uses.

Run with `.venv/bin/python -m gigledger.web`. It binds to 127.0.0.1 only, and
access.py decides which requests to refuse.
"""
import argparse
import io
import os
import sqlite3
import sys
import threading
import webbrowser
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path as FilePath
from typing import Annotated, Callable, Literal

from fastapi import FastAPI, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from gigledger import backup, checks, config, db, export, fuel, heatmap, stations, tax, vehicle
from gigledger import pace as pacing
from gigledger import shifts as sh
from gigledger.access import LOCAL_HOSTS, PORT, Phone, refusal
from gigledger.paths import ROOT, config_file, data_dir
from gigledger.shifts import Shift, Totals

STATIC_DIR = FilePath(__file__).parent / "static"
PAGES = {"/": "dashboard.html", "/add": "add.html", "/edit": "add.html", "/shifts": "shifts.html",
         "/charts": "charts.html", "/settings": "settings.html", "/gas": "gas.html", "/tax": "tax.html"}

# Pages may load only GigLedger's own files, inline scripts and styles are
# refused, and no site may embed them.
CONTENT_POLICY = "; ".join((
    "default-src 'none'", "script-src 'self'", "style-src 'self'", "img-src 'self'", "connect-src 'self'",
    "manifest-src 'self'",
    "base-uri 'none'", "form-action 'self'", "frame-ancestors 'none'"))


class ShiftForm(BaseModel):
    """What was typed. The CLI's own parsers check it."""
    date: str = ""
    start_time: str = ""
    end_time: str = ""
    ends_next_day: bool | None = None  # False: an end before the start is a mistake
    miles: str = ""
    gross: str = ""
    apps_used: list[str] = []
    notes: str = ""
    tolls: str = ""
    odometer_start: str | None = None  # blank is none; missing keeps what's saved
    odometer_end: str | None = None


class TaxPayment(BaseModel):
    amount: str
    date: str = ""  # blank is today
    note: str = ""


class IrsRate(BaseModel):
    irs_rate_2027: str


class SettingsForm(BaseModel):
    weekly_target: str
    push_target: str
    mpg: str
    gas_price: str
    vehicle_cost: str | None = None  # blank is the IRS rate; missing keeps the saved one


class PushWeek(BaseModel):
    on: bool
    push_week_ends: str | None = None  # blank is no end date; missing keeps the saved one


class WeekBlocks(BaseModel):
    """Each day's blocks, like "10am-12pm, 3pm-6pm". Blank is a day off."""
    mon: str
    tue: str
    wed: str
    thu: str
    fri: str
    sat: str
    sun: str


class GasAuto(BaseModel):
    on: bool
    eia_key: str = ""     # blank keeps the saved one
    gas_region: str = ""  # likewise


class Home(BaseModel):
    home_lat: str
    home_lng: str


class BackupFolder(BaseModel):
    backup_folder: str  # blank turns nightly copies off


class StationPrice(BaseModel):
    station: Annotated[str, Field(pattern=r"^(node|way|relation)/\d{1,19}$")]
    price: str


class Refused(Exception):
    def __init__(self, message: str, status: int = 400, field: str | None = None):
        super().__init__(message)
        self.status, self.field = status, field


def read(form: BaseModel, field: str, parse: Callable):
    """Parse one field; a bad value names the field, so the page can point at it."""
    try:
        return parse(getattr(form, field))
    except ValueError as exc:
        raise Refused(str(exc), field=field) from None


def dollars(value: Decimal | None) -> str | None:
    return None if value is None else f"{sh.cents(value):.2f}"


def figures(item: Shift | Totals) -> dict:
    return {"gross": dollars(item.gross), "gas": dollars(item.gas), "net": dollars(item.net), "tax": dollars(item.tax),
            "tolls": dollars(item.tolls),
            "hours": f"{item.hours:.2f}", "miles": str(item.miles), "per_hour": dollars(item.per_hour),
            "per_mile": dollars(item.per_mile), "band": sh.hourly_band(item.per_hour)}


def true_figures(item: Shift | Totals, cost: Decimal) -> dict:
    """After the whole cost of the car, not just gas."""
    net = item.gross - cost
    per_hour = sh.ratio(net, item.hours)
    return {"vehicle_cost": dollars(cost), "true_net": dollars(net), "true_per_hour": dollars(per_hour), "true_band": sh.hourly_band(per_hour)}


def shift_json(s: Shift, cfg: config.Config) -> dict:
    return {"id": s.id, "date": s.date.isoformat(), "start_time": s.start_time, "end_time": s.end_time,
            "ends_next_day": s.ends_next_day,
            "apps_used": s.apps_used, "notes": s.notes, "mpg": f"{s.mpg.normalize():f}", "gas_price": sh.price(s.gas_price),
            **figures(s), **true_figures(s, vehicle.cost([s], cfg))}


def read_shift(form: ShiftForm, today: date) -> dict:
    """The checked fields, by the same rules as the CLI."""
    start = read(form, "start_time", sh.parse_time)
    return {
        "date": read(form, "date", lambda t: sh.parse_date(t, today)),
        "start_time": start,
        "end_time": read(form, "end_time", lambda t: sh.parse_end_time(t, start, form.ends_next_day)),
        "miles": read(form, "miles", sh.parse_amount),
        "gross": read(form, "gross", sh.parse_amount),
        "apps_used": read(form, "apps_used", sh.parse_apps),
        "notes": " ".join(form.notes.split()),  # one line, as in the CLI
        "tolls": read(form, "tolls", tax.parse_tolls),
    }


Odometer = tuple[Decimal | None, Decimal | None]


def read_odometer(form: ShiftForm, saved: Odometer = (None, None)) -> Odometer:
    start = saved[0] if form.odometer_start is None else read(form, "odometer_start", checks.parse_odometer)
    end = saved[1] if form.odometer_end is None else read(form, "odometer_end", lambda t: checks.parse_odometer_end(t, start))
    if start is not None and end is not None and end < start:  # only one was sent, and the saved one no longer fits
        raise Refused("The end reading must be at least the start reading.", field="odometer_start")
    return start, end


def with_checks(conn: sqlite3.Connection, s: Shift, odometer: Odometer, cfg: config.Config) -> dict:
    """A shift, its odometer readings, and anything about it that looks like a typo."""
    return {"shift": shift_json(s, cfg), "odometer": [None if v is None else f"{v.normalize():f}" for v in odometer],
            "warnings": checks.warnings(s, db.nearby_shifts(conn, s.date), odometer)}


RowId = Annotated[int, Path(ge=1, le=2**63 - 1)]


def gone(shift_id: int) -> Refused:
    return Refused(f"Shift #{shift_id} is gone. It may have been deleted.", 404)


def find(conn: sqlite3.Connection, shift_id: int) -> Shift:
    shift = db.get_shift(conn, shift_id)
    if shift is None:
        raise gone(shift_id)
    return shift


def everything(conn: sqlite3.Connection) -> list[Shift]:
    return db.shifts_between(conn, date.min, date.max)


def tax_by_week(conn: sqlite3.Connection, this_monday: date) -> list[tuple[date, Decimal, Decimal]]:
    """(week, owed, moved) for every week from the first one with a shift or a payment."""
    owed = tax.owed_by_week(everything(conn))
    moved: dict[date, Decimal] = {}
    for p in db.tax_payments(conn):
        monday = sh.week_bounds(p.date)[0]
        moved[monday] = moved.get(monday, Decimal(0)) + p.amount
    weeks, week = [], min([*owed, *moved], default=None)
    while week is not None and week <= this_monday:
        weeks.append((week, owed.get(week, Decimal(0)), moved.get(week, Decimal(0))))
        week += timedelta(days=7)
    return weeks


def tax_left(conn: sqlite3.Connection) -> Decimal:
    """Still to move, over all time. Negative if more than owed was moved."""
    return tax.owed(everything(conn)) - tax.paid(db.tax_payments(conn))


def period_json(label: str, p: tax.Period) -> dict:
    t = p.totals
    return {"label": label, "start": p.start.isoformat(), "end": p.end.isoformat(), "gross": dollars(t.gross),
            "miles": str(t.miles), "hours": f"{t.hours:.2f}", "tolls": dollars(t.tolls),
            "rates": [{"cents": f"{cents.normalize():f}", "miles": str(miles)} for cents, miles in p.miles_at],
            "unrated_miles": str(p.unrated_miles) if p.unrated_miles else None, "provisional": p.provisional,
            "deduction": dollars(p.deduction), "taxable": dollars(p.taxable), "owed": dollars(p.owed), "moved": dollars(p.moved)}


def slot_json(s: heatmap.Slot) -> dict:
    return {"day": s.day, "hour": s.hour, "minutes": s.minutes, "per_hour": dollars(s.per_hour)}


def charts_json(conn: sqlite3.Connection, cfg: config.Config, today: date) -> dict:
    """Everything the Charts page draws. Days and weeks without shifts are zeros."""
    monday, sunday = sh.week_bounds(today)
    shifts = db.shifts_between(conn, date.min, sunday)
    by_week: dict[date, list[Shift]] = {}
    for s in shifts:
        by_week.setdefault(sh.week_bounds(s.date)[0], []).append(s)

    def week_total(start: date) -> Totals:
        return sh.total(by_week.get(start, []))

    days = [monday + timedelta(days=n) for n in range(7)]
    by_day = [(d, sh.total([s for s in by_week.get(monday, []) if s.date == d])) for d in days]
    running, owed_sum, moved_sum = [], Decimal(0), Decimal(0)
    for week, owed, moved in tax_by_week(conn, monday):
        owed_sum += owed
        moved_sum += moved
        running.append({"start": week.isoformat(), "owed": dollars(owed_sum), "moved": dollars(moved_sum)})
    recent = [s for s in shifts if today - timedelta(days=30) < s.date <= today]
    slots = heatmap.slots([s for s in shifts if today - timedelta(days=heatmap.DAYS) < s.date <= today])
    best = heatmap.best(slots)
    return {
        "daily": [{"date": d.isoformat(), "gross": dollars(t.gross), "gas": dollars(t.gas),
                   "net": dollars(t.net)} for d, t in by_day],
        "hourly": [shift_json(s, cfg) for s in recent],
        "heat": {"slots": [slot_json(s) for s in slots], "best": best and slot_json(best), "best_hours": heatmap.BEST_HOURS, "days": heatmap.DAYS},
        "weekly": [{"start": w.isoformat(), "gross": dollars(week_total(w).gross)}
                   for w in (monday - timedelta(weeks=n) for n in range(7, -1, -1))],
        "target": dollars(cfg.target_on(today)),
        "tax": running,
    }


def create_app(root: FilePath, phone: Phone | None = None, today: Callable[[], date] = date.today,
               now: Callable[[], datetime] = fuel.now_utc, clock: Callable[[], time] = lambda: datetime.now().time()) -> FastAPI:
    app = FastAPI(title="GigLedger", docs_url=None, redoc_url=None, openapi_url=None)
    config_path = config_file(root)

    # One connection per request, as for each CLI command: nothing is cached
    # here, so both always see the same data.
    def connect():
        return closing(db.connect(data_dir(root) / "gigledger.db"))

    @app.get("/api/form")
    def form_defaults() -> dict:
        return {"today": today().isoformat(), "apps": sh.APPS}

    def gas_note(cfg: config.Config, shifts: list[Shift]) -> dict | None:
        """EIA's price if it's in use, and whether this week's shifts were all logged with it."""
        price = fuel.auto_price(root, cfg)
        return None if price is None else {"price": dollars(price), "whole_week": all(s.gas_price == price for s in shifts)}

    def week_json(conn: sqlite3.Connection) -> dict:
        cfg = config.load(config_path)
        monday, sunday = sh.week_bounds(today())
        shifts = db.shifts_between(conn, monday, sunday)
        combined = sh.total(shifts)
        extremes = sh.best_and_worst(shifts)
        target = cfg.target_on(today())
        recent = sh.total(db.shifts_between(conn, *sh.trailing(today()))).per_hour
        pace = pacing.pace(combined.gross, target, datetime.combine(today(), clock()), cfg.schedule, recent)
        unmoved = tax_left(conn)
        return {
            "start": monday.isoformat(), "end": sunday.isoformat(),
            "combined": {"count": combined.count, **figures(combined), **true_figures(combined, vehicle.cost(shifts, cfg))},
            "gas_auto": gas_note(cfg, shifts),
            "vehicle_rate": f"{vehicle.rate(today(), cfg).normalize():f}", "vehicle_rate_is_irs": cfg.vehicle_cost is None,
            "target": dollars(target), "push_week": cfg.push_on(today()),
            "push_week_ends": cfg.push_week_ends.isoformat() if cfg.push_on(today()) and cfg.push_week_ends else None,
            "target_left": dollars(max(target - combined.gross, Decimal(0))),
            "percent": f"{combined.gross / target * 100:.0f}",
            "pace": {"state": pace.state, "need": dollars(pace.need), "expected": dollars(pace.expected),
                     "difference": dollars(pace.difference), "hours": None if pace.hours is None else f"{pace.hours:.1f}",
                     "recent_per_hour": dollars(recent), "days": [d.isoformat() for d in pace.days],
                     "scheduled": pace.scheduled, "blocks_left": pace.blocks_left, "hours_left": f"{pace.hours_left:.1f}",
                     "forecast_gap": dollars(pace.forecast_gap)},
            # overdue: some of it is from before this week
            "tax_left": dollars(unmoved), "tax_overdue": unmoved > combined.tax, "today": today().isoformat(),
            "recent": [shift_json(s, cfg) for s in db.recent_shifts(conn, 5)],
            "best_and_worst": [shift_json(s, cfg) for s in extremes] if extremes else None,
        }

    @app.get("/api/week")
    def week() -> dict:
        with connect() as conn:
            return week_json(conn)

    @app.get("/api/tax")
    def tax_view(year: str = "") -> dict:
        now_ = today()
        try:
            chosen = tax.parse_year(year, now_) if year else now_.year
        except ValueError as exc:
            raise Refused(str(exc), field="year") from None
        with connect() as conn:
            shifts, payments = everything(conn), db.tax_payments(conn)
        rate = config.load(config_path).irs_rate_2027
        return {"year": chosen, "years": tax.years(shifts, payments, now_), "today": now_.isoformat(),
                "left": dollars(tax.owed(shifts) - tax.paid(payments)),
                "periods": [period_json(*p) for p in tax.periods(shifts, payments, chosen, now_, rate)],
                "payments": [{"id": p.id, "date": p.date.isoformat(), "amount": dollars(p.amount), "note": p.note}
                             for p in reversed(payments) if p.date.year == chosen]}

    @app.post("/api/tax-payments", status_code=201)
    def add_tax_payment(form: TaxPayment) -> dict:
        payment = tax.Payment(read(form, "date", lambda t: sh.parse_date(t, today())),
                              read(form, "amount", tax.parse_payment), " ".join(form.note.split()))
        with connect() as conn:
            return {"id": db.add_tax_payment(conn, payment), "left": dollars(tax_left(conn))}

    @app.delete("/api/tax-payments/{payment_id}")
    def delete_tax_payment(payment_id: RowId) -> dict:
        with connect() as conn:
            if not db.delete_tax_payment(conn, payment_id):
                raise Refused("That payment is already gone.", 404)
            return {"left": dollars(tax_left(conn))}

    @app.get("/api/export.csv")
    def export_csv(year: str = "") -> Response:
        """Every shift, or one year's, as a download."""
        try:
            chosen = tax.parse_year(year, today()) if year else None
        except ValueError as exc:
            raise Refused(str(exc), field="year") from None
        with connect() as conn:
            shifts = [s for s in everything(conn) if chosen in (None, s.date.year)]
        out = io.StringIO(newline="")
        export.write(shifts, out)
        return Response(out.getvalue(), media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="gigledger-shifts-{chosen or "all"}.csv"'})

    @app.get("/api/shifts")
    def list_shifts(week: Literal["this", "last", "all"] = "this") -> dict:
        first, last = date.min, date.max
        if week != "all":
            first, last = sh.week_bounds(today() - timedelta(days=7 if week == "last" else 0))
        cfg = config.load(config_path)
        with connect() as conn:
            shifts = db.shifts_between(conn, first, last)
        return {"shifts": [shift_json(s, cfg) for s in reversed(shifts)]}

    @app.post("/api/shifts", status_code=201)
    def add_shift(form: ShiftForm) -> dict:
        cfg = fuel.in_effect(root, config.load(config_path))
        shift = Shift(**read_shift(form, today()), mpg=cfg.mpg, gas_price=cfg.gas_price)
        odometer = read_odometer(form)
        with connect() as conn:
            shift_id = db.add_shift(conn, shift)
            db.set_odometer(conn, shift_id, *odometer)
            return with_checks(conn, db.get_shift(conn, shift_id), odometer, cfg)

    @app.post("/api/preview")
    def preview(form: ShiftForm, shift_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None) -> dict:
        """What saving this form would show, by the same code. Saves nothing."""
        fields = read_shift(form, today())
        cfg = fuel.in_effect(root, config.load(config_path))
        with connect() as conn:
            if shift_id is None:
                return with_checks(conn, Shift(**fields, mpg=cfg.mpg, gas_price=cfg.gas_price), read_odometer(form), cfg)
            return with_checks(conn, replace(find(conn, shift_id), **fields), read_odometer(form, db.odometer(conn, shift_id)), cfg)

    @app.get("/api/shifts/{shift_id}")
    def get_shift(shift_id: RowId) -> dict:
        with connect() as conn:
            return with_checks(conn, find(conn, shift_id), db.odometer(conn, shift_id), config.load(config_path))

    @app.put("/api/shifts/{shift_id}")
    def edit_shift(shift_id: RowId, form: ShiftForm) -> dict:
        """Keeps the MPG and gas price the shift was logged with."""
        with connect() as conn:
            old = find(conn, shift_id)
            odometer = read_odometer(form, db.odometer(conn, shift_id))
            if not db.update_shift(conn, replace(old, **read_shift(form, today()))):
                raise gone(shift_id)
            db.set_odometer(conn, shift_id, *odometer)
            return with_checks(conn, find(conn, shift_id), odometer, config.load(config_path))

    @app.delete("/api/shifts/{shift_id}")
    def delete_shift(shift_id: RowId) -> dict:
        with connect() as conn:
            find(conn, shift_id)
            db.delete_shift(conn, shift_id)
        return {"ok": True}

    @app.get("/api/charts")
    def charts() -> dict:
        with connect() as conn:
            return charts_json(conn, config.load(config_path), today())

    def settings_json() -> dict:
        cfg = config.load(config_path)
        eia = fuel.current(root, cfg)
        unchosen = "Choose your region to keep the price up to date." if cfg.gas_auto and not cfg.gas_region else None
        made = backup.load_status(root)
        return {"push_week": cfg.push_on(today()), "today": today().isoformat(),
                "push_week_ends": cfg.push_week_ends.isoformat() if cfg.push_on(today()) and cfg.push_week_ends else "",
                "schedule": {name: pacing.show_blocks(blocks) for name, blocks in zip(pacing.DAYS, cfg.schedule)},
                "vehicle_cost": "" if cfg.vehicle_cost is None else f"{cfg.vehicle_cost.normalize():f}",
                "irs_rate": f"{vehicle.rate(today(), replace(cfg, vehicle_cost=None)).normalize():f}", **{key: str(getattr(cfg, key)) for key in config.NUMBERS},
                **{key: "" if getattr(cfg, key) is None else str(getattr(cfg, key)) for key in config.PLACE},
                "gas_region": cfg.gas_region, "regions": config.REGIONS,
                "gas_price": sh.price(cfg.gas_price), "gas_auto": cfg.gas_auto,
                "irs_rate_2027": "" if cfg.irs_rate_2027 is None else f"{cfg.irs_rate_2027.normalize():f}",
                "has_eia_key": bool(cfg.eia_key),  # the key itself is never sent back
                "new_shift_price": sh.price(fuel.in_effect(root, cfg).gas_price),
                "backup": {"folder": cfg.backup_folder, "last": made.last, "error": made.error if cfg.backup_folder else None},
                "eia": {"price": None if eia.price is None else sh.price(Decimal(eia.price)), "region": config.REGIONS.get(eia.region),
                        "week": eia.week, "fetched_at": eia.fetched_at, "error": unchosen or eia.error,
                        "stale": fuel.is_stale(eia, now())}}

    @app.get("/api/settings")
    def get_settings() -> dict:
        return settings_json()

    @app.put("/api/settings")
    def put_settings(form: SettingsForm) -> dict:
        values = {key: read(form, key, config.parse_setting) for key in config.NUMBERS}
        for key in config.ABOVE_ZERO:
            if values[key] == 0:
                raise Refused("This must be more than 0.", field=key)
        if form.vehicle_cost is not None:
            values["vehicle_cost"] = read(form, "vehicle_cost", config.parse_vehicle_cost)
        config.save(config_path, replace(config.load(config_path), **values))
        return settings_json()

    @app.put("/api/push-week")
    def put_push_week(body: PushWeek) -> dict:
        cfg = config.load(config_path)
        ends = cfg.push_week_ends if cfg.push_on(today()) else None  # an end that has passed doesn't carry over
        if body.on and body.push_week_ends is not None:
            ends = read(body, "push_week_ends", lambda t: config.parse_push_end(t, today()))
        config.save(config_path, replace(cfg, push_week=body.on, push_week_ends=ends if body.on else None))
        return settings_json()

    @app.put("/api/schedule")
    def put_schedule(form: WeekBlocks) -> dict:
        schedule = tuple(read(form, name, pacing.parse_blocks) for name in pacing.DAYS)
        if name := pacing.overlapping_day(schedule):
            raise Refused("This starts before the last block of the day before is over.", field=name)
        config.save(config_path, replace(config.load(config_path), schedule=schedule))
        return settings_json()

    @app.put("/api/gas-auto")
    def put_gas_auto(body: GasAuto) -> dict:
        """Fetches a price straight away if one is needed, so a bad key shows at once."""
        cfg = config.load(config_path)
        key = read(body, "eia_key", config.parse_key) if body.eia_key.strip() else cfg.eia_key
        if body.on and not key:
            raise Refused("Paste your EIA key first.", field="eia_key")
        region = read(body, "gas_region", config.parse_region) if body.gas_region else cfg.gas_region
        if body.on and not region:
            raise Refused("Choose your region first.", field="gas_region")
        config.save(config_path, new := replace(cfg, gas_auto=body.on, eia_key=key, gas_region=region))
        fuel.refresh(root, now, force=key != cfg.eia_key or fuel.current(root, new).error is not None)
        return settings_json()

    @app.put("/api/irs-rate")
    def put_irs_rate(form: IrsRate) -> dict:
        config.save(config_path, replace(config.load(config_path), irs_rate_2027=read(form, "irs_rate_2027", config.parse_irs_rate)))
        return settings_json()

    @app.put("/api/home")
    def put_home(form: Home) -> dict:
        values = {key: read(form, key, lambda t: config.parse_place(t, limit)) for key, limit in config.PLACE.items()}
        config.save(config_path, replace(config.load(config_path), **values))
        return settings_json()

    @app.get("/api/backup.zip")
    def download_backup() -> Response:
        try:
            name, data = backup.download(root, now().astimezone().replace(tzinfo=None))
        except backup.BackupError as err:
            raise Refused(str(err), 500) from None
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.put("/api/backup-folder")
    def put_backup_folder(form: BackupFolder) -> dict:
        """Makes one straight away, so a folder that can't be written to shows at once."""
        folder = read(form, "backup_folder", backup.parse_folder)
        cfg = config.load(config_path)
        if folder:
            try:
                backup.copy_to(root, folder, now().astimezone().replace(tzinfo=None))
            except backup.BackupError as err:
                raise Refused(str(err), field="backup_folder") from None
        config.save(config_path, replace(cfg, backup_folder=folder))
        return settings_json()

    @app.get("/api/stations")
    def list_stations() -> dict:
        cfg = config.load(config_path)
        near = stations.nearby(root, cfg, now)
        average = fuel.auto_price(root, cfg)
        with connect() as conn:
            seen = db.last_station_prices(conn)

        def row(miles: float, s: stations.Station) -> dict:
            last = seen.get(s.id)
            return {"id": s.id, "name": s.name, "brand": s.brand, "address": s.address, "miles": f"{miles:.1f}",
                    "links": stations.links(s),
                    "last_seen": {"price": sh.price(last[0]), "date": last[1].isoformat()} if last else None}

        return {**near, "home_set": cfg.home is not None, "within": stations.MILES,
                "average": None if average is None else {"price": dollars(average), "week": fuel.current(root, cfg).week},
                "stations": None if near["stations"] is None else [row(*pair) for pair in near["stations"]]}

    @app.post("/api/station-prices", status_code=201)
    def log_station_price(body: StationPrice) -> dict:
        price = read(body, "price", config.parse_setting)
        if not Decimal("0.5") < price < 20:
            raise Refused("Enter the price per gallon, e.g. 3.199.", field="price")
        near = stations.nearby(root, config.load(config_path), now)["stations"] or []
        name = next((s.name for _, s in near if s.id == body.station), None)
        if name is None:
            raise Refused("That station isn't in the list any more. Reload the page.", 404)
        with connect() as conn:
            db.log_station_price(conn, body.station, name, today(), price)
        return {"last_seen": {"price": sh.price(price), "date": today().isoformat()}}

    # --- protections -------------------------------------------------------

    @app.middleware("http")
    async def check_access(request: Request, call_next):
        if reason := refusal(request.headers, request.method, request.url.path, phone):
            return JSONResponse({"error": reason}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def set_headers(request: Request, call_next):
        response = await call_next(request)
        is_api = request.url.path.startswith("/api/")
        response.headers["Cache-Control"] = "no-store" if is_api else "no-cache"
        response.headers["Content-Security-Policy"] = CONTENT_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    # Added last so it runs first: unknown Host headers never reach a route.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*LOCAL_HOSTS, *([phone.host] if phone else [])])

    @app.exception_handler(Refused)
    def refused(_: Request, err: Refused) -> JSONResponse:
        return JSONResponse({"error": str(err), "field": err.field}, status_code=err.status)

    @app.exception_handler(config.ConfigError)
    def bad_config(_: Request, err: config.ConfigError) -> JSONResponse:
        return JSONResponse({"error": f"Fix this on your Mac: {err}"}, status_code=500)

    for path, filename in PAGES.items():
        app.add_api_route(path, page(filename), methods=["GET"])
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def page(filename: str):
    def serve() -> FileResponse:
        return FileResponse(STATIC_DIR / filename)
    return serve


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    from gigledger import service
    from gigledger.phone import SetupProblem, load_phone

    parser = argparse.ArgumentParser(prog="python -m gigledger.web", description="Run the GigLedger web UI.")
    parser.add_argument("--no-browser", action="store_true", help="don't open it in your browser")
    args = parser.parse_args(argv)
    os.umask(0o077)  # files created from here on are readable only by you
    try:
        config.load(config_file(ROOT))
        phone = load_phone(ROOT)
    except (config.ConfigError, SetupProblem) as err:
        sys.exit(f"GigLedger can't start: {err}")
    url = f"http://127.0.0.1:{PORT}/"
    print(f"GigLedger on this Mac: {url}")
    print(f"On your phone:         {phone.url}/" if phone else
          "Phone access is off. To set it up: .venv/bin/python -m gigledger.phone")
    if service.answers():
        print("It's already running, so there's nothing to start.")
        if not args.no_browser:
            webbrowser.open(url)
        return
    print("Press Ctrl-C to stop.")
    if not args.no_browser:
        # Daemon: if the server can't start (say, port in use), nothing opens.
        timer = threading.Timer(1.5, webbrowser.open, args=[url])
        timer.daemon = True
        timer.start()
    fuel.keep_fresh(ROOT)
    backup.keep_nightly(ROOT)
    uvicorn.run(create_app(ROOT, phone), host="127.0.0.1", port=PORT, log_level="warning",
                proxy_headers=False)  # access.py reads the proxy headers itself


if __name__ == "__main__":
    main()
