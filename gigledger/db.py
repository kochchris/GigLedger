"""SQLite storage. Only what was entered is stored, plus the MPG and gas price
in force at the time; derived values never are."""
import os
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from gigledger.config import Config
from gigledger.shifts import Shift
from gigledger.tax import Payment

VERSION = 4  # PRAGMA user_version. v1 databases have 0; 3 allows overnight shifts; 4 has tolls and dated tax payments

SHIFTS = """
CREATE TABLE {name} (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,  -- deleted ids are never reused
    date       TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL CHECK (end_time <> start_time),  -- earlier than start_time: next day
    miles      REAL NOT NULL CHECK (miles >= 0),
    gross      REAL NOT NULL CHECK (gross >= 0),
    mpg        REAL NOT NULL CHECK (mpg > 0),
    gas_price  REAL NOT NULL CHECK (gas_price >= 0),
    apps_used  TEXT NOT NULL DEFAULT '',  -- comma-separated tag, never used in math
    notes      TEXT NOT NULL DEFAULT '',
    tolls      REAL DEFAULT 0 CHECK (tolls >= 0)  -- and parking; empty means none
)"""
# Money moved to savings for tax. Before v4 this was one checkbox a week, in tax_moved.
TAX_PAYMENTS = """
CREATE TABLE IF NOT EXISTS tax_payments (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    date   TEXT NOT NULL,
    amount REAL NOT NULL CHECK (amount > 0),
    note   TEXT NOT NULL DEFAULT ''
)"""


# What you paid at each gas station. Made the first time it's needed and never used
# in shift math, so older code can still open the database.
STATION_PRICES = """
CREATE TABLE IF NOT EXISTS station_prices (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    station TEXT NOT NULL,  -- OpenStreetMap id, like node/123
    name    TEXT NOT NULL,  -- as it was then, in case it leaves the map
    date    TEXT NOT NULL,
    price   REAL NOT NULL CHECK (price > 0)
)"""


# Odometer readings, for shifts that have them. Like station_prices, this is made the
# first time it's needed, so older code can still open the database.
ODOMETER = """
CREATE TABLE IF NOT EXISTS odometer (
    shift_id INTEGER PRIMARY KEY,
    start    REAL CHECK (start >= 0),
    end      REAL CHECK (end >= start)
)"""


def connect(path: Path | str) -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        if _version(conn) != VERSION:
            _set_up(conn, path)
    except BaseException:
        conn.close()
        raise
    return conn


def _version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def _set_up(conn: sqlite3.Connection, path: Path | str) -> None:
    """Create the tables, or upgrade an older database after backing it up. It all
    happens in one transaction: either everything changes or nothing does."""
    if _version(conn) > VERSION:
        raise sqlite3.DatabaseError(f"{path} was made by a newer GigLedger")
    if _has(conn, "shifts") and path != ":memory:":
        backup(conn, Path(path))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if _version(conn) == VERSION:
            return  # another process got here first
        if _has(conn, "shifts"):
            _migrate(conn)
        else:
            conn.execute(SHIFTS.format(name="shifts"))
        conn.execute(TAX_PAYMENTS)
        if _has(conn, "tax_moved"):
            _ticks_to_payments(conn)
        conn.execute(f"PRAGMA user_version = {VERSION}")


def _migrate(conn: sqlite3.Connection) -> None:
    """Rebuild the shifts table in today's form, keeping every shift and its id."""
    before = conn.execute("SELECT count(*) FROM shifts").fetchone()[0]
    last_id = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'shifts'").fetchone()
    conn.execute(SHIFTS.format(name="shifts_new"))
    if _version(conn) == 0:
        _copy_v1(conn)
    else:
        old = {r["name"] for r in conn.execute("PRAGMA table_info(shifts)")}
        columns = ", ".join(("id", *(c for c in COLUMNS if c in old)))
        conn.execute(f"INSERT INTO shifts_new ({columns}) SELECT {columns} FROM shifts")
    if conn.execute("SELECT count(*) FROM shifts_new").fetchone()[0] != before:
        raise sqlite3.DatabaseError("the upgrade would have lost shifts, so nothing was changed")
    conn.execute("DROP TABLE shifts")
    conn.execute("ALTER TABLE shifts_new RENAME TO shifts")
    if last_id:
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'shifts'")
        conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('shifts', ?)", (last_id[0],))


def _copy_v1(conn: sqlite3.Connection) -> None:
    """Each v1 shift becomes one combined shift. Its app becomes the tag, and gas
    typed in by hand moves to the notes."""
    conn.execute("""
        INSERT INTO shifts_new (id, date, start_time, end_time, miles, gross, mpg, gas_price, apps_used, notes)
        SELECT id, date, start_time, end_time, miles, gross, ?, ?, app,
               CASE WHEN gas_cost IS NULL THEN notes
                    ELSE trim(notes || ' (gas entered: $' || printf('%.2f', gas_cost) || ')') END
        FROM shifts""", (float(Config.mpg), float(Config.gas_price)))


def _ticks_to_payments(conn: sqlite3.Connection) -> None:
    """Each ticked week becomes a payment of the same amount. The day it was ticked
    was never saved, so it's dated the end of that week, or today if that's sooner."""
    ticks = [(date.fromisoformat(r["week_start"]), r["amount"])
             for r in conn.execute("SELECT * FROM tax_moved WHERE amount > 0 ORDER BY week_start")]
    conn.executemany("INSERT INTO tax_payments (date, amount, note) VALUES (?, ?, ?)", [
        (min(monday + timedelta(days=6), date.today()).isoformat(), amount, f"Week of {monday}") for monday, amount in ticks])
    if [r["amount"] for r in conn.execute("SELECT amount FROM tax_payments ORDER BY id")] != [amount for _, amount in ticks]:
        raise sqlite3.DatabaseError("the upgrade would have changed tax records, so nothing was changed")
    conn.execute("DROP TABLE tax_moved")


