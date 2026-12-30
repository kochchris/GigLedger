"""Payments, the quarter and year view, IRS rates and the export. All data is fake."""
import csv
import io
import unittest
from datetime import date
from decimal import Decimal as D

from gigledger import tax
from gigledger.rates import irs_rate
from gigledger.shifts import Shift
from tests.test_web import WebCase


def shift(day, miles="10", gross="100", tolls="0", **more):
    return Shift(date.fromisoformat(day), more.get("start", "17:00"), more.get("end", "21:00"), D(miles), D(gross),
                 D("30"), D("3.00"), tolls=D(tolls))


class RateTest(unittest.TestCase):
    def test_by_date(self):
        for day, cents in (("2025-12-31", None), ("2026-01-01", "72.5"), ("2026-06-30", "72.5"), ("2026-07-01", "76"),
                           ("2026-12-31", "76"), ("2027-01-01", "76"), ("2028-05-05", "76")):
            with self.subTest(day):
                self.assertEqual(irs_rate(date.fromisoformat(day)), cents and D(cents))
        self.assertEqual([irs_rate(date(2026, 12, 31), D("80")), irs_rate(date(2027, 1, 1), D("80"))], [76, 80])


class PeriodTest(unittest.TestCase):
    def period(self, shifts, start="2026-01-01", end="2026-12-31", payments=(), rate=None):
        return tax.period(shifts, list(payments), date.fromisoformat(start), date.fromisoformat(end), rate)

    def test_deduction_splits_at_the_rate_change(self):
        # The last one runs past midnight into July, but started in June.
        p = self.period([shift("2026-06-29", "100"), shift("2026-06-30", "10", start="22:00", end="02:00"), shift("2026-07-01", "50.5")])
        self.assertEqual(p.miles_at, ((D("72.5"), D(110)), (D(76), D("50.5"))))
        self.assertEqual(p.deduction, D("118.13"))  # 79.75 + 38.38
        self.assertEqual(p.taxable, D("181.87"))

    def test_tolls_come_off_taxable_but_not_the_set_aside(self):
        plain, tolled = (self.period([shift("2026-08-03", "100", "200", tolls)]) for tolls in ("0", "12.35"))
        self.assertEqual((plain.taxable, tolled.taxable), (D("124.00"), D("111.65")))
        self.assertEqual((plain.owed, tolled.owed), (D("38.00"), D("38.00")))  # 20% of 200 - 10 gas

    def test_taxable_is_never_negative(self):
        self.assertEqual(self.period([shift("2026-08-03", "500", "20")]).taxable, 0)

    def test_only_the_period_counts(self):
        shifts = [shift(d) for d in ("2026-09-30", "2026-10-01", "2026-12-31", "2027-01-01")]
        paid = [tax.Payment(date.fromisoformat(d), D(a)) for d, a in (("2026-09-30", "1"), ("2026-10-01", "2"), ("2026-12-31", "4"), ("2027-01-01", "8"))]
        p = self.period(shifts, "2026-10-01", "2026-12-31", paid)
        self.assertEqual((p.totals.count, p.moved), (2, 6))

    def test_miles_before_the_table_and_an_unknown_2027_rate_are_flagged(self):
        p = self.period([shift("2025-12-30", "40"), shift("2026-01-02", "10")], "2025-01-01")
        self.assertEqual((p.unrated_miles, p.deduction, p.provisional), (40, D("7.25"), False))
        new = [shift("2027-01-04", "100")]
        for rate, deduction, provisional in ((None, "76.00", True), (D("74.5"), "74.50", False)):
            p = self.period(new, "2027-01-01", "2027-12-31", rate=rate)
            self.assertEqual((p.deduction, p.provisional), (D(deduction), provisional))

    def test_quarters_and_years(self):
        labels = {d: [(l, p.start.isoformat(), p.end.isoformat()) for l, p in tax.periods([], [], y, date.fromisoformat(d))]
                  for d, y in (("2026-12-31", 2026), ("2027-01-01", 2027), ("2027-01-02", 2026))}
        self.assertEqual(labels, {
            "2026-12-31": [("Q4 2026 to date", "2026-10-01", "2026-12-31"), ("2026 to date", "2026-01-01", "2026-12-31")],
            "2027-01-01": [("Q1 2027 to date", "2027-01-01", "2027-01-01"), ("2027 to date", "2027-01-01", "2027-01-01")],
            "2027-01-02": [("All of 2026", "2026-01-01", "2026-12-31")]})
        self.assertEqual([tax.quarter_start(date(2026, m, 15)).month for m in range(1, 13)], [1] * 3 + [4] * 3 + [7] * 3 + [10] * 3)


class NovemberCase(WebCase):
    def setUp(self):
        super().setUp()
        self.today = date(2026, 11, 18)

    def add(self, **changes):
        return super().add(**{"date": "2026-11-18"} | changes)


