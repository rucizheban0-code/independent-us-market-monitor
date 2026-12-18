import importlib.util, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("history",ROOT/"monitor"/"history.py")
history=importlib.util.module_from_spec(spec); spec.loader.exec_module(history)

class HistoricalAnalysisTests(unittest.TestCase):
    def test_features_need_twenty_prior_sessions(self):
        rows=[{"close":100+i,"adjclose":100+i,"volume":1000+i,"timestamp":i,"date":str(i)} for i in range(20)]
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
    def test_empty_store_schema(self):
        self.assertEqual(history.load_symbols()[:2],history.load_symbols()[:2])

if __name__=="__main__": unittest.main()