def backup(conn: sqlite3.Connection, path: Path) -> Path:
    """An owner-only copy in the backups folder beside the database. Safe while it's in use."""
    folder = path.parent / "backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    dest = folder / f"{path.stem}-v{_version(conn) or 1}-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    os.close(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    out = sqlite3.connect(dest)
    try:
        conn.backup(out)
    finally:
        out.close()
    return dest


COLUMNS = ("date", "start_time", "end_time", "miles", "gross", "mpg", "gas_price", "apps_used", "notes", "tolls")


def _values(s: Shift) -> tuple:
    return (s.date.isoformat(), s.start_time, s.end_time, float(s.miles), float(s.gross), float(s.mpg),
            float(s.gas_price), ",".join(s.apps_used), s.notes, float(s.tolls))


def add_shift(conn: sqlite3.Connection, s: Shift) -> int:
    with conn:
        return conn.execute(f"INSERT INTO shifts ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                            _values(s)).lastrowid


def update_shift(conn: sqlite3.Connection, s: Shift) -> bool:
    """Save over the shift with the same id. False if it's gone."""
    with conn:
        return conn.execute(f"UPDATE shifts SET {', '.join(f'{c} = ?' for c in COLUMNS)} WHERE id = ?",
                            (*_values(s), s.id)).rowcount == 1


def _shift(row: sqlite3.Row) -> Shift:
    numbers = {k: Decimal(str(row[k] or 0)) for k in ("miles", "gross", "mpg", "gas_price", "tolls")}
    return Shift(
        id=row["id"], date=date.fromisoformat(row["date"]), start_time=row["start_time"], end_time=row["end_time"],
        apps_used=tuple(filter(None, row["apps_used"].split(","))), notes=row["notes"], **numbers,
    )


def get_shift(conn: sqlite3.Connection, shift_id: int) -> Shift | None:
    row = conn.execute("SELECT * FROM shifts WHERE id = ?", (shift_id,)).fetchone()
    return _shift(row) if row else None


def delete_shift(conn: sqlite3.Connection, shift_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM shifts WHERE id = ?", (shift_id,))
        if _has_odometer(conn):
            conn.execute("DELETE FROM odometer WHERE shift_id = ?", (shift_id,))


def nearby_shifts(conn: sqlite3.Connection, day: date) -> list[Shift]:
    """Any shift that could overlap one starting that day."""
    return shifts_between(conn, day - timedelta(days=1), day + timedelta(days=1))


def _has_odometer(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'odometer'").fetchone() is not None


def odometer(conn: sqlite3.Connection, shift_id: int) -> tuple[Decimal | None, Decimal | None]:
    row = conn.execute("SELECT start, end FROM odometer WHERE shift_id = ?", (shift_id,)).fetchone() if _has_odometer(conn) else None
    return tuple(None if v is None else Decimal(str(v)) for v in row) if row else (None, None)


def set_odometer(conn: sqlite3.Connection, shift_id: int, start: Decimal | None, end: Decimal | None) -> None:
    """Both None removes the readings."""
    if start is None and end is None and not _has_odometer(conn):
        return
    with conn:
        conn.execute(ODOMETER)
        conn.execute("DELETE FROM odometer WHERE shift_id = ?", (shift_id,))
        if start is not None or end is not None:
            conn.execute("INSERT INTO odometer VALUES (?, ?, ?)", (shift_id, *(None if v is None else float(v) for v in (start, end))))


def recent_shifts(conn: sqlite3.Connection, limit: int) -> list[Shift]:
    """Newest first."""
    return [_shift(r) for r in conn.execute(
        "SELECT * FROM shifts ORDER BY date DESC, start_time DESC, id DESC LIMIT ?", (limit,))]


def shifts_between(conn: sqlite3.Connection, first: date, last: date) -> list[Shift]:
    """Oldest first, both ends included."""
    return [_shift(r) for r in conn.execute(
        "SELECT * FROM shifts WHERE date BETWEEN ? AND ? ORDER BY date, start_time, id",
        (first.isoformat(), last.isoformat()))]


def tax_payments(conn: sqlite3.Connection) -> list[Payment]:
    """Oldest first."""
    return [Payment(date.fromisoformat(r["date"]), Decimal(str(r["amount"])), r["note"], r["id"])
            for r in conn.execute("SELECT * FROM tax_payments ORDER BY date, id")]


def add_tax_payment(conn: sqlite3.Connection, p: Payment) -> int:
    with conn:
        return conn.execute("INSERT INTO tax_payments (date, amount, note) VALUES (?, ?, ?)",
                            (p.date.isoformat(), float(p.amount), p.note)).lastrowid


def delete_tax_payment(conn: sqlite3.Connection, payment_id: int) -> bool:
    with conn:
        return conn.execute("DELETE FROM tax_payments WHERE id = ?", (payment_id,)).rowcount == 1


def log_station_price(conn: sqlite3.Connection, station: str, name: str, day: date, price: Decimal) -> None:
    with conn:
        conn.execute(STATION_PRICES)
        conn.execute("INSERT INTO station_prices (station, name, date, price) VALUES (?, ?, ?, ?)",
                     (station, name, day.isoformat(), float(price)))


def last_station_prices(conn: sqlite3.Connection) -> dict[str, tuple[Decimal, date]]:
    """The latest price logged at each station."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'station_prices'").fetchone():
        return {}
    return {r["station"]: (Decimal(str(r["price"])), date.fromisoformat(r["date"]))
            for r in conn.execute("SELECT * FROM station_prices ORDER BY date, id")}
