"""Local web UI: a second front end to the database and settings the CLI uses.

Run with `.venv/bin/python -m gigledger.web`. It binds to 127.0.0.1 only, and
access.py decides which requests to refuse.
"""
import argparse
import os
import sqlite3
import sys
import threading
import webbrowser
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path as FilePath
from typing import Annotated, Callable, Literal

from fastapi import FastAPI, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from gigledger import config, db, fuel, stations
from gigledger import shifts as sh
from gigledger.access import LOCAL_HOSTS, PORT, Phone, refusal
from gigledger.paths import ROOT, config_file, data_dir
from gigledger.shifts import Shift, Totals

STATIC_DIR = FilePath(__file__).parent / "static"
PAGES = {"/": "dashboard.html", "/add": "add.html", "/edit": "add.html", "/shifts": "shifts.html",
         "/charts": "charts.html", "/settings": "settings.html", "/gas": "gas.html"}

# Pages may load only GigLedger's own files, inline scripts and styles are
# refused, and no site may embed them.
CONTENT_POLICY = "; ".join((
    "default-src 'none'", "script-src 'self'", "style-src 'self'", "img-src 'self'", "connect-src 'self'",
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


class TaxMoved(BaseModel):
    week_start: date
    moved: bool
    owed: Decimal  # the amount the page was showing


class SettingsForm(BaseModel):
    weekly_target: str
    push_target: str
    mpg: str
    gas_price: str


class PushWeek(BaseModel):
    on: bool


class GasAuto(BaseModel):
    on: bool
    eia_key: str = ""     # blank keeps the saved one
    gas_region: str = ""  # likewise


class Home(BaseModel):
    home_lat: str
    home_lng: str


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
            "hours": f"{item.hours:.2f}", "miles": str(item.miles), "per_hour": dollars(item.per_hour),
            "per_mile": dollars(item.per_mile), "band": sh.hourly_band(item.per_hour)}


def shift_json(s: Shift) -> dict:
    return {"id": s.id, "date": s.date.isoformat(), "start_time": s.start_time, "end_time": s.end_time,
            "ends_next_day": s.ends_next_day,
            "apps_used": s.apps_used, "notes": s.notes, "mpg": f"{s.mpg.normalize():f}", "gas_price": sh.price(s.gas_price), **figures(s)}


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
    }


ShiftId = Annotated[int, Path(ge=1, le=2**63 - 1)]


def gone(shift_id: int) -> Refused:
    return Refused(f"Shift #{shift_id} is gone. It may have been deleted.", 404)


def find(conn: sqlite3.Connection, shift_id: int) -> Shift:
    shift = db.get_shift(conn, shift_id)
    if shift is None:
        raise gone(shift_id)
    return shift


def tax_by_week(conn: sqlite3.Connection, this_monday: date) -> list[tuple[date, Decimal, Decimal]]:
    """(week, owed, moved) for every week from the first one with a shift or a tax record."""
    by_week: dict[date, list[Shift]] = {}
    for s in db.shifts_between(conn, date.min, this_monday + timedelta(days=6)):
        by_week.setdefault(sh.week_bounds(s.date)[0], []).append(s)
    moved = db.all_tax_moved(conn)
    weeks, week = [], min([*by_week, *moved], default=None)
    while week is not None and week <= this_monday:
        weeks.append((week, sh.total(by_week.get(week, [])).tax, moved.get(week, Decimal(0))))
        week += timedelta(days=7)
    return weeks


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
    tax, owed_sum, moved_sum = [], Decimal(0), Decimal(0)
    for week, owed, moved in tax_by_week(conn, monday):
        owed_sum += owed
        moved_sum += moved
        tax.append({"start": week.isoformat(), "owed": dollars(owed_sum), "moved": dollars(moved_sum)})
    return {
        "daily": [{"date": d.isoformat(), "gross": dollars(t.gross), "gas": dollars(t.gas),
                   "net": dollars(t.net)} for d, t in by_day],
        "hourly": [shift_json(s) for s in shifts if today - timedelta(days=30) < s.date <= today],
        "weekly": [{"start": w.isoformat(), "gross": dollars(week_total(w).gross)}
                   for w in (monday - timedelta(weeks=n) for n in range(7, -1, -1))],
        "target": dollars(cfg.target),
        "tax": tax,
    }


