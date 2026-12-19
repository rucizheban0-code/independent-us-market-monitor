import unittest
from monitor.t_simulation import run, validate_input

def bars():
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
    rows = []
    # Stable, bounded intraday path; deterministic synthetic fixture only.
    prices = [100 + (i % 10 - 5) * 0.12 for i in range(40)]
    for i, p in enumerate(prices):
        ts = (start + timedelta(minutes=i)).isoformat().replace("+00:00", "Z")
        rows.append({"timestamp": ts, "open": p, "high": p + 0.15, "low": p - 0.15,
                     "close": p, "volume": 10000, "vwap": 100})
    return rows

class TSimulationTests(unittest.TestCase):
    def test_flat_position_is_excluded(self):
        doc = {"symbols": {"XYZ": {"base_shares": 0, "float_shares": 10, "bars": bars()}}}
        self.assertEqual(run(doc)["eligible_symbols"], 0)

    def test_missing_float_or_bad_bars_excluded(self):
        doc = {"symbols": {"XYZ": {"base_shares": 100, "float_shares": 0, "bars": bars()},
                           "BAD": {"base_shares": 100, "float_shares": 10, "bars": []}}}
        self.assertEqual(run(doc)["eligible_symbols"], 0)

    def test_simulation_never_changes_base_position_or_authorizes_execution(self):
        doc = {"generated_at": "2026-12-01T16:00:00Z",
               "symbols": {"XYZ": {"base_shares": 100, "float_shares": 10, "bars": bars()}}}
        result = run(doc)
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["formal_probability_authorized"])
        self.assertEqual(result["symbols"]["XYZ"]["base_shares_untouched"], 100)

    def test_duplicate_timestamps_excluded(self):
        rows = bars()
        rows[-1] = dict(rows[-2])
        doc = {"symbols": {"XYZ": {"base_shares": 100, "float_shares": 10, "bars": rows}}}
        self.assertEqual(run(doc)["eligible_symbols"], 0)

if __name__ == "__main__":
    unittest.main()
