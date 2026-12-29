import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from friday_digest import sources, store

from .util import NOW, fixture_url, make_config


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = make_config(self.root)
        self.conn = store.open_db(":memory:")

    def tearDown(self):
        self.tmp.cleanup()

    def test_arxiv_scan_filters_by_lookback(self):
        report = sources.scan_arxiv(self.conn, self.cfg, NOW)
        self.assertTrue(report.ok)
        # 4 entries in the fixture, one is from last month
        self.assertEqual(report.new, 3)
        rows = self.conn.execute("SELECT * FROM items WHERE kind='paper'").fetchall()
        urls = {r["url"] for r in rows}
        self.assertIn("https://arxiv.org/abs/2507.04321", urls)  # canonicalized
        self.assertNotIn("https://arxiv.org/abs/2506.09999", urls)

    def test_github_search_marks_known_and_skips_forks(self):
        store.add_known_repo(self.conn, "langchain-ai/langgraph", "langgraph")
        reports = sources.scan_github_searches(self.conn, self.cfg, NOW)
        self.assertEqual(len(reports), 1)
        report = reports[0]
        self.assertTrue(report.ok)
        self.assertEqual(report.new, 3)  # fork skipped
        self.assertIn("1 already in your index", report.note)
        rows = self.conn.execute("SELECT * FROM items WHERE kind='repo'").fetchall()
        known_flags = {r["title"]: "known" in (r["extra"] or "") and '"known": true' in r["extra"] for r in rows}
        self.assertTrue(known_flags["langchain-ai/langgraph"])
        self.assertFalse(known_flags["newdev/agent-memory-kit"])

    def test_releases_scan(self):
        self.cfg.github.api_base = fixture_url("github_releases.json")
        self.cfg.github.watch = ["SakanaAI/ShinkaEvolve"]
        report = sources.scan_github_releases(self.conn, self.cfg, NOW)
        self.assertTrue(report.ok)
        # recent release + recent prerelease; old + draft excluded
        self.assertEqual(report.new, 2)
        rows = self.conn.execute("SELECT * FROM items WHERE kind='release'").fetchall()
        titles = {r["title"] for r in rows}
        self.assertIn("SakanaAI/ShinkaEvolve ShinkaEvolve 0.4.0", titles)

    def test_radar_scan_and_rescan_dedupe(self):
        reports = sources.scan_radar(self.conn, self.cfg, NOW)
        self.assertEqual(reports[0].new, 2)
        again = sources.scan_radar(self.conn, self.cfg, NOW)
        self.assertEqual(again[0].new, 0)
        self.assertEqual(again[0].dupes, 2)

    def test_radar_strips_tracking_params(self):
        sources.scan_radar(self.conn, self.cfg, NOW)
        row = self.conn.execute(
            "SELECT * FROM items WHERE url LIKE '%agent-harness%'"
        ).fetchone()
        self.assertEqual(row["url"], "https://blog.example.com/agent-harness")

    def test_scan_all_aggregates_and_survives_broken_source(self):
        self.cfg.arxiv.api_base = fixture_url("does-not-exist.atom")
        reports = sources.scan_all(self.conn, self.cfg, now=NOW)
        arxiv = next(r for r in reports if r.source == "arXiv")
        self.assertFalse(arxiv.ok)
        blog = next(r for r in reports if r.source == "Blog")
        self.assertTrue(blog.ok)

    def test_capture_with_title_needs_no_network(self):
        item_id, created, title = sources.capture(
            self.conn,
            "https://example.com/essay?utm_source=x",
            note="for the harness chapter",
            title="A Good Essay",
            now=NOW,
        )
        self.assertTrue(created)
        self.assertEqual(title, "A Good Essay")
        row = store.get_item(self.conn, item_id)
        self.assertEqual(row["url"], "https://example.com/essay")
        self.assertEqual(row["kind"], "link")
        self.assertEqual(row["note"], "for the harness chapter")

    def test_capture_duplicate_keeps_existing_but_fills_note(self):
        first_id, _, _ = sources.capture(
            self.conn, "https://example.com/e", title="E", now=NOW
        )
        second_id, created, _ = sources.capture(
            self.conn, "https://example.com/e", title="E2", note="late note", now=NOW
        )
        self.assertFalse(created)
        self.assertEqual(first_id, second_id)
        self.assertEqual(store.get_item(self.conn, first_id)["note"], "late note")


if __name__ == "__main__":
    unittest.main()
