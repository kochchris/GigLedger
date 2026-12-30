"""The automatic gas price: EIA's weekly average for regular in the
region you choose in Settings.

The web server refreshes it in the background and keeps it in gas_price.json in
the data folder. Logging a shift only ever reads that file, so a slow or broken
EIA can't get in the way. After a failure the last price stays in use.
"""
import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

from gigledger import config
from gigledger.config import Config
from gigledger.paths import config_file, data_dir, write_private

URL = "https://api.eia.gov/v2/petroleum/pri/gnd/data/"
REFRESH = timedelta(days=1)
RETRY = timedelta(hours=1)  # after a failure
TIMEOUT = 10  # seconds
NETWORK_ERRORS = (OSError, http.client.HTTPException)  # URLError and timeouts are OSErrors
_lock = threading.Lock()


class FetchError(Exception):
    """Why there's no new price, in words for the Settings page. Never holds the key."""


@dataclass(frozen=True)
class Cached:
    price: str | None = None       # dollars a gallon, as EIA wrote it
    week: str | None = None        # the Monday EIA dates it
    fetched_at: str | None = None  # last success, UTC
    tried_at: str | None = None    # last attempt, UTC
    error: str | None = None       # why the last attempt failed, if it did
    region: str = ""               # which of config.REGIONS it's for


def series(region: str) -> str:
    """EIA's name for regular, all formulations, retail, in one region."""
    return f"EMM_EPMR_PTE_{region}_DPG"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def cache_file(root: Path) -> Path:
    return data_dir(root) / "gas_price.json"


def _price(value) -> Decimal:
    price = Decimal(str(value))
    if not price.is_finite() or not Decimal("0.5") < price < 20:
        raise ValueError("not a believable price")
    return price


def parse(raw, region: str) -> tuple[Decimal, date]:
    """(price, week) of the newest week that has a price, from EIA's JSON."""
    try:
        rows = [(date.fromisoformat(r["period"]), _price(r["value"])) for r in raw["response"]["data"]
                if r["series"] == series(region) and r["value"] is not None]
        week, price = max(rows)
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise FetchError("EIA's answer didn't have a gas price in it.") from None
    return price, week


def fetch(key: str, region: str) -> tuple[Decimal, date]:
    query = urllib.parse.urlencode({
        "api_key": key, "frequency": "weekly", "data[0]": "value", "facets[series][]": series(region),
        "sort[0][column]": "period", "sort[0][direction]": "desc", "length": 5})
    try:
        with urllib.request.urlopen(f"{URL}?{query}", timeout=TIMEOUT) as r:
            raw = json.load(r)
    except urllib.error.HTTPError as err:
        err.close()
        raise FetchError({403: "EIA didn't accept the API key.", 429: "EIA says too many requests."}
                         .get(err.code, f"EIA had a problem (HTTP {err.code}).")) from None
    except NETWORK_ERRORS:
        raise FetchError("Couldn't reach EIA.") from None
    except ValueError:
        raise FetchError("EIA's answer wasn't readable.") from None
    return parse(raw, region)


def load(root: Path) -> Cached:
    """The saved price. A missing or damaged file is the same as none: it's only a cache."""
    try:
        raw = json.loads(cache_file(root).read_text())
        cached = Cached(**{k: raw[k] for k in Cached.__dataclass_fields__ if k != "region"}, region=raw.get("region", ""))
        for stamp in (cached.fetched_at, cached.tried_at):
            if stamp is not None and datetime.fromisoformat(stamp).tzinfo is None:
                raise ValueError("no time zone")
        if cached.price is not None:
            _price(cached.price)
            date.fromisoformat(cached.week)
            datetime.fromisoformat(cached.fetched_at)
        return cached
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
        return Cached()


def current(root: Path, cfg: Config) -> Cached:
    """The saved price, if it's for the region in Settings. Files from before there
    was a choice name no region, and stay in use until one is chosen."""
    cached = load(root)
    return cached if cached.region == cfg.gas_region else Cached(region=cfg.gas_region)


def age(stamp: str, now: datetime) -> timedelta:
    """A time in the future (the clock was changed) counts as long ago."""
    passed = now - datetime.fromisoformat(stamp)
    return passed if passed >= timedelta(0) else timedelta.max


def is_due(cached: Cached, now: datetime) -> bool:
    return cached.tried_at is None or age(cached.tried_at, now) >= (RETRY if cached.error else REFRESH)


def is_stale(cached: Cached, now: datetime) -> bool:
    """There is a price, but it couldn't be refreshed. An hour's grace: the server
    looks every few minutes, and a Mac that just woke up needs a moment."""
    return cached.price is not None and (cached.error is not None or age(cached.fetched_at, now) > REFRESH + RETRY)


def refresh(root: Path, now: Callable[[], datetime] = now_utc, force: bool = False) -> None:
    """Get a new price if the toggle is on and one is due. Never raises for a
    failed fetch: the last price is kept and the reason saved."""
    with _lock:
        cfg = config.load(config_file(root))
        cached = current(root, cfg)
        if not cfg.gas_auto or not cfg.eia_key or not cfg.gas_region or not (force or is_due(cached, now())):
            return
        tried = now().isoformat(timespec="seconds")
        try:
            price, week = fetch(cfg.eia_key, cfg.gas_region)
            cached = Cached(str(price), week.isoformat(), tried, tried, region=cfg.gas_region)
        except FetchError as err:
            cached = replace(cached, tried_at=tried, error=str(err))
        write_private(cache_file(root), json.dumps(asdict(cached), indent=2) + "\n")


def auto_price(root: Path, cfg: Config) -> Decimal | None:
    """EIA's price if it's in use. None means the manual price is."""
    price = current(root, cfg).price if cfg.gas_auto else None
    return None if price is None else Decimal(price)


def in_effect(root: Path, cfg: Config) -> Config:
    """The settings a new shift is logged with. Don't save these: the manual price is replaced."""
    price = auto_price(root, cfg)
    return cfg if price is None else replace(cfg, gas_price=price)


def keep_fresh(root: Path, every: float = 600) -> None:
    """Refresh in the background for as long as the server runs."""
    def loop():
        while True:
            try:
                refresh(root)
            except (config.ConfigError, OSError) as err:
                print(f"Gas price not refreshed: {err}", flush=True)
            time.sleep(every)

    threading.Thread(target=loop, daemon=True, name="gas-price").start()
