"""User settings, kept in config.json in the data folder (see paths.py)."""
import json
import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from gigledger import pace
from gigledger.paths import write_private


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    weekly_target: Decimal = Decimal("500")
    push_target: Decimal = Decimal("750")
    push_week: bool = False  # stays on until switched off, or the day below is over
    push_week_ends: date | None = None  # the last day of it
    schedule: pace.Schedule = pace.NO_BLOCKS  # the blocks you plan to work each week (pace.py)
    mpg: Decimal = Decimal("30")
    gas_price: Decimal = Decimal("3.00")  # per gallon; the fallback when gas_auto is on
    gas_auto: bool = False  # use EIA's weekly average (fuel.py)
    gas_region: str = ""  # one of REGIONS; none until you choose
    vehicle_cost: Decimal | None = None  # cents a mile, gas included; none means the IRS rate (rates.py)
    backup_folder: str = ""  # nightly backups go here; blank is off (backup.py)
    eia_key: str = field(default="", repr=False)
    irs_rate_2027: Decimal | None = None  # cents a mile, once the IRS announces it (rates.py)
    home_lat: Decimal | None = field(default=None, repr=False)  # none until you set it
    home_lng: Decimal | None = field(default=None, repr=False)

    def push_on(self, today: date) -> bool:
        return self.push_week and (self.push_week_ends is None or today <= self.push_week_ends)

    def target_on(self, today: date) -> Decimal:
        return self.push_target if self.push_on(today) else self.weekly_target

    @property
    def home(self) -> tuple[Decimal, Decimal] | None:
        return None if self.home_lat is None or self.home_lng is None else (self.home_lat, self.home_lng)


NUMBERS = ("weekly_target", "push_target", "mpg", "gas_price")
ABOVE_ZERO = ("weekly_target", "push_target", "mpg")
SWITCHES = ("push_week", "gas_auto")
PLACE = {"home_lat": 90, "home_lng": 180}  # the furthest from 0 each can be
# EIA's areas for gas prices, by its own codes
REGIONS = {"NUS": "U.S. average", "R1X": "New England", "R1Y": "Central Atlantic", "R1Z": "Lower Atlantic",
           "R20": "Midwest", "R30": "Gulf Coast", "R40": "Rocky Mountain", "R50": "West Coast"}
RETIRED = ("gas_cost_per_mile",)  # v1


def load(path: Path) -> Config:
    """Read settings; a missing file or key falls back to the default."""
    if not path.exists():
        return Config()
    try:
        raw = json.loads(path.read_text(), parse_float=Decimal, parse_int=Decimal)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a JSON object")
    config = Config(**{k: raw[k] for k in Config.__dataclass_fields__ if k in raw})
    for key in NUMBERS:
        value = getattr(config, key)
        if not isinstance(value, Decimal) or value < 0:
            raise ConfigError(f"{path}: {key} must be a number, 0 or more")
        if key in ABOVE_ZERO and value == 0:
            raise ConfigError(f"{path}: {key} must be more than 0")
    for key, limit in PLACE.items():
        value = getattr(config, key)
        if value is not None and (not isinstance(value, Decimal) or not -limit <= value <= limit):
            raise ConfigError(f"{path}: {key} must be a number from -{limit} to {limit}")
    if config.irs_rate_2027 is not None and not (isinstance(config.irs_rate_2027, Decimal) and 10 <= config.irs_rate_2027 < 200):
        raise ConfigError(f"{path}: irs_rate_2027 must be in cents a mile, like 76")
    if config.vehicle_cost is not None and not (isinstance(config.vehicle_cost, Decimal) and 0 <= config.vehicle_cost < 1000):
        raise ConfigError(f"{path}: vehicle_cost must be in cents a mile, like 76")
    if config.push_week_ends is not None:
        try:
            config = replace(config, push_week_ends=date.fromisoformat(config.push_week_ends))
        except (TypeError, ValueError):
            raise ConfigError(f"{path}: push_week_ends must be a date like 2026-01-31") from None
    if "schedule" in raw:
        config = replace(config, schedule=read_schedule(path, raw["schedule"]))
    for key in SWITCHES:
        if not isinstance(getattr(config, key), bool):
            raise ConfigError(f"{path}: {key} must be true or false")
    if not isinstance(config.eia_key, str):
        raise ConfigError(f"{path}: eia_key must be text in quotes")
    if config.gas_region not in ("", *REGIONS):
        raise ConfigError(f"{path}: gas_region must be one of {', '.join(REGIONS)}")
    if not isinstance(config.backup_folder, str):
        raise ConfigError(f"{path}: backup_folder must be text in quotes")
    return config


