"""Typo warnings and odometer readings. All data is fake."""
import sqlite3
import unittest
from datetime import date
from decimal import Decimal as D

from gigledger import checks, db
from gigledger.shifts import Shift
from tests.test_web import SHIFT, WebCase


def shift(day=17, start="17:00", end="21:00", miles="40", gross="90", id=None):
    return Shift(date(2026, 11, day), start, end, D(miles), D(gross), D("30"), D("3.00"), id=id)


class WarningsTest(unittest.TestCase):
    def test_an_ordinary_shift_has_none(self):
        self.assertEqual(checks.warnings(shift(), [shift(16, id=1), shift(18, id=2)]), [])

    def test_duplicates_and_overlaps(self):
        old = [shift(id=7)]
        for new, words in ((shift(), "duplicate"), (shift(start="20:59", end="23:00"), "overlaps shift #7"),
                           (shift(start="18:00", end="19:00", miles="5", gross="20"), "overlaps"), (shift(start="16:00", end="22:00"), "overlaps"),
                           (shift(start="21:00", end="23:00"), None), (shift(start="15:00", end="17:00"), None), (shift(18), None),
                           (shift(id=7, start="17:30"), None)):  # editing itself
            with self.subTest(new):
                found = checks.warnings(new, old)
                self.assertEqual(len(found), 1 if words else 0)
                self.assertIn(words or "", "".join(found))

    def test_overlap_past_midnight(self):
        night = [shift(16, "22:00", "02:00", id=3)]
        self.assertIn("overlaps shift #3 (Nov 16", checks.warnings(shift(17, "01:30", "04:00"), night)[0])
        self.assertEqual(checks.warnings(shift(17, "02:00", "04:00"), night), [])
        self.assertIn("overlaps", checks.warnings(shift(16, "22:30", "02:30"), [shift(17, "01:00", "03:00", miles="20", id=4)])[0])

    def test_implausible_figures(self):
        for new, words in ((shift(gross="300"), None), (shift(gross="300.04"), "unusually high"), (shift(gross="20"), None),
                           (shift(gross="19.96"), "unusually low"), (shift(gross="0"), "unusually low"),
                           (shift(miles="180"), None), (shift(miles="181"), "181 miles in 4.0 hours"),
                           (shift(start="06:00", end="20:00", gross="200"), None), (shift(start="06:00", end="20:01", gross="200"), "long shift")):
            with self.subTest(new):
                found = checks.warnings(new, [])
                self.assertEqual(len(found), 1 if words else 0)
                self.assertIn(words or "", "".join(found))

    def test_miles_that_dont_match_the_odometer(self):
        for start, end, warns in (("1000", "1040", False), ("1000", "1044.4", False), ("1000", "1050", True), ("1000", None, False), (None, "5", False)):
            with self.subTest(start=start, end=end):
                found = checks.warnings(shift(), [], (start and D(start), end and D(end)))
                self.assertEqual(any("odometer" in w for w in found), warns)


class OnTheWebTest(WebCase):
    def setUp(self):
        super().setUp()
        self.today = date(2026, 11, 18)

    def body(self, **changes):
        return SHIFT | {"date": "2026-11-18"} | changes

    def preview(self, shift_id=None, **changes):
        return self.client.post(f"/api/preview{'' if shift_id is None else f'?shift_id={shift_id}'}", json=self.body(**changes)).json()

    def save(self, **changes):
        return self.client.post("/api/shifts", json=self.body(**changes))

    def test_warnings_never_stop_a_save(self):
        self.assertEqual(self.save().json()["warnings"], [])
        shown = self.preview(gross="900")
        self.assertEqual(len(shown["warnings"]), 2)  # a duplicate, and too much an hour
        res = self.save(gross="900")
        self.assertEqual((res.status_code, res.json()["warnings"]), (201, shown["warnings"]))
        self.assertEqual(len(self.shifts()), 2)

    def test_editing_doesnt_clash_with_itself(self):
        self.save()
        self.assertEqual(self.preview(1)["warnings"], [])
        self.assertEqual(self.client.put("/api/shifts/1", json=self.body(end_time="21:30")).json()["warnings"], [])

    def test_preview_math(self):
        s = self.preview(miles="62", gross="126.40")["shift"]  # the default settings: 30 mpg, $3.00
        self.assertEqual([s[k] for k in ("per_hour", "per_mile", "gas", "tax")], ["31.60", "2.04", "6.20", "24.04"])
        self.assertEqual(self.shifts(), [])

    def test_odometer_is_optional_kept_and_removable(self):
        self.assertEqual(self.save().json()["odometer"], [None, None])
        self.assertEqual(self.save(odometer_start="12,000.5", odometer_end="12031.5").json()["odometer"], ["12000.5", "12031.5"])
        self.client.put("/api/shifts/2", json=self.body(notes="an older page doesn't send it"))
        self.run_cli("edit", "2", answers=["", "", "", "", "", "", "from the CLI", "y"])
        self.assertEqual(self.client.get("/api/shifts/2").json()["odometer"], ["12000.5", "12031.5"])
        self.assertEqual(self.client.put("/api/shifts/2", json=self.body(odometer_start="12000", odometer_end="")).json()["odometer"], ["12000", None])
        self.client.put("/api/shifts/2", json=self.body(odometer_start="", odometer_end=""))
        self.assertEqual(self.client.get("/api/shifts/2").json()["odometer"], [None, None])

    def test_bad_readings_save_nothing(self):
        for field, bad in (("odometer_end", {"odometer_start": "100", "odometer_end": "99"}), ("odometer_start", {"odometer_start": "x"}), ("odometer_end", {"odometer_end": "-1"})):
            res = self.save(**bad)
            self.assertEqual((res.status_code, res.json()["field"]), (400, field))
        self.assertEqual(self.shifts(), [])
        self.save(odometer_start="100", odometer_end="131")
        self.assertEqual(self.client.put("/api/shifts/1", json=self.body(odometer_start="500")).json()["field"], "odometer_start")

    def test_deleting_removes_the_readings_and_the_database_version_stays(self):
        self.save(odometer_start="1", odometer_end="32")
        self.client.delete("/api/shifts/1")
        conn = sqlite3.connect(self.root / "data" / "gigledger.db")
        self.addCleanup(conn.close)
        self.assertEqual((conn.execute("SELECT count(*) FROM odometer").fetchone()[0], conn.execute("PRAGMA user_version").fetchone()[0]), (0, db.VERSION))

    def test_cli_warns_and_saves(self):
        self.save()
        out = self.run_cli("add", answers=["", "5pm", "9pm", "30", "103.00", "", "", "y"])
        self.assertIn("Check: Shift #1 has the same date and times", out)
        self.assertEqual(len(self.shifts()), 2)
