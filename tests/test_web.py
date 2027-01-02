"""The web layer, and that it and the CLI share one database. All data is fake,
and nothing here runs tailscale."""
import contextlib
import io
import json
import re
import tempfile
import unittest
from datetime import date, time
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gigledger import cli, config, phone
from gigledger.access import PHONE_CHANGES, SAFE_METHODS, Phone
from gigledger.paths import config_file
from gigledger.web import create_app

TODAY = date(2020, 12, 23)  # Wednesday; week is Dec 21-27
HOST = "test-mac.example.ts.net"
ME = Phone(HOST, "me@example.com")
VIA = {"Host": f"{HOST}:8443", "Tailscale-User-Login": "me@example.com", "X-Forwarded-For": "100.64.0.2"}
# Gas 3.00, net 100, tax 20
SHIFT = {"date": "2020-12-23", "start_time": "17:00", "end_time": "21:00", "miles": "30", "gross": "103.00",
         "apps_used": ["doordash", "uber"], "notes": "fake rain"}
SETTINGS = {"weekly_target": "500", "push_target": "750", "mpg": "30", "gas_price": "3.00"}


class WebCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "data").mkdir()
        self.today = TODAY
        self.clock = time(12, 0)
        self.app = create_app(self.root, ME, today=lambda: self.today, clock=lambda: self.clock)
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8020")
        self.addCleanup(self.client.close)

    def add(self, **changes):
        return self.client.post("/api/shifts", json=SHIFT | changes)

    def shifts(self, week="all"):
        return self.client.get(f"/api/shifts?week={week}").json()["shifts"]

    def week(self):
        return self.client.get("/api/week").json()

    def pay(self, amount, **more):
        return self.client.post("/api/tax-payments", json={"amount": amount} | more)

    def run_cli(self, *argv, answers=()):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("builtins.input", side_effect=[*answers, EOFError]):
            cli.main(list(argv), root=self.root, today=self.today)
        return out.getvalue()


class PagesTest(WebCase):
    def test_pages_and_their_files_load(self):
        for path in ("/", "/add", "/edit?id=1", "/shifts", "/charts", "/settings", "/gas", "/tax"):
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, path)
            for asset in re.findall(r'(?:src|href)="(/static/[^"]+)"', res.text):
                self.assertEqual(self.client.get(asset).status_code, 200, asset)
            # The content policy refuses these, so they would silently not work.
            self.assertNotRegex(res.text, r"<style|style=|onclick=|<script>")
            for icon in ('rel="manifest"', 'rel="icon"', 'rel="apple-touch-icon"'):
                self.assertIn(icon, res.text, path)

    def test_push_week_and_gas_switches_wait_for_a_save_button(self):
        page = self.client.get("/settings").text
        for form in ("push-form", "gas-auto"):
            block = page.split(f'<form id="{form}"')[1].split("</form>")[0]
            self.assertRegex(block, r'<button class="primary" disabled>Save')
            self.assertIn('class="save-state" role="status"', block)
        self.assertIn('id="push_week_ends"', page.split('<form id="push-form"')[1].split("</form>")[0])

    def test_the_manifest_and_its_icons_load(self):
        res = self.client.get("/static/manifest.webmanifest")
        self.assertIn("manifest-src 'self'", res.headers["content-security-policy"])  # or browsers ignore it
        for i in res.json()["icons"]:
            image = self.client.get(i["src"])
            self.assertEqual((image.status_code, image.headers["content-type"]), (200, "image/png"), i["src"])


