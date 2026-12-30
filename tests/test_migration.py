"""Upgrading a v1 database. All data is fake."""
import sqlite3
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from gigledger import db, tax

V1 = """
CREATE TABLE shifts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    date       TEXT NOT NULL,
    app        TEXT NOT NULL CHECK (app IN ('doordash', 'grubhub', 'uber')),
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL CHECK (end_time > start_time),
    miles      REAL NOT NULL CHECK (miles >= 0),
    gross      REAL NOT NULL CHECK (gross >= 0),
    gas_cost   REAL CHECK (gas_cost >= 0),
    notes      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE tax_moved (week_start TEXT PRIMARY KEY, amount REAL NOT NULL CHECK (amount >= 0));
INSERT INTO shifts VALUES
    (1, '2020-12-21', 'doordash', '17:00', '21:00', 42.5, 96.75, NULL, 'rain'),
    (3, '2020-12-21', 'uber', '17:00', '21:00', 18, 41, 3.1, ''),
    (7, '2020-12-22', 'grubhub', '11:00', '13:30', 10, 50.05, 0, 'slow'),
    (9, '2020-12-23', 'uber', '11:00', '13:30', 10, 50, NULL, 'deleted below');
DELETE FROM shifts WHERE id = 9;
INSERT INTO tax_moved VALUES ('2020-12-14', 31.4);
"""


class MigrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "gigledger.db"
        conn = sqlite3.connect(self.path)
        conn.executescript(V1)
        conn.close()
        self.before = self.dump(self.path)

    def dump(self, path):
        conn = sqlite3.connect(path)
        try:
            return list(conn.iterdump())
        finally:
            conn.close()

    def open(self):
        conn = db.connect(self.path)
        self.addCleanup(conn.close)
        return conn

    def backups(self):
        return list((self.path.parent / "backups").glob("*.db"))

    def test_every_shift_survives_as_a_combined_shift(self):
        rows = [tuple(r)[:-1] for r in self.open().execute("SELECT * FROM shifts ORDER BY id")]  # all but tolls
        self.assertEqual(rows, [
            (1, "2020-12-21", "17:00", "21:00", 42.5, 96.75, 30.0, 3.0, "doordash", "rain"),
            (3, "2020-12-21", "17:00", "21:00", 18.0, 41.0, 30.0, 3.0, "uber", "(gas entered: $3.10)"),
            (7, "2020-12-22", "11:00", "13:30", 10.0, 50.05, 30.0, 3.0, "grubhub", "slow (gas entered: $0.00)")])

    def test_tax_records_and_deleted_ids_survive(self):
        conn = self.open()
        self.assertEqual([tuple(r) for r in conn.execute("SELECT date, amount, note FROM tax_payments")],
                         [(min("2020-12-20", date.today().isoformat()), 31.4, "Week of 2020-12-14")])
        self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'tax_moved'").fetchone())
        shift = db.get_shift(conn, 1)
        self.assertEqual(db.add_shift(conn, shift), 10)  # 9 was deleted, and stays used

    def test_backup_is_the_untouched_v1_database(self):
        self.open()
        [copy] = self.backups()
        self.assertEqual(self.dump(copy), self.before)
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)

    def test_it_runs_once(self):
        self.open()
        after = self.dump(self.path)
        self.open()
        self.assertEqual(self.dump(self.path), after)
        self.assertEqual(len(self.backups()), 1)

    def test_a_failure_partway_changes_nothing(self):
        for broken in ({"TAX_PAYMENTS": "CREATE NONSENSE"}, {"SHIFTS": db.SHIFTS.replace("gross >= 0", "gross >= 50")}):
            with self.subTest(broken), mock.patch.multiple(db, **broken), self.assertRaises(sqlite3.Error):
                db.connect(self.path)
            self.assertEqual(self.dump(self.path), self.before)
        self.assertEqual(self.open().execute("SELECT count(*) FROM shifts").fetchone()[0], 3)

    def test_two_requests_at_once(self):
        errors = []

        def connect():
            try:
                db.connect(self.path).close()
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=connect) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(self.open().execute("SELECT count(*) FROM shifts").fetchone()[0], 3)

    def test_empty_v1_database_and_newer_database(self):
        conn = sqlite3.connect(self.path)
        conn.execute("DELETE FROM shifts")
        conn.commit()
        conn.close()
        conn = self.open()
        self.assertEqual(conn.execute("SELECT count(*) FROM shifts").fetchone()[0], 0)
        conn.execute("PRAGMA user_version = 99")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "newer"):
            db.connect(self.path)


