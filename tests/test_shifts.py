"""Validation, math and week boundaries. All data is fake."""
import unittest
from datetime import date
from decimal import Decimal as D

from gigledger import shifts as sh
from gigledger.shifts import Shift

TODAY = date(2020, 12, 25)


def shift(start="17:00", end="21:00", miles="30", gross="100", mpg="30", price="3.00", day=TODAY):
    return Shift(day, start, end, D(miles), D(gross), D(mpg), D(price))


class ValidationTest(unittest.TestCase):
    def test_date(self):
        self.assertEqual(sh.parse_date("", TODAY), TODAY)
        self.assertEqual(sh.parse_date("2020-12-24", TODAY), date(2020, 12, 24))
        for bad in ("12/24/2020", "2020-02-30", "2020-12-26"):
            with self.subTest(bad), self.assertRaises(ValueError):
                sh.parse_date(bad, TODAY)

    def test_apps_are_an_optional_tag(self):
        self.assertEqual(sh.parse_apps([]), ())
        self.assertEqual(sh.parse_apps(["uber", "doordash"]), ("doordash", "uber"))
        with self.assertRaises(ValueError):
            sh.parse_apps(["uber", "lyft"])

    def test_time(self):
        for text, expected in {"17:30": "17:30", "5:30pm": "17:30", "5 PM": "17:00",
                               "12am": "00:00", "12pm": "12:00", "9:05": "09:05"}.items():
            with self.subTest(text):
                self.assertEqual(sh.parse_time(text), expected)
        for bad in ("", "5", "24:00", "13pm", "0am", "5:60pm", "soon"):
            with self.subTest(bad), self.assertRaises(ValueError):
                sh.parse_time(bad)

    def test_end_before_start_is_the_next_day_unless_ruled_out(self):
        self.assertEqual(sh.parse_end_time("9pm", "17:00"), "21:00")
        self.assertEqual(sh.parse_end_time("9pm", "17:00", False), "21:00")
        for answer in (None, True):
            self.assertEqual(sh.parse_end_time("1:25am", "23:05", answer), "01:25")
        with self.assertRaisesRegex(ValueError, "after the start time"):
            sh.parse_end_time("4pm", "17:00", False)
        for answer in (None, True, False):
            with self.assertRaisesRegex(ValueError, "same as"):
                sh.parse_end_time("5pm", "17:00", answer)

    def test_amounts(self):
        self.assertEqual(sh.parse_amount("$1,084.50"), D("1084.50"))
        self.assertEqual(sh.parse_amount("0"), 0)
        for bad in ("", "abc", "-1", "nan", "inf", "1.234", "1e30"):
            with self.subTest(bad), self.assertRaises(ValueError):
                sh.parse_amount(bad)