class ShiftsTest(WebCase):
    def test_add_returns_the_figures(self):
        res = self.add()
        self.assertEqual(res.status_code, 201)
        s = res.json()["shift"]
        self.assertEqual({k: s[k] for k in ("per_hour", "band", "per_mile", "gas", "net", "tax", "mpg", "gas_price", "apps_used")},
                         {"per_hour": "25.75", "band": "good", "per_mile": "3.43", "gas": "3.00", "net": "100.00",
                          "tax": "20.00", "mpg": "30", "gas_price": "3.00", "apps_used": ["doordash", "uber"]})

    def test_blank_date_is_today_and_apps_are_optional(self):
        s = self.add(date="", apps_used=[]).json()["shift"]
        self.assertEqual((s["date"], s["apps_used"], s["tax"]), ("2020-12-23", [], "20.00"))

    BAD = (("date", "2020-12-24"), ("date", "soon"), ("apps_used", ["lyft"]), ("start_time", ""), ("end_time", "17:00"),
           ("miles", "-1"), ("miles", ""), ("gross", "nan"), ("gross", "1.234"), ("tolls", "-1"), ("tolls", "x"))

    def test_bad_fields_are_named_and_nothing_is_saved(self):
        for field, bad in self.BAD:
            with self.subTest(field=field, bad=bad):
                res = self.add(**{field: bad})
                self.assertEqual((res.status_code, res.json()["field"]), (400, field))
                self.assertTrue(res.json()["error"])
        self.assertEqual(self.shifts(), [])

    def test_edit_changes_only_that_shift_and_keeps_its_gas_price(self):
        self.add(), self.add()
        self.client.put("/api/settings", json=SETTINGS | {"mpg": "10", "gas_price": "9"})
        s = self.client.put("/api/shifts/1", json=SHIFT | {"gross": "53.00", "apps_used": [], "notes": "fixed"}).json()["shift"]
        self.assertEqual((s["id"], s["gross"], s["gas"], s["tax"], s["apps_used"], s["notes"]),
                         (1, "53.00", "3.00", "10.00", [], "fixed"))
        self.assertEqual(self.client.get("/api/shifts/1").json()["shift"], s)
        self.assertEqual(self.client.get("/api/shifts/2").json()["shift"]["gross"], "103.00")
        self.assertEqual(self.add().json()["shift"]["gas"], "27.00")  # new shifts use the new settings

    def test_overnight_add_and_edit(self):
        night = {"start_time": "23:05", "end_time": "01:25"}
        for answer in ({}, {"ends_next_day": None}, {"ends_next_day": True}):
            s = self.add(**night, **answer).json()["shift"]
            self.assertEqual((s["date"], s["hours"], s["ends_next_day"]), (TODAY.isoformat(), "2.33", True))
        for res in (self.add(**night, ends_next_day=False),
                    self.client.put("/api/shifts/1", json=SHIFT | night | {"ends_next_day": False})):
            self.assertEqual((res.status_code, res.json()["field"]), (400, "end_time"))
        self.assertEqual(len(self.shifts()), 3)
        s = self.client.put("/api/shifts/1", json=SHIFT | {"end_time": "00:30"}).json()["shift"]
        self.assertEqual((s["hours"], s["ends_next_day"]), ("7.50", True))

    def test_normal_shifts_are_unchanged(self):
        for answer in (None, True, False):
            s = self.add(ends_next_day=answer).json()["shift"]
            self.assertEqual((s["hours"], s["per_hour"], s["ends_next_day"]), ("4.00", "25.75", False))

    def test_preview_matches_what_saving_gives_and_saves_nothing(self):
        config_file(self.root).write_text('{"mpg": 27.5, "gas_price": 3.459}')
        forms = ({}, {"miles": "42.7", "gross": "96.75", "end_time": "21:13"}, {"start_time": "23:05", "end_time": "01:25", "tolls": "4.25"},
                 {"miles": "0"}, {"miles": "300", "gross": "5"}, {"date": "", "notes": ""})
        for form in forms:
            with self.subTest(form):
                count = len(self.shifts())
                shown = self.client.post("/api/preview", json=SHIFT | form).json()["shift"]
                self.assertEqual(len(self.shifts()), count)
                self.assertEqual(shown | {"id": 0, "miles": 0}, self.add(**form).json()["shift"] | {"id": 0, "miles": 0})

    def test_preview_of_an_edit_uses_the_shifts_own_gas_price(self):
        self.add()
        config_file(self.root).write_text('{"mpg": 10, "gas_price": 9}')
        changed = SHIFT | {"gross": "53.00"}
        shown = self.client.post("/api/preview?shift_id=1", json=changed).json()["shift"]
        self.assertEqual(shown["gas"], "3.00")
        self.assertEqual(self.shifts()[0]["gross"], "103.00")
        self.assertEqual(shown | {"miles": 0}, self.client.put("/api/shifts/1", json=changed).json()["shift"] | {"miles": 0})
        self.assertEqual(self.client.post("/api/preview?shift_id=9", json=changed).status_code, 404)

    def test_no_preview_until_valid(self):
        for field, bad in self.BAD:
            with self.subTest(field=field, bad=bad):
                self.assertEqual(self.client.post("/api/preview", json=SHIFT | {field: bad}).json()["field"], field)

    def test_a_bad_edit_changes_nothing(self):
        self.add()
        before = self.shifts()
        for field, bad in self.BAD:
            with self.subTest(field=field, bad=bad):
                self.assertEqual(self.client.put("/api/shifts/1", json=SHIFT | {field: bad}).json()["field"], field)
        self.assertEqual(self.client.put("/api/shifts/9", json=SHIFT).status_code, 404)
        self.assertEqual(self.client.get("/api/shifts/9").status_code, 404)
        self.assertEqual(self.shifts(), before)

    def test_newest_first_and_week_filter(self):
        for day in ("2020-12-13", "2020-12-14", "2020-12-20", "2020-12-21", "2020-12-23"):
            self.add(date=day)
        days = {w: [s["date"][-2:] for s in self.shifts(w)] for w in ("this", "last", "all")}
        self.assertEqual(days, {"this": ["23", "21"], "last": ["20", "14"], "all": ["23", "21", "20", "14", "13"]})
        self.assertEqual(self.client.get("/api/shifts?week=next").status_code, 422)

    def test_delete_removes_only_that_shift(self):
        self.add(), self.add()
        self.assertEqual(self.client.delete("/api/shifts/1").status_code, 200)
        self.assertEqual([s["id"] for s in self.shifts()], [2])
        for gone in ("1", "99"):
            self.assertEqual(self.client.delete(f"/api/shifts/{gone}").status_code, 404)
        self.assertEqual(self.client.delete("/api/shifts/99999999999999999999").status_code, 422)


