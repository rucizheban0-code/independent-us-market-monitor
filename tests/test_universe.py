import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("universe", ROOT / "monitor" / "universe.py")
universe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(universe)

class UniverseTests(unittest.TestCase):
    def test_nasdaq_directory_parser(self):
        sample = "Nasdaq Traded|Symbol|Security Name|Listing Exchange|ETF|Test Issue\nY|AAPL|Apple Inc|Q|N|N\nY|BAD|Bad Test|Q|N|Y\nFile Creation Time: today"
        rows = universe.parse_nasdaq_traded(sample)
        self.assertEqual([r["symbol"] for r in rows], ["AAPL"])
        self.assertEqual(rows[0]["exchange"], "NASDAQ")

    def test_other_listed_parser(self):
        sample = "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Test Issue\nBRK.B|Berkshire Hathaway|N|BRK.B|N|N\nBAD|Bad Test|N|BAD|N|Y"
        rows = universe.parse_other_listed(sample)
        self.assertEqual([r["symbol"] for r in rows], ["BRK.B"])
        self.assertEqual(rows[0]["exchange"], "NYSE")

    def test_invalid_symbol_rejected(self):
        self.assertIsNone(universe.SYMBOL_RE.fullmatch("BAD SYMBOL"))
        self.assertIsNone(universe.SYMBOL_RE.fullmatch(""))
        self.assertIsNotNone(universe.SYMBOL_RE.fullmatch("ABC-A"))

if __name__ == "__main__":
    unittest.main()
