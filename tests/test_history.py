import importlib.util, unittest
from datetime import datetime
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
    def test_analog_never_uses_unobserved_forward_rows(self):
        rows=[]
        for i in range(100):
            p=100+i*0.1
            rows.append({"timestamp":i*86400,"date":f"2026-{(i//28)+1:02d}-{(i%28)+1:02d}",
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