class WeekTest(WebCase):
    def test_totals_target_and_best_worst(self):
        self.add()
        self.add(gross="63.00")
        self.add(date="2020-12-20", gross="500")  # last week
        w = self.week()
        self.assertEqual((w["start"], w["end"]), ("2020-12-21", "2020-12-27"))
        c = w["combined"]
        self.assertEqual((c["gross"], c["gas"], c["net"], c["hours"], c["miles"], c["per_hour"], c["per_mile"], c["tax"]),
                         ("166.00", "6.00", "160.00", "8.00", "60.0", "20.75", "2.77", "32.00"))
        self.assertNotIn("by_app", w)
        self.assertEqual((w["target"], w["target_left"], w["percent"]), ("500.00", "334.00", "33"))
        self.assertEqual([s["gross"] for s in w["best_and_worst"]], ["103.00", "63.00"])

    def test_pace_and_recent(self):
        for day in ("2020-12-02", "2020-12-14", "2020-12-15", "2020-12-20", "2020-12-21", "2020-12-22"):
            self.add(date=day)
        w = self.week()  # Wednesday, 206 of 500: more than 2/7
        w["pace"] = {k: w["pace"][k] for k in ("state", "need", "days")}  # test_pace.py has the rest
        self.assertEqual(w["pace"], {"state": "ahead", "need": "294.00", "days": ["2020-12-23", "2020-12-24", "2020-12-25", "2020-12-26", "2020-12-27"]})
        self.assertEqual([s["date"][-2:] for s in w["recent"]], ["22", "21", "20", "15", "14"])

    def test_tax_left_all_time(self):
        def left():
            w = self.week()
            return w["tax_left"], w["tax_overdue"]
        self.assertEqual(left(), ("0.00", False))
        self.add()
        self.assertEqual(left(), ("20.00", False))  # all from this week
        self.add(date="2020-12-02"), self.add(date="2020-12-14")
        self.assertEqual(left(), ("60.00", True))
        self.pay("15"), self.pay("25.00", date="2020-12-15")
        self.assertEqual(left(), ("20.00", False))
        last = self.client.get("/api/charts").json()["tax"][-1]
        self.assertEqual((last["owed"], last["moved"]), ("60.00", "40.00"))
        self.pay("20")
        self.assertEqual(left(), ("0.00", False))
        self.client.delete("/api/shifts/2")
        self.assertEqual(left(), ("-20.00", False))  # more was moved than is owed now

    def test_empty_week(self):
        w = self.week()
        self.assertEqual((w["combined"]["gross"], w["combined"]["per_hour"], w["best_and_worst"]), ("0.00", None, None))


