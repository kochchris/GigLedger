"""Commands end to end, against a temporary folder and fake data."""
import contextlib
import csv
import io
import json
import sqlite3
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from gigledger import cli, config, db
from gigledger.paths import config_file
from gigledger.shifts import Shift

TODAY = date(2020, 12, 23)  # Wednesday; week is Dec 21-27


class CliCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conn = db.connect(self.root / "data" / "gigledger.db")
        self.addCleanup(self.conn.close)

    def run_cli(self, *argv, answers=(), today=TODAY):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch("builtins.input", side_effect=[*answers, EOFError]):
            code = cli.main(list(argv), root=self.root, today=today)
        return code, out.getvalue()

    def seed(self, day, start="17:00", end="21:00", miles="30", gross="103.00", apps=(), notes=""):
        """By default: gas 3.00, net 100, tax 20."""
        db.add_shift(self.conn, Shift(date.fromisoformat(day), start, end, D(miles), D(gross), D("30"), D("3.00"), apps, notes))

    def count(self):
        return self.conn.execute("SELECT count(*) FROM shifts").fetchone()[0]


class AddTest(CliCase):
    def test_saves_what_was_entered_and_the_gas_settings(self):
        config_file(self.root).write_text('{"mpg": 25, "gas_price": 4}')
        code, out = self.run_cli("add", answers=["", "5pm", "9pm", "40", "100", "rain", ""])
        self.assertEqual(code, 0)
        self.assertIn("Gas (est.) $6.40", out)
        self.assertIn("40 mi x ($4.00 / 25 mpg)", out)
        self.assertEqual(tuple(self.conn.execute("SELECT * FROM shifts").fetchone()),
                         (1, "2020-12-23", "17:00", "21:00", 40.0, 100.0, 25.0, 4.0, "", "rain"))

    def test_never_asks_for_app_or_gas(self):
        with contextlib.redirect_stdout(io.StringIO()), mock.patch("builtins.input", side_effect=[
                "", "5pm", "9pm", "40", "100", "", ""]) as ask:
            cli.main(["add"], root=self.root, today=TODAY)
        prompts = " ".join(c.args[0] for c in ask.call_args_list).lower()
        self.assertNotRegex(prompts, r"\bapp\b|gas")

    def test_bad_answers_are_asked_again(self):
        code, out = self.run_cli("add", answers=[
            "tomorrow", "", "5pm", "5pm", "4pm", "n", "9pm", "-3", "40", "lots", "100", "", "y"])
        self.assertEqual(code, 0)
        self.assertIn("can't be the same", out)
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT start_time, end_time FROM shifts")], [("17:00", "21:00")])

    def test_overnight(self):
        code, out = self.run_cli("add", answers=["", "11:05pm", "1:25am", "", "12", "47.77", "", ""])
        self.assertEqual(code, 0)
        self.assertIn("23:05-01:25 (+1)  2.33 h", out)
        self.assertIn("23:05-01:25 (+1)", self.run_cli("list")[1])

    def test_a_normal_shift_is_not_asked_about_the_next_day(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch("builtins.input", side_effect=[
                "", "5pm", "9pm", "40", "100", "", ""]) as ask:
            cli.main(["add"], root=self.root, today=TODAY)
        self.assertFalse([c for c in ask.call_args_list if "next day" in c.args[0]])
        self.assertNotIn("+1", out.getvalue())

    def test_decline_or_interrupt_saves_nothing(self):
        answers = ["", "5pm", "9pm", "40", "100", ""]
        self.assertEqual(self.run_cli("add", answers=[*answers, "n"])[0], 1)
        self.assertEqual(self.run_cli("add", answers=answers[:3])[0], 1)
        self.assertEqual(self.count(), 0)

    def test_database_rejects_an_empty_shift(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.seed("2020-12-23", start="17:00", end="17:00")


class EditTest(CliCase):
    def setUp(self):
        super().setUp()
        self.seed("2020-12-21", notes="keep")
        self.seed("2020-12-22", apps=("uber",), notes="rain")
        config_file(self.root).write_text('{"mpg": 10, "gas_price": 9}')

    def rows(self):
        return [tuple(r) for r in self.conn.execute("SELECT * FROM shifts ORDER BY id")]

    def test_enter_keeps_each_value_and_the_old_gas_price(self):
        before = self.rows()
        code, out = self.run_cli("edit", "2", answers=["", "", "", "", "120", "", "y"])
        self.assertEqual(code, 0)
        self.assertIn("Gas (est.) $3.00", out)
        self.assertEqual(self.rows(), [before[0], (2, "2020-12-22", "17:00", "21:00", 30.0, 120.0, 30.0, 3.0, "uber", "rain")])

    def test_same_checks_as_add_and_notes_can_be_cleared(self):
        self.run_cli("edit", "2", answers=["", "10pm", "", "n", "11pm", "", "", "-", ""])  # "n": the old 9pm end no longer fits
        self.assertEqual(self.rows()[1][2:4] + self.rows()[1][-1:], ("22:00", "23:00", ""))

    def test_edit_to_overnight(self):
        self.run_cli("edit", "2", answers=["", "", "1:25am", "y", "", "", "", "y"])
        self.assertEqual(self.rows()[1][1:4], ("2020-12-22", "17:00", "01:25"))
        self.assertIn("Nothing changed", self.run_cli("edit", "2", answers=["", "", "", "", "", "", ""])[1])

    def test_no_change_decline_or_unknown_id(self):
        before = self.rows()
        self.assertIn("Nothing changed", self.run_cli("edit", "2", answers=[""] * 6)[1])
        self.assertEqual(self.run_cli("edit", "2", answers=["", "", "", "", "5", "", "n"])[0], 1)
        self.assertEqual(self.run_cli("edit", "99")[0], 1)
        self.assertEqual(self.rows(), before)


class WeekTest(CliCase):
    def test_only_monday_to_sunday_is_counted(self):
        self.seed("2020-12-20", gross="1")    # Sunday before
        self.seed("2020-12-21", gross="100")  # Monday
        self.seed("2020-12-27", gross="200")  # Sunday
        self.seed("2020-12-28", gross="2")    # Monday after
        for today in (date(2020, 12, 21), date(2020, 12, 27)):
            with self.subTest(today):
                self.assertIn("$300.00 of $500.00", self.run_cli("week", today=today)[1])
        self.assertIn("$2.00 of $500.00", self.run_cli("week", today=date(2020, 12, 28))[1])

    def test_totals_target_tax_and_best_worst(self):
        self.seed("2020-12-21")
        self.seed("2020-12-22", gross="63.00", apps=("uber",))
        out = self.run_cli("week")[1]
        self.assertIn(["2", "$166.00", "$6.00", "$160.00", "8.00", "60.0", "$20.75", "$2.77"],
                      [line.split() for line in out.splitlines()])
        self.assertIn("(33%), $334.00 to go", out)
        self.assertIn("$32.00 owed", out)
        self.assertRegex(out, r"Best: +\$25.75/hour")
        self.assertRegex(out, r"Worst: +\$15.75/hour")
        self.assertNotIn("uber", out)

    def test_sunday_night_into_monday_counts_in_the_week_it_started(self):
        self.seed("2020-12-20", start="23:00", end="02:00")
        self.assertIn("No shifts logged", self.run_cli("week", today=date(2020, 12, 21))[1])
        out = self.run_cli("week", "--last", today=date(2020, 12, 21))[1]
        self.assertIn("$103.00 of", out)
        self.assertIn(" 3.00 ", out)

    def test_push_week_target(self):
        config_file(self.root).write_text('{"push_week": true}')
        self.assertIn("of $750.00 gross (0%), $750.00 to go [push week]", self.run_cli("week")[1])

    def test_tax_checkbox(self):
        self.seed("2020-12-21")
        self.assertIn("[ ] not moved", self.run_cli("week")[1])
        self.assertIn("[x] $20.00 moved", self.run_cli("week", "--tax-moved")[1])
        self.seed("2020-12-22", gross="53.00")
        self.assertIn("$10.00 still to move", self.run_cli("week")[1])
        self.assertIn("[ ] not moved", self.run_cli("week", "--tax-not-moved")[1])

    def test_last_shows_only_the_previous_week(self):
        self.seed("2020-12-13", gross="1")    # Sunday two weeks back
        self.seed("2020-12-14", gross="100")  # Monday
        self.seed("2020-12-20", gross="200")  # Sunday
        self.seed("2020-12-21", gross="2")    # this Monday
        for today in (date(2020, 12, 21), date(2020, 12, 27)):
            with self.subTest(today):
                out = self.run_cli("week", "--last", today=today)[1]
                self.assertIn("Week of Mon 2020-12-14 to Sun 2020-12-20", out)
                self.assertIn("$300.00 of $500.00", out)

    def test_last_ticks_only_the_previous_week(self):
        self.seed("2020-12-20")
        self.seed("2020-12-21", gross="53.00")
        self.assertIn("[x] $20.00 moved", self.run_cli("week", "--last", "--tax-moved")[1])
        self.assertIn("[x] $20.00 moved", self.run_cli("week", "--last")[1])
        self.assertIn("[ ] not moved", self.run_cli("week")[1])
        self.assertIn("[ ] not moved", self.run_cli("week", "--last", "--tax-not-moved")[1])

    def test_empty_week(self):
        code, out = self.run_cli("week")
        self.assertEqual(code, 0)
        self.assertIn("No shifts logged for this week", out)


class DeleteTest(CliCase):
    def setUp(self):
        super().setUp()
        self.seed("2020-12-21", notes="keep")
        self.seed("2020-12-22", notes="remove")

    def ids(self):
        return [r[0] for r in self.conn.execute("SELECT id FROM shifts ORDER BY id")]

    def test_confirmed_delete_removes_only_that_shift(self):
        code, out = self.run_cli("delete", "2", answers=["y"])
        self.assertEqual(code, 0)
        self.assertIn("remove", out)
        self.assertEqual(self.ids(), [1])

    def test_anything_but_yes_keeps_the_shift(self):
        for answers in ([""], ["n"], ["2"], []):  # [] is Ctrl-D
            with self.subTest(answers):
                self.assertEqual(self.run_cli("delete", "2", answers=answers)[0], 1)
                self.assertEqual(self.ids(), [1, 2])

    def test_unknown_id(self):
        code, out = self.run_cli("delete", "99", answers=["y"])
        self.assertEqual(code, 1)
        self.assertIn("No shift #99", out)
        self.assertEqual(self.ids(), [1, 2])

    def test_deleted_id_is_not_reused(self):
        self.run_cli("delete", "2", answers=["y"])
        self.seed("2020-12-23")
        self.assertEqual(self.ids(), [1, 3])

    def test_list_shows_ids(self):
        lines = self.run_cli("list")[1].splitlines()
        self.assertEqual([line.split()[0] for line in lines[:3]], ["ID", "2", "1"])


class ListAndExportTest(CliCase):
    def test_list_is_newest_first(self):
        self.seed("2020-12-22", notes="middle")
        self.seed("2020-12-20", notes="oldest")
        self.seed("2020-12-23", notes="newest")
        out = self.run_cli("list")[1]
        self.assertLess(out.index("newest"), out.index("middle"))
        self.assertLess(out.index("middle"), out.index("oldest"))
        self.assertNotIn("middle", self.run_cli("list", "-n", "1")[1])

    def test_export_has_every_shift(self):
        self.seed("2019-01-02", apps=("doordash", "uber"), notes='rain, "slow"')
        self.seed("2020-12-23")
        self.assertEqual(self.run_cli("export")[0], 0)
        with (self.root / "data" / "shifts-2020-12-23.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual((rows[0]["apps_used"], rows[0]["notes"]), ("doordash uber", 'rain, "slow"'))
        self.assertEqual({r["ends_next_day"] for r in rows}, {"no"})
        self.assertEqual((rows[1]["gas_est"], rows[1]["net"], rows[1]["tax_set_aside"]), ("3.00", "100.00", "20.00"))

    def test_export_will_not_overwrite_a_named_file(self):
        target = self.root / "mine.csv"
        target.write_text("keep")
        self.assertEqual(self.run_cli("export", str(target))[0], 1)
        self.assertEqual(target.read_text(), "keep")


class ConfigTest(CliCase):
    def test_defaults_and_bad_values(self):
        path = config_file(self.root)
        cfg = config.load(path)
        self.assertEqual((cfg.target, cfg.push_target, cfg.mpg, cfg.gas_price), (500, 750, 30, D("3.00")))
        self.assertEqual((cfg.home, cfg.gas_region, cfg.gas_auto, cfg.eia_key), (None, "", False, ""))  # yours to choose
        for bad in ("{", "[]", '{"weekly_target": 0}', '{"push_target": 0}', '{"mpg": 0}', '{"mpg": "x"}',
                    '{"gas_price": -1}', '{"push_week": 1}', '{"weekly_target": true}',
                    '{"home_lat": 91}', '{"home_lng": "x"}', '{"gas_region": "nowhere"}', '{"gas_region": null}'):
            path.write_text(bad)
            with self.subTest(bad), self.assertRaises(config.ConfigError):
                config.load(path)
