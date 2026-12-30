"""EIA prices and nearby stations. Everything is fake and nothing goes online:
urlopen is always replaced, and fails the test if a fetch wasn't expected."""
import io
import json
import sqlite3
import urllib.error
import urllib.parse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gigledger import config, db, fuel, stations
from gigledger.paths import config_file
from gigledger.web import create_app
from tests.test_web import ME, SETTINGS, SHIFT, WebCase

FIXTURES = Path(__file__).parent / "fixtures"
REGION = "R20"
KEY = "FAKEfake0123456789FAKEfake0123456789abcd"
EIA = json.loads((FIXTURES / "eia.json").read_text())
OSM = json.loads((FIXTURES / "overpass.json").read_text())


class GasCase(WebCase):
    def setUp(self):
        super().setUp()
        self.time = datetime(2020, 12, 23, 12, tzinfo=timezone.utc)
        self.answer = AssertionError("nothing should be fetched here")
        self.requests = []
        patch = mock.patch("urllib.request.urlopen", side_effect=self.urlopen)
        patch.start()
        self.addCleanup(patch.stop)
        self.app = create_app(self.root, ME, today=lambda: self.today, now=lambda: self.time)
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8020")
        self.addCleanup(self.client.close)

    def urlopen(self, request, timeout):
        self.requests.append(request)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return io.BytesIO(self.answer if isinstance(self.answer, bytes) else json.dumps(self.answer).encode())

    def http_error(self, code):
        return urllib.error.HTTPError(f"https://example.invalid/?api_key={KEY}", code, "no", {}, io.BytesIO(b"{}"))

    def eia(self, value, week="2020-12-28"):
        return {"response": {"data": [{"period": week, "series": fuel.series(REGION), "value": value}]}}

    def auto(self, on=True, key="", region=""):
        return self.client.put("/api/gas-auto", json={"on": on, "eia_key": key, "gas_region": region})

    def turn_on(self):
        self.answer = EIA
        res = self.auto(key=KEY, region=REGION)
        self.assertEqual(res.status_code, 200)
        return res.json()

    def refresh(self):
        fuel.refresh(self.root, lambda: self.time)

    def settings(self):
        return self.client.get("/api/settings").json()

    def new_price(self, **changes):
        return self.add(**changes).json()["shift"]["gas_price"]


class EiaParsingTest(GasCase):
    def test_newest_week_with_a_price_in_our_series(self):
        price, week = fuel.parse(EIA, REGION)
        self.assertEqual((price, week.isoformat()), (D("3.183"), "2020-12-21"))

    def test_the_request(self):
        self.turn_on()
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.requests[0]).query)
        self.assertEqual((query["api_key"], query["facets[series][]"], query["frequency"]), ([KEY], ["EMM_EPMR_PTE_R20_DPG"], ["weekly"]))

    def test_unusable_answers(self):
        for raw in ({}, [], None, {"response": {"data": []}}, {"response": {"data": [None]}}, self.eia(None),
                    self.eia("n/a"), self.eia("NaN"), self.eia("0"), self.eia("318.3"), self.eia("3.18", "soon")):
            with self.subTest(raw), self.assertRaises(fuel.FetchError):
                fuel.parse(raw, REGION)


