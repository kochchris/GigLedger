"""True cost, pace and the end of a push week. All data is fake."""
import json
import unittest
from datetime import date
from decimal import Decimal as D

from gigledger import config, vehicle
from gigledger import shifts as sh
from gigledger.config import Config
from gigledger.paths import config_file
from gigledger.shifts import Shift
from tests.test_web import SETTINGS, WebCase


def shift(day="2026-11-17", miles="50", gross="100"):
    return Shift(date.fromisoformat(day), "17:00", "21:00", D(miles), D(gross), D("30"), D("3.00"))


class NovemberCase(WebCase):
    def setUp(self):
        super().setUp()
        self.today = date(2026, 11, 18)  # Wednesday; week is Nov 16-22

    def add(self, **changes):
        return super().add(**{"date": "2026-11-18"} | changes)


class VehicleCostTest(unittest.TestCase):
    def test_irs_rate_by_date_unless_you_set_one(self):
        own = Config(vehicle_cost=D("50"))
        for day, cost in (("2026-06-30", "36.25"), ("2026-07-01", "38.00"), ("2025-05-05", "36.25"), ("2027-02-02", "38.00")):
            with self.subTest(day):
                self.assertEqual(vehicle.cost([shift(day)], Config()), D(cost))
                self.assertEqual(vehicle.cost([shift(day)], own), D("25.00"))
        self.assertEqual(vehicle.cost([shift()], Config(vehicle_cost=D(0))), 0)

    def test_a_week_is_the_sum_of_its_shifts(self):
        week = [shift(miles="33.33"), shift(miles="12.34"), shift(miles="0.07")]
        self.assertEqual(vehicle.cost(week, Config()), sum(vehicle.cost([s], Config()) for s in week))


class TrueFiguresTest(NovemberCase):
    def test_shift_and_week(self):
        s = self.add(miles="50", gross="100").json()["shift"]
        self.assertEqual({k: s[k] for k in ("vehicle_cost", "true_net", "true_per_hour", "true_band")},
                         {"vehicle_cost": "38.00", "true_net": "62.00", "true_per_hour": "15.50", "true_band": "ok"})
        self.assertEqual((s["band"], s["tax"], s["net"]), ("good", "19.00", "95.00"))  # cash figures and tax as before
        self.add(miles="100", gross="60")
        c = self.client.get("/api/week").json()["combined"]
        self.assertEqual((c["vehicle_cost"], c["true_net"], c["true_per_hour"], c["true_band"]), ("114.00", "46.00", "5.75", "low"))
        out = self.run_cli("week")
        self.assertIn("True net $46.00   True $/hour $5.75", out)

    def test_costing_more_than_you_made(self):
        s = self.add(miles="100", gross="20").json()["shift"]
        self.assertEqual((s["true_net"], s["true_per_hour"], s["true_band"]), ("-56.00", "-14.00", "low"))

    def test_setting(self):
        def put(text):
            return self.client.put("/api/settings", json=SETTINGS | {"vehicle_cost": text})
        for bad in ("0.76", "-1", "x", "1000"):
            self.assertEqual(put(bad).json()["field"], "vehicle_cost", bad)
        self.assertEqual(put("45.5").json()["vehicle_cost"], "45.5")
        self.client.put("/api/settings", json=SETTINGS)  # a page from before the field existed
        self.assertEqual(self.add(miles="100").json()["shift"]["vehicle_cost"], "45.50")
        self.assertEqual((put("").json()["vehicle_cost"], self.shifts()[0]["vehicle_cost"]), ("", "76.00"))
        for day, cents in (((2025, 5, 5), "72.5"), ((2026, 6, 30), "72.5"), ((2026, 7, 1), "76")):
            self.today = date(*day)
            self.assertEqual(self.client.get("/api/settings").json()["irs_rate"], cents)
        self.assertNotIn("vehicle_cost", json.loads(config_file(self.root).read_text()))
        put("0")
        self.assertEqual(config.load(config_file(self.root)).vehicle_cost, 0)