class ChartsTest(WebCase):
    def charts(self):
        return self.client.get("/api/charts").json()

    def test_nothing_logged_yet(self):
        c = self.charts()
        self.assertEqual([d["gross"] for d in c["daily"]], ["0.00"] * 7)
        self.assertEqual([w["gross"] for w in c["weekly"]], ["0.00"] * 8)
        self.assertEqual((c["hourly"], c["tax"], c["target"]), ([], [], "500.00"))

    def test_net_and_gas_stack_to_gross(self):
        self.add(date="2020-12-21"), self.add(gross="1", miles="60"), self.add(gross="77.77", miles="13")
        days = [{k: D(d[k]) for k in ("gross", "net", "gas")} for d in self.charts()["daily"]]
        self.assertEqual(days[0], {"gross": D("103.00"), "net": D("100"), "gas": D("3.00")})
        for d in days:
            self.assertEqual(d["net"] + d["gas"], d["gross"])

    def test_an_empty_week_after_busy_ones(self):
        self.add(date="2020-12-16")
        c = self.charts()
        self.assertEqual({d["gross"] for d in c["daily"]}, {"0.00"})
        self.assertEqual([w["gross"] for w in c["weekly"][-2:]], ["103.00", "0.00"])
        self.assertEqual([t["owed"] for t in c["tax"]], ["20.00", "20.00"])

    def test_ranges(self):
        for day in ("2020-10-31", "2020-11-02", "2020-11-23", "2020-11-24", "2020-12-21", "2020-12-23"):
            self.add(date=day)
        self.add(gross="50")
        c = self.charts()
        self.assertEqual([d["date"][-2:] for d in c["daily"]], ["21", "22", "23", "24", "25", "26", "27"])
        self.assertEqual([d["gross"] for d in c["daily"][:3]], ["103.00", "0.00", "153.00"])
        self.assertEqual(c["daily"][2]["gas"], "6.00")
        self.assertEqual([s["date"] for s in c["hourly"]], ["2020-11-24", "2020-12-21", "2020-12-23", "2020-12-23"])
        self.assertEqual([w["start"] for w in c["weekly"]][::7], ["2020-11-02", "2020-12-21"])
        self.assertEqual([w["gross"] for w in c["weekly"]],
                         ["103.00", "0.00", "0.00", "206.00", "0.00", "0.00", "0.00", "256.00"])

    def test_sunday_night_into_monday_counts_in_the_week_it_started(self):
        self.add(date="2020-12-20", start_time="23:00", end_time="02:00")
        c = self.charts()
        self.assertEqual([w["gross"] for w in c["weekly"][-2:]], ["103.00", "0.00"])
        self.assertEqual({d["gross"] for d in c["daily"]}, {"0.00"})
        self.assertEqual((self.week()["combined"]["count"], len(self.shifts("this")), len(self.shifts("last"))), (0, 0, 1))
        self.add(date="2020-12-27", start_time="23:00", end_time="02:00")  # rejected: in the future
        self.today = date(2020, 12, 27)
        self.add(date="2020-12-27", start_time="23:00", end_time="02:00")
        self.assertEqual((self.week()["combined"]["hours"], self.charts()["daily"][6]["gross"]), ("3.00", "103.00"))

    def test_tax_adds_up_across_weeks(self):
        self.add(date="2020-12-09")
        self.pay("20", date="2020-12-09")
        self.add()
        self.assertEqual(self.charts()["tax"], [{"start": "2020-12-07", "owed": "20.00", "moved": "20.00"},
                                                {"start": "2020-12-14", "owed": "20.00", "moved": "20.00"},
                                                {"start": "2020-12-21", "owed": "40.00", "moved": "20.00"}])


