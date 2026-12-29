import unittest
from datetime import date, datetime, timezone

from friday_digest.textutils import (
    canonicalize_url,
    display_date,
    inline_markdown_to_html,
    last_friday_before,
    next_friday,
    parse_date,
    slugify,
    strip_html,
    truncate,
)


class ParseDateTests(unittest.TestCase):
    def test_rfc822(self):
        dt = parse_date("Thu, 09 Jul 2026 12:00:00 GMT")
        self.assertEqual(dt, datetime(2026, 7, 9, 12, 0, tzinfo=timezone.utc))

    def test_rfc822_with_offset(self):
        dt = parse_date("Thu, 09 Jul 2026 12:00:00 -0600")
        self.assertEqual(dt, datetime(2026, 7, 9, 18, 0, tzinfo=timezone.utc))

    def test_iso_zulu(self):
        dt = parse_date("2026-07-09T08:00:00Z")
        self.assertEqual(dt, datetime(2026, 7, 9, 8, 0, tzinfo=timezone.utc))

    def test_iso_naive_assumed_utc(self):
        dt = parse_date("2026-07-09T08:00:00")
        self.assertEqual(dt.tzinfo, timezone.utc)

    def test_date_only(self):
        dt = parse_date("2026-07-09")
        self.assertEqual(dt.date(), date(2026, 7, 9))

    def test_garbage_and_empty(self):
        self.assertIsNone(parse_date("not a date at all"))
        self.assertIsNone(parse_date(""))
        self.assertIsNone(parse_date(None))


class FridayMathTests(unittest.TestCase):
    def test_next_friday_from_saturday(self):
        self.assertEqual(next_friday(date(2026, 7, 11)), date(2026, 7, 17))

    def test_next_friday_on_friday_is_today(self):
        self.assertEqual(next_friday(date(2026, 7, 10)), date(2026, 7, 10))

    def test_last_friday_before_saturday(self):
        self.assertEqual(last_friday_before(date(2026, 7, 11)), date(2026, 7, 10))

    def test_last_friday_before_friday_is_previous_week(self):
        self.assertEqual(last_friday_before(date(2026, 7, 17)), date(2026, 7, 10))


class CanonicalizeTests(unittest.TestCase):
    def test_strips_tracking_and_fragment(self):
        url = "HTTPS://Blog.Example.com/post?utm_source=rss&b=2&a=1&fbclid=xyz#frag"
        self.assertEqual(
            canonicalize_url(url), "https://blog.example.com/post?a=1&b=2"
        )

    def test_default_port_dropped(self):
        self.assertEqual(
            canonicalize_url("https://example.com:443/x"), "https://example.com/x"
        )
        self.assertEqual(
            canonicalize_url("http://example.com:8080/x"), "http://example.com:8080/x"
        )

    def test_arxiv_version_normalized(self):
        self.assertEqual(
            canonicalize_url("http://arxiv.org/abs/2507.04321v3"),
            "https://arxiv.org/abs/2507.04321",
        )

    def test_non_http_passthrough(self):
        self.assertEqual(canonicalize_url("mailto:a@b.c"), "mailto:a@b.c")


class TextTests(unittest.TestCase):
    def test_strip_html(self):
        self.assertEqual(
            strip_html("<p>Hello &amp; <script>bad()</script><b>world</b></p>"),
            "Hello & world",
        )

    def test_truncate_word_boundary(self):
        out = truncate("alpha beta gamma delta", 12)
        self.assertTrue(out.endswith("…"))
        self.assertLessEqual(len(out), 12)

    def test_inline_markdown(self):
        html = inline_markdown_to_html(
            'See [the paper](https://x.y/z?a=1&b=2) — **bold** *em* `code` <script>'
        )
        self.assertIn('<a href="https://x.y/z?a=1&amp;b=2">the paper</a>', html)
        self.assertIn("<strong>bold</strong>", html)
        self.assertIn("<em>em</em>", html)
        self.assertIn("<code>code</code>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_slugify(self):
        self.assertEqual(slugify("Hello, World! 2026"), "hello-world-2026")

    def test_display_date(self):
        self.assertEqual(display_date(date(2026, 7, 17)), "July 17, 2026")


if __name__ == "__main__":
    unittest.main()
