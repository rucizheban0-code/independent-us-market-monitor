import importlib.util, unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("healthcheck",ROOT/"monitor"/"healthcheck.py")
healthcheck=importlib.util.module_from_spec(spec); spec.loader.exec_module(healthcheck)

class HealthcheckTests(unittest.TestCase):
    def test_news_zero_coverage_is_reported_as_warning(self):
        now=datetime.now(timezone.utc).isoformat()
        docs={
            "market.json":{"generated_at":now,"quotes":[{"symbol":"SPY","status":"OK","price":500}]},
            "analysis.json":{"quality":{"gate":"PASS"}},
            "universe.json":{"symbols":[{"symbol":"SPY"}]},
            "history_analysis.json":{},
            "events.json":{"coverage":{"requested_symbols":8,"successful_symbols":0,"failed_symbols":1},
                "macro_headlines":[],"errors":{"MACRO":"HTTPError: 429"}}
        }
        with patch.object(healthcheck,"fetch_json",side_effect=lambda name:docs[name]), patch("builtins.print") as output:
            result=healthcheck.main()
        self.assertEqual(result,0)
        lines=" ".join(str(call.args[0]) for call in output.call_args_list)
        self.assertIn("news event feed has zero successful symbol lookups",lines)
        self.assertIn("news event feed reports source errors",lines)

if __name__=="__main__": unittest.main()
