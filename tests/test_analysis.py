import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("analysis", ROOT / "monitor" / "analyze.py")
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)

class AnalysisTests(unittest.TestCase):
    def test_breadth_uses_only_quote_eligible_successes(self):
        market = {"generated_at":"2026-12-18T05:00:00Z","quotes":[
            {"symbol":"A","status":"OK","quote_eligible":True,"change_pct":2.0,"price":10,"volume":200000},
            {"symbol":"B","status":"OK","quote_eligible":True,"change_pct":-1.0,"price":10,"volume":200000},
            {"symbol":"C","status":"OK","quote_eligible":False,"change_pct":100.0,"price":0.01,"volume":1},
            {"symbol":"D","status":"ERROR","quote_eligible":True,"change_pct":None}
        ]}
        report = analysis.analyze_document(market)
        self.assertEqual(report["breadth"]["up"], 1)
        self.assertEqual(report["breadth"]["down"], 1)
        self.assertEqual(report["quality"]["core_requested"], 3)
        self.assertEqual(report["quality"]["core_successful"], 2)
        self.assertEqual(report["quality"]["special_instruments"], 1)

if __name__ == "__main__":
    unittest.main()