class AutoPriceTest(GasCase):
    def test_settings_show_price_region_week_and_time(self):
        s = self.turn_on()
        self.assertEqual(s["eia"], {"price": "3.183", "region": "Midwest", "week": "2020-12-21",
                                    "fetched_at": "2020-12-23T12:00:00+00:00", "error": None, "stale": False})
        self.assertEqual((s["gas_auto"], s["has_eia_key"], s["gas_price"], s["new_shift_price"]), (True, True, "3.00", "3.183"))

    def test_the_key_is_kept_private(self):
        self.assertNotIn(KEY, json.dumps(self.turn_on()))
        for path in ("/api/settings", "/api/week", "/api/form"):
            self.assertNotIn(KEY, self.client.get(path).text)
        self.assertNotIn(KEY, repr(config.load(config_file(self.root))))
        self.answer = self.http_error(403)
        self.assertNotIn(KEY, self.auto(key=KEY[::-1]).text)
        self.assertNotIn(KEY, fuel.cache_file(self.root).read_text())
        self.assertEqual(config_file(self.root).stat().st_mode & 0o777, 0o600)

    def test_a_key_is_needed_and_then_kept(self):
        for key in ("", "two words", "x"):
            res = self.auto(key=key)
            self.assertEqual((res.status_code, res.json()["field"]), (400, "eia_key"))
        self.assertFalse(self.settings()["gas_auto"])
        self.turn_on()
        self.auto(on=False)
        self.client.put("/api/settings", json=SETTINGS)
        self.client.put("/api/push-week", json={"on": True})
        self.assertEqual(config.load(config_file(self.root)).eia_key, KEY)
        self.assertTrue(self.auto().json()["gas_auto"])

    def test_a_region_must_be_chosen(self):
        s = self.settings()
        self.assertEqual((s["gas_region"], s["eia"]["region"]), ("", None))
        for region in ("", "nowhere"):
            res = self.auto(key=KEY, region=region)
            self.assertEqual((res.status_code, res.json()["field"]), (400, "gas_region"))
        self.assertEqual((self.settings()["gas_auto"], self.requests), (False, []))

    def test_changing_region_gets_its_own_price(self):
        self.turn_on()
        self.answer = {"response": {"data": [{"period": "2020-12-21", "series": fuel.series("R50"), "value": "4.321"}]}}
        s = self.auto(region="R50").json()
        self.assertEqual((s["eia"]["price"], s["eia"]["region"], s["gas_region"]), ("4.321", "West Coast", "R50"))
        self.answer = urllib.error.URLError("offline")
        s = self.auto(region="R30").json()  # never another region's price
        self.assertEqual((s["eia"]["price"], s["new_shift_price"]), (None, "3.00"))

    def test_settings_from_before_regions_keep_their_last_price(self):
        self.turn_on()
        for path in (config_file(self.root), fuel.cache_file(self.root)):
            raw = json.loads(path.read_text())
            raw.pop("gas_region", None), raw.pop("region", None)
            path.write_text(json.dumps(raw))
        self.time += timedelta(days=9)
        self.refresh()
        s = self.settings()
        self.assertEqual((self.new_price(), s["eia"]["price"], len(self.requests)), ("3.183", "3.183", 1))
        self.assertIn("Choose your region", s["eia"]["error"])

    def test_refreshed_at_most_daily(self):
        self.turn_on()
        for hours in (1, 22.9):
            self.time += timedelta(hours=hours)
            self.refresh(), self.auto(), self.settings()
        self.assertEqual(len(self.requests), 1)
        self.time += timedelta(hours=0.2)
        self.answer = self.eia("3.301")
        self.refresh()
        self.assertEqual((len(self.requests), self.settings()["eia"]["price"]), (2, "3.301"))

    def test_nothing_is_fetched_when_off(self):
        self.refresh()
        self.turn_on()
        self.auto(on=False)
        self.time += timedelta(days=9)
        self.refresh()
        self.assertEqual(len(self.requests), 1)

    def test_failures_keep_the_last_price_and_say_it_is_stale(self):
        self.turn_on()
        for answer, words in ((self.http_error(403), "key"), (self.http_error(429), "too many"), (self.http_error(500), "500"),
                              (urllib.error.URLError("no route"), "reach"), (TimeoutError(), "reach"),
                              (b"<html>", "readable"), ({"response": {}}, "price")):
            with self.subTest(words):
                self.time += timedelta(days=1)
                self.answer = answer
                self.refresh()
                eia = self.settings()["eia"]
                self.assertEqual((eia["price"], eia["stale"], eia["fetched_at"]), ("3.183", True, "2020-12-23T12:00:00+00:00"))
                self.assertIn(words, eia["error"])
                self.assertEqual(self.new_price(), "3.183")
        tries = len(self.requests)
        self.time += timedelta(minutes=59)
        self.refresh()
        self.assertEqual(len(self.requests), tries)  # not again within the hour
        self.time += timedelta(minutes=1)
        self.answer = EIA
        self.refresh()
        self.assertEqual((self.settings()["eia"]["stale"], self.settings()["eia"]["error"]), (False, None))

    def test_stale_when_nothing_has_refreshed_it(self):
        self.turn_on()
        self.time += timedelta(hours=24.5)
        self.assertFalse(self.settings()["eia"]["stale"])
        self.time += timedelta(hours=1)
        self.assertTrue(self.settings()["eia"]["stale"])

    def test_first_fetch_fails_so_the_manual_price_is_used(self):
        self.answer = urllib.error.URLError("offline")
        s = self.auto(key=KEY, region=REGION).json()
        self.assertEqual((s["gas_auto"], s["eia"]["price"], s["new_shift_price"]), (True, None, "3.00"))
        self.assertTrue(s["eia"]["error"])
        self.assertEqual(self.new_price(), "3.00")
        self.assertIsNone(self.week()["gas_auto"])

    def test_adding_a_shift_never_goes_online(self):
        self.turn_on()
        self.time += timedelta(days=30)
        self.answer = AssertionError("adding a shift must not fetch")
        self.assertEqual(self.add().status_code, 201)
        self.assertEqual(self.client.post("/api/preview", json=SHIFT).status_code, 200)
        self.run_cli("add", answers=["", "5pm", "9pm", "30", "103.00", "", "", "y"])
        self.assertEqual([s["gas_price"] for s in self.shifts()], ["3.183", "3.183"])
        self.assertEqual(len(self.requests), 1)

    def test_a_damaged_cache_counts_as_none(self):
        self.turn_on()
        good = json.loads(fuel.cache_file(self.root).read_text())
        for bad in ("{", "[]", "null", "{}", json.dumps(good | {"price": "lots"}), json.dumps(good | {"price": "-1"}),
                    json.dumps(good | {"fetched_at": None}), json.dumps(good | {"tried_at": "2020-12-23T12:00:00"})):
            fuel.cache_file(self.root).write_text(bad)
            with self.subTest(bad):
                self.assertEqual(self.new_price(), "3.00")
                self.assertEqual(self.client.get("/api/settings").status_code, 200)


