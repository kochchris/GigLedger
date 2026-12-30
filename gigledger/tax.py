"""Tax set-aside, dated payments toward it, and totals for a quarter or a year.

The set-aside is a rule of thumb: 20% of gross after estimated gas. The mileage
deduction is an estimate from the IRS standard rate. Neither is tax advice."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from gigledger import shifts as sh
from gigledger.rates import YEAR_2027, irs_rate
from gigledger.shifts import Shift, Totals


@dataclass(frozen=True)
class Payment:
    date: date
    amount: Decimal
    note: str = ""
    id: int | None = None


def owed_by_week(shifts: list[Shift]) -> dict[date, Decimal]:
    """Each week's set-aside, by its Monday. Weeks without shifts aren't listed."""
    weeks: dict[date, list[Shift]] = {}
    for s in shifts:
        weeks.setdefault(sh.week_bounds(s.date)[0], []).append(s)
    return {monday: sh.total(week).tax for monday, week in sorted(weeks.items())}


def owed(shifts: list[Shift]) -> Decimal:
    return sum(owed_by_week(shifts).values(), Decimal(0))


def paid(payments: list[Payment]) -> Decimal:
    return sum((p.amount for p in payments), Decimal(0))


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    totals: Totals
    miles_at: tuple[tuple[Decimal, Decimal], ...]  # (IRS cents a mile, miles)
    unrated_miles: Decimal  # from before the rate table starts, so not deducted
    owed: Decimal
    moved: Decimal          # payments dated in the period
    provisional: bool       # 2027 miles, at the last known rate

    @property
    def deduction(self) -> Decimal:
        return sh.cents(sum((cents * miles / 100 for cents, miles in self.miles_at), Decimal(0)))

    @property
    def taxable(self) -> Decimal:
        """Estimated: gross - mileage deduction - tolls and parking, never below 0."""
        return max(self.totals.gross - self.deduction - self.totals.tolls, Decimal(0))


def period(shifts: list[Shift], payments: list[Payment], start: date, end: date, rate_2027: Decimal | None = None) -> Period:
    """Both ends included. A shift past midnight belongs to the day it started."""
    mine = [s for s in shifts if start <= s.date <= end]
    miles: dict[Decimal | None, Decimal] = {}
    for s in mine:
        cents = irs_rate(s.date, rate_2027)
        miles[cents] = miles.get(cents, Decimal(0)) + s.miles
    unrated = miles.pop(None, Decimal(0))
    return Period(start, end, sh.total(mine), tuple(miles.items()), unrated, owed(mine),
                  paid([p for p in payments if start <= p.date <= end]),
                  rate_2027 is None and any(s.date >= YEAR_2027 and s.miles for s in mine))


def quarter_start(day: date) -> date:
    """Calendar quarters: January, April, July and October."""
    return date(day.year, (day.month - 1) // 3 * 3 + 1, 1)


def periods(shifts: list[Shift], payments: list[Payment], year: int, today: date,
            rate_2027: Decimal | None = None) -> list[tuple[str, Period]]:
    """This year: quarter to date and year to date. An earlier year: all of it."""
    first = date(year, 1, 1)
    if year != today.year:
        spans = [(f"All of {year}", first, date(year, 12, 31))]
    else:
        start = quarter_start(today)
        spans = [(f"Q{(today.month + 2) // 3} {year} to date", start, today), (f"{year} to date", first, today)]
    return [(label, period(shifts, payments, a, b, rate_2027)) for label, a, b in spans]


def years(shifts: list[Shift], payments: list[Payment], today: date) -> list[int]:
    """Every year with something in it, and this one. Newest first."""
    return sorted({today.year, *(s.date.year for s in shifts), *(p.date.year for p in payments)}, reverse=True)


# Parsers raise ValueError with a readable message, like those in shifts.py.

def parse_payment(text: str) -> Decimal:
    amount = sh.parse_amount(text)
    if amount == 0:
        raise ValueError("Enter an amount above 0.")
    return amount


def parse_tolls(text: str) -> Decimal:
    """Optional: blank is 0."""
    return sh.parse_amount(text) if text.strip() else Decimal(0)


def parse_year(text: str, today: date) -> int:
    try:
        year = datetime.strptime(text.strip(), "%Y").year
    except ValueError:
        raise ValueError("Use a year like 2026.") from None
    if not 2000 <= year <= today.year:
        raise ValueError(f"Use a year from 2000 to {today.year}.")
    return year
