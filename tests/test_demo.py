"""Demo mode: made-up shifts, in a folder of its own."""
import contextlib
import io
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gigledger import config, demo
from gigledger.web import create_app


class DemoTest(unittest.TestCase):
    def test_every_weekday_has_data_for_every_page(self):
        for n in range(7):
            today = date(2020, 6, 15) + timedelta(days=n)  # a Monday, and on
            with self.subTest(today), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                count = demo.seed(root, today)
                with TestClient(create_app(root, today=lambda: today), base_url="http://127.0.0.1:8030") as c:
                    shifts = c.get("/api/shifts?week=all").json()["shifts"]
                    self.assertEqual(len(shifts), count)
                    self.assertEqual({s["notes"] for s in shifts}, {"demo"})
                    self.assertLessEqual(max(s["date"] for s in shifts), today.isoformat())
                    self.assertTrue(any(s["ends_next_day"] for s in shifts))
                    self.assertGreater(c.get("/api/week").json()["combined"]["count"], 0)
                    self.assertNotIn("0.00", [w["gross"] for w in c.get("/api/charts").json()["weekly"]])
                with self.assertRaises(ValueError):
                    demo.seed(root, today)  # never on top of existing shifts

    def test_it_stays_out_of_the_real_data_folder(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict("os.environ", {"GIGLEDGER_HOME": f"{home}/real"}), \
                mock.patch("uvicorn.run") as run, contextlib.redirect_stdout(io.StringIO()):
            demo.main(["--no-browser"])
            self.assertFalse(Path(home, "real").exists())
        self.assertEqual((run.call_args.kwargs["host"], run.call_args.kwargs["port"]), ("127.0.0.1", demo.PORT))


class ExampleConfigTest(unittest.TestCase):
    def test_it_loads_and_holds_only_the_defaults(self):
        example = Path(__file__).resolve().parent.parent / "config.example.json"
        self.assertTrue(example.exists())
        self.assertEqual(config.load(example), config.Config())