class PaymentsTest(NovemberCase):
    def left(self):
        return self.client.get("/api/tax").json()["left"]

    def test_partial_payments_add_up(self):
        self.add(), self.add(date="2026-11-10")  # 40 owed
        for amount, left in (("0.10", "39.90"), ("0.20", "39.70"), ("$19.70", "20.00"), ("20", "0.00"), ("5", "-5.00")):
            self.assertEqual(self.pay(amount).json()["left"], left)
        self.assertEqual(self.left(), "-5.00")
        self.assertEqual(self.client.delete("/api/tax-payments/5").json()["left"], "0.00")
        self.assertEqual(self.client.delete("/api/tax-payments/5").status_code, 404)

    def test_dates_and_notes(self):
        self.pay("5"), self.pay("6", date="2026-10-30", note=" to  savings ")
        self.pay("7", date="2025-03-03")
        t = self.client.get("/api/tax").json()
        self.assertEqual([(p["date"], p["amount"], p["note"]) for p in t["payments"]], [("2026-11-18", "5.00", ""), ("2026-10-30", "6.00", "to savings")])
        self.assertEqual(t["years"], [2026, 2025])
        self.assertEqual([p["amount"] for p in self.client.get("/api/tax?year=2025").json()["payments"]], ["7.00"])

    def test_bad_payments_are_refused(self):
        for bad in ({"amount": "0"}, {"amount": ""}, {"amount": "-5"}, {"amount": "1.234"}, {"amount": "5", "date": "2026-11-19"}):
            with self.subTest(bad):
                res = self.client.post("/api/tax-payments", json=bad)
                self.assertEqual((res.status_code, res.json()["field"]), (400, "date" if "date" in bad else "amount"))
        self.assertEqual(self.client.get("/api/tax").json()["payments"], [])

    def test_the_view(self):
        self.add(date="2026-06-30", miles="100"), self.add(date="2026-07-01", miles="100"), self.add(miles="100", tolls="3.50")
        quarter, year = self.client.get("/api/tax").json()["periods"]
        self.assertEqual({k: year[k] for k in ("label", "gross", "miles", "hours", "deduction", "tolls", "taxable")},
                         {"label": "2026 to date", "gross": "309.00", "miles": "300.0", "hours": "12.00", "deduction": "224.50",
                          "tolls": "3.50", "taxable": "81.00"})
        self.assertEqual(year["rates"], [{"cents": "72.5", "miles": "100.0"}, {"cents": "76", "miles": "200.0"}])
        self.assertEqual((quarter["label"], quarter["deduction"], quarter["taxable"]), ("Q4 2026 to date", "76.00", "23.50"))
        for bad in ("2027", "1999", "soon"):
            self.assertEqual(self.client.get(f"/api/tax?year={bad}").status_code, 400)

    def test_the_2027_rate(self):
        def put(text):
            return self.client.put("/api/irs-rate", json={"irs_rate_2027": text})
        self.assertEqual(self.client.get("/api/settings").json()["irs_rate_2027"], "")
        for bad in ("0.76", "x", "500", "76.55"):
            self.assertEqual(put(bad).json()["field"], "irs_rate_2027", bad)
        self.today = date(2027, 1, 5)
        self.add(date="2027-01-04", miles="100")
        self.assertTrue(self.client.get("/api/tax").json()["periods"][0]["provisional"])
        self.assertEqual(put("77.5").json()["irs_rate_2027"], "77.5")
        self.assertEqual(self.client.get("/api/tax").json()["periods"][0]["deduction"], "77.50")
        self.assertIn("100.0 mi x 77.5c", self.run_cli("tax"))
        self.assertEqual(put("").json()["irs_rate_2027"], "")

    def test_cli(self):
        self.add(), self.add(date="2026-11-10", tolls="2")
        self.assertIn("Recorded $12.50 moved on 2026-11-15 as payment #1", self.run_cli("tax", "--moved", "12.50", "--date", "2026-11-15", "--note", "half"))
        out = self.run_cli("tax")
        self.assertIn("$27.50 still to move, all time", out)
        self.assertIn("Tolls/parking $2.00", out)
        self.assertIn("half", out)
        self.assertIn("rule of thumb, not tax advice", out)
        self.assertIn("Nothing left to move", self.run_cli("tax", "--moved"))
        self.assertIn("Nothing left to move", self.run_cli("tax", "--moved"))
        self.assertEqual(self.left(), "0.00")


class TollsAndExportTest(NovemberCase):
    def rows(self, query=""):
        res = self.client.get(f"/api/export.csv{query}")
        self.assertIn("attachment", res.headers["Content-Disposition"])
        return list(csv.DictReader(io.StringIO(res.text)))

    def test_tolls_are_optional_and_kept_by_edits(self):
        self.assertEqual(self.add().json()["shift"]["tolls"], "0.00")
        self.run_cli("add", answers=["", "5pm", "9pm", "30", "103.00", "4.75", "", "y"])
        s = self.shifts()[0]
        self.assertEqual((s["tolls"], s["net"], s["tax"]), ("4.75", "100.00", "20.00"))
        self.run_cli("edit", "2", answers=["", "", "", "", "", "", "new note", "y"])
        self.assertEqual((self.shifts()[0]["tolls"], self.shifts()[0]["notes"]), ("4.75", "new note"))

    def test_export_by_year(self):
        for day in ("2025-12-31", "2026-01-01", "2026-11-18"):
            self.add(date=day, tolls="1.5")
        self.assertEqual([r["date"] for r in self.rows()], ["2025-12-31", "2026-01-01", "2026-11-18"])
        self.assertEqual([r["date"] for r in self.rows("?year=2026")], ["2026-01-01", "2026-11-18"])
        self.assertEqual([(r["date"], r["tolls_parking"]) for r in self.rows("?year=2025")], [("2025-12-31", "1.50")])
        self.assertEqual(self.client.get("/api/export.csv?year=2099").status_code, 400)
        self.assertIn("Exported 2 shift(s)", self.run_cli("export", "--year", "2026"))
        with (self.root / "data" / "shifts-2026-as-of-2026-11-18.csv").open(newline="") as f:
            self.assertEqual(list(csv.DictReader(f)), self.rows("?year=2026"))
