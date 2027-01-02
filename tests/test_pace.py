"""Pace by scheduled hours, and the weekly blocks setting. The schedule and money are made up."""
import json
import unittest
from datetime import date, datetime, time
from decimal import Decimal as D

from gigledger import config, pace
from gigledger.paths import config_file
from tests.test_web import WebCase

NIGHT, DOUBLE = "4pm-8pm", "10am-12pm, 3pm-6pm"
# 4 h Monday to Friday, 5 h Saturday and Sunday: 30 h, so a 600 target is 20 an hour
TYPED = dict.fromkeys(pace.DAYS[:5], NIGHT) | dict.fromkeys(pace.DAYS[5:], DOUBLE)
WEEK = tuple(pace.parse_blocks(TYPED[name]) for name in pace.DAYS)


def at(day, hhmm):  # Dec 21 is a Monday, Dec 26 a Saturday
    return datetime.combine(date(2020, 12, day), time.fromisoformat(hhmm))


def check(gross, day, hhmm, per_hour="25", schedule=WEEK, target="600"):
    return pace.pace(D(gross), D(target), at(day, hhmm), schedule, per_hour and D(per_hour))


class ScheduledPaceTest(unittest.TestCase):
    def test_saturday_before_dawn_is_not_behind(self):
        p = check("350", 26, "02:45")  # 50 short of Friday night's 400
        self.assertEqual((p.state, p.expected, p.difference, p.forecast_gap), ("open", 400, -50, None))
        self.assertEqual((p.need, [d.day for d in p.days], p.blocks_left, p.hours_left, p.hours), (250, [26, 27], 4, 10, 10))

    def test_saturday_at_ten_is_behind_if_short(self):
        for gross, state in (("499.99", "behind"), ("500", "on"), ("500.01", "ahead")):
            p = check(gross, 26, "22:00")
            self.assertEqual((p.state, p.expected, [d.day for d in p.days]), (state, 500, [27]), gross)

    def test_weekday_morning_is_not_behind(self):
        for day in range(21, 26):
            p = check(str((day - 21) * 80 - 20 if day > 21 else 0), day, "08:00")
            self.assertEqual((p.state, p.expected), ("open" if day > 21 else "on", (day - 21) * 80), day)

    def test_expected_grows_only_during_blocks(self):
        for day, hhmm, expected in ((25, "20:00", 400), (25, "23:59", 400), (26, "00:00", 400), (26, "09:59", 400), (26, "10:30", 410),
                                    (26, "12:00", 440), (26, "14:59", 440), (26, "16:00", 460), (26, "18:00", 500), (27, "09:00", 500), (27, "18:00", 600)):
            self.assertEqual(check("0", day, hhmm).expected, expected, (day, hhmm))

    def test_the_warning_waits_for_the_last_block(self):
        for hhmm, state in (("12:30", "open"), ("17:59", "open"), ("18:00", "behind")):
            self.assertEqual(check("390", 26, hhmm, "50").state, state, hhmm)

    def test_behind_early_if_the_blocks_left_wont_reach_it(self):
        # 10 h left at 20 is 200
        self.assertEqual(check("400", 26, "02:45", "20").state, "on")
        p = check("399", 26, "02:45", "20")
        self.assertEqual((p.state, p.forecast_gap), ("behind", 1))
        self.assertEqual(check("399", 26, "22:00", "20").forecast_gap, None)  # the day is over, so that's the reason given

    def test_not_behind_while_the_expected_money_is_in(self):
        self.assertEqual(check("0", 21, "02:00", "10").state, "on")  # a slow month isn't a reason to warn on Monday morning

    def test_a_running_block_still_counts_as_left(self):
        p = check("450", 26, "16:30", "25")  # its pay isn't logged yet
        self.assertEqual((p.state, p.hours_left, p.blocks_left), ("open", 8, 3))

    def test_no_recent_rate(self):
        for rate in (None, "0"):
            p = check("0", 26, "02:45", rate)
            self.assertEqual((p.state, p.hours), ("open", None))

    def test_a_day_off_goes_by_the_blocks_left(self):
        days_off = WEEK[:3] + ((),) + WEEK[4:]  # no Thursday: 26 h
        self.assertEqual(check("200", 24, "22:00", "30", days_off).state, "open")
        self.assertEqual(check("200", 24, "22:00", "20", days_off).state, "behind")

    def test_week_over_and_target_hit(self):
        p = check("500", 27, "22:00")
        self.assertEqual((p.state, p.need, p.days, p.hours_left), ("behind", 100, (), 0))
        for gross in ("600", "812.50"):
            p = check(gross, 22, "08:00")
            self.assertEqual((p.state, p.need, p.hours), ("hit", 0, 0))

    def test_need_rounds_up(self):
        self.assertEqual(check("451.13", 26, "02:45").need, 149)

    def test_a_block_past_midnight_belongs_to_its_day(self):
        late = ((),) * 4 + (pace.parse_blocks("9pm-1am"),) + (pace.parse_blocks("5pm-9pm"), ())
        for day, hhmm, expected, days in ((25, "23:00", 150, [25, 26]), (26, "00:30", 262.5, [25, 26]), (26, "01:00", 300, [26]), (26, "12:00", 300, [26])):
            p = check("0", day, hhmm, None, late)
            self.assertEqual((p.expected, [d.day for d in p.days], p.state), (D(str(expected)), days, "open"), (day, hhmm))