class PaceTest(unittest.TestCase):
    def pace(self, day, gross, per_hour="25"):  # Nov 16 is a Monday; 100 a day
        return sh.pace(D(gross), D(700), date(2026, 11, day), per_hour and D(per_hour))

    def test_monday_and_sunday(self):
        p = self.pace(16, "0")
        self.assertEqual((p.state, p.expected, p.difference, p.per_day, len(p.days), p.hours), ("on", 100, -100, 117, 6, 28))
        p = self.pace(22, "500")
        self.assertEqual((p.state, p.expected, p.difference, p.per_day, [d.day for d in p.days], p.hours), ("behind", 700, -200, 200, [22], 8))

    def test_ahead_and_behind_midweek(self):
        for gross, state, difference in (("199", "behind", -101), ("200", "on", -100), ("300", "on", 0), ("350", "ahead", 50)):
            p = self.pace(18, gross)
            self.assertEqual((p.state, p.difference), (state, difference), gross)

    def test_target_met_early(self):
        for gross, over in (("700", 500), ("912.50", D("712.50"))):
            p = self.pace(17, gross)
            self.assertEqual((p.state, p.per_day, p.hours, p.difference), ("hit", 0, 0, over))

    def test_no_hours_without_a_recent_rate(self):
        self.assertIsNone(self.pace(18, "0", None).hours)
        self.assertIsNone(self.pace(18, "0", "0").hours)

    def test_trailing_four_weeks_is_28_days(self):
        first, last = sh.trailing(date(2026, 11, 18))
        self.assertEqual(((last - first).days, first), (27, date(2026, 10, 22)))


class PaceOnTheWeekTest(NovemberCase):
    def test_hours_use_only_the_last_four_weeks(self):
        self.add(date="2026-10-21", gross="4000")  # one day too old
        self.add(date="2026-10-22", gross="60")
        self.add(gross="100")
        p = self.client.get("/api/week").json()["pace"]
        self.assertEqual((p["recent_per_hour"], p["hours"], p["expected"], p["difference"]), ("20.00", "20.0", "214.29", "-114.29"))

    def test_nothing_logged(self):
        p = self.client.get("/api/week").json()["pace"]
        self.assertEqual((p["hours"], p["recent_per_hour"]), (None, None))


class PushWeekEndTest(NovemberCase):
    def push(self, on=True, **more):
        return self.client.put("/api/push-week", json={"on": on} | more)

    def seen(self):
        w, s = self.client.get("/api/week").json(), self.client.get("/api/settings").json()
        chart = self.client.get("/api/charts").json()["target"]
        self.assertEqual((w["push_week"], w["target"]), (s["push_week"], chart))
        return w["target"], w["push_week"], w["push_week_ends"]

    def test_it_flips_the_day_after(self):
        self.push(push_week_ends="2026-11-22")
        for day, seen in ((18, ("750.00", True, "2026-11-22")), (22, ("750.00", True, "2026-11-22")), (23, ("500.00", False, None))):
            self.today = date(2026, 11, day)
            with self.subTest(day):
                self.assertEqual(self.seen(), seen)
        self.assertIn("of $500.00", self.run_cli("week"))
        self.assertIn("of $750.00 gross (0%), $750.00 to go [push week ends 2026-11-22]", self.run_cli("week", "--last"))
        self.assertEqual(self.push().json()["push_week_ends"], "")  # turned on again: the old end is gone
        self.assertEqual(self.seen(), ("750.00", True, None))

    def test_setting_and_clearing(self):
        self.assertEqual(self.push(push_week_ends="2026-11-17").json()["field"], "push_week_ends")
        self.assertEqual(self.push(push_week_ends="soon").status_code, 400)
        self.assertFalse(self.seen()[1])
        self.push(push_week_ends="2026-11-18")
        self.assertEqual(self.push().json()["push_week_ends"], "2026-11-18")  # an older page doesn't send it
        self.client.put("/api/settings", json=SETTINGS)
        self.assertEqual(self.seen()[2], "2026-11-18")
        self.assertEqual(self.push(push_week_ends="").json()["push_week_ends"], "")
        self.push(push_week_ends="2026-11-20"), self.push(on=False, push_week_ends="2026-11-20")
        self.assertNotIn("push_week_ends", json.loads(config_file(self.root).read_text()))

    def test_no_end_by_default_and_bad_files(self):
        path = config_file(self.root)
        self.assertEqual((Config().push_week_ends, Config().vehicle_cost), (None, None))
        for bad in ('{"push_week_ends": "soon"}', '{"push_week_ends": 5}', '{"vehicle_cost": "x"}', '{"vehicle_cost": -1}'):
            path.write_text(bad)
            with self.subTest(bad), self.assertRaises(config.ConfigError):
                config.load(path)
