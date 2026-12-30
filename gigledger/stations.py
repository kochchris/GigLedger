"""Gas stations near home, from OpenStreetMap's Overpass API. It knows where they
are but not what they charge, so each one links to pages that show prices, and
you can log what you paid.

The list is kept for a day in stations.json in the data folder.
"""
import json
import math
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from gigledger.config import Config
from gigledger.fuel import NETWORK_ERRORS, FetchError, age, now_utc
from gigledger.paths import data_dir, write_private

URL = "https://overpass-api.de/api/interpreter"
MILES = 5
MAX_AGE = timedelta(days=1)
RETRY = timedelta(minutes=5)  # after a failure, so reloading the page doesn't hammer a busy server
TIMEOUT = 15  # seconds; the page gives up after 20
_lock = threading.Lock()


@dataclass(frozen=True)
class Station:
    id: str  # "node/123", OpenStreetMap's own
    name: str
    brand: str | None
    address: str | None
    lat: float
    lng: float


def parse(raw) -> list[Station]:
    """Stations from Overpass's JSON, leaving out private ones such as fleet depots."""
    try:
        if raw.get("remark"):  # it ran out of time or memory: the list may be partial
            raise FetchError("OpenStreetMap's server was too busy to finish.")
        found = []
        for e in raw["elements"]:
            tags = e.get("tags", {})
            if tags.get("amenity") != "fuel" or tags.get("access") in ("private", "no"):
                continue
            spot = e if e["type"] == "node" else e["center"]  # a building's middle
            brand = tags.get("brand")
            street = " ".join(filter(None, (tags.get("addr:housenumber"), tags.get("addr:street"))))
            address = ", ".join(filter(None, (street, tags.get("addr:city")))) if tags.get("addr:street") else None
            found.append(Station(f"{e['type']}/{int(e['id'])}", tags.get("name") or brand or "Gas station", brand, address,
                                 float(spot["lat"]), float(spot["lon"])))
        return found
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FetchError("OpenStreetMap's answer wasn't readable.") from None


def fetch(lat: float, lng: float) -> list[Station]:
    query = f'[out:json][timeout:12];nwr["amenity"="fuel"](around:{round(MILES * 1609.344)},{lat},{lng});out center;'
    request = urllib.request.Request(URL, data=urllib.parse.urlencode({"data": query}).encode(),
                                     headers={"User-Agent": "gas-station-list/1.0"})  # Python's own is often refused
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as r:
            raw = json.load(r)
    except urllib.error.HTTPError as err:
        err.close()
        raise FetchError("OpenStreetMap's server is busy." if err.code in (429, 504) else
                         f"OpenStreetMap's server had a problem (HTTP {err.code}).") from None
    except NETWORK_ERRORS:
        raise FetchError("Couldn't reach OpenStreetMap.") from None
    except ValueError:
        raise FetchError("OpenStreetMap's answer wasn't readable.") from None
    return parse(raw)


def miles_between(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """In a straight line (haversine)."""
    a, b = math.radians(lat1), math.radians(lat2)
    h = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * 3958.8 * math.asin(math.sqrt(min(h, 1)))


def by_distance(stations: list[Station], lat: float, lng: float) -> list[tuple[float, Station]]:
    return sorted(((miles_between(lat, lng, s.lat, s.lng), s) for s in stations), key=lambda pair: (pair[0], pair[1].id))


def links(s: Station) -> dict[str, str]:
    """Pages that show live prices. Google's is its documented search link. GasBuddy
    has no documented one; this is its price map, centered on the station."""
    where = f"{s.name}, {s.address}" if s.address else f"{s.name} gas station near {s.lat:.5f},{s.lng:.5f}"
    return {
        "google": "https://www.google.com/maps/search/?" + urllib.parse.urlencode({"api": 1, "query": where}),
        "gasbuddy": "https://www.gasbuddy.com/gaspricemap?" + urllib.parse.urlencode(
            {"fuel": 1, "z": 16, "lat": f"{s.lat:.5f}", "lng": f"{s.lng:.5f}"}),
    }


def cache_file(root: Path) -> Path:
    return data_dir(root) / "stations.json"


def _load(root: Path, home: list[float]) -> dict:
    """What's saved for this home. Nothing, if home has moved or the file is damaged."""
    empty = {"home": home, "stations": None, "fetched_at": None, "tried_at": None, "error": None}
    try:
        raw = json.loads(cache_file(root).read_text())
        if raw["home"] != home:
            return empty
        for stamp in (raw["fetched_at"], raw["tried_at"]):
            if stamp is not None and datetime.fromisoformat(stamp).tzinfo is None:
                return empty
        if raw["stations"] is not None:
            raw["stations"] = [Station(**s) for s in raw["stations"]]
            datetime.fromisoformat(raw["fetched_at"])
        return {k: raw[k] for k in empty}
    except (OSError, ValueError, KeyError, TypeError):
        return empty


def nearby(root: Path, cfg: Config, now: Callable[[], datetime] = now_utc) -> dict:
    """{"stations": [(miles, Station)] or None, "fetched_at", "error"}, nearest first.
    An error along with stations means they're the last ones that could be had.
    Without a home nothing is looked up."""
    if cfg.home is None:
        return {"stations": None, "fetched_at": None, "error": None}
    home = [float(n) for n in cfg.home]
    with _lock:
        saved = _load(root, home)
        fresh = saved["stations"] is not None and age(saved["fetched_at"], now()) < MAX_AGE
        waiting = saved["error"] and age(saved["tried_at"], now()) < RETRY
        if not fresh and not waiting:
            tried = now().isoformat(timespec="seconds")
            try:
                saved = {"home": home, "stations": fetch(*home), "fetched_at": tried, "tried_at": tried, "error": None}
            except FetchError as err:
                saved |= {"tried_at": tried, "error": str(err)}
            keep = saved | {"stations": None if saved["stations"] is None else [asdict(s) for s in saved["stations"]]}
            write_private(cache_file(root), json.dumps(keep) + "\n")
    found = saved["stations"]
    return {"stations": None if found is None else by_distance(found, *home),
            "fetched_at": saved["fetched_at"], "error": saved["error"]}