class WithoutAScheduleTest(unittest.TestCase):
    def test_goes_by_the_days_already_over(self):
        for day in range(21, 28):
            due = (day - 21) * 100
            for gross, state in ((due - 1, "behind"), (due, "on"), (due + 1, "ahead")):
                if gross >= 0:
                    for hhmm in ("00:00", "23:59"):
                        p = check(str(gross), day, hhmm, None, pace.NO_BLOCKS, "700")
                        self.assertEqual((p.state, p.expected, [d.day for d in p.days], p.scheduled), (state, due, list(range(day, 28)), False), (day, gross))


class BlocksTest(unittest.TestCase):
    def test_reads_and_shows(self):
        for typed, blocks, shown in (("", (), ""), (" 3pm-6pm , 10am to 12pm,", ((600, 720), (900, 1080)), DOUBLE), ("14:15–16:45", ((855, 1005),), "2:15pm-4:45pm"),
                                     ("10pm-12am", ((1320, 1440),), "10pm-12am"), ("9pm-1am", ((1260, 1500),), "9pm-1am")):
            self.assertEqual(pace.parse_blocks(typed), blocks)
            self.assertEqual(pace.show_blocks(blocks), shown)
            self.assertEqual(pace.parse_blocks(shown), blocks)

    def test_refuses(self):
        for typed in ("10-1", "3pm", "3pm-6:15", "3-6pm", "3pm-3pm", "3pm-6pm-7pm", "25:00-26:00", "off", "10am-1pm, 12pm-4pm"):
            with self.subTest(typed), self.assertRaises(ValueError):
                pace.parse_blocks(typed)


class BlocksSettingTest(WebCase):
    def put(self, **days):
        return self.client.put("/api/schedule", json=dict.fromkeys(pace.DAYS, "") | days)

    def test_saving_changes_the_pace(self):
        self.today, self.clock = date(2020, 12, 26), time(2, 45)
        self.add(date="2020-12-25", gross="300", start_time="07:00", end_time="19:00")  # 25 an hour
        self.assertEqual(self.week()["pace"]["state"], "behind")
        self.assertEqual(self.put(**TYPED).json()["schedule"], TYPED)
        p = self.week()["pace"]
        self.assertEqual({k: p[k] for k in ("state", "expected", "need", "days", "scheduled", "blocks_left", "hours_left", "forecast_gap")},
                         {"state": "open", "expected": "333.33", "need": "200.00", "days": ["2020-12-26", "2020-12-27"], "scheduled": True,
                          "blocks_left": 4, "hours_left": "10.0", "forecast_gap": None})
        self.clock = time(22, 0)
        self.assertEqual(self.week()["pace"]["state"], "behind")
        self.put()
        self.assertNotIn("schedule", json.loads(config_file(self.root).read_text()))

    def test_bad_days_are_named_and_nothing_is_saved(self):
        for days, field in (({"tue": "soon"}, "tue"), ({"sat": "9pm-2am", "sun": "1am-3am"}, "sun"), ({"sun": "9pm-2am", "mon": "1am-3am"}, "mon")):
            res = self.put(**days)
            self.assertEqual((res.status_code, res.json()["field"]), (400, field))
        self.assertEqual(self.client.get("/api/settings").json()["schedule"], dict.fromkeys(pace.DAYS, ""))

    def test_other_settings_keep_it_and_a_bad_file_is_refused(self):
        self.put(sat=DOUBLE)
        self.client.put("/api/push-week", json={"on": True})
        self.assertEqual(self.client.get("/api/settings").json()["schedule"]["sat"], DOUBLE)
        for bad in ([], {"sat": 5}, {"saturday": NIGHT}, {"sat": "3-6"}, {"sat": "9pm-2am", "sun": "1am-3am"}):
            config_file(self.root).write_text(json.dumps({"schedule": bad}))
            with self.subTest(bad), self.assertRaises(config.ConfigError):
                config.load(config_file(self.root))
