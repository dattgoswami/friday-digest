import unittest
from datetime import datetime, timezone
from pathlib import Path

from friday_digest.feedparse import FeedParseError, parse_feed

from .util import FIXTURES


def load(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class Rss2Tests(unittest.TestCase):
    def setUp(self):
        self.feed = parse_feed(load("rss2.xml"), base_url="https://blog.example.com/")

    def test_feed_title(self):
        self.assertEqual(self.feed.title, "Example Engineering Blog")

    def test_linkless_item_skipped(self):
        self.assertEqual(len(self.feed.entries), 2)

    def test_entities_and_tags_cleaned(self):
        first = self.feed.entries[0]
        self.assertEqual(first.title, "AT&T’s new agent harness")
        self.assertEqual(
            first.published, datetime(2026, 7, 9, 12, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(first.authors, ["Casey Writer"])
        # description wins over content:encoded in our ordering
        self.assertIn("write-up", first.summary)

    def test_script_stripped_from_summary(self):
        second = self.feed.entries[1]
        self.assertIsNone(second.published)
        self.assertNotIn("alert", second.summary)
        self.assertIn("No pubDate", second.summary)


class AtomTests(unittest.TestCase):
    def setUp(self):
        self.feed = parse_feed(load("atom.xml"), base_url="https://atom.example.org/feed")

    def test_html_title_decoded(self):
        self.assertEqual(self.feed.entries[0].title, "Fast & curious agents")

    def test_relative_alternate_link_resolved(self):
        self.assertEqual(
            self.feed.entries[0].url, "https://atom.example.org/posts/fast-agents"
        )

    def test_fallback_to_first_link_and_xhtml_content(self):
        second = self.feed.entries[1]
        self.assertEqual(second.url, "https://atom.example.org/posts/self-only")
        self.assertIn("Mixed", second.summary)

    def test_updated_used_when_no_published(self):
        self.assertEqual(
            self.feed.entries[0].published,
            datetime(2026, 7, 10, 6, 0, tzinfo=timezone.utc),
        )


class ArxivTests(unittest.TestCase):
    def setUp(self):
        self.feed = parse_feed(load("arxiv.atom"), base_url="https://export.arxiv.org/")

    def test_entries_and_categories(self):
        self.assertEqual(len(self.feed.entries), 4)
        first = self.feed.entries[0]
        self.assertEqual(first.categories, ["cs.LG", "cs.AI"])
        self.assertEqual(len(first.authors), 4)
        self.assertTrue(first.url.startswith("http://arxiv.org/abs/2507.04321"))


class RdfTests(unittest.TestCase):
    def test_rdf_parses(self):
        feed = parse_feed(load("rdf.xml"), base_url="https://rdf.example.net/")
        self.assertEqual(feed.title, "RDF Site")
        self.assertEqual(len(feed.entries), 1)
        self.assertEqual(feed.entries[0].url, "https://rdf.example.net/story-one")
        self.assertEqual(
            feed.entries[0].published,
            datetime(2026, 7, 10, 15, 30, tzinfo=timezone.utc),
        )


class ErrorTests(unittest.TestCase):
    def test_not_xml(self):
        with self.assertRaises(FeedParseError):
            parse_feed(b"this is not xml")

    def test_unknown_root(self):
        with self.assertRaises(FeedParseError):
            parse_feed(b"<html><body>nope</body></html>")


if __name__ == "__main__":
    unittest.main()