class MathTest(unittest.TestCase):
    def test_per_hour_and_per_mile(self):
        s = shift(start="17:00", end="20:30", miles="35", gross="87.50")
        self.assertEqual(s.hours, D("3.5"))
        self.assertEqual(s.per_hour, D("25"))
        self.assertEqual(s.per_mile, D("2.5"))

    def test_overnight_hours(self):
        for start, end, minutes in (("23:05", "01:25", 140), ("23:58", "00:00", 2), ("22:00", "02:00", 240),
                                    ("00:00", "23:58", 1438), ("17:00", "16:59", 1439)):
            with self.subTest(start=start, end=end):
                s = shift(start, end)
                self.assertEqual((s.minutes, s.ends_next_day), (minutes, end < start))
        s = shift("22:00", "02:00")
        self.assertEqual((s.hours, s.per_hour, s.gas, s.tax), (4, 25, D("3.00"), D("19.40")))
        self.assertEqual(sh.total([s, shift()]).hours, 8)

    def test_zero_miles_has_no_per_mile(self):
        self.assertIsNone(shift(miles="0").per_mile)

    def test_gas_is_miles_times_price_over_mpg(self):
        for miles, mpg, price, gas in (("30", "30", "3.00", "3.00"), ("42.7", "30", "3.10", "4.41"),
                                       ("100", "25", "4.00", "16.00"), ("0", "30", "3.00", "0"), ("40", "30", "0", "0")):
            with self.subTest(miles=miles, mpg=mpg, price=price):
                self.assertEqual(shift(miles=miles, mpg=mpg, price=price).gas, D(gas))

    def test_tax_is_20_percent_after_gas(self):
        s = shift(miles="60", gross="106.00")
        self.assertEqual((s.gas, s.net, s.tax), (D("6.00"), D("100"), D("20")))

    def test_tax_is_never_negative(self):
        self.assertEqual(shift(gross="1", miles="300").tax, 0)

    def test_hourly_band_edges(self):
        for value, band in (("20.01", "good"), ("20.004", "ok"), ("20", "ok"), ("15", "ok"), ("14.99", "low"), ("0", "low")):
            with self.subTest(value):
                self.assertEqual(sh.hourly_band(D(value)), band)
        self.assertIsNone(sh.hourly_band(None))

    def test_price_shows_at_least_cents(self):
        self.assertEqual([sh.price(D(p)) for p in ("3.2", "3", "3.199")], ["3.20", "3.00", "3.199"])


class TotalsTest(unittest.TestCase):
    def test_combined(self):
        # Each shift's own price counts, not today's.
        t = sh.total([shift(), shift("10:00", "12:00", gross="50"), shift("13:00", "15:00", gross="60", price="4.20")])
        self.assertEqual((t.count, t.gross, t.gas, t.net, t.hours, t.miles),
                         (3, 210, D("10.20"), D("199.80"), 8, 90))
        self.assertEqual((t.per_hour, t.tax), (D("26.25"), D("39.96")))

    def test_nothing(self):
        t = sh.total([])
        self.assertEqual((t.gross, t.tax, t.per_hour, t.per_mile), (0, 0, None, None))


class PaceTest(unittest.TestCase):
    def pace(self, day, gross, target="1000"):  # Dec 21 is a Monday
        p = sh.pace(D(gross), D(target), date(2020, 12, day))
        return p.state, p.per_day, [d.day for d in p.days]

    def test_the_example(self):
        self.assertEqual(self.pace(25, "560"), ("behind", 220, [26, 27]))

    def test_each_weekday(self):
        # target 700: 100 a day. Behind below the days already over; ahead above today's share too.
        for day, left in zip(range(21, 28), ([22, 23, 24, 25, 26, 27], [23, 24, 25, 26, 27], [24, 25, 26, 27], [25, 26, 27], [26, 27], [27], [27])):
            due, share = (day - 21) * 100, (day - 20) * 100
            for gross, state in ((due - 1, "behind"), (due, "on"), (share, "on"), (share + 1, "ahead")):
                if 0 <= gross < 700:
                    with self.subTest(day=day, gross=gross):
                        need = -(-(700 - gross) // len(left))  # rounded up
                        self.assertEqual(self.pace(day, gross, "700"), (state, need, left))

    def test_rounding_up_always_reaches_the_target(self):
        self.assertEqual(self.pace(25, "437.21")[1] * 2 + D("437.21") >= 1000, True)

    def test_target_hit_on_any_day(self):
        for day in range(21, 28):
            for gross in ("1000", "1200.50"):
                self.assertEqual(self.pace(day, gross)[:2], ("hit", 0))


class WeekBoundsTest(unittest.TestCase):
    def test_monday_and_sunday_share_a_week(self):
        week = (date(2020, 12, 21), date(2020, 12, 27))
        self.assertEqual(sh.week_bounds(date(2020, 12, 21)), week)
        self.assertEqual(sh.week_bounds(date(2020, 12, 27)), week)

    def test_next_monday_starts_a_new_week_across_year_end(self):
        self.assertEqual(sh.week_bounds(date(2020, 12, 28)), (date(2020, 12, 28), date(2021, 1, 3)))
