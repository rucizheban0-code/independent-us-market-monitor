import importlib.util
import io
import json
from urllib.error import HTTPError
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("collector", ROOT / "monitor" / "collector.py")
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)

class CollectorTests(unittest.TestCase):
    def test_config_has_unique_priority_symbols(self):
        cfg = json.loads((ROOT / "monitor" / "config.json").read_text())
        symbols = cfg["priority_symbols"]
        self.assertGreaterEqual(len(symbols), 20)
        self.assertEqual(len(symbols), len(set(symbols)))

    def test_output_is_under_docs(self):
        self.assertTrue(str(collector.OUTPUT).startswith(str(ROOT / "docs")))

    def test_error_record_is_explicit(self):
        with patch.object(collector.urllib.request, "urlopen", side_effect=OSError("offline")):
            record = collector.fetch_yahoo_quote("INVALID_TEST_SYMBOL")
        self.assertEqual(record["status"], "ERROR")
        self.assertIsNone(record["price"])

    def test_symbols_load_from_universe_and_keep_priority(self):
        symbols, metadata = collector.load_symbols()
        self.assertIn("SPY", symbols)
        self.assertIn("AAOI", symbols)
        self.assertEqual(symbols[0], "SPY")
        self.assertEqual(len(symbols), len(set(symbols)))
        self.assertIn("SPY", metadata)


    def test_sina_parser_extracts_quote(self):
        sample = 'var hq_str_gb_aapl="Apple,250.00,1.25,2026-12-17 15:59:00,3.00,248.00,251.00,247.00,300.00,200.00,123456";'
        parsed = collector.parse_sina_response(sample, ["AAPL"], {"AAPL": {"exchange": "NASDAQ"}})
        self.assertEqual(parsed["AAPL"]["price"], 250.0)
        self.assertEqual(parsed["AAPL"]["change_pct"], 1.25)
        self.assertEqual(parsed["AAPL"]["provider"], "Sina hq.sinajs.cn")
        self.assertTrue(parsed["AAPL"]["quote_eligible"])
        self.assertEqual(parsed["AAPL"]["instrument_type"], "EQUITY")

    def test_sina_parser_ignores_empty_quotes(self):
        sample = 'var hq_str_gb_aapl="";'
        self.assertEqual(collector.parse_sina_response(sample, ["AAPL"]), {})


    def test_sina_timestamp_is_beijing_time(self):
        self.assertEqual(
            collector._sina_timestamp("2026-12-18 13:17:17"),
            "2026-12-18T05:17:17Z"
        )

    def test_yahoo_crosscheck_recognizes_nasdaq_23_5_sessions(self):
        from datetime import datetime, timezone
        # 2026-12-20 21:00 ET (Sunday overnight session).
        self.assertTrue(collector.is_us_extended_session(datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)))
        # Monday 00:00 ET, still in the overnight session.
        self.assertTrue(collector.is_us_extended_session(datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)))
        # Existing weekday pre-market and regular/post-market hours.
        self.assertTrue(collector.is_us_extended_session(datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)))
        self.assertTrue(collector.is_us_extended_session(datetime(2026, 12, 22, 0, 30, tzinfo=timezone.utc)))
        # Daily 20:00-21:00 ET maintenance pause.
        self.assertFalse(collector.is_us_extended_session(datetime(2026, 12, 22, 1, 30, tzinfo=timezone.utc)))
        # Thursday 21:00 ET opens the overnight session; Friday 21:00 ET does not.
        self.assertTrue(collector.is_us_extended_session(datetime(2026, 12, 25, 2, 0, tzinfo=timezone.utc)))
        self.assertFalse(collector.is_us_extended_session(datetime(2026, 12, 27, 2, 0, tzinfo=timezone.utc)))
        # Saturday daytime and Friday night are outside the 23/5 window.
        self.assertFalse(collector.is_us_extended_session(datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc)))
        self.assertFalse(collector.is_us_extended_session(datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)))

    def test_stale_sample_is_bounded_rotating_and_only_at_half_hour_windows(self):
        from datetime import datetime, timezone
        symbols = [f"SYM{i:03d}" for i in range(200)]
        first = collector.select_stale_sample(symbols, datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
        second = collector.select_stale_sample(symbols, datetime(2026, 12, 21, 12, 30, tzinfo=timezone.utc))
        off_window = collector.select_stale_sample(symbols, datetime(2026, 12, 21, 12, 7, tzinfo=timezone.utc))
        self.assertEqual(len(first), 60)
        self.assertEqual(len(second), 60)
        self.assertNotEqual(first, second)
        self.assertEqual(off_window, [])

    def test_select_freshest_quote_uses_provider_timestamp_not_observed_at(self):
        now = collector._timestamp_epoch("2026-12-18T00:40:00Z")
        old = {"symbol":"AAPL","status":"OK","price":250.0,"provider":"Sina",
               "provider_timestamp":"2026-12-17T15:59:00Z","observed_at":"2026-12-18T00:00:00Z"}
        new = {"symbol":"AAPL","status":"OK","price":251.0,"provider":"Yahoo",
               "provider_timestamp":"2026-12-18T00:39:00Z","observed_at":"2026-12-18T00:39:01Z"}
        chosen = collector.select_freshest_quote([old, new], now_epoch=now)
        self.assertEqual(chosen["provider"], "Yahoo")
        self.assertEqual(chosen["selection_rule"], "newest_valid_provider_timestamp_vs_system_utc")
        self.assertEqual(chosen["freshness_status"], "FRESH")
        self.assertEqual(len(chosen["source_candidates"]), 2)

    def test_select_freshest_quote_rejects_future_and_missing_timestamps(self):
        now = collector._timestamp_epoch("2026-12-18T00:40:00Z")
        items = [
            {"status":"OK","price":10,"provider":"future","provider_timestamp":"2026-12-18T01:00:00Z"},
            {"status":"OK","price":11,"provider":"missing","provider_timestamp":None},
        ]
        self.assertIsNone(collector.select_freshest_quote(items, now_epoch=now))

    def test_instrument_classification(self):
        self.assertEqual(collector.classify_instrument("Apple Inc. Common Stock"), "EQUITY")
        self.assertEqual(collector.classify_instrument("SPDR S&P 500 ETF", True), "ETF")
        self.assertEqual(collector.classify_instrument("Preferred Stock Series A"), "PREFERRED")
        self.assertEqual(collector.classify_instrument("Company Warrant"), "WARRANT")
        self.assertEqual(collector.classify_instrument("Acquisition Units"), "UNIT")
        self.assertEqual(collector.classify_instrument("Depositary Shares, Fixed-to-Floating Rate"), "PREFERRED")
        self.assertEqual(collector.classify_instrument("Income Capital Obligation Notes initially due 2066"), "DEBT")
        self.assertEqual(collector.classify_instrument("Morgan Stanley Dep Shs Rpstg 1/1000th Int Prd Ser F Fxd to Flag"), "PREFERRED")
        self.assertEqual(collector.classify_instrument("Annaly Capital Management Inc 6.95% Series F"), "PREFERRED")
        self.assertEqual(collector.classify_instrument("SCE TRUST VI"), "PREFERRED")

    def test_alpaca_snapshot_parser_uses_latest_trade_and_iex_source(self):
        payload = {
            "AAPL": {
                "latestTrade": {"p": 251.25, "t": "2026-12-18T15:30:00Z"},
                "minuteBar": {"c": 251.20, "t": "2026-12-18T15:30:00Z"},
                "dailyBar": {"o": 250.0, "h": 252.0, "l": 249.0, "v": 100000},
                "prevDailyBar": {"c": 248.0}
            }
        }
        response = io.BytesIO(json.dumps(payload).encode("utf-8"))
        with patch.object(collector.urllib.request, "urlopen", return_value=response) as mocked:
            records, error = collector.fetch_alpaca_snapshot_batch(
                ["AAPL"], {"AAPL": {"name": "Apple Inc."}}, "test-key", "test-secret", "iex"
            )
        self.assertIsNone(error)
        self.assertEqual(records["AAPL"]["price"], 251.25)
        self.assertEqual(records["AAPL"]["provider"], "Alpaca Market Data (IEX)")
        self.assertEqual(records["AAPL"]["provider_timestamp"], "2026-12-18T15:30:00Z")
        request = mocked.call_args.args[0]
        self.assertIn("feed=iex", request.full_url)
        self.assertEqual(request.get_header("Apca-api-key-id"), "test-key")
        self.assertEqual(request.get_header("Apca-api-secret-key"), "test-secret")

    def test_yahoo_share_class_alias_preserves_original_symbol(self):
        self.assertEqual(collector.yahoo_symbol_candidates("BRK.B"), ["BRK.B", "BRK-B"])
        self.assertEqual(collector.yahoo_symbol_candidates("AAPL"), ["AAPL"])

    def test_yahoo_falls_back_to_regular_market_metadata_when_no_minute_bars(self):
        payload = {"chart":{"result":[{
            "meta":{"regularMarketPrice":12.5,"regularMarketTime":1797570000,
                    "regularMarketVolume":12345,"previousClose":12.0,"currency":"USD"},
            "timestamp":[],
            "indicators":{"quote":[{"close":[None],"volume":[None]}]}
        }],"error":None}}
        not_found = HTTPError("https://query1.finance.yahoo.com/",404,"Not Found",None,None)
        response = io.BytesIO(json.dumps(payload).encode("utf-8"))
        with patch.object(collector.urllib.request, "urlopen", side_effect=[not_found,response]):
            record = collector.fetch_yahoo_quote("BIO.B", {"name":"Bio-Rad Class B Common Stock"})
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["provider_symbol"], "BIO-B")
        self.assertEqual(record["quote_basis"], "regular_market_meta")
        self.assertEqual(record["price"], 12.5)
        self.assertEqual(record["volume"], 12345)

if __name__ == "__main__":
    unittest.main()
