"""Offline regression tests. Only temporary content files are written."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import g

import main
from data import app_signals, app_weekly_report
from data.stock_directory import StockDirectory, SymbolError


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = StockDirectory({}, {})

    def test_offline_directory_and_company_spellings(self):
        stocks = self.directory.stocks
        self.assertEqual(sum(row["nifty500"] for row in stocks), 500)
        self.assertEqual(len({row["symbol"] for row in stocks}), 524)
        for row in stocks:
            for value in (row["symbol"], row["name"]):
                with self.subTest(value=value):
                    self.assertEqual(self.directory.resolve(value), row["symbol"])

    def test_names_punctuation_and_former_symbols(self):
        for text, expected in {
            " infosys ": "INFY", "Infosys Ltd.": "INFY", "NSE:INFY-EQ": "INFY",
            "Mahindra and Mahindra": "M&M", "M&MFIN": "M&MFIN", "ARE&M": "ARE&M",
            "BAJAJ-AUTO": "BAJAJ-AUTO", "3M India": "3MINDIA", "MCDOWELL-N": "UNITDSPR",
            "LTIM": "LTM", "ADANITRANS": "ADANIENSOL", "ICICIPRULI": "ICICILIFE",
            "ZOMATO": "ETERNAL", "TMCV": "TMCV", "TMPV": "TMPV",
        }.items():
            with self.subTest(text=text):
                self.assertEqual(self.directory.resolve(text), expected)

    def test_no_guessing_or_mutating_history(self):
        for value in (None, [], 1, "", "IN", "INFOSYSS", "BSE:INFY", "KPIT", "TATAMOTORS"):
            with self.subTest(value=value), self.assertRaises(SymbolError):
                self.directory.resolve(value)
        original = {"symbol": "INFOSYS", "price": 25}
        self.assertEqual(self.directory.for_display(original),
                         {"symbol": "INFY", "name": "Infosys Limited", "price": 25})
        self.assertEqual(original, {"symbol": "INFOSYS", "price": 25})

    def test_every_card_gets_a_name_and_preserves_custom_labels(self):
        for stock in self.directory.stocks:
            symbol = stock["symbol"]
            with self.subTest(symbol=symbol):
                display = self.directory.for_display({"symbol": symbol, "name": ""})
                self.assertTrue(display["name"].strip())
                self.assertNotEqual(display["name"].strip().upper(), symbol)
        self.assertEqual(self.directory.for_display({"symbol": "ADANIPORTS"})["name"], "Adani Ports")
        self.assertEqual(self.directory.for_display({"symbol": "INFY", "name": "infy"})["name"],
                         "Infosys Limited")
        self.assertEqual(self.directory.for_display({"symbol": "INFY", "name": "Custom"})["name"],
                         "Custom")
        self.assertEqual(self.directory.for_display({"symbol": "TATAMOTORS"}), {"symbol": "TATAMOTORS"})

    def test_old_isin_requires_confirmation_from_matching_master(self):
        old = "INE323A01026"
        directory = StockDirectory({"BOSCHLTD": old}, {"BOSCHLTD": ("BOSCH LIMITED", old)})
        self.assertEqual(directory.resolve("MICO"), "BOSCHLTD")
        reused = StockDirectory({"BOSCHLTD": old}, {"BOSCHLTD": ("Other Ltd", old)})
        with self.assertRaises(SymbolError):
            reused.resolve("MICO")

    def test_conflicting_aliases_require_explicit_selection(self):
        for value in ("TATAMOTORS", "Tata Motors", "Tata\tMotors", "MOTHERSUMI", "BAJAJAUTO", "MMFSL"):
            with self.subTest(value=value), self.assertRaisesRegex(SymbolError, "Ambiguous"):
                self.directory.resolve(value)

    def test_new_members_reused_codes_and_ambiguous_names(self):
        current = StockDirectory(
            {"AAA": "A", "BBB": "B", "INFY": "CHANGED", "LTIM": "NEW"},
            {"AAA": ("Same Ltd", "A"), "BBB": ("Same Limited", "B"),
             "OUTSIDE": ("Outside Ltd", "C")},
        )
        self.assertEqual(current.resolve("NSE:AAA-EQ"), "AAA")
        self.assertEqual(current.resolve("LTIM"), "LTIM")
        self.assertEqual(current.resolve("outside"), "OUTSIDE")
        with self.assertRaisesRegex(SymbolError, "AAA, BBB"):
            current.resolve("Same")
        with self.assertRaises(SymbolError):
            current.resolve("Infosys")


class RouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.directory = StockDirectory({}, {})
        for handle in (
            patch.object(app_signals, "APP_SIGNALS_FILE", str(root / "signals.json")),
            patch.object(app_weekly_report, "APP_WEEKLY_REPORT_FILE", str(root / "reports.json")),
            patch.object(main, "_stock_directory", return_value=self.directory),
            patch.object(main, "_configured_admin_users", return_value={"test"}),
            patch.object(main, "_fyers", None),
        ):
            handle.start()
            self.addCleanup(handle.stop)
        self.client = main.app.test_client()
        with self.client.session_transaction() as session:
            session.update(authenticated=True, username="test")

    def test_search_and_access_control(self):
        self.assertEqual(len(self.client.get("/api/stocks").json["stocks"]), 524)
        anonymous = main.app.test_client()
        self.assertEqual(anonymous.get("/api/stocks").status_code, 401)
        self.assertEqual(anonymous.post("/api/signals", json={"symbol": "INFY"}).status_code, 401)

    def test_save_edit_and_invalid_inputs(self):
        result = self.client.post("/api/signals", json={"symbol": "Infosys Limited"})
        self.assertEqual(result.status_code, 201)
        signal = result.json["signal"]
        self.assertFalse(signal["published"])
        self.assertEqual(signal["symbol"], "INFY")
        invalid = {"id": signal["id"], "symbol": "FAKESTOCK"}
        self.assertEqual(self.client.post("/api/signals", json=invalid).status_code, 400)
        self.assertEqual(main.load_signals()[0]["symbol"], "INFY")
        edit = self.client.post("/api/signals", json={**invalid, "symbol": "LTIM"})
        self.assertEqual(edit.json["signal"]["symbol"], "LTM")
        self.assertEqual(self.client.post("/api/exits", json={"symbol": "TATAMOTORS"}).status_code, 400)
        with patch.object(main, "_suggest_ranges_for", return_value=None) as quote:
            self.client.get("/api/ranges/suggest?symbol=Infosys")
            quote.assert_called_once_with("INFY")

    def test_legacy_publication_requires_valid_symbol_and_confirmation(self):
        for symbol, expected in [("INFOSYS", 200), ("TATAMOTORS", 400), ("ZZUNKNOWN", 400)]:
            entry = main.add_signal(symbol, "", "test")
            path = "/api/signals/" + entry["id"] + "/publish"
            self.assertEqual(self.client.post(path, json={}).status_code, 400)
            response = self.client.post(path, json={"confirm": True})
            self.assertEqual(response.status_code, expected)
            saved = next(s for s in main.load_signals() if s["id"] == entry["id"])
            self.assertEqual(saved["published"], expected == 200)
            if expected == 200:
                self.assertEqual(saved["symbol"], "INFY")
        self.assertEqual([s["symbol"] for s in self.client.get("/api/signals").json["signals"]], ["INFY"])

    def test_legacy_home_display_without_rewriting(self):
        app_signals.save_signals([{"id": "a", "symbol": "INFOSYS", "published": True},
                                  {"id": "b", "symbol": "OLDUNKNOWN", "published": True},
                                  {"id": "c", "symbol": "TCS", "published": False}])
        rows = self.client.get("/api/signals").json["signals"]
        self.assertCountEqual([s["symbol"] for s in rows], ["INFY", "OLDUNKNOWN"])
        self.assertNotIn("published", rows[0])
        self.assertEqual(next(s["name"] for s in rows if s["symbol"] == "INFY"), "Infosys Limited")
        self.assertIn("INFOSYS", [s["symbol"] for s in main.load_signals()])
        response = self.client.post("/api/signals/b/unpublish", json={"confirm": True})
        self.assertEqual(response.status_code, 200)

    def test_weekly_validation_is_atomic(self):
        row = {"symbol": "Infosys", "entry_price": 10, "exit_price": 11, "outcome": "target"}
        body = {"week_start": "2026-12-07", "week_end": "2026-12-11",
                "stocks": [row, {**row, "symbol": "TATAMOTORS"}]}
        bad = self.client.post("/api/weekly-report", json=body)
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Row 2", bad.json["error"])
        self.assertIn("TMCV", bad.json["error"])
        self.assertEqual(main.load_reports(), [])
        body["stocks"][1]["symbol"] = "ICICIPRULI"
        report = self.client.post("/api/weekly-report", json=body).json["report"]
        self.assertEqual([r["symbol"] for r in report["stocks"]], ["INFY", "ICICILIFE"])
        self.assertEqual(report["stocks"][0]["profit_pct"], 10.0)

    def test_mobile_reports_and_conditional_requests(self):
        main.add_report("2026-12-07", "2026-12-11", [{"symbol": "Infosys"}, {"symbol": "TATAMOTORS"}])
        main.add_report("2026-12-14", "2026-12-18", [{"symbol": "TCS"}], enabled=False)

        def mobile(etag=None):
            headers = {"If-None-Match": etag} if etag else {}
            with main.app.test_request_context("/api/weekly-report", headers=headers):
                g.app_user = {"uid": "test"}
                return main.api_weekly_report_list()

        response = mobile()
        self.assertEqual(len(response.json["reports"]), 1)
        rows = response.json["reports"][0]["stocks"]
        self.assertEqual([s["symbol"] for s in rows], ["INFY", "TATAMOTORS"])
        self.assertEqual(rows[0]["name"], "Infosys Limited")
        self.assertEqual(rows[1]["name"], "")
        etag = response.headers["ETag"]
        self.assertEqual(mobile(etag).status_code, 304)
        with patch.object(main, "_stock_directory", return_value=StockDirectory({"OTHER": None}, {})):
            self.assertEqual(mobile(etag).status_code, 200)
        self.assertEqual(main.load_reports(enabled_only=True)[0]["stocks"][0]["symbol"], "INFOSYS")


if __name__ == "__main__":
    unittest.main()
