import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from friday_digest import UserError, newsletter, sources, store, templates
from friday_digest.newsletter import LockedError

from .util import LAST_FRIDAY, NOW, TODAY, make_config


def seed_cron_streak(conn, weeks=4, end=LAST_FRIDAY):
    for i in range(weeks):
        d = end - timedelta(days=7 * (weeks - 1 - i))
        store.record_run(conn, d, "cron", f"digests/{d}.md", {"papers_scanned": 200 + i, "papers_shown": 10})


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.cfg = make_config(Path(self.tmp.name))
        self.conn = store.open_db(":memory:")

    def tearDown(self):
        self.tmp.cleanup()

    def test_locked_without_streak(self):
        with self.assertRaises(LockedError) as ctx:
            newsletter.build(self.conn, self.cfg, now=NOW)
        self.assertIn("0/4", str(ctx.exception))

    def test_locked_with_partial_streak(self):
        seed_cron_streak(self.conn, weeks=2)
        with self.assertRaises(LockedError) as ctx:
            newsletter.build(self.conn, self.cfg, now=NOW)
        self.assertIn("2/4", str(ctx.exception))

    def test_override_bypasses(self):
        item, _ = store.add_item(
            self.conn,
            url="https://x.example/a",
            original_url="https://x.example/a",
            kind="link",
            title="Kept thing",
            fetched=NOW,
        )
        store.keep_items(self.conn, [item])
        issue, bundle, md, html = newsletter.build(
            self.conn, self.cfg, override=True, now=NOW
        )
        self.assertEqual(issue["number"], 1)

    def test_unlocked_after_four_cron_fridays(self):
        seed_cron_streak(self.conn, weeks=4)
        item, _ = store.add_item(
            self.conn,
            url="https://x.example/a",
            original_url="https://x.example/a",
            kind="link",
            title="Kept thing",
            fetched=NOW,
        )
        store.keep_items(self.conn, [item])
        issue, *_ = newsletter.build(self.conn, self.cfg, now=NOW)
        self.assertEqual(issue["date"], "2026-07-17")


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = make_config(self.root)
        self.cfg.name = "The Friday Digest"
        self.cfg.author = "Datt Goswami"
        self.conn = store.open_db(":memory:")
        seed_cron_streak(self.conn, weeks=4)
        sources.scan_all(self.conn, self.cfg, now=NOW)
        rows = self.conn.execute(
            "SELECT id, kind, title FROM items ORDER BY id"
        ).fetchall()
        self.by_title = {r["title"]: r["id"] for r in rows}

    def tearDown(self):
        self.tmp.cleanup()

    def _keep_some(self):
        paper = self.by_title["Continual Learning for Coding Agents via Episodic Replay"]
        repo = self.by_title["newdev/agent-memory-kit"]
        store.keep_items(self.conn, [paper, repo])
        store.set_blurb(self.conn, paper, "The **replay** result matters for [cl-agent](https://github.com/dattgoswami/cl-agent).")
        store.set_featured(self.conn, paper)
        return paper, repo

    def test_empty_build_refuses(self):
        with self.assertRaises(UserError):
            newsletter.build(self.conn, self.cfg, now=NOW)

    def test_build_bundle_and_files(self):
        paper, repo = self._keep_some()
        # the digest run for this Friday provides the ledger's receipts
        store.record_run(
            self.conn,
            date(2026, 7, 17),
            "cron",
            "digests/2026-07-17.md",
            {"papers_scanned": 214, "papers_shown": 12, "repos_found": 31},
        )
        issue, bundle, md_path, html_path = newsletter.build(
            self.conn,
            self.cfg,
            intro="One page, once a week.",
            now=NOW,
        )
        self.assertEqual(issue["number"], 1)
        self.assertIsNotNone(bundle.featured)
        self.assertEqual(bundle.featured.id, paper)
        # featured item is pulled out of its section
        section_titles = [t for _, items in bundle.sections for t in (i.title for i in items)]
        self.assertNotIn(
            "Continual Learning for Coding Agents via Episodic Replay", section_titles
        )
        self.assertIn("newdev/agent-memory-kit", section_titles)
        self.assertTrue(md_path.exists())
        self.assertTrue(html_path.exists())
        # the ledger uses the digest run's receipts for that Friday
        run_stats_segment = [num for num, _ in bundle.ledger]
        self.assertTrue(any("→" in n for n in run_stats_segment))

    def test_rebuild_adopts_new_keeps(self):
        self._keep_some()
        newsletter.build(self.conn, self.cfg, now=NOW)
        extra = self.by_title["tiny/starter"]
        store.keep_items(self.conn, [extra])
        issue, bundle, *_ = newsletter.build(self.conn, self.cfg, now=NOW)
        self.assertEqual(issue["number"], 1)  # same draft
        titles = [t for _, items in bundle.sections for t in (i.title for i in items)]
        self.assertIn("tiny/starter", titles)

    def test_html_render_escapes_and_includes(self):
        paper, repo = self._keep_some()
        issue, bundle, _, html_path = newsletter.build(
            self.conn, self.cfg, intro="Hello <world> & co.", now=NOW
        )
        html = html_path.read_text()
        self.assertIn("THE WEEK, FILTERED", html)
        self.assertIn("Hello &lt;world&gt; &amp; co.", html)
        self.assertIn("Featured", html)
        self.assertIn("<strong>replay</strong>", html)  # blurb mini-markdown
        self.assertIn('href="https://github.com/dattgoswami/cl-agent"', html)
        self.assertIn("Datt Goswami", html)

    def test_subject_and_publish_freeze(self):
        paper, repo = self._keep_some()
        newsletter.build(self.conn, self.cfg, now=NOW)
        issue, subject, *_ = newsletter.publish(self.conn, self.cfg, now=NOW)
        self.assertEqual(subject, "The Friday Digest #1 — July 17, 2026")
        self.assertEqual(issue["status"], "published")
        # frozen: keeping into a published issue is guarded at the CLI, and
        # a new build starts issue 2
        extra = self.by_title["tiny/starter"]
        store.keep_items(self.conn, [extra])
        issue2, *_ = newsletter.build(self.conn, self.cfg, now=NOW)
        self.assertEqual(issue2["number"], 2)

    def test_text_render(self):
        self._keep_some()
        issue, bundle, *_ = newsletter.build(self.conn, self.cfg, now=NOW)
        text = templates.render_issue_text(bundle)
        self.assertIn("THE FRIDAY DIGEST — No. 1", text)
        self.assertIn("FEATURED", text)
        self.assertIn("https://arxiv.org/abs/2507.04321", text)


class EmailTests(unittest.TestCase):
    def test_eml_roundtrip(self):
        from email import message_from_bytes

        from friday_digest import emailer

        msg = emailer.build_email(
            subject="The Friday Digest #1",
            text="plain body",
            html="<html><body><b>html body</b></body></html>",
            from_addr="Datt <d@example.com>",
            to=["reader@example.com"],
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "issue.eml"
            emailer.write_eml(msg, path)
            parsed = message_from_bytes(path.read_bytes())
        self.assertEqual(parsed["Subject"], "The Friday Digest #1")
        parts = [p.get_content_type() for p in parsed.walk()]
        self.assertIn("text/plain", parts)
        self.assertIn("text/html", parts)

    def test_missing_recipients_rejected(self):
        from friday_digest import emailer

        with self.assertRaises(UserError):
            emailer.build_email(
                subject="s", text="t", html="h", from_addr="a@b.c", to=[]
            )


if __name__ == "__main__":
    unittest.main()
