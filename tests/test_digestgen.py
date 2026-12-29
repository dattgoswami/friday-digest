import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from friday_digest import digestgen, sources, store
from friday_digest.digestgen import cron_streak, keyword_score

from .util import NEXT_FRIDAY, NOW, TODAY, make_config

F = date.fromisoformat


class KeywordScoreTests(unittest.TestCase):
    KEYWORDS = ["continual learning", "agent memory", "rl"]

    def test_title_hits_weigh_double(self):
        self.assertEqual(
            keyword_score("Continual Learning for Agents", "", self.KEYWORDS), 2
        )
        self.assertEqual(
            keyword_score("", "we study continual learning", self.KEYWORDS), 1
        )
        self.assertEqual(
            keyword_score(
                "Continual learning survey", "continual learning is nice", self.KEYWORDS
            ),
            3,
        )

    def test_short_keyword_respects_word_boundaries(self):
        self.assertEqual(keyword_score("A world model", "", self.KEYWORDS), 0)
        self.assertEqual(keyword_score("RL at scale", "", self.KEYWORDS), 2)

    def test_no_match(self):
        self.assertEqual(keyword_score("Quantum solvers", "lattice qcd", self.KEYWORDS), 0)


class StreakTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(cron_streak([], TODAY), 0)

    def test_single_recent_cron(self):
        self.assertEqual(cron_streak([(F("2026-07-10"), "cron")], TODAY), 1)

    def test_four_consecutive(self):
        runs = [
            (F("2026-06-19"), "cron"),
            (F("2026-06-26"), "cron"),
            (F("2026-07-03"), "cron"),
            (F("2026-07-10"), "cron"),
        ]
        self.assertEqual(cron_streak(runs, TODAY), 4)

    def test_gap_resets_to_recent_run_only(self):
        runs = [(F("2026-06-26"), "cron"), (F("2026-07-10"), "cron")]
        self.assertEqual(cron_streak(runs, TODAY), 1)

    def test_missed_latest_friday_breaks(self):
        self.assertEqual(cron_streak([(F("2026-07-03"), "cron")], TODAY), 0)

    def test_manual_friday_does_not_count(self):
        runs = [(F("2026-07-03"), "cron"), (F("2026-07-10"), "manual")]
        self.assertEqual(cron_streak(runs, TODAY), 0)

    def test_manual_rerun_on_cron_friday_is_harmless(self):
        runs = [(F("2026-07-10"), "cron"), (F("2026-07-10"), "manual")]
        self.assertEqual(cron_streak(runs, TODAY), 1)

    def test_friday_itself_has_grace_until_cron_fires(self):
        runs = [(F("2026-07-03"), "cron"), (F("2026-07-10"), "cron")]
        self.assertEqual(cron_streak(runs, F("2026-07-17")), 2)


class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = make_config(self.root)
        self.conn = store.open_db(":memory:")
        store.add_known_repo(self.conn, "langchain-ai/langgraph", "langgraph")
        sources.scan_all(self.conn, self.cfg, now=NOW)
        sources.capture(
            self.conn,
            "https://example.com/essay",
            title="A Captured Essay",
            note="read this",
            now=NOW,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_selection_shapes(self):
        digest = digestgen.select_digest(self.conn, self.cfg, NEXT_FRIDAY, TODAY)
        # papers: 2 keyword matches out of 3 harvested
        self.assertEqual(digest.scanned["paper"], 3)
        self.assertEqual(len(digest.papers), 2)
        self.assertTrue(
            all(p.score > 0 for p in digest.papers)
        )
        self.assertGreaterEqual(digest.papers[0].score, digest.papers[-1].score)
        # repos: known excluded, sorted by stars
        titles = [r.title for r in digest.new_repos]
        self.assertEqual(titles, ["newdev/agent-memory-kit", "tiny/starter"])
        self.assertEqual(digest.known_excluded, 1)
        # captured link present
        self.assertEqual(len(digest.links), 1)
        # radar within cap
        self.assertEqual(len(digest.radar), 2)

    def test_caps_apply(self):
        self.cfg.arxiv.max_papers = 1
        self.cfg.github.max_new_repos = 1
        self.cfg.max_radar = 1
        digest = digestgen.select_digest(self.conn, self.cfg, NEXT_FRIDAY, TODAY)
        self.assertEqual(len(digest.papers), 1)
        self.assertEqual(len(digest.new_repos), 1)
        self.assertEqual(len(digest.radar), 1)
        self.assertEqual(digest.new_repos[0].title, "newdev/agent-memory-kit")

    def test_render_contains_sections_ids_and_meter(self):
        digest = digestgen.select_digest(self.conn, self.cfg, NEXT_FRIDAY, TODAY)
        md = digestgen.render_markdown(digest, self.cfg, "manual")
        self.assertIn("# The Friday Digest — July 17, 2026", md)
        self.assertIn("## 📄 Papers", md)
        self.assertIn("## 🆕 New repos", md)
        self.assertIn("## 🔗 Captured this week", md)
        self.assertIn("## 📡 Radar", md)
        self.assertIn("`id ", md)
        self.assertIn("Unlock meter:", md)
        self.assertIn("0/4", md)

    def test_generate_writes_records_and_is_idempotent(self):
        path, digest, _ = digestgen.generate(
            self.conn, self.cfg, generated_by="manual", now=NOW
        )
        self.assertTrue(path.exists())
        self.assertEqual(path.name, "2026-07-17.md")
        runs = store.runs_list(self.conn)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["generated_by"], "manual")
        shown_first = {i.id for i in digest.all_shown()}

        # Regenerating the same Friday shows the same items (idempotent).
        _, digest2, _ = digestgen.generate(
            self.conn, self.cfg, generated_by="manual", now=NOW
        )
        self.assertEqual({i.id for i in digest2.all_shown()}, shown_first)

        # A later Friday must not repeat them.
        _, digest3, _ = digestgen.generate(
            self.conn,
            self.cfg,
            generated_by="manual",
            now=NOW,
            date_override=NEXT_FRIDAY.replace(day=24),
        )
        self.assertEqual(digest3.all_shown(), [])

    def test_dry_run_records_nothing(self):
        _, _, md = digestgen.generate(
            self.conn, self.cfg, generated_by="manual", now=NOW, dry=True
        )
        self.assertIn("The Friday Digest", md)
        self.assertEqual(store.runs_list(self.conn), [])
        self.assertFalse((self.root / "digests").exists())

    def test_cron_run_advances_meter_in_written_file(self):
        path, digest, _ = digestgen.generate(
            self.conn, self.cfg, generated_by="cron", now=NOW
        )
        self.assertEqual(digest.streak, 1)
        self.assertIn("●○○○ 1/4", path.read_text())


if __name__ == "__main__":
    unittest.main()