class LockingTest(GasCase):
    def test_each_shift_keeps_the_price_it_was_logged_with(self):
        self.add()                                   # manual
        self.turn_on()
        self.add()                                   # EIA
        self.time += timedelta(days=7)
        self.answer = self.eia("4.10")
        self.refresh()
        self.add()                                   # EIA, a week later
        self.auto(on=False)
        self.add()                                   # manual again
        shifts = [self.client.get(f"/api/shifts/{n}").json()["shift"] for n in (1, 2, 3, 4)]
        self.assertEqual([(s["gas_price"], s["gas"]) for s in shifts],
                         [("3.00", "3.00"), ("3.183", "3.18"), ("4.10", "4.10"), ("3.00", "3.00")])

    def test_editing_keeps_the_price(self):
        self.add()
        self.turn_on()
        changed = SHIFT | {"gross": "53.00"}
        self.assertEqual(self.client.post("/api/preview?shift_id=1", json=changed).json()["shift"]["gas_price"], "3.00")
        self.assertEqual(self.client.put("/api/shifts/1", json=changed).json()["shift"]["gas_price"], "3.00")
        self.run_cli("edit", "1", answers=["", "", "", "", "60", "", "", "y"])
        self.assertEqual((self.shifts()[0]["gross"], self.shifts()[0]["gas_price"]), ("60.00", "3.00"))

    def test_the_manual_price_is_never_overwritten(self):
        self.turn_on()
        self.client.put("/api/push-week", json={"on": True})
        self.assertEqual(config.load(config_file(self.root)).gas_price, D("3.00"))

    def test_the_dashboard_names_eia_only_for_shifts_that_used_it(self):
        self.assertIsNone(self.week()["gas_auto"])
        self.turn_on()
        self.add()
        self.assertEqual(self.week()["gas_auto"], {"price": "3.18", "whole_week": True})
        self.auto(on=False)
        self.add()
        self.auto()
        self.assertEqual(self.week()["gas_auto"], {"price": "3.18", "whole_week": False})


