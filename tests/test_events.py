import unittest
from monitor import events


class NewsCollectorTests(unittest.TestCase):
    def test_classify_detects_market_events(self):
        tags = events.classify("Company raises earnings guidance after SEC investigation")
        self.assertIn("earnings", tags)
        self.assertIn("guidance", tags)
        self.assertIn("sec investigation", tags)

    def test_rss_parser_extracts_source_and_link(self):
        payload = b"""<?xml version="1.0"?><rss version="2.0"><channel>
        <item><title>Example Corp raises earnings guidance</title>
        <link>https://example.com/story</link><pubDate>Mon, 28 Dec 2026 15:00:00 GMT</pubDate></item>
        </channel></rss>"""
        rows = events.parse_rss(payload, "Test Publisher")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "Test Publisher")
        self.assertEqual(rows[0]["url"], "https://example.com/story")
        self.assertTrue(rows[0]["published_at"].startswith("2026-12-28T15:00:00"))
        self.assertIn("guidance", rows[0]["tags"])

    def test_normalize_doc_keeps_domain_and_timestamp(self):
        row = events.normalize_doc({
            "title": "Fed rate decision",
            "url": "https://www.example.org/fed",
            "published_at": "2026-12-28T10:30:00-05:00"
        }, "Example")
        self.assertEqual(row["domain"], "www.example.org")
        self.assertEqual(row["published_at"], "2026-12-28T15:30:00Z")
        self.assertIn("fed rate", row["tags"])

    def test_google_rss_url_is_encoded(self):
        url = events.GOOGLE_RSS.format(query="Federal%20Reserve%20CPI")
        self.assertIn("Federal%20Reserve%20CPI", url)
        self.assertIn("ceid=US:en", url)


if __name__ == "__main__":
    unittest.main()