def read_schedule(path: Path, saved: object) -> pace.Schedule:
    """{"sat": "10am-12pm, 3pm-6pm"}; a missing day is a day off."""
    if not isinstance(saved, dict) or not set(saved) <= set(pace.DAYS) or not all(isinstance(v, str) for v in saved.values()):
        raise ConfigError(f"{path}: schedule must be like {{\"sat\": \"10am-12pm, 3pm-6pm\"}}")
    days = []
    for name in pace.DAYS:
        try:
            days.append(pace.parse_blocks(saved.get(name, "")))
        except ValueError as exc:
            raise ConfigError(f"{path}: schedule, {name}: {exc}") from None
    if name := pace.overlapping_day(tuple(days)):
        raise ConfigError(f"{path}: schedule, {name}: the block before it isn't over yet")
    return tuple(days)


def parse_setting(text: str) -> Decimal:
    """A number typed on the Settings page. Four decimals, for prices like 3.199."""
    try:
        value = Decimal(text.strip().removeprefix("$").replace(",", ""))
    except InvalidOperation:
        raise ValueError("Enter a number, e.g. 3.50.") from None
    if not value.is_finite() or not 0 <= value < 1_000_000:
        raise ValueError("Enter a number that is 0 or more.")
    if value != value.quantize(Decimal("0.0001")):
        raise ValueError("Use at most 4 decimal places.")
    return value


def parse_key(text: str) -> str:
    key = text.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", key):
        raise ValueError("That doesn't look like an EIA key. Paste just the key from their email.")
    return key


def parse_region(text: str) -> str:
    if text not in REGIONS:
        raise ValueError("Choose your region.")
    return text


def parse_irs_rate(text: str) -> Decimal | None:
    """Cents a mile; blank means it isn't known yet."""
    if not text.strip():
        return None
    try:
        value = Decimal(text.strip().removesuffix("¢"))
    except InvalidOperation:
        raise ValueError("Enter cents a mile, e.g. 76.") from None
    if not value.is_finite() or not 10 <= value < 200:
        raise ValueError("Enter cents, not dollars: 76, not 0.76.")
    if value != value.quantize(Decimal("0.1")):
        raise ValueError("Use at most 1 decimal place.")
    return value


def parse_vehicle_cost(text: str) -> Decimal | None:
    """Cents a mile; blank means the IRS rate."""
    if not text.strip():
        return None
    value = parse_setting(text.strip().removesuffix("¢"))
    if value >= 1000 or 0 < value < 1:
        raise ValueError("Enter cents, not dollars: 76, not 0.76.")
    return value


def parse_push_end(text: str, today: date) -> date | None:
    """Blank means it stays on until switched off."""
    if not text.strip():
        return None
    try:
        day = date.fromisoformat(text.strip())
    except ValueError:
        raise ValueError("Use a date like 2026-01-31.") from None
    if day < today:
        raise ValueError("That date is in the past.")
    return day


def parse_place(text: str, limit: int) -> Decimal:
    """A latitude or longitude, to about 10 meters."""
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        raise ValueError("Enter a number, e.g. 12.3456 or -65.4321.") from None
    if not value.is_finite() or abs(value) > limit:
        raise ValueError(f"Enter a number from -{limit} to {limit}.")
    return value.quantize(Decimal("0.0001"))


def save(path: Path, config: Config) -> None:
    """Write the settings, keeping any other keys. The file is swapped in whole,
    so the CLI never reads half of it."""
    raw = json.loads(path.read_text()) if path.exists() else {}
    for key in RETIRED:
        raw.pop(key, None)
    raw["eia_key"], raw["gas_region"] = config.eia_key, config.gas_region
    raw.pop("irs_rate_2027", None)
    if config.irs_rate_2027 is not None:
        raw["irs_rate_2027"] = float(config.irs_rate_2027)
    for key, value in (("vehicle_cost", None if config.vehicle_cost is None else float(config.vehicle_cost)),
                       ("push_week_ends", config.push_week_ends and config.push_week_ends.isoformat())):
        raw.pop(key, None)
        if value is not None:
            raw[key] = value
    raw.pop("backup_folder", None)
    if config.backup_folder:
        raw["backup_folder"] = config.backup_folder
    raw.pop("schedule", None)
    if any(config.schedule):
        raw["schedule"] = {name: pace.show_blocks(blocks) for name, blocks in zip(pace.DAYS, config.schedule) if blocks}
    for key in SWITCHES:
        raw[key] = getattr(config, key)
    for key in (*NUMBERS, *PLACE):
        value = getattr(config, key)
        if value is None:
            raw.pop(key, None)
            continue
        raw[key] = int(value) if value == value.to_integral_value() else float(value)
    write_private(path, json.dumps(raw, indent=2) + "\n")
