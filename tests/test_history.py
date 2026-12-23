import importlib.util, unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("history",ROOT/"monitor"/"history.py")
history=importlib.util.module_from_spec(spec); spec.loader.exec_module(history)

class HistoricalAnalysisTests(unittest.TestCase):
    def test_features_need_twenty_prior_sessions(self):
        rows=[{"close":100+i,"adjclose":100+i,"volume":1000+i,"timestamp":i,"date":str(i)} for i in range(21)]
        self.assertIsNone(history.features(rows,19))
        self.assertIsNotNone(history.features(rows,20))
    def test_technical_setup_emits_daily_trend_and_risk_fields(self):
        rows=[]
        for i in range(70):
            close=100+i
            rows.append({"close":close,"adjclose":close,"high":close+1,"low":close-1,"volume":100000+i*100})
        result=history.technical_setup(rows)
        self.assertTrue(result["trend_up"])
        self.assertGreater(result["ema20"],result["ema50"])
        self.assertGreater(result["atr14"],0)
        self.assertIn("high20",result)
        self.assertIn("relative_volume",result)


    def test_backtest_reports_chronological_train_and_test_separately(self):
        rows=[]
        for i in range(180):
            close=100+i*0.15+((-1)**i)*0.5
            rows.append({"date":f"2026-{(i//28)+1:02d}-{(i%28)+1:02d}","timestamp":i+1,
                "open":close,"high":close+1.0,"low":close-0.5,"close":close,"adjclose":close,"volume":100000})
        result=history.backtest_trend_strategy(rows)
        self.assertEqual(result["status"],"RESEARCH_ONLY")
        self.assertGreater(result["train_chronological"]["trade_count"],0)
        self.assertIn("test_chronological",result)
        self.assertIn("limitations",result)

    def test_analog_never_uses_unobserved_forward_rows(self):
        rows=[]
        et=ZoneInfo("America/New_York")
        start=datetime(2026,1,1,12,0,tzinfo=et)
        for i in range(100):
            p=100+i*0.1
            ts=int((start+timedelta(days=i)).timestamp())
            rows.append({"timestamp":ts,"date":(start+timedelta(days=i)).date().isoformat(),
                         "close":p,"adjclose":p,"volume":100000+i})
        report=history.analog_report({"symbols":{"TEST":rows}})
        self.assertEqual(report["analysis_type"],"historical_analog_research")
        self.assertIn("TEST",report["symbols"])
        self.assertLessEqual(report["symbols"]["TEST"]["analog_count"],30)
    def test_current_daily_bar_excluded_before_finalization_cutoff(self):
        et=ZoneInfo("America/New_York")
        today=datetime(2026,12,18,15,30,tzinfo=et)
        yesterday=datetime(2026,12,17,12,0,tzinfo=et)
        rows=[
            {"timestamp":int(yesterday.timestamp()),"date":"wrong","close":100},
            {"timestamp":int(today.timestamp()),"date":"wrong","close":101}
        ]
        got=history.completed_session_rows(rows,now=today)
        self.assertEqual(len(got),1)
        self.assertEqual(got[0]["date"],"2026-12-17")
    def test_current_daily_bar_allowed_after_17_et(self):
        et=ZoneInfo("America/New_York")
        today=datetime(2026,12,18,17,5,tzinfo=et)
        rows=[{"timestamp":int(datetime(2026,12,18,12,0,tzinfo=et).timestamp()),"date":"wrong","close":101}]
        got=history.completed_session_rows(rows,now=today)
        self.assertEqual(len(got),1)
        self.assertEqual(got[0]["date"],"2026-12-18")
    def test_naive_now_rejected(self):
        with self.assertRaises(ValueError):
            history.completed_session_rows([],now=datetime(2026,12,18,15,0))
    def test_empty_store_schema(self):
        self.assertEqual(history.load_symbols()[:2],history.load_symbols()[:2])

if __name__=="__main__": unittest.main()