class SharedDataTest(WebCase):
    """The CLI and the web UI are two views of the same data."""
    ANSWERS = ["", "5pm", "9pm", "30", "103.00", "", "fake rain", "y"]

    def test_added_on_the_web_seen_edited_and_deleted_in_the_cli(self):
        self.add()
        out = self.run_cli("list")
        self.assertIn("fake rain", out)
        self.assertIn("doordash, uber", out)
        self.run_cli("edit", "1", answers=["", "", "", "", "53.00", "", "", "y"])
        s = self.shifts()[0]
        self.assertEqual((s["gross"], s["apps_used"]), ("53.00", ["doordash", "uber"]))
        self.run_cli("delete", "1", answers=["y"])
        self.assertEqual(self.shifts(), [])

    def test_added_in_the_cli_seen_edited_and_deleted_on_the_web(self):
        self.run_cli("add", answers=self.ANSWERS)
        self.assertEqual(self.shifts()[0]["notes"], "fake rain")
        self.client.put("/api/shifts/1", json=SHIFT | {"notes": "edited"})
        self.assertIn("edited", self.run_cli("list"))
        self.client.delete("/api/shifts/1")
        self.assertIn("No shifts logged yet", self.run_cli("list"))

    def test_same_row_whichever_way_it_is_added(self):
        self.client.put("/api/settings", json=SETTINGS | {"mpg": "28", "gas_price": "3.199"})
        self.add(apps_used=[])
        self.run_cli("add", answers=self.ANSWERS)
        web, typed = (s | {"id": 0} for s in self.shifts())
        self.assertEqual(web, typed)

    def test_week_figures_match(self):
        self.add(miles="42.5", gross="96.75", end_time="21:15")
        self.add(miles="18", gross="41")
        c, out = self.week()["combined"], self.run_cli("week")
        self.assertIn([str(c["count"]), "$" + c["gross"], "$" + c["gas"], "$" + c["net"], c["hours"], c["miles"],
                       "$" + c["per_hour"], "$" + c["per_mile"]], [line.split() for line in out.splitlines()])
        self.assertIn(f"${c['tax']} owed for this week", out)

    def test_payments_are_shared_both_ways(self):
        self.add()
        self.pay("5", note="from the web")
        self.assertIn("$15.00 still to move", self.run_cli("week"))
        self.assertIn("from the web", self.run_cli("tax"))
        self.run_cli("tax", "--moved")
        self.assertEqual(self.week()["tax_left"], "0.00")
        self.run_cli("tax", "--undo", "1")
        self.assertEqual(self.week()["tax_left"], "5.00")

    def test_push_week_is_shared(self):
        self.assertTrue(self.client.put("/api/push-week", json={"on": True}).json()["push_week"])
        self.assertIn("of $750.00", self.run_cli("week"))
        self.assertEqual((self.week()["target"], self.week()["push_week"]), ("750.00", True))
        self.client.put("/api/push-week", json={"on": False})
        self.assertIn("of $500.00", self.run_cli("week"))


class SettingsTest(WebCase):
    def test_bad_values_change_nothing(self):
        path = config_file(self.root)
        path.write_text('{"weekly_target": 500}')
        for field, bad in (("weekly_target", "0"), ("weekly_target", ""), ("push_target", "-5"), ("mpg", "0"),
                           ("gas_price", "nan"), ("gas_price", "3.12345")):
            with self.subTest(field=field, bad=bad):
                res = self.client.put("/api/settings", json=SETTINGS | {field: bad})
                self.assertEqual((res.status_code, res.json()["field"]), (400, field))
        self.assertEqual(path.read_text(), '{"weekly_target": 500}')

    def test_v1_file_push_week_and_other_keys(self):
        path = config_file(self.root)
        path.write_text('{"note": "keep", "gas_cost_per_mile": 0.15, "push_week": true}')
        self.client.put("/api/settings", json=SETTINGS | {"weekly_target": "1,800"})
        self.assertEqual(json.loads(path.read_text()), {"note": "keep", "push_week": True, "weekly_target": 1800,
                                                        "push_target": 750, "mpg": 30, "gas_price": 3,
                                                        "gas_auto": False, "eia_key": "", "gas_region": ""})

    def test_a_broken_file_is_left_alone(self):
        path = config_file(self.root)
        path.write_text("{")
        self.assertEqual(self.client.put("/api/settings", json=SETTINGS).status_code, 500)
        self.assertEqual(self.client.put("/api/push-week", json={"on": True}).status_code, 500)
        self.assertEqual(path.read_text(), "{")


