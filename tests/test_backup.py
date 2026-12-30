"""Backups, in temporary folders only. All data is fake."""
import io
import json
import os
import sqlite3
import tempfile
import zipfile
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from gigledger import backup, config
from gigledger.paths import ROOT, config_file
from tests.test_web import SETTINGS, WebCase

KEY = "fake-key-1234567"
NIGHT = datetime(2026, 11, 19, 2, 0)


class BackupCase(WebCase):
    def setUp(self):
        super().setUp()
        self.today = date(2026, 11, 18)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        config_file(self.root).write_text(json.dumps({"eia_key": KEY, "mpg": 28, "note": "keep"}))
        self.add(date="2026-11-18"), self.add(date="2026-11-17", gross="77.77")

    def set_folder(self, folder):
        return self.client.put("/api/backup-folder", json={"backup_folder": str(folder)})

    def status(self):
        return self.client.get("/api/settings").json()["backup"]

    def check(self, data):
        """The zip holds the same shifts and settings, and no key."""
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(sorted(z.namelist()), ["README.txt", "config.json", "gigledger.db"])
            self.assertEqual(json.loads(z.read("config.json")).get("note"), "keep")
            for name in z.namelist():
                self.assertNotIn(KEY.encode(), z.read(name))
            path = self.folder / "restored.db"
            path.write_bytes(z.read("gigledger.db"))
        dumps = []
        for db in (path, self.root / "data" / "gigledger.db"):
            conn = sqlite3.connect(db)
            dumps.append(list(conn.iterdump()))
            conn.close()
        path.unlink()
        self.assertEqual(*dumps)

    def files(self):
        return sorted(p.name for p in self.folder.iterdir())


class DownloadTest(BackupCase):
    def test_download_and_its_time(self):
        self.assertIsNone(self.status()["last"])
        res = self.client.get("/api/backup.zip")
        self.assertRegex(res.headers["Content-Disposition"], r'attachment; filename="gigledger-backup-\d{4}-\d\d-\d\d\.zip"')
        self.check(res.content)
        self.assertLess(abs((datetime.now() - datetime.fromisoformat(self.status()["last"])).total_seconds()), 60)

    def test_settings_and_key_are_left_alone(self):
        before = config_file(self.root).read_text()
        self.client.get("/api/backup.zip")
        self.assertEqual(config_file(self.root).read_text(), before)

    def test_a_copy_that_doesnt_match_is_refused(self):
        with mock.patch.object(backup, "_count", side_effect=[1, 2]):
            self.assertEqual(self.client.get("/api/backup.zip").status_code, 500)
        self.assertIsNone(self.status()["last"])

    def test_a_damaged_status_file_is_no_backups_yet(self):
        for bad in ("{", "[]", '{"last": "soon"}', '{"last": 5}'):
            backup.status_file(self.root).write_text(bad)
            self.assertIsNone(self.status()["last"], bad)


class FolderTest(BackupCase):
    def test_setting_a_folder_backs_up_at_once(self):
        res = self.set_folder(self.folder)
        self.assertEqual((res.status_code, res.json()["backup"]["folder"]), (200, str(self.folder)))
        [name] = self.files()
        self.check((self.folder / name).read_bytes())
        self.assertEqual((self.folder / name).stat().st_mode & 0o777, 0o600)
        self.assertIsNotNone(self.status()["last"])
        self.client.put("/api/settings", json=SETTINGS)  # other settings keep it
        self.assertEqual(self.status()["folder"], str(self.folder))
        self.assertEqual(self.set_folder("").json()["backup"]["folder"], "")
        self.assertNotIn("backup_folder", json.loads(config_file(self.root).read_text()))

    def test_bad_folders_are_refused_and_not_saved(self):
        (self.folder / "file").write_text("x")
        for bad in ("relative/path", self.folder / "missing", self.folder / "file", ROOT, ROOT / "docs"):
            with self.subTest(bad):
                res = self.set_folder(bad)
                self.assertEqual((res.status_code, res.json()["field"]), (400, "backup_folder"))
        locked = self.folder / "locked"
        locked.mkdir(mode=0o500)
        self.assertEqual(self.set_folder(locked).status_code, 400)
        self.assertEqual(self.status(), {"folder": "", "last": None, "error": None})


class NightlyTest(BackupCase):
    def use(self, folder):
        config.save(config_file(self.root), config.Config(backup_folder=str(folder)))

    def test_once_a_night_from_2am(self):
        backup.nightly(self.root, NIGHT)
        self.assertEqual(self.files(), [])  # off until a folder is set
        self.use(self.folder)
        backup.nightly(self.root, NIGHT.replace(hour=1, minute=59))
        self.assertEqual(self.files(), [])
        with mock.patch.object(backup, "make", wraps=backup.make) as make:
            for hour in (2, 3, 14, 23):
                backup.nightly(self.root, NIGHT.replace(hour=hour))
            self.assertEqual(make.call_count, 1)
        backup.nightly(self.root, NIGHT.replace(day=20, hour=9))  # the Mac was asleep at 2
        self.assertEqual(self.files(), ["gigledger-backup-2026-11-19.zip", "gigledger-backup-2026-11-20.zip"])

    def test_nothing_else_in_the_folder_is_touched(self):
        for name in ("gigledger-backup-2020-01-01.zip", "mine.txt"):
            (self.folder / name).write_text("old")
        self.use(self.folder)
        backup.nightly(self.root, NIGHT)
        self.assertEqual(self.files(), ["gigledger-backup-2020-01-01.zip", "gigledger-backup-2026-11-19.zip", "mine.txt"])
        self.assertEqual((self.folder / "mine.txt").read_text(), "old")

    def test_a_missing_folder_is_reported_then_recovers(self):
        gone = self.folder / "drive"
        self.use(gone)
        backup.nightly(self.root, NIGHT)
        self.assertIn("isn't there", self.status()["error"])
        self.assertFalse(gone.exists())
        gone.mkdir()
        backup.nightly(self.root, NIGHT.replace(minute=10))
        self.assertIsNone(self.status()["error"])
        self.assertEqual(len(os.listdir(gone)), 1)

    def test_a_failed_write_leaves_nothing_behind(self):
        with mock.patch("os.replace", side_effect=OSError(28, "No space left on device")), self.assertRaisesRegex(backup.BackupError, "No space"):
            backup.copy_to(self.root, str(self.folder), NIGHT)
        self.assertEqual(self.files(), [])

    def test_a_download_doesnt_count_as_the_nightly_copy(self):
        self.use(self.folder)
        backup.download(self.root, NIGHT)
        self.assertTrue(backup.is_due(backup.load_status(self.root), NIGHT))
