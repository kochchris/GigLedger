"""Your weekly delivery blocks, and whether you're on pace for the target by them.

The target is spread over scheduled hours, not calendar days, so what's expected by
now grows only while a block is running and never overnight."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal

from gigledger.shifts import cents, parse_time, ratio, week_bounds

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY = 24 * 60

Block = tuple[int, int]  # start and end, in minutes from midnight; an end past 24:00 is the next day
Schedule = tuple[tuple[Block, ...], ...]  # Monday to Sunday
NO_BLOCKS: Schedule = ((),) * 7


def parse_blocks(text: str) -> tuple[Block, ...]:
    """One day's blocks, like "10am-12pm, 3pm-6pm". Blank is a day off."""
    blocks = []
    for part in filter(None, (p.strip() for p in text.split(","))):
        times = re.split(r"\s*(?:-|–|to)\s*", part.lower())
        # 3pm-6:15 would read as 6:15 the next morning, so it's both or neither
        if len(times) != 2 or len({t.endswith(("am", "pm")) for t in times}) != 1:
            raise ValueError("Use blocks like 10am-12pm, 3pm-6pm.")
        try:
            start, end = (int(t[:2]) * 60 + int(t[3:]) for t in map(parse_time, times))
        except ValueError:
            raise ValueError("Use blocks like 10am-12pm, 3pm-6pm.") from None
        if start == end:
            raise ValueError("A block can't end when it starts.")
        blocks.append((start, end if end > start else end + DAY))
    blocks.sort()
    if any(a[1] > b[0] for a, b in zip(blocks, blocks[1:])):
        raise ValueError("Two of these blocks overlap.")
    return tuple(blocks)


def overlapping_day(schedule: Schedule) -> str | None:
    """A day whose first block starts before the previous day's last one is over."""
    for n in range(7):
        before, after = schedule[n - 1], schedule[n]
        if before and after and before[-1][1] - DAY > after[0][0]:
            return DAYS[n]
    return None


def show_blocks(blocks: tuple[Block, ...]) -> str:
    """As parse_blocks reads it."""
    def clock(at: int) -> str:
        hour, minute = divmod(at % DAY, 60)
        return f"{hour % 12 or 12}{f':{minute:02d}' if minute else ''}{'am' if hour < 12 else 'pm'}"
    return ", ".join(f"{clock(start)}-{clock(end)}" for start, end in blocks)


@dataclass(frozen=True)
class Pace:
    state: str              # hit, ahead, on, open (short, but there's still time) or behind
    expected: Decimal       # the target's share for the scheduled hours already over
    difference: Decimal     # gross - expected; negative is short
    need: Decimal           # whole dollars still to earn
    days: tuple[date, ...]  # days with a block left; with no schedule, today to Sunday
    hours: Decimal | None   # to reach the target at the recent $/hour, if there is one
    scheduled: bool         # False: no blocks are set, so it goes by days
    blocks_left: int = 0
    hours_left: Decimal = Decimal(0)  # in those blocks
    forecast_gap: Decimal | None = None  # set when it's behind only because the blocks left won't reach the target


def pace(gross: Decimal, target: Decimal, now: datetime, schedule: Schedule = NO_BLOCKS, per_hour: Decimal | None = None) -> Pace:
    """Short of what's expected is only "behind" once today's last block is over, or
    if the blocks left this week, at the recent $/hour, wouldn't reach the target.

    A block counts as left until it ends: its pay isn't logged before then. With no
    schedule, each day before today is an even share of the target."""
    monday, today = week_bounds(now.date())[0], now.weekday()
    at = today * DAY + now.hour * 60 + now.minute
    blocks = [(n, n * DAY + start, n * DAY + end) for n, day in enumerate(schedule) for start, end in day]
    left = [b for b in blocks if b[2] > at]
    if blocks:
        over = sum(min(max(at - start, 0), end - start) for _, start, end in blocks)
        expected = cents(target * over / sum(end - start for _, start, end in blocks))
        days = sorted({n for n, _, _ in left})
        today_over = bool(schedule[today]) and today not in days
    else:
        expected, days, today_over = cents(target * today / 7), range(today, 7), True
    hours_left = Decimal(sum(end - start for _, start, end in left)) / 60
    to_go = max(target - gross, Decimal(0))
    gap = cents(to_go - hours_left * per_hour) if blocks and per_hour else Decimal(0)
    if not to_go:
        state = "hit"
    elif gross >= expected:
        state = "ahead" if gross > expected else "on"
    else:
        state = "behind" if today_over or gap > 0 else "open"
    return Pace(state, expected, gross - expected, to_go.quantize(Decimal(1), rounding=ROUND_CEILING),
                tuple(monday + timedelta(days=n) for n in days), ratio(to_go, per_hour) if per_hour else None,
                bool(blocks), len(left), hours_left, gap if state == "behind" and not today_over else None)