class AccessTest(WebCase):
    def call(self, method, path, drop=(), **headers):
        sent = {k: v for k, v in VIA.items() if k not in drop} | {k.replace("_", "-"): v for k, v in headers.items()}
        return self.client.request(method, path, headers=sent, json=SHIFT if method == "POST" else None)

    def test_your_phone_can_read_and_add(self):
        self.assertEqual(self.call("GET", "/").status_code, 200)
        self.assertEqual(self.call("POST", "/api/shifts", Origin=f"https://{HOST}:8443").status_code, 201)
        self.assertEqual(len(self.call("GET", "/api/shifts").json()["shifts"]), 1)

    def test_anyone_else_is_refused_even_for_reading(self):
        for case, res in {
            "someone else": self.call("GET", "/api/week", Tailscale_User_Login="other@example.com"),
            "no login": self.call("GET", "/api/week", drop=("Tailscale-User-Login",)),
            "public Funnel": self.call("GET", "/api/week", Tailscale_Funnel_Request="?1"),
            "local address through a proxy": self.call("GET", "/api/week", Host="127.0.0.1:8020"),
            "bare address": self.client.get("/", headers={"Host": HOST}),
        }.items():
            with self.subTest(case):
                self.assertEqual(res.status_code, 403)
                self.assertNotIn("example.com", res.text)
        two = [*VIA.items(), ("Tailscale-User-Login", "other@example.com")]
        self.assertEqual(self.client.get("/api/week", headers=two).status_code, 403)
        for host in ("evil.example", "other.example.ts.net"):
            self.assertEqual(self.client.get("/", headers={"Host": host}).status_code, 400)

    def test_other_sites_cannot_change_anything(self):
        for bad in ("https://evil.example", "null", f"https://{HOST}", f"http://{HOST}:8443", "http://127.0.0.1:8020"):
            self.assertEqual(self.call("POST", "/api/shifts", Origin=bad).status_code, 403, bad)
        # Another app on this Mac is another site too.
        for bad in ("https://evil.example", "null", "http://127.0.0.1:8010", f"https://{HOST}:8443"):
            self.assertEqual(self.client.post("/api/shifts", json=SHIFT, headers={"Origin": bad}).status_code, 403, bad)
        for site in ("cross-site", "same-site"):
            self.assertEqual(self.client.post("/api/shifts", json=SHIFT, headers={"Sec-Fetch-Site": site}).status_code, 403)
        self.assertEqual(self.shifts(), [])
        self.assertEqual(self.client.post("/api/shifts", json=SHIFT, headers={
            "Origin": "http://127.0.0.1:8020", "Sec-Fetch-Site": "same-origin"}).status_code, 201)

    def test_every_route_that_changes_something_is_listed_for_the_phone(self):
        found = {(m, re.sub(r"\{\w+\}", "1", r.path)) for r in self.app.routes
                 for m in (getattr(r, "methods", None) or set()) - set(SAFE_METHODS)}
        self.assertEqual(len(found), len(PHONE_CHANGES))
        for method, path in found:
            self.assertTrue(any(method == m and p.fullmatch(path) for m, p in PHONE_CHANGES), path)
        with mock.patch("gigledger.access.PHONE_CHANGES", []):
            self.assertEqual(self.call("POST", "/api/shifts").status_code, 403)

    def test_phone_is_refused_until_set_up(self):
        with TestClient(create_app(self.root), base_url="http://127.0.0.1:8020") as c:
            self.assertEqual(c.get("/", headers=VIA).status_code, 400)
            self.assertEqual(c.get("/", headers=VIA | {"Host": "127.0.0.1"}).status_code, 403)

    def test_headers(self):
        api, html = self.client.get("/api/week").headers, self.client.get("/").headers
        self.assertEqual((api["cache-control"], html["cache-control"]), ("no-store", "no-cache"))
        self.assertIn("script-src 'self';", html["content-security-policy"])
        self.assertEqual((html["x-frame-options"], html["x-content-type-options"]), ("DENY", "nosniff"))

    def test_server_listens_on_this_mac_only(self):
        with mock.patch("uvicorn.run") as run, mock.patch("os.umask"), mock.patch("gigledger.web.ROOT", self.root), \
                mock.patch("gigledger.service.answers", return_value=False), \
                mock.patch("gigledger.fuel.keep_fresh"), \
                contextlib.redirect_stdout(io.StringIO()):
            from gigledger.web import main
            main(["--no-browser"])
        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")
        self.assertFalse(run.call_args.kwargs["proxy_headers"])

    def test_a_second_copy_is_not_started(self):
        out = io.StringIO()
        with mock.patch("uvicorn.run") as run, mock.patch("os.umask"), mock.patch("gigledger.web.ROOT", self.root), \
                mock.patch("gigledger.service.answers", return_value=True), contextlib.redirect_stdout(out):
            from gigledger.web import main
            main(["--no-browser"])
        run.assert_not_called()
        self.assertIn("already running", out.getvalue())


