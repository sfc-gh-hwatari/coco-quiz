import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import fetch_updates as fu  # noqa: E402

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
<item><title>Amazon Redshift adds a feature</title><link>https://aws.amazon.com/about-aws/whats-new/2026/01/a/</link>
<pubDate>Tue, 06 Jan 2026 06:03:01 GMT</pubDate><description>&lt;p&gt;Redshift &amp;amp; Iceberg&lt;/p&gt;</description></item>
<item><title>Amazon GameLift update</title><link>https://aws.amazon.com/about-aws/whats-new/2026/01/b/</link>
<pubDate>Tue, 06 Jan 2026 05:00:00 GMT</pubDate><description>games</description></item>
<item><title>Old Glue news</title><link>https://aws.amazon.com/about-aws/whats-new/2025/12/c/</link>
<pubDate>Mon, 01 Dec 2025 05:00:00 Z</pubDate><description>Glue</description></item>
</channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>GCP</title>
<entry><title>BigQuery</title><link rel="alternate" href="https://cloud.google.com/bigquery/docs/release-notes#Jan_05_2026"/>
<updated>2026-01-05T00:00:00-08:00</updated><content type="html">&lt;h3&gt;Feature&lt;/h3&gt;&lt;p&gt;New BigQuery thing&lt;/p&gt;</content></entry>
</feed>"""

CARDS = """<div class="flex"><span>Feature Update</span></span></div><p class="text-card-label">January 5, 2026</p></div><a href="/en/release-notes/2026/other/2026-01-05-some-feature-ga"><h2 id="x" class="t">Some feature is GA</h2></a><article class="text-card-description"><div><p class="main-text">Now generally available.</p></div></article>"""


class FeedParsingTest(unittest.TestCase):
    def test_rss_items(self):
        items = fu.parse_feed(RSS)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["summary"], "Redshift & Iceberg")
        self.assertEqual(items[0]["published"], datetime(2026, 1, 6, 6, 3, 1, tzinfo=timezone.utc))
        self.assertIsNotNone(items[2]["published"])  # "Z" zone parses

    def test_atom_entries(self):
        items = fu.parse_feed(ATOM)
        self.assertEqual(items[0]["title"], "BigQuery")
        self.assertTrue(items[0]["url"].startswith("https://cloud.google.com/bigquery/"))
        self.assertEqual(items[0]["summary"], "Feature New BigQuery thing")

    def test_snowflake_cards_and_fallback(self):
        items = fu.parse_snowflake_release_cards(CARDS)
        self.assertEqual(items[0]["title"], "Some feature is GA")
        self.assertEqual(items[0]["kind"], "Feature Update")
        self.assertEqual(items[0]["url"], "https://docs.snowflake.com/en/release-notes/2026/other/2026-01-05-some-feature-ga")
        links_only = '<a href="/en/release-notes/2026/other/2026-01-04-other-thing">x</a>'
        fallback = fu.parse_snowflake_release_cards(links_only)
        self.assertEqual(fallback[0]["title"], "other thing")

    def test_select_filters_by_keyword_and_date(self):
        since = datetime(2026, 1, 1, tzinfo=timezone.utc)
        picked = fu.select_items(fu.parse_feed(RSS), ["Redshift", "Glue"], since, 10, 500)
        self.assertEqual([i["title"] for i in picked], ["Amazon Redshift adds a feature"])
        self.assertEqual(picked[0]["published"], "2026-01-06")
        everything = fu.select_items(fu.parse_feed(RSS), [], since, 1, 5)
        self.assertEqual(len(everything), 1)
        self.assertLessEqual(len(everything[0]["summary"]), 6)

    def test_collect_reports_errors_per_source(self):
        def broken(*_):
            raise OSError("network down")

        source = {"id": "x", "vendor": "aws", "kind": "feed", "url": "https://example.invalid/feed", "keywords": []}
        result = fu.collect(source, {"user_agent": "t", "timeout_seconds": 1}, datetime(2026, 1, 1, tzinfo=timezone.utc),
                            {"max_items_per_source": 5, "max_summary_chars": 100}, fetch=broken)
        self.assertFalse(result["ok"])
        self.assertIn("network down", result["error"])


if __name__ == "__main__":
    unittest.main()
