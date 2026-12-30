import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "docs" / "index.html"

class FrontendSmokeTests(unittest.TestCase):
    def test_inline_script_has_no_escaped_newline_tokens(self):
        text = HTML.read_text(encoding="utf-8")
        match = re.search(r"<script>(.*?)</script>", text, re.S)
        self.assertIsNotNone(match, "inline application script missing")
        self.assertNotIn(r"\\n", match.group(1), "literal backslash-n breaks JavaScript parsing")

    def test_inline_script_passes_node_syntax_check(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js unavailable")
        text = HTML.read_text(encoding="utf-8")
        match = re.search(r"<script>(.*?)</script>", text, re.S)
        self.assertIsNotNone(match, "inline application script missing")
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as handle:
            handle.write(match.group(1))
            handle.flush()
            result = subprocess.run([node, "--check", handle.name], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dashboard_separates_return_rate_from_five_minute_freshness(self):
        text = HTML.read_text(encoding="utf-8")
        self.assertIn('id="fresh5m"', text)
        self.assertIn('tq.fresh_under_5m_pct', text)
        self.assertIn("行情返回数", text)
        self.assertIn("收到报价数量", text)

    def test_three_buy_tabs_have_click_handlers(self):
        text = HTML.read_text(encoding="utf-8")
        self.assertEqual(text.count('data-buy-tab="'), 3)
        self.assertIn('b.addEventListener("click"', text)
        self.assertIn("renderBuyTab()", text)

    def test_buy_tabs_use_motion_and_respect_reduced_motion(self):
        text = HTML.read_text(encoding="utf-8")
        self.assertIn("cubic-bezier(.22,1,.36,1)", text)
        self.assertIn("function revealBuyPanel", text)
        self.assertIn("function animateBuyCount", text)
        self.assertIn("prefers-reduced-motion:reduce", text)

    def test_buy_tabs_keep_all_three_data_routes(self):
        text = HTML.read_text(encoding="utf-8")
        self.assertIn('data-buy-tab="ready"', text)
        self.assertIn('data-buy-tab="waiting"', text)
        self.assertIn('data-buy-tab="rejected"', text)
        self.assertIn('buyData.historySymbols', text)

if __name__ == "__main__":
    unittest.main()
