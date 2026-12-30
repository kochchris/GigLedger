"""The IRS standard mileage rate for business driving, in cents a mile, by date."""
from datetime import date
from decimal import Decimal

RATES = ((date(2026, 1, 1), Decimal("72.5")), (date(2026, 7, 1), Decimal("76")))
YEAR_2027 = date(2027, 1, 1)


def irs_rate(day: date, rate_2027: Decimal | None = None) -> Decimal | None:
    """The rate in force that day, or None before the table starts. Until the 2027
    rate is known, the last one stays in use."""
    table = RATES if rate_2027 is None else (*RATES, (YEAR_2027, rate_2027))
    return next((cents for start, cents in reversed(table) if start <= day), None)