class StationParsingTest(GasCase):
    def test_nodes_buildings_names_and_private_ones(self):
        found = {s.id: s for s in stations.parse(OSM)}
        self.assertEqual(set(found), {"way/202", "node/101", "node/103"})  # not the fleet depot
        self.assertEqual((found["way/202"].lat, found["way/202"].name, found["way/202"].brand), (40.02, "Fakeco Express", "Fakeco"))
        self.assertEqual((found["node/101"].name, found["node/101"].address), ("Testgas", "12 Sample & Main St, Sampleville"))
        self.assertEqual((found["node/103"].name, found["node/103"].brand), ("Gas station", None))

    def test_unusable_answers(self):
        for raw in ({}, [], None, OSM | {"remark": "runtime error: Query timed out"}, {"elements": [{"type": "way", "id": 1, "tags": {"amenity": "fuel"}}]}):
            with self.subTest(str(raw)[:40]), self.assertRaises(fuel.FetchError):
                stations.parse(raw)

    def test_distance(self):
        self.assertAlmostEqual(stations.miles_between(40, -30, 41, -30), 69.09, places=1)
        self.assertAlmostEqual(stations.miles_between(48.8566, 2.3522, 51.5074, -0.1278), 213.5, delta=0.5)  # Paris to London
        self.assertEqual(stations.miles_between(40, -30, 40, -30), 0)

    def test_nearest_first(self):
        near = stations.by_distance(stations.parse(OSM), 40.0, -30.0)
        self.assertEqual([s.id for _, s in near], ["node/101", "way/202", "node/103"])
        self.assertEqual([s.id for _, s in stations.by_distance(stations.parse(OSM), 39.98, -29.9712)][0], "node/103")

    def test_links_are_safe_to_click(self):
        by_id = {s.id: stations.links(s) for s in stations.parse(OSM)}
        def query(url):
            return urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(query(by_id["node/101"]["google"]), {"api": ["1"], "query": ["Testgas, 12 Sample & Main St, Sampleville"]})
        self.assertIn("40.02000,-30.00000", query(by_id["way/202"]["google"])["query"][0])
        self.assertEqual(query(by_id["way/202"]["gasbuddy"])["lat"], ["40.02000"])
        for links in by_id.values():
            self.assertTrue(links["google"].startswith("https://www.google.com/maps/"))
            self.assertTrue(links["gasbuddy"].startswith("https://www.gasbuddy.com/"))


