"""What driving really costs: gas, wear, repairs, insurance and lost value.

A flat rate for every mile, the IRS standard rate unless you set your own. It
already covers gas, so it replaces the gas estimate and isn't added to it."""
from datetime import date
from decimal import Decimal

from gigledger import shifts as sh
from gigledger.config import Config
from gigledger.rates import RATES, irs_rate
from gigledger.shifts import Shift


def rate(day: date, cfg: Config) -> Decimal:
    """Cents a mile. Days before the IRS table starts use its first rate."""
    return cfg.vehicle_cost if cfg.vehicle_cost is not None else irs_rate(day, cfg.irs_rate_2027) or RATES[0][1]


def cost(shifts: list[Shift], cfg: Config) -> Decimal:
    """Rounded per shift, so a week is always the sum of its shifts."""
    return sum((sh.cents(s.miles * rate(s.date, cfg) / 100) for s in shifts), Decimal(0))
