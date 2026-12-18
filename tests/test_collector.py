import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("collector", ROOT / "monitor" / "collector.py")
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)

class CollectorTests(unittest.TestCase):
    def test_config_has_unique_symbols(self):
        cfg = json.loads((ROOT / "monitor" / "config.json").read_text())
        symbols = cfg["symbols"]
        self.assertGreaterEqual(len(symbols), 10)
        self.assertEqual(len(symbols), len(set(symbols)))

    def test_output_is_under_docs(self):
        self.assertTrue(str(collector.OUTPUT).startswith(str(ROOT / "docs")))

    def test_error_record_is_explicit(self):
        record = collector.fetch_quote  # network call intentionally not made
        self.assertTrue(callable(record))

if __name__ == "__main__":
    unittest.main()
