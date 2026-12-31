"""Which hours pay: average gross per hour for each weekday and hour of the day.

Only a shift's total is entered, so it's spread evenly over its minutes. Hours past
midnight stay with the day the shift started (hour 24 is midnight to 1am), the same
rule that decides a shift's day and week everywhere else."""
from dataclasses import dataclass
from decimal import Decimal

from gigledger.shifts import Shift, cents

DAYS = 60  # how far back it looks: long enough for a slot worked every other week to reach BEST_HOURS
BEST_HOURS = 4  # worked in one slot before it can be called the best: one lucky hour proves nothing


@dataclass(frozen=True)
class Slot:
    day: int   # Monday is 0
    hour: int  # 0 to 47
    minutes: int
    gross: Decimal

    @property
    def per_hour(self) -> Decimal:
        return self.gross * 60 / self.minutes


def slots(shifts: list[Shift]) -> list[Slot]:
    """Every weekday and hour with any time worked, in order."""
    minutes: dict[tuple[int, int], int] = {}
    gross: dict[tuple[int, int], Decimal] = {}
    for s in shifts:
        at = int(s.start_time[:2]) * 60 + int(s.start_time[3:])
        end = at + s.minutes
        while at < end:
            until = min(end, (at // 60 + 1) * 60)
            key = (s.date.weekday(), at // 60)
            minutes[key] = minutes.get(key, 0) + until - at
            gross[key] = gross.get(key, Decimal(0)) + s.gross * (until - at) / s.minutes
            at = until
    return [Slot(*key, minutes[key], gross[key]) for key in sorted(minutes)]


def best(found: list[Slot]) -> Slot | None:
    """The best-paid slot with enough hours behind it, or None if there isn't one.
    On a tie, to the cent, the one with more hours."""
    enough = [s for s in found if s.minutes >= BEST_HOURS * 60]
    return max(enough, key=lambda s: (cents(s.per_hour), s.minutes), default=None)
