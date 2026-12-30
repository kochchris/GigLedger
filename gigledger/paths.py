"""Where things live. Your data is kept out of the project folder, so it can't
be committed by accident or uploaded with a synced Desktop."""
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def data_dir(root: Path = ROOT) -> Path:
    """The database, phone settings and exports. GIGLEDGER_HOME overrides it.
    Any other root (the tests use temporary ones) keeps its data inside itself,
    so tests can never reach your real data."""
    if root != ROOT:
        return root / "data"
    custom = os.environ.get("GIGLEDGER_HOME")
    return Path(custom).expanduser() if custom else Path.home() / "Library" / "Application Support" / "GigLedger"


def write_private(path: Path, text: str) -> None:
    """Swap the file in whole, readable only by you, so nothing ever reads half of it."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def config_file(root: Path = ROOT) -> Path:
    return data_dir(root) / "config.json"
