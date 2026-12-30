"""SQLite storage. Only what was entered is stored, plus the MPG and gas price
in force at the time; derived values never are."""
import os
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from gigledger.config import Config
from gigledger.shifts import Shift

VERSION = 3  # PRAGMA user_version. v1 databases have 0; 3 allows overnight shifts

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
    notes      TEXT NOT NULL DEFAULT ''
)"""
# The weekly "tax moved" checkbox: how much had been moved when it was ticked.
TAX_MOVED = """
CREATE TABLE IF NOT EXISTS tax_moved (
    week_start TEXT PRIMARY KEY,
    amount     REAL NOT NULL CHECK (amount >= 0)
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


def _has_shifts(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'shifts'").fetchone() is not None


def _set_up(conn: sqlite3.Connection, path: Path | str) -> None:
    """Create the tables, or upgrade an older database after backing it up. It all
    happens in one transaction: either everything changes or nothing does."""
    if _version(conn) > VERSION:
        raise sqlite3.DatabaseError(f"{path} was made by a newer GigLedger")
    if _has_shifts(conn) and path != ":memory:":
        backup(conn, Path(path))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if _version(conn) == VERSION:
            return  # another process got here first
        if _has_shifts(conn):
            _migrate(conn)
        else:
            conn.execute(SHIFTS.format(name="shifts"))
        conn.execute(TAX_MOVED)
        conn.execute(f"PRAGMA user_version = {VERSION}")


def _migrate(conn: sqlite3.Connection) -> None:
    """Rebuild the shifts table in today's form, keeping every shift and its id."""
    before = conn.execute("SELECT count(*) FROM shifts").fetchone()[0]
    last_id = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'shifts'").fetchone()
    conn.execute(SHIFTS.format(name="shifts_new"))
    if _version(conn) == 0:
        _copy_v1(conn)
    else:
        columns = ", ".join(("id", *COLUMNS))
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


COLUMNS = ("date", "start_time", "end_time", "miles", "gross", "mpg", "gas_price", "apps_used", "notes")


def _values(s: Shift) -> tuple:
    return (s.date.isoformat(), s.start_time, s.end_time, float(s.miles), float(s.gross), float(s.mpg),
            float(s.gas_price), ",".join(s.apps_used), s.notes)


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
    numbers = {k: Decimal(str(row[k])) for k in ("miles", "gross", "mpg", "gas_price")}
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


def recent_shifts(conn: sqlite3.Connection, limit: int) -> list[Shift]:
    """Newest first."""
    return [_shift(r) for r in conn.execute(
        "SELECT * FROM shifts ORDER BY date DESC, start_time DESC, id DESC LIMIT ?", (limit,))]


def shifts_between(conn: sqlite3.Connection, first: date, last: date) -> list[Shift]:
    """Oldest first, both ends included."""
    return [_shift(r) for r in conn.execute(
        "SELECT * FROM shifts WHERE date BETWEEN ? AND ? ORDER BY date, start_time, id",
        (first.isoformat(), last.isoformat()))]


def tax_moved(conn: sqlite3.Connection, week_start: date) -> Decimal | None:
    row = conn.execute("SELECT amount FROM tax_moved WHERE week_start = ?",
                       (week_start.isoformat(),)).fetchone()
    return Decimal(str(row["amount"])) if row else None


def all_tax_moved(conn: sqlite3.Connection) -> dict[date, Decimal]:
    return {date.fromisoformat(r["week_start"]): Decimal(str(r["amount"])) for r in conn.execute("SELECT * FROM tax_moved")}


def set_tax_moved(conn: sqlite3.Connection, week_start: date, amount: Decimal | None) -> None:
    """Tick the week's checkbox with the amount moved; None unticks it."""
    with conn:
        if amount is None:
            conn.execute("DELETE FROM tax_moved WHERE week_start = ?", (week_start.isoformat(),))
        else:
            conn.execute("INSERT OR REPLACE INTO tax_moved VALUES (?, ?)",
                         (week_start.isoformat(), float(amount)))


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
