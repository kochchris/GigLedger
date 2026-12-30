"""Where data goes. Nothing here creates or opens the real data folder."""
import contextlib
import io
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from gigledger import cli, config, phone
from gigledger.paths import ROOT, config_file, data_dir


class DataDirTest(unittest.TestCase):
    def test_real_data_is_outside_the_project(self):
        with mock.patch.dict("os.environ"):
            os.environ.pop("GIGLEDGER_HOME", None)
            self.assertEqual(data_dir(), Path.home() / "Library" / "Application Support" / "GigLedger")
            self.assertFalse(data_dir().is_relative_to(ROOT))

    def test_a_test_root_keeps_its_data_inside_even_with_the_override(self):
        with mock.patch.dict("os.environ", {"GIGLEDGER_HOME": "/elsewhere"}):
            self.assertEqual(data_dir(Path("/tmp/fake")), Path("/tmp/fake/data"))

    def test_cli_and_phone_settings_share_the_folder(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {"GIGLEDGER_HOME": f"{tmp}/home"}):
            home = Path(tmp) / "home"
            with mock.patch("builtins.print"):
                self.assertEqual(cli.main(["list"]), 0)
            self.assertTrue((home / "gigledger.db").exists())
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)
            self.assertEqual(phone.phone_file(ROOT), home / "phone.json")
            self.assertEqual(config_file(), home / "config.json")

    def test_settings_come_from_the_data_folder_and_not_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = Path(tmp), io.StringIO()
            (root / "config.json").write_text('{"weekly_target": 111}')
            config.save(config_file(root), config.Config(Decimal("222")))  # creates the folder
            with contextlib.redirect_stdout(out):
                cli.main(["week"], root=root)
            self.assertIn("of $222.00", out.getvalue())
            self.assertEqual(config_file(root).stat().st_mode & 0o777, 0o600)
