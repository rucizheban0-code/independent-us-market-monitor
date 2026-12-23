import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("analysis", ROOT / "monitor" / "analyze.py")
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)

class AnalysisTests(unittest.TestCase):

    def test_watchlist_only_emits_fresh_liquid_ordinary_equity_as_waiting(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"GOOD","name":"Good Inc","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":2.0,"volume":250000,"provider_timestamp":"2026-12-18T04:59:30Z"},
            {"symbol":"OLD","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":2.0,"volume":250000,"provider_timestamp":"2026-12-18T04:40:00Z"},
            {"symbol":"LEV","instrument_type":"ETF","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":2.0,"volume":250000,"provider_timestamp":"2026-12-18T04:59:30Z"},
            {"symbol":"THIN","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":2.0,"volume":1000,"provider_timestamp":"2026-12-18T04:59:30Z"}
        ]}
        result = analysis.build_watch_candidates(market, market["quotes"])
        self.assertEqual([x["symbol"] for x in result["candidates"]], ["GOOD"])
        self.assertEqual(result["ready_count"], 0)
        self.assertEqual(result["candidates"][0]["status"], "WAIT_CONFIRMATION")
        self.assertEqual(result["gate"], "NOT_VALIDATED")


    def test_watchlist_separates_stocks_and_leveraged_etfs(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"GOOD","name":"Good Inc","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":2.0,"volume":250000,"provider_timestamp":"2026-12-18T04:59:30Z"},
            {"symbol":"TQQQ","name":"3x Nasdaq","instrument_type":"ETF","quote_eligible":True,"status":"OK",
             "price":50,"change_pct":3.0,"volume":500000,"provider_timestamp":"2026-12-18T04:59:30Z"},
            {"symbol":"SPY","name":"S&P 500 ETF","instrument_type":"ETF","quote_eligible":True,"status":"OK",
             "price":500,"change_pct":1.0,"volume":1000000,"provider_timestamp":"2026-12-18T04:59:30Z"},
            {"symbol":"OLD","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":2.0,"volume":250000,"provider_timestamp":"2026-12-18T04:40:00Z"}
        ]}
        result = analysis.build_watch_candidates(market, market["quotes"])
        self.assertEqual([x["symbol"] for x in result["stock_candidates"]], ["GOOD"])
        self.assertEqual([x["symbol"] for x in result["leveraged_candidates"]], ["TQQQ"])
        self.assertEqual(result["ready_count"], 0)
        self.assertEqual(result["leveraged_candidates"][0]["risk_label"], "高风险：杠杆/反向ETF")

    def test_trade_candidate_requires_trend_and_outputs_risk_plan_without_authorizing_buy(self):
        market={"generated_at":"2026-12-22T15:00:00Z","quotes":[
            {"symbol":"GOOD","name":"Good Inc","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":109.2,"change_pct":2.0,"volume":900000,"provider_timestamp":"2026-12-22T14:59:30Z"}
        ]}
        history={"symbols":{
            "SPY":{"technical":{"return_5d_pct":2.0}},
            "GOOD":{"technical":{"trend_up":True,"ema20":106.0,"ema50":102.0,"atr14":2.0,
                "high20":109.0,"rsi14":60.0,"return_5d_pct":5.0,"return_20d_pct":10.0,"relative_volume":1.5}}
        }}
        result=analysis.build_trade_candidates(market,history)
        self.assertEqual(result["gate"],"RULE_BASED_UNVALIDATED")
        self.assertEqual(len(result["candidates"]),1)
        candidate=result["candidates"][0]
        self.assertEqual(candidate["setup_status"],"买入观察区")
        self.assertEqual(candidate["entry_zone"],[109.0,109.5])
        self.assertEqual(candidate["stop_reference"],106.0)
        self.assertEqual(candidate["target_reference"],115.0)
        self.assertFalse(candidate["buy_authorized"])


    def test_exit_plan_flags_stop_and_keeps_execution_disabled(self):
        candidate={"entry_zone":[100.0,101.0],"stop_reference":95.0,"target_reference":115.0}
        result=analysis.build_exit_plan(candidate,{"price":94.5},{"trend_up":True,"atr14":2.0})
        self.assertEqual(result["status"],"STOP_REFERENCE_BREACHED")
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["initial_risk_reward"],3.0)

    def test_breadth_uses_only_quote_eligible_successes(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"A","status":"OK","quote_eligible":True,"change_pct":2.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:59:30Z","observed_at":"2026-12-18T05:00:00Z"},
            {"symbol":"B","status":"OK","quote_eligible":True,"change_pct":-1.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:59:30Z","observed_at":"2026-12-18T05:00:00Z"},
            {"symbol":"C","status":"OK","quote_eligible":False,"change_pct":100.0,"price":0.01,"volume":1},
            {"symbol":"D","status":"ERROR","quote_eligible":True,"change_pct":None}
        ]}
        report = analysis.analyze_document(market)
        self.assertEqual(report["breadth"]["up"], 1)
        self.assertEqual(report["breadth"]["down"], 1)
        self.assertEqual(report["quality"]["core_requested"], 3)
        self.assertEqual(report["quality"]["core_successful"], 2)
        self.assertEqual(report["quality"]["special_instruments"], 1)
        self.assertEqual(report["quality"]["timestamp_coverage_pct"], 100)

    def test_stale_quotes_are_excluded_from_live_breadth_but_counted(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"FRESH","status":"OK","quote_eligible":True,"change_pct":2.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:59:30Z","observed_at":"2026-12-18T05:00:00Z"},
            {"symbol":"STALE","status":"OK","quote_eligible":True,"change_pct":-8.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:40:00Z","observed_at":"2026-12-18T05:00:00Z"}
        ]}
        report = analysis.analyze_document(market)
        self.assertEqual(report["breadth"]["up"], 1)
        self.assertEqual(report["breadth"]["down"], 0)
        self.assertEqual(report["quality"]["core_received"], 2)
        self.assertEqual(report["quality"]["core_successful"], 1)
        self.assertEqual(report["quality"]["stale_or_untimestamped_excluded"], 1)
        self.assertEqual(report["time_quality"]["max_quote_age_seconds"], 1200.0)

    def test_missing_provider_timestamp_is_not_silently_ignored(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"A","status":"OK","quote_eligible":True,"change_pct":1.0,"observed_at":"2026-12-18T05:00:00Z"}
        ]}
        report = analysis.analyze_document(market)
        self.assertEqual(report["time_quality"]["missing_timestamp_count"], 1)
        self.assertEqual(report["time_quality"]["timestamp_integrity"], "CHECK")
        self.assertEqual(report["quality"]["gate"], "PARTIAL")

    def test_quote_age_uses_observed_at_and_detects_future_timestamp(self):
        market = {"generated_at":"2026-12-18T05:10:00Z","quotes":[
            {"symbol":"A","status":"OK","quote_eligible":True,"change_pct":1.0,
             "provider_timestamp":"2026-12-18T05:01:00Z","observed_at":"2026-12-18T05:02:00Z"},
            {"symbol":"B","status":"OK","quote_eligible":True,"change_pct":-1.0,
             "provider_timestamp":"2026-12-18T05:03:30Z","observed_at":"2026-12-18T05:02:00Z"}
        ]}
        report = analysis.analyze_document(market)
        self.assertEqual(report["time_quality"]["median_quote_age_seconds"], 60.0)
        self.assertEqual(report["time_quality"]["future_timestamp_count"], 1)
        self.assertEqual(report["time_quality"]["timestamp_integrity"], "CHECK")

    def test_watchlist_rejects_quotes_older_than_60_seconds(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"FRESH","name":"Fresh Inc","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":1.0,"volume":150000,"provider_timestamp":"2026-12-18T04:59:30Z"},
            {"symbol":"STALE","name":"Stale Inc","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":4.0,"volume":900000,"provider_timestamp":"2026-12-18T04:53:20Z"}
        ]}
        result = analysis.build_watch_candidates(market, market["quotes"])
        self.assertEqual([x["symbol"] for x in result["candidates"]], ["FRESH"])
        self.assertEqual(result["candidates"][0]["freshness_gate_seconds"], 60)

    def test_watchlist_orders_fresher_quotes_before_higher_volume(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"OLDER","name":"Older Inc","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":3.0,"volume":900000,"provider_timestamp":"2026-12-18T04:59:05Z"},
            {"symbol":"NEWER","name":"Newer Inc","instrument_type":"EQUITY","quote_eligible":True,"status":"OK",
             "price":20,"change_pct":1.0,"volume":150000,"provider_timestamp":"2026-12-18T04:59:50Z"}
        ]}
        result = analysis.build_watch_candidates(market, market["quotes"])
        self.assertEqual([x["symbol"] for x in result["candidates"]], ["NEWER", "OLDER"])

    def test_duplicate_symbols_are_deduplicated_and_fail_quality_gate(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"DUP","status":"OK","quote_eligible":True,"change_pct":2.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:59:20Z","observed_at":"2026-12-18T05:00:00Z"},
            {"symbol":"dup","status":"OK","quote_eligible":True,"change_pct":-2.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:59:40Z","observed_at":"2026-12-18T05:00:00Z"},
            {"symbol":"OTHER","status":"OK","quote_eligible":True,"change_pct":1.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:59:30Z","observed_at":"2026-12-18T05:00:00Z"}
        ]}
        report = analysis.analyze_document(market)
        self.assertEqual(report["quality"]["core_requested"], 2)
        self.assertEqual(report["quality"]["core_successful"], 2)
        self.assertEqual(report["quality"]["duplicate_quote_rows"], 1)
        self.assertEqual(report["quality"]["duplicate_symbols"], ["DUP"])
        self.assertEqual(report["breadth"]["up"], 1)
        self.assertEqual(report["breadth"]["down"], 1)
        self.assertEqual(report["quality"]["gate"], "PARTIAL")

    def test_all_stale_quotes_publish_no_fresh_quotes_state(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"STALE","status":"OK","quote_eligible":True,"change_pct":-1.0,"price":10,"volume":200000,
             "provider_timestamp":"2026-12-18T04:40:00Z","observed_at":"2026-12-18T05:00:00Z"}
        ]}
        report = analysis.analyze_document(market)
        self.assertEqual(report["quality"]["core_successful"], 0)
        self.assertEqual(report["quality"]["gate"], "NO_FRESH_QUOTES")


if __name__ == "__main__":
    unittest.main()
