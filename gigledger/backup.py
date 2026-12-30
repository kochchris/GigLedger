"""Backups: a zip of the database and settings, to download or copy to a folder nightly.

The EIA key is left out, so a backup is safe to keep in cloud storage. Only
gigledger-backup-<date>.zip files are ever written, and none are deleted."""
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import zipfile
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable

from gigledger import config, db
from gigledger.paths import ROOT, config_file, data_dir, write_private

NIGHTLY_HOUR = 2  # from 2 AM, or once the Mac is next awake
SECRETS = ("eia_key",)
README = """GigLedger backup

To restore: stop GigLedger, then copy gigledger.db and config.json into
~/Library/Application Support/GigLedger, and start it again.
Your EIA key isn't included. Paste it again in Settings.
"""
_lock = threading.Lock()


class BackupError(Exception):
    """Why there's no backup, in words for the Settings page."""


@dataclass(frozen=True)
class Status:
    last: str | None = None          # when the last good backup was made, local time
    last_nightly: str | None = None  # the date of the last one copied to the folder
    error: str | None = None         # why the last nightly copy failed, if it did


def status_file(root: Path) -> Path:
    return data_dir(root) / "last_backup.json"


def load_status(root: Path) -> Status:
    """A missing or damaged file is the same as no backups yet."""
    try:
        raw = json.loads(status_file(root).read_text())
        status = Status(**{k: raw.get(k) for k in Status.__dataclass_fields__})
        if status.last is not None:
            datetime.fromisoformat(status.last)
        return status
    except (OSError, ValueError, TypeError, AttributeError):
        return Status()


def _save_status(root: Path, status: Status) -> None:
    write_private(status_file(root), json.dumps(asdict(status), indent=2) + "\n")


def _count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM shifts").fetchone()[0]


def _database(root: Path) -> bytes:
    """A copy of the database, safe while it's in use, and checked before it's trusted."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "gigledger.db"
        with closing(db.connect(data_dir(root) / "gigledger.db")) as conn, closing(sqlite3.connect(path)) as out:
            conn.backup(out)
            if out.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or _count(out) != _count(conn):
                raise BackupError("The copy of the database didn't match, so it wasn't kept. Try again.")
        return path.read_bytes()


def make(root: Path, now: datetime) -> tuple[str, bytes]:
    """(file name, zip). Raises BackupError."""
    try:
        settings = json.loads(config_file(root).read_text()) if config_file(root).exists() else {}
        for key in SECRETS:
            settings.pop(key, None)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("gigledger.db", _database(root))
            z.writestr("config.json", json.dumps(settings, indent=2) + "\n")
            z.writestr("README.txt", README)
    except (OSError, ValueError, sqlite3.Error) as err:
        raise BackupError(f"Couldn't make the backup: {err}") from None
    return f"gigledger-backup-{now:%Y-%m-%d}.zip", out.getvalue()


def download(root: Path, now: datetime) -> tuple[str, bytes]:
    with _lock:
        made = make(root, now)
        _save_status(root, replace(load_status(root), last=now.isoformat(timespec="seconds")))
        return made


def parse_folder(text: str) -> str:
    """An existing folder that isn't GigLedger's own. Blank turns nightly copies off."""
    if not text.strip():
        return ""
    folder = Path(text.strip()).expanduser()
    if not folder.is_absolute():
        raise ValueError("Use the full path, like ~/Documents/Backups.")
    if not folder.is_dir():
        raise ValueError("There's no folder there. Make it first.")
    folder = folder.resolve()
    for ours in (ROOT.resolve(), data_dir().resolve()):
        if folder == ours or ours in folder.parents:
            raise ValueError("Pick a folder outside GigLedger's own.")
    return str(folder)


def copy_to(root: Path, folder: str, now: datetime) -> None:
    """Put today's backup in the folder, whole or not at all. Raises BackupError."""
    with _lock:
        name, data = make(root, now)
        try:
            if not Path(folder).is_dir():  # an unplugged drive: don't create a folder in its place
                raise BackupError(f"The folder isn't there: {folder}")
            fd, temp = tempfile.mkstemp(dir=folder, prefix=".gigledger-")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                os.replace(temp, Path(folder) / name)
            except BaseException:
                os.unlink(temp)
                raise
        except OSError as err:
            raise BackupError(f"Couldn't write to the folder: {err.strerror}.") from None
        _save_status(root, Status(now.isoformat(timespec="seconds"), now.date().isoformat()))


def is_due(status: Status, now: datetime) -> bool:
    return now.hour >= NIGHTLY_HOUR and status.last_nightly != now.date().isoformat()


def nightly(root: Path, now: datetime) -> None:
    """Copy to the folder if one is set and today's isn't done. A failure is
    saved for the Settings page, and tried again next time."""
    folder = config.load(config_file(root)).backup_folder
    status = load_status(root)
    if not folder or not is_due(status, now):
        return
    try:
        copy_to(root, folder, now)
    except BackupError as err:
        if status.error != str(err):
            _save_status(root, replace(status, error=str(err)))


def keep_nightly(root: Path, every: float = 600, now: Callable[[], datetime] = datetime.now) -> None:
    """Check in the background for as long as the server runs."""
    def loop():
        while True:
            try:
                nightly(root, now())
            except (config.ConfigError, OSError) as err:
                print(f"Nightly backup not made: {err}", flush=True)
            time.sleep(every)

    threading.Thread(target=loop, daemon=True, name="backup").start()
