import sqlite3
import unittest
from datetime import date, timedelta, timezone

from friday_digest import store

from .util import NOW


def db():
    return store.open_db(":memory:")


def add(conn, url, **kw):
    defaults = dict(
        url=url,
        original_url=url,
        kind="radar",
        title=f"Item {url}",
        fetched=NOW,
    )
    defaults.update(kw)
    return store.add_item(conn, **defaults)


class ItemTests(unittest.TestCase):
    def test_dedupe_by_canonical_url(self):
        conn = db()
        id1, created1 = add(conn, "https://a.example/x")
        id2, created2 = add(conn, "https://a.example/x", title="Different title")
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(id1, id2)

    def test_keep_and_unkeep(self):
        conn = db()
        item_id, _ = add(conn, "https://a.example/keepme")
        store.keep_items(conn, [item_id])
        row = store.get_item(conn, item_id)
        self.assertEqual(row["status"], "kept")
        self.assertIsNotNone(row["kept_at"])
        store.unkeep_item(conn, item_id)
        row = store.get_item(conn, item_id)
        self.assertEqual(row["status"], "new")
        self.assertIsNone(row["kept_at"])
        self.assertIsNone(row["issue_id"])

    def test_featured_is_exclusive(self):
        conn = db()
        a, _ = add(conn, "https://a.example/1")
        b, _ = add(conn, "https://a.example/2")
        store.keep_items(conn, [a, b])
        store.set_featured(conn, a)
        store.set_featured(conn, b)
        self.assertEqual(store.get_item(conn, a)["is_featured"], 0)
        self.assertEqual(store.get_item(conn, b)["is_featured"], 1)

    def test_featured_in_published_issue_is_frozen(self):
        conn = db()
        a, _ = add(conn, "https://a.example/old-lead")
        store.keep_items(conn, [a])
        store.set_featured(conn, a)
        issue_id = store.create_issue(
            conn, number=1, issue_date=date(2026, 7, 10), title="", intro=""
        )
        store.assign_to_issue(conn, [a], issue_id)
        store.publish_issue(conn, issue_id, "subject")
        b, _ = add(conn, "https://a.example/new-lead")
        store.keep_items(conn, [b])
        store.set_featured(conn, b)
        self.assertEqual(store.get_item(conn, a)["is_featured"], 1)  # untouched
        self.assertEqual(store.get_item(conn, b)["is_featured"], 1)


class WindowTests(unittest.TestCase):
    def test_window_uses_published_then_fetched(self):
        conn = db()
        inside, _ = add(conn, "https://w.example/in", published=NOW - timedelta(days=1))
        outside, _ = add(
            conn, "https://w.example/out", published=NOW - timedelta(days=30)
        )
        undated, _ = add(conn, "https://w.example/undated")  # fetched = NOW
        start, end = NOW - timedelta(days=7), NOW + timedelta(days=1)
        got = {r["id"] for r in store.items_in_window(conn, start, end)}
        self.assertEqual(got, {inside, undated})

    def test_digest_candidates_respects_digest_date(self):
        conn = db()
        a, _ = add(conn, "https://w.example/a", published=NOW - timedelta(days=1))
        b, _ = add(conn, "https://w.example/b", published=NOW - timedelta(days=1))
        start, end = NOW - timedelta(days=7), NOW + timedelta(days=1)
        friday = date(2026, 7, 17)
        store.mark_digested(conn, [a], friday)
        # same issue date: both still visible (idempotent regeneration)
        got = {r["id"] for r in store.digest_candidates(conn, start, end, friday)}
        self.assertEqual(got, {a, b})
        # a later issue: the already-shown item is excluded
        got = {
            r["id"]
            for r in store.digest_candidates(
                conn, start, end, friday + timedelta(days=7)
            )
        }
        self.assertEqual(got, {b})


class KnownRepoTests(unittest.TestCase):
    def test_full_name_matching_case_insensitive(self):
        conn = db()
        self.assertTrue(store.add_known_repo(conn, "OpenHands/OpenHands", "OpenHands"))
        self.assertFalse(store.add_known_repo(conn, "OpenHands/OpenHands", "OpenHands"))
        self.assertTrue(store.known_repo_exists(conn, full_name="openhands/openhands"))

    def test_name_only_matching(self):
        conn = db()
        store.add_known_repo(conn, None, "langgraph")
        self.assertTrue(store.known_repo_exists(conn, name="LangGraph"))
        self.assertFalse(store.known_repo_exists(conn, name="unheard-of"))
        self.assertFalse(store.add_known_repo(conn, None, "LANGGRAPH"))


class IssueTests(unittest.TestCase):
    def test_single_draft_enforced(self):
        conn = db()
        store.create_issue(conn, number=1, issue_date=date(2026, 7, 17), title="", intro="")
        with self.assertRaises(sqlite3.IntegrityError):
            store.create_issue(
                conn, number=2, issue_date=date(2026, 7, 24), title="", intro=""
            )

    def test_publish_allows_next_draft(self):
        conn = db()
        first = store.create_issue(
            conn, number=1, issue_date=date(2026, 7, 17), title="", intro=""
        )
        store.publish_issue(conn, first, "subject one")
        second = store.create_issue(
            conn, number=2, issue_date=date(2026, 7, 24), title="", intro=""
        )
        self.assertEqual(store.draft_issue(conn)["id"], second)
        self.assertEqual(store.next_issue_number(conn), 3)


class RunTests(unittest.TestCase):
    def test_record_and_list(self):
        conn = db()
        store.record_run(conn, date(2026, 7, 10), "cron", "digests/2026-07-10.md", {"papers_shown": 3})
        store.record_run(conn, date(2026, 7, 17), "manual", "digests/2026-07-17.md", {})
        runs = store.runs_list(conn)
        self.assertEqual(runs[0]["issue_date"], "2026-07-17")
        self.assertEqual(runs[1]["generated_by"], "cron")


if __name__ == "__main__":
    unittest.main()