class PhoneSetupTest(unittest.TestCase):
    STATUS = {"BackendState": "Running", "CertDomains": [HOST], "Self": {"DNSName": f"{HOST}.", "UserID": 7},
              "User": {"7": {"LoginName": "me@example.com"}}}
    OTHER_APP = {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8010"}}}}}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls, self.serving = [], self.OTHER_APP
        self.installed = False
        # Never touch the real background service.
        for patch in (mock.patch.object(phone, "run", side_effect=self.fake_run),
                      mock.patch("gigledger.service.installed", side_effect=lambda: self.installed),
                      mock.patch("gigledger.service.restart", return_value=True)):
            self.restart = patch.start()
            self.addCleanup(patch.stop)

    def fake_run(self, *args):
        self.calls.append(args)
        return json.dumps(self.STATUS if args[0] == "status" else self.serving)

    def main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            phone.main(list(argv), root=self.root)
        return out.getvalue()

    def test_set_up_then_off(self):
        out = self.main()
        self.assertIn(f"https://{HOST}:8443/", out)
        self.assertNotIn("me@example.com", out)
        self.assertEqual(self.calls[-1], ("serve", "--bg", "--https=8443", "http://127.0.0.1:8020"))
        self.assertEqual(phone.load_phone(self.root), ME)
        self.assertEqual(phone.phone_file(self.root).stat().st_mode & 0o777, 0o600)
        self.main("--off")
        self.assertIsNone(phone.load_phone(self.root))
        self.assertEqual(self.calls[-1], ("serve", "--https=8443", "off"))

    def test_the_background_service_picks_up_changes(self):
        self.main()
        self.restart.assert_not_called()
        self.installed = True
        self.assertNotIn("Start GigLedger", self.main())
        self.main("--off")
        self.assertEqual(self.restart.call_count, 2)

    def test_public_sharing_or_a_taken_port_stops_setup(self):
        for serving, words in ((self.OTHER_APP | {"AllowFunnel": {f"{HOST}:443": True}}, "Funnel"),
                               ({"TCP": {"8443": {"HTTPS": True}}}, "8443")):
            self.serving = serving
            with self.subTest(words), self.assertRaises(SystemExit) as ctx:
                self.main()
            self.assertIn(words, str(ctx.exception))
            self.assertIsNone(phone.load_phone(self.root))

    def test_damaged_settings_are_refused(self):
        self.main()
        for bad in ("{", "[]", '{"host": "evil.example", "login": "x"}', json.dumps({"host": HOST, "login": ""})):
            phone.phone_file(self.root).write_text(bad)
            with self.subTest(bad), self.assertRaises(phone.SetupProblem):
                phone.load_phone(self.root)
