"""The heatmap's numbers: how a shift is spread over hours, and what may be called best.
Every shift is made up."""
import unittest
from datetime import date, timedelta
from decimal import Decimal as D

from gigledger import heatmap
from gigledger.shifts import Shift
from tests.test_web import WebCase

MONDAY = date(2020, 12, 7)


def shift(day=MONDAY, start="17:00", end="19:00", gross="40"):
    return Shift(date=day, start_time=start, end_time=end, miles=D(10), gross=D(gross), mpg=D(31), gas_price=D("3.20"))


class SpreadTests(unittest.TestCase):
    def rows(self, *shifts):
        return [(s.day, s.hour, s.minutes, round(s.gross, 2)) for s in heatmap.slots(list(shifts))]

    def test_pay_is_spread_evenly_over_whole_hours(self):
        self.assertEqual(self.rows(shift()), [(0, 17, 60, D(20)), (0, 18, 60, D(20))])

    def test_part_hours_get_their_share(self):
        self.assertEqual(self.rows(shift(start="17:30", end="19:15", gross="42")),
                         [(0, 17, 30, D(12)), (0, 18, 60, D(24)), (0, 19, 15, D(6))])

    def test_a_shift_inside_one_hour(self):
        self.assertEqual(self.rows(shift(start="17:10", end="17:40", gross="15")), [(0, 17, 30, D(15))])
        self.assertEqual(heatmap.slots([shift(start="17:10", end="17:40", gross="15")])[0].per_hour, D(30))

    def test_past_midnight_stays_with_the_day_it_started(self):
        saturday = MONDAY + timedelta(days=5)
        self.assertEqual(self.rows(shift(saturday, "23:00", "01:30", "50")),
                         [(5, 23, 60, D(20)), (5, 24, 60, D(20)), (5, 25, 30, D(10))])

    def test_weeks_add_up_weighted_by_time_and_nothing_is_lost(self):
        shifts = [shift(), shift(MONDAY + timedelta(days=7), "17:30", "18:30", "30"), shift(MONDAY + timedelta(days=1), "09:15", "13:50", "77.77")]
        found = heatmap.slots(shifts)
        five_pm = next(s for s in found if (s.day, s.hour) == (0, 17))
        self.assertEqual((five_pm.minutes, round(five_pm.per_hour, 2)), (90, D("23.33")))  # $20 in 60 min, $15 in 30
        self.assertEqual(sum(s.minutes for s in found), sum(s.minutes for s in shifts))
        self.assertAlmostEqual(sum(s.gross for s in found), D("147.77"))


class BestTests(unittest.TestCase):
    def weeks(self, n, gross, day=0, start="17:00", end="18:00"):
        return [shift(MONDAY + timedelta(days=7 * w + day), start, end, gross) for w in range(n)]

    def best(self, *shifts):
        found = heatmap.best(heatmap.slots(list(shifts)))
        return found and (found.day, found.hour, round(found.per_hour, 2))

    def test_a_lucky_hour_loses_to_a_slot_with_enough_hours(self):
        self.assertEqual(self.best(*self.weeks(4, "25"), *self.weeks(3, "60", day=4)), (0, 17, D(25)))

    def test_exactly_four_hours_counts_and_a_minute_less_does_not(self):
        self.assertEqual(self.best(*self.weeks(4, "25")), (0, 17, D(25)))
        self.assertIsNone(self.best(*self.weeks(3, "25"), *self.weeks(1, "25", start="17:01")))

    def test_no_claim_without_enough_hours_or_without_shifts(self):
        self.assertIsNone(self.best(*self.weeks(3, "60")))
        self.assertIsNone(self.best())

    def test_a_tie_goes_to_more_hours(self):
        self.assertEqual(self.best(*self.weeks(4, "25"), *self.weeks(5, "25", day=2)), (2, 17, D(25)))


class ChartsApiTests(WebCase):
    def heat(self):
        return self.client.get("/api/charts").json()["heat"]

    def hour(self, day, gross="30"):
        self.add(date=day, start_time="17:00", end_time="18:00", gross=gross)

    def test_best_is_named_only_with_enough_hours(self):
        self.assertEqual(self.heat(), {"slots": [], "best": None, "best_hours": 4, "days": 60})
        for day in ("2020-12-02", "2020-12-09", "2020-12-16"):
            self.hour(day)
        self.assertEqual((self.heat()["slots"], self.heat()["best"]), ([{"day": 2, "hour": 17, "minutes": 180, "per_hour": "30.00"}], None))
        self.hour("2020-12-23", "22")
        self.assertEqual(self.heat()["best"], {"day": 2, "hour": 17, "minutes": 240, "per_hour": "28.00"})

    def test_a_slot_worked_every_other_week_can_be_the_best(self):
        for day in ("2020-11-11", "2020-11-25", "2020-12-09", "2020-12-23"):
            self.hour(day)
        self.assertEqual(self.heat()["best"]["minutes"], 240)

    def test_window_is_60_days_and_the_shift_chart_stays_at_30(self):
        self.hour("2020-10-24")  # 60 days before Dec 23: just outside
        self.assertEqual(self.heat()["slots"], [])
        self.hour("2020-10-25")
        self.assertEqual([s["minutes"] for s in self.heat()["slots"]], [60])
        self.assertEqual(self.client.get("/api/charts").json()["hourly"], [])
