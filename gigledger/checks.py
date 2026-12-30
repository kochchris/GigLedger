"""Things about a shift that look like a typo. They warn, and never stop you saving."""
from datetime import datetime, timedelta
from decimal import Decimal

from gigledger import shifts as sh
from gigledger.shifts import Shift

HOURLY_HIGH, HOURLY_LOW = 75, 5  # dollars
MPH_HIGH = 45                    # averaged over the whole shift, waiting included
HOURS_HIGH = 14


def times(s: Shift) -> tuple[datetime, datetime]:
    start = datetime.combine(s.date, datetime.strptime(s.start_time, "%H:%M").time())
    return start, start + timedelta(minutes=s.minutes)


def warnings(shift: Shift, nearby: list[Shift], odometer: tuple[Decimal | None, Decimal | None] = (None, None)) -> list[str]:
    """nearby: shifts that could overlap, from the day before to the day after."""
    found = []
    start, end = times(shift)
    for other in nearby:
        if other.id == shift.id:
            continue  # itself, while editing
        a, b = times(other)
        if (a, b) == (start, end):
            found.append(f"Shift #{other.id} has the same date and times. Is this a duplicate?")
        elif a < end and start < b:
            found.append(f"This overlaps shift #{other.id} ({other.date:%b} {other.date.day}, {other.start_time}-{other.end_time}).")
    if shift.per_hour > HOURLY_HIGH:
        found.append(f"${sh.cents(shift.per_hour)} an hour is unusually high. Check the times and gross.")
    elif shift.per_hour < HOURLY_LOW:
        found.append(f"${sh.cents(shift.per_hour)} an hour is unusually low. Check the times and gross.")
    if shift.miles > MPH_HIGH * shift.hours:
        found.append(f"{shift.miles} miles in {shift.hours:.1f} hours is a lot. Check the miles and times.")
    if shift.hours > HOURS_HIGH:
        found.append(f"{shift.hours:.1f} hours is a long shift. Check the times.")
    driven = miles_from(*odometer)
    if driven is not None and abs(driven - shift.miles) > max(Decimal(1), driven / 10):
        found.append(f"The odometer says {driven} miles, not {shift.miles}.")
    return found


def miles_from(start: Decimal | None, end: Decimal | None) -> Decimal | None:
    return None if start is None or end is None else end - start


def parse_odometer(text: str) -> Decimal | None:
    """Optional: blank is none."""
    return sh.parse_amount(text) if text.strip() else None


def parse_odometer_end(text: str, start: Decimal | None) -> Decimal | None:
    end = parse_odometer(text)
    if end is not None and start is not None and end < start:
        raise ValueError(f"This must be at least the start reading ({start}).")
    return end
