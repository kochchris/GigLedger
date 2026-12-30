"""Shift fields, input validation, and the math derived from them."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

APPS = ("doordash", "grubhub", "uber")  # a tag only: they run at the same time, so no math is split by app
TAX_RATE = Decimal("0.20")
CENT = Decimal("0.01")


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def price(value: Decimal) -> str:
    """A gas price with at least two decimals: 3.20, 3.199."""
    return f"{value:.2f}" if value == cents(value) else f"{value.normalize():f}"


def tax_set_aside(gross: Decimal, gas: Decimal) -> Decimal:
    """20% of (gross - gas), never negative."""
    return cents(max(gross - gas, Decimal(0)) * TAX_RATE)


def ratio(amount: Decimal, per: Decimal) -> Decimal | None:
    return amount / per if per else None


def hourly_band(per_hour: Decimal | None) -> str | None:
    """good above $20, ok from $15 to $20, low below $15 (as displayed, to the cent)."""
    if per_hour is None:
        return None
    shown = cents(per_hour)
    return "good" if shown > 20 else "ok" if shown >= 15 else "low"


class Rates:
    """Figures shared by one shift and by totals, from gross, gas, minutes and miles."""

    @property
    def net(self) -> Decimal:
        return self.gross - self.gas

    @property
    def tax(self) -> Decimal:
        return tax_set_aside(self.gross, self.gas)

    @property
    def hours(self) -> Decimal:
        return Decimal(self.minutes) / 60

    @property
    def per_hour(self) -> Decimal | None:
        return ratio(self.gross, self.hours)

    @property
    def per_mile(self) -> Decimal | None:
        return ratio(self.gross, self.miles)


@dataclass(frozen=True)
class Shift(Rates):
    date: date  # the day it started, which decides its week
    start_time: str  # 24-hour HH:MM
    end_time: str    # earlier than start_time means the next day
    miles: Decimal
    gross: Decimal
    mpg: Decimal        # as they were when the shift was logged, so a new
    gas_price: Decimal  # gas price never changes a past week's tax
    apps_used: tuple[str, ...] = ()
    notes: str = ""
    id: int | None = None
    tolls: Decimal = Decimal(0)  # and parking; not part of net, gas or the set-aside

    @property
    def ends_next_day(self) -> bool:
        return self.end_time < self.start_time

    @property
    def minutes(self) -> int:
        start, end = (datetime.strptime(t, "%H:%M") for t in (self.start_time, self.end_time))
        return int((end - start).total_seconds()) // 60 + (24 * 60 if self.ends_next_day else 0)

    @property
    def gas(self) -> Decimal:
        """Estimated: miles x (gas price / MPG)."""
        return cents(self.miles * self.gas_price / self.mpg)


@dataclass(frozen=True)
class Totals(Rates):
    count: int
    gross: Decimal
    gas: Decimal
    minutes: int
    miles: Decimal
    tolls: Decimal = Decimal(0)


def total(shifts: list[Shift]) -> Totals:
    return Totals(
        count=len(shifts),
        gross=sum((s.gross for s in shifts), Decimal(0)),
        gas=sum((s.gas for s in shifts), Decimal(0)),
        minutes=sum(s.minutes for s in shifts),
        miles=sum((s.miles for s in shifts), Decimal(0)),
        tolls=sum((s.tolls for s in shifts), Decimal(0)),
    )


@dataclass(frozen=True)
class Pace:
    state: str              # hit, ahead, on or behind
    expected: Decimal       # an even share of the target, through the end of today
    difference: Decimal     # gross - expected; negative is behind
    per_day: Decimal        # whole dollars needed on each of the days below
    days: tuple[date, ...]  # days left after today; on Sunday, just today
    hours: Decimal | None   # to reach the target at the recent $/hour, if there is one


def pace(gross: Decimal, target: Decimal, today: date, per_hour: Decimal | None = None) -> Pace:
    """An even share of the target is due each day. Today isn't over, so you're
    behind only if you haven't covered the days before it, and ahead once you've
    covered today as well."""
    done = today.weekday()  # full days before today: Monday 0, Sunday 6
    days = tuple(today + timedelta(days=n) for n in range(1, 7 - done)) or (today,)
    expected = cents(target * (done + 1) / 7)
    left = target - gross
    if left <= 0:
        return Pace("hit", expected, gross - expected, Decimal(0), days, Decimal(0))
    state = "behind" if gross * 7 < target * done else "ahead" if gross * 7 > target * (done + 1) else "on"
    return Pace(state, expected, gross - expected, (left / len(days)).quantize(Decimal(1), rounding=ROUND_CEILING), days,
                ratio(left, per_hour) if per_hour else None)


def trailing(today: date) -> tuple[date, date]:
    """The four weeks ending today, for a recent $/hour."""
    return today - timedelta(days=27), today


def best_and_worst(shifts: list[Shift]) -> tuple[Shift, Shift] | None:
    """By $/hour. None with fewer than two shifts to compare."""
    if len(shifts) < 2:
        return None
    ranked = sorted(shifts, key=lambda s: s.per_hour)
    return ranked[-1], ranked[0]


def week_bounds(day: date) -> tuple[date, date]:
    """Monday and Sunday of the week containing day."""
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


# Parsers turn typed text into a value, or raise ValueError with a readable message.

def parse_date(text: str, today: date) -> date:
    if not text.strip():
        return today
    try:
        day = datetime.strptime(text.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("Use YYYY-MM-DD, e.g. 2026-01-31.") from None
    if day > today:
        raise ValueError("That date is in the future.")
    return day


def parse_apps(names: list[str]) -> tuple[str, ...]:
    if unknown := set(names) - set(APPS):
        raise ValueError(f"Unknown app: {', '.join(sorted(unknown))}.")
    return tuple(app for app in APPS if app in names)


def parse_time(text: str) -> str:
    """Accept 17:30, 5:30pm or 5pm; return 24-hour HH:MM."""
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text.strip().lower(), re.ASCII)
    if match and (match[2] or match[3]):
        hour, minute, half = int(match[1]), int(match[2] or 0), match[3]
        if minute < 60 and (1 <= hour <= 12 if half else hour < 24):
            if half:
                hour = hour % 12 + (12 if half == "pm" else 0)
            return f"{hour:02d}:{minute:02d}"
    raise ValueError("Use a time like 17:30 or 5:30pm.")


def parse_end_time(text: str, start_time: str, ends_next_day: bool | None = None) -> str:
    """An end before the start means the next day, unless ends_next_day is False."""
    end = parse_time(text)
    if end == start_time:
        raise ValueError("End time can't be the same as the start time.")
    if end < start_time and ends_next_day is False:
        raise ValueError(f"End time must be after the start time ({start_time}), unless the shift ends the next day.")
    return end


def parse_amount(text: str) -> Decimal:
    """A number of dollars or miles: 0 or more, at most 2 decimals."""
    try:
        value = Decimal(text.strip().removeprefix("$").replace(",", ""))
    except InvalidOperation:
        raise ValueError("Enter a number, e.g. 84.50.") from None
    if not value.is_finite() or value < 0:
        raise ValueError("Enter a number that is 0 or more.")
    if value >= 1_000_000:
        raise ValueError("That number is too large.")
    if value != value.quantize(CENT):
        raise ValueError("Use at most 2 decimal places.")
    return value