# v2 and v3, as they were. v2 also refused an end time before the start.
V3 = """
CREATE TABLE shifts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    date       TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time   TEXT NOT NULL CHECK (end_time <> start_time),
    miles      REAL NOT NULL CHECK (miles >= 0),
    gross      REAL NOT NULL CHECK (gross >= 0),
    mpg        REAL NOT NULL CHECK (mpg > 0),
    gas_price  REAL NOT NULL CHECK (gas_price >= 0),
    apps_used  TEXT NOT NULL DEFAULT '',
    notes      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE tax_moved (week_start TEXT PRIMARY KEY, amount REAL NOT NULL CHECK (amount >= 0));
INSERT INTO shifts VALUES (2, '2020-06-03', '10:08', '15:19', 44.4, 88.25, 28, 3.199, 'doordash,uber', 'rain');
INSERT INTO shifts VALUES (5, '2020-06-05', '20:10', '20:48', 12, 47.77, 30, 3.0, '', '');
DELETE FROM shifts WHERE id = 5;
INSERT INTO shifts VALUES (4, '2020-06-04', '20:10', '20:48', 12, 47.77, 30, 3.0, '', '');
INSERT INTO tax_moved VALUES ('2020-05-25', 31.4), ('2020-06-01', 0), ('2020-06-08', 0.1), ('2020-06-15', 12.34);
"""


class FromV2AndV3Test(unittest.TestCase):
    def upgrade(self, version, script):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "gigledger.db"
        old = sqlite3.connect(path)
        old.executescript(f"{script} PRAGMA user_version = {version};")
        before = [tuple(r) for r in old.execute("SELECT * FROM shifts ORDER BY id")]
        old.close()
        conn = db.connect(path)
        self.addCleanup(conn.close)
        self.assertEqual(len(list((path.parent / "backups").glob(f"gigledger-v{version}-*.db"))), 1)
        return conn, before

    def test_shifts_and_ticked_amounts_are_identical(self):
        for version, script in ((2, V3.replace("end_time <> start_time", "end_time > start_time")), (3, V3)):
            with self.subTest(version):
                conn, before = self.upgrade(version, script)
                self.assertEqual([tuple(r) for r in conn.execute("SELECT * FROM shifts ORDER BY id")], [(*r, 0.0) for r in before])
                self.assertEqual([(p.date.isoformat(), str(p.amount), p.note) for p in db.tax_payments(conn)], [
                    ("2020-05-31", "31.4", "Week of 2020-05-25"), ("2020-06-14", "0.1", "Week of 2020-06-08"),
                    ("2020-06-21", "12.34", "Week of 2020-06-15")])  # a $0 tick moved nothing
                self.assertEqual(tax.paid(db.tax_payments(conn)), Decimal("43.84"))
                shift = db.get_shift(conn, 4)
                self.assertTrue(db.update_shift(conn, replace(shift, end_time="01:25", tolls=Decimal("2.50"))))
                self.assertEqual((db.get_shift(conn, 4).minutes, db.get_shift(conn, 4).tolls), (315, Decimal("2.5")))
                self.assertEqual(db.add_shift(conn, shift), 6)

    def test_a_week_that_isnt_over_is_dated_today(self):
        monday = date.today().replace(year=date.today().year + 1)  # any week whose Sunday is still ahead
        conn, _ = self.upgrade(3, V3.replace("'2020-06-15'", f"'{monday}'"))
        self.assertEqual(db.tax_payments(conn)[-1].date, date.today())

    def test_an_empty_tolls_value_counts_as_none(self):
        conn, _ = self.upgrade(3, V3)
        conn.execute("UPDATE shifts SET tolls = NULL WHERE id = 2")
        self.assertEqual(db.get_shift(conn, 2).tolls, 0)
