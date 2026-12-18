import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("universe", ROOT / "monitor" / "universe.py")
universe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(universe)

class UniverseTests(unittest.TestCase):
    def test_extract_rows_supports_nasdaq_response_shapes(self):
        self.assertEqual(universe.extract_rows({"data": {"rows": [{"symbol": "A"}]}}), [{"symbol": "A"}])
        self.assertEqual(universe.extract_rows({"data": {"table": {"rows": [{"symbol": "B"}]}}}), [{"symbol": "B"}])

    def test_invalid_symbol_rejected(self):
        self.assertIsNone(universe.SYMBOL_RE.fullmatch("BAD SYMBOL"))
        self.assertIsNone(universe.SYMBOL_RE.fullmatch(""))

if __name__ == "__main__":
    unittest.main()
