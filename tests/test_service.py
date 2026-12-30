"""The background service. Nothing here runs launchctl or touches the real agent."""
import contextlib
import io
import plistlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from gigledger import service
from gigledger.paths import ROOT


class ServiceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plist = Path(tmp.name) / "LaunchAgents" / "test.plist"
        self.calls, self.loaded, self.up = [], False, False
        for patch in (mock.patch.dict("os.environ", {"GIGLEDGER_HOME": f"{tmp.name}/home"}),
                      mock.patch.object(service, "agent_path", return_value=self.plist),
                      mock.patch.object(service, "launchctl", side_effect=self.launchctl),
                      mock.patch.object(service, "answers", side_effect=lambda: self.up)):
            patch.start()
            self.addCleanup(patch.stop)

    def launchctl(self, action, *args):
        self.calls.append(action)
        ok = action == "bootstrap" or self.loaded
        if action == "bootstrap":
            self.loaded = self.up = True
        elif action == "bootout" and self.loaded:
            self.loaded = self.up = False
        return SimpleNamespace(returncode=0 if ok else 1, stderr="")

    def test_agent_starts_at_login_and_stays_private(self):
        a = service.agent()
        self.assertEqual(a["ProgramArguments"][1:], ["-m", "gigledger.web", "--no-browser"])
        self.assertEqual(a["WorkingDirectory"], str(ROOT))
        self.assertTrue(a["RunAtLoad"] and a["KeepAlive"])
        self.assertEqual(a["Umask"], 0o077)

    def test_mac_app_looks_for_the_same_agent(self):
        self.assertIn(f"LaunchAgents/{service.LABEL}.plist", (ROOT / "desktop" / "main.swift").read_text())

    def test_install_reinstall_uninstall(self):
        self.assertTrue(service.install())
        self.assertEqual(plistlib.loads(self.plist.read_bytes()), service.agent())
        self.assertTrue(service.install())
        self.assertEqual(self.calls, ["bootout", "bootstrap", "bootout", "print", "bootstrap"])
        service.uninstall()
        self.assertFalse(service.installed())
        self.assertFalse(self.up)

    def test_install_does_not_fight_a_running_copy(self):
        self.up = True
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertFalse(service.install())
        self.assertIn("already running", out.getvalue())
        self.assertFalse(service.installed())
        self.assertNotIn("bootstrap", self.calls)