def create_app(root: FilePath, phone: Phone | None = None, today: Callable[[], date] = date.today,
               now: Callable[[], datetime] = fuel.now_utc) -> FastAPI:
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
        pace = sh.pace(combined.gross, cfg.target, today())
        unmoved = sum((owed - moved for _, owed, moved in tax_by_week(conn, monday)), Decimal(0))
        return {
            "start": monday.isoformat(), "end": sunday.isoformat(),
            "combined": {"count": combined.count, **figures(combined)},
            "gas_auto": gas_note(cfg, shifts),
            "target": dollars(cfg.target), "push_week": cfg.push_week,
            "target_left": dollars(max(cfg.target - combined.gross, Decimal(0))),
            "percent": f"{combined.gross / cfg.target * 100:.0f}",
            "pace": {"state": pace.state, "per_day": dollars(pace.per_day), "days": [d.isoformat() for d in pace.days]},
            "tax_moved": dollars(db.tax_moved(conn, monday)),
            "tax_left_all_time": dollars(max(unmoved, Decimal(0))),
            "recent": [shift_json(s) for s in db.recent_shifts(conn, 5)],
            "best_and_worst": [shift_json(s) for s in extremes] if extremes else None,
        }

    @app.get("/api/week")
    def week() -> dict:
        with connect() as conn:
            return week_json(conn)

    @app.put("/api/tax-moved")
    def set_tax_moved(body: TaxMoved) -> dict:
        """Like `week --tax-moved`, but refused if the page was out of date: it
        must never record an amount you didn't see."""
        with connect() as conn:
            monday, sunday = sh.week_bounds(today())
            if body.week_start != monday:
                raise Refused("A new week has started. Check the new figures and try again.", 409)
            owed = sh.total(db.shifts_between(conn, monday, sunday)).tax
            if body.moved and body.owed != owed:
                raise Refused("The amount owed has changed. Check the new figure and try again.", 409)
            db.set_tax_moved(conn, monday, owed if body.moved else None)
            return week_json(conn)

    @app.get("/api/shifts")
    def list_shifts(week: Literal["this", "last", "all"] = "this") -> dict:
        first, last = date.min, date.max
        if week != "all":
            first, last = sh.week_bounds(today() - timedelta(days=7 if week == "last" else 0))
        with connect() as conn:
            shifts = db.shifts_between(conn, first, last)
        return {"shifts": [shift_json(s) for s in reversed(shifts)]}

    @app.post("/api/shifts", status_code=201)
    def add_shift(form: ShiftForm) -> dict:
        cfg = fuel.in_effect(root, config.load(config_path))
        shift = Shift(**read_shift(form, today()), mpg=cfg.mpg, gas_price=cfg.gas_price)
        with connect() as conn:
            return {"shift": shift_json(db.get_shift(conn, db.add_shift(conn, shift)))}

    @app.post("/api/preview")
    def preview(form: ShiftForm, shift_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None) -> dict:
        """What saving this form would show, by the same code. Saves nothing."""
        fields = read_shift(form, today())
        if shift_id is None:
            cfg = fuel.in_effect(root, config.load(config_path))
            return {"shift": shift_json(Shift(**fields, mpg=cfg.mpg, gas_price=cfg.gas_price))}
        with connect() as conn:
            return {"shift": shift_json(replace(find(conn, shift_id), **fields))}

    @app.get("/api/shifts/{shift_id}")
    def get_shift(shift_id: ShiftId) -> dict:
        with connect() as conn:
            return {"shift": shift_json(find(conn, shift_id))}

    @app.put("/api/shifts/{shift_id}")
    def edit_shift(shift_id: ShiftId, form: ShiftForm) -> dict:
        """Keeps the MPG and gas price the shift was logged with."""
        with connect() as conn:
            old = find(conn, shift_id)
            if not db.update_shift(conn, replace(old, **read_shift(form, today()))):
                raise gone(shift_id)
            return {"shift": shift_json(find(conn, shift_id))}

    @app.delete("/api/shifts/{shift_id}")
    def delete_shift(shift_id: ShiftId) -> dict:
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
        return {"push_week": cfg.push_week, **{key: str(getattr(cfg, key)) for key in config.NUMBERS},
                **{key: "" if getattr(cfg, key) is None else str(getattr(cfg, key)) for key in config.PLACE},
                "gas_region": cfg.gas_region, "regions": config.REGIONS,
                "gas_price": sh.price(cfg.gas_price), "gas_auto": cfg.gas_auto,
                "has_eia_key": bool(cfg.eia_key),  # the key itself is never sent back
                "new_shift_price": sh.price(fuel.in_effect(root, cfg).gas_price),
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
        config.save(config_path, replace(config.load(config_path), **values))
        return settings_json()

    @app.put("/api/push-week")
    def put_push_week(body: PushWeek) -> dict:
        config.save(config_path, replace(config.load(config_path), push_week=body.on))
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

    @app.put("/api/home")
    def put_home(form: Home) -> dict:
        values = {key: read(form, key, lambda t: config.parse_place(t, limit)) for key, limit in config.PLACE.items()}
        config.save(config_path, replace(config.load(config_path), **values))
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
    uvicorn.run(create_app(ROOT, phone), host="127.0.0.1", port=PORT, log_level="warning",
                proxy_headers=False)  # access.py reads the proxy headers itself


if __name__ == "__main__":
    main()
