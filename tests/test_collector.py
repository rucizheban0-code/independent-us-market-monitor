import importlib.util
import json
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
            record = collector.fetch_quote("INVALID_TEST_SYMBOL")
        self.assertEqual(record["status"], "ERROR")
        self.assertIsNone(record["price"])

    def test_symbols_load_from_universe_and_keep_priority(self):
        symbols, metadata = collector.load_symbols()
        self.assertIn("SPY", symbols)
        self.assertIn("AAOI", symbols)
        self.assertEqual(len(symbols), len(set(symbols)))
        self.assertIn("SPY", metadata)

if __name__ == "__main__":
    unittest.main()