class StationsTest(GasCase):
    HOME = {"home_lat": "40", "home_lng": "-30"}  # in the middle of the ocean

    def setUp(self):
        super().setUp()
        self.client.put("/api/home", json=self.HOME)

    def test_nothing_is_looked_up_until_home_is_set(self):
        config_file(self.root).unlink()
        s = self.settings()
        self.assertEqual((s["home_lat"], s["home_lng"]), ("", ""))
        shown = self.near()  # fails if it fetches
        self.assertEqual((shown["home_set"], shown["stations"], shown["error"]), (False, None, None))
        self.assertEqual(self.log().status_code, 404)
        self.client.put("/api/settings", json=SETTINGS)
        self.assertIsNone(config.load(config_file(self.root)).home)
        self.assertEqual(self.requests, [])

    def near(self):
        res = self.client.get("/api/stations")
        self.assertEqual(res.status_code, 200)
        return res.json()

    def test_listed_by_distance_and_kept_for_a_day(self):
        self.answer = OSM
        first = self.near()
        self.assertEqual([(s["id"], s["miles"]) for s in first["stations"]], [("node/101", "0.1"), ("way/202", "1.4"), ("node/103", "2.1")])
        self.time += timedelta(hours=23)
        self.assertEqual((self.near(), len(self.requests)), (first, 1))
        self.time += timedelta(hours=1)
        self.near()
        self.assertEqual(len(self.requests), 2)

    def test_a_busy_server_leaves_the_saved_list_and_a_note(self):
        self.answer = OSM
        first = self.near()
        for answer in (self.http_error(429), self.http_error(504), TimeoutError(), OSM | {"remark": "timed out"}, b"<html>"):
            self.time += timedelta(days=1)
            self.answer = answer
            shown = self.near()
            self.assertEqual((shown["stations"], shown["fetched_at"]), (first["stations"], first["fetched_at"]))
            self.assertTrue(shown["error"])
        tries = len(self.requests)
        self.near()
        self.assertEqual(len(self.requests), tries)  # reloading doesn't ask again at once
        self.time += timedelta(minutes=5)
        self.answer = OSM
        self.assertIsNone(self.near()["error"])

    def test_the_area_average_is_shown_when_auto_is_on(self):
        self.answer = OSM
        self.assertIsNone(self.near()["average"])
        self.turn_on()
        self.assertEqual(self.near()["average"], {"price": "3.18", "week": "2020-12-21"})
        self.auto(on=False)
        self.assertIsNone(self.near()["average"])

    def test_nothing_saved_and_no_answer(self):
        self.answer = self.http_error(429)
        shown = self.near()
        self.assertEqual((shown["stations"], shown["error"]), (None, "OpenStreetMap's server is busy."))

    def test_moving_home_gets_a_new_list(self):
        self.answer = OSM
        self.near()
        for field, bad in (("home_lat", "91"), ("home_lng", "-181"), ("home_lat", ""), ("home_lng", "nan")):
            res = self.client.put("/api/home", json={"home_lat": "40", "home_lng": "-30"} | {field: bad})
            self.assertEqual((res.status_code, res.json()["field"]), (400, field))
        s = self.client.put("/api/home", json={"home_lat": "39.98", "home_lng": "-29.97121"}).json()
        self.assertEqual((s["home_lat"], s["home_lng"]), ("39.98", "-29.9712"))
        self.assertEqual(self.near()["stations"][0]["id"], "node/103")
        self.assertIn("39.98,-29.9712)", urllib.parse.parse_qs(self.requests[1].data.decode())["data"][0])

    def log(self, station="node/101", price="3.199"):
        return self.client.post("/api/station-prices", json={"station": station, "price": price})

    def test_logging_a_price(self):
        self.answer = OSM
        self.assertEqual([s["last_seen"] for s in self.near()["stations"]], [None] * 3)
        self.assertEqual(self.log(price="3.259").status_code, 201)
        self.today += timedelta(days=2)
        self.log()
        self.assertEqual([s["last_seen"] for s in self.near()["stations"]], [{"price": "3.199", "date": "2020-12-25"}, None, None])
        with closing(sqlite3.connect(self.root / "data" / "gigledger.db")) as conn:
            self.assertEqual(conn.execute("SELECT name, date, price FROM station_prices").fetchall(),
                             [("Testgas", "2020-12-23", 3.259), ("Testgas", "2020-12-25", 3.199)])
            # Unchanged, so the version before this feature can still open it.
            self.assertEqual((conn.execute("PRAGMA user_version").fetchone()[0], db.VERSION), (4, 4))
        self.assertEqual(self.new_price(), "3.00")  # never used for shifts

    def test_bad_prices_and_stations(self):
        self.answer = OSM
        for price in ("", "0", "-3", "319.9", "cheap"):
            self.assertEqual(self.log(price=price).json()["field"], "price")
        self.assertEqual(self.log(station="node/999").status_code, 404)
        self.assertEqual(self.log(station="../x").status_code, 422)
        self.assertEqual([s["last_seen"] for s in self.near()["stations"]], [None] * 3)
