"""SQLite state: harvested items, the known-repo index, digest runs, issues."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

from .textutils import iso, now_utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id            INTEGER PRIMARY KEY,
    url           TEXT NOT NULL UNIQUE,
    original_url  TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('paper','repo','release','link','radar')),
    title         TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT '',
    summary       TEXT NOT NULL DEFAULT '',
    authors       TEXT NOT NULL DEFAULT '[]',
    extra         TEXT NOT NULL DEFAULT '{}',
    published_at  TEXT,
    fetched_at    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','kept')),
    note          TEXT NOT NULL DEFAULT '',
    blurb         TEXT NOT NULL DEFAULT '',
    is_featured   INTEGER NOT NULL DEFAULT 0,
    kept_at       TEXT,
    issue_id      INTEGER REFERENCES issues(id),
    digest_date   TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_kind ON items(kind, published_at);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);

CREATE TABLE IF NOT EXISTS known_repos (
    id         INTEGER PRIMARY KEY,
    full_name  TEXT UNIQUE,
    name       TEXT NOT NULL COLLATE NOCASE,
    source     TEXT NOT NULL DEFAULT '',
    added_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_known_name ON known_repos(name);

CREATE TABLE IF NOT EXISTS feed_state (
    url             TEXT PRIMARY KEY,
    etag            TEXT,
    last_modified   TEXT,
    last_fetched_at TEXT,
    last_status     TEXT,
    last_error      TEXT
);

CREATE TABLE IF NOT EXISTS digest_runs (
    id           INTEGER PRIMARY KEY,
    issue_date   TEXT NOT NULL,
    generated_by TEXT NOT NULL CHECK (generated_by IN ('cron','manual')),
    created_at   TEXT NOT NULL,
    path         TEXT NOT NULL DEFAULT '',
    stats        TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS issues (
    id           INTEGER PRIMARY KEY,
    number       INTEGER NOT NULL UNIQUE,
    date         TEXT NOT NULL,
    title        TEXT NOT NULL DEFAULT '',
    intro        TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published')),
    subject      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    published_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_draft ON issues(status) WHERE status = 'draft';

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def open_db(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', '1')"
    )
    conn.commit()
    return conn


# ---------------------------------------------------------------- items

def add_item(
    conn: sqlite3.Connection,
    *,
    url: str,
    original_url: str,
    kind: str,
    title: str,
    source: str = "",
    summary: str = "",
    authors: list[str] | None = None,
    extra: dict | None = None,
    published: datetime | None = None,
    fetched: datetime | None = None,
    note: str = "",
) -> tuple[int, bool]:
    """Insert an item unless its canonical URL is already known.

    Returns (item_id, created).
    """
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO items
            (url, original_url, kind, title, source, summary, authors, extra,
             published_at, fetched_at, note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            url,
            original_url,
            kind,
            title,
            source,
            summary,
            json.dumps(authors or []),
            json.dumps(extra or {}),
            iso(published),
            iso(fetched or now_utc()),
            note,
        ),
    )
    if cur.rowcount:
        conn.commit()
        return cur.lastrowid, True
    row = conn.execute("SELECT id FROM items WHERE url = ?", (url,)).fetchone()
    return row["id"], False


def get_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def items_in_window(
    conn: sqlite3.Connection, start: datetime, end: datetime
) -> list[sqlite3.Row]:
    """Items belonging to the week [start, end): dated items by published_at,
    undated items (captured links, some feeds) by fetched_at."""
    return conn.execute(
        """
        SELECT * FROM items
        WHERE (published_at IS NOT NULL AND published_at >= ? AND published_at < ?)
           OR (published_at IS NULL AND fetched_at >= ? AND fetched_at < ?)
        ORDER BY COALESCE(published_at, fetched_at) DESC
        """,
        (iso(start), iso(end), iso(start), iso(end)),
    ).fetchall()


def digest_candidates(
    conn: sqlite3.Connection, start: datetime, end: datetime, issue_date: date
) -> list[sqlite3.Row]:
    """Window items not yet shown in a digest — except those shown for this
    same issue date, so regenerating a Friday is idempotent."""
    return conn.execute(
        """
        SELECT * FROM items
        WHERE ((published_at IS NOT NULL AND published_at >= ? AND published_at < ?)
            OR (published_at IS NULL AND fetched_at >= ? AND fetched_at < ?))
          AND (digest_date IS NULL OR digest_date = ?)
        ORDER BY COALESCE(published_at, fetched_at) DESC
        """,
        (iso(start), iso(end), iso(start), iso(end), issue_date.isoformat()),
    ).fetchall()


def mark_digested(
    conn: sqlite3.Connection, ids: list[int], issue_date: date
) -> None:
    conn.executemany(
        "UPDATE items SET digest_date = ? WHERE id = ?",
        [(issue_date.isoformat(), i) for i in ids],
    )
    conn.commit()


def items_recent(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 30,
) -> list[sqlite3.Row]:
    clauses, params = [], []
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    return conn.execute(
        f"""
        SELECT * FROM items {where}
        ORDER BY COALESCE(published_at, fetched_at) DESC LIMIT ?
        """,
        params,
    ).fetchall()


def keep_items(conn: sqlite3.Connection, ids: list[int]) -> None:
    ts = iso(now_utc())
    conn.executemany(
        "UPDATE items SET status = 'kept', kept_at = ? WHERE id = ?",
        [(ts, i) for i in ids],
    )
    conn.commit()


def unkeep_item(conn: sqlite3.Connection, item_id: int) -> None:
    conn.execute(
        """
        UPDATE items SET status = 'new', kept_at = NULL, is_featured = 0,
                         issue_id = NULL
        WHERE id = ?
        """,
        (item_id,),
    )
    conn.commit()


def set_blurb(conn: sqlite3.Connection, item_id: int, blurb: str) -> None:
    conn.execute("UPDATE items SET blurb = ? WHERE id = ?", (blurb, item_id))
    conn.commit()


def set_featured(conn: sqlite3.Connection, item_id: int, on: bool = True) -> None:
    """There is one lead story: featuring an item un-features every other item
    that is not frozen inside a published issue."""
    if on:
        conn.execute(
            """
            UPDATE items SET is_featured = 0
            WHERE is_featured = 1 AND (issue_id IS NULL OR issue_id IN
                (SELECT id FROM issues WHERE status = 'draft'))
            """
        )
    conn.execute(
        "UPDATE items SET is_featured = ? WHERE id = ?", (1 if on else 0, item_id)
    )
    conn.commit()


def kept_unassigned(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT * FROM items WHERE status = 'kept' AND issue_id IS NULL
        ORDER BY kept_at
        """
    ).fetchall()


def counts_by_kind_since(
    conn: sqlite3.Connection, start: datetime
) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT kind, COUNT(*) AS n FROM items
        WHERE COALESCE(published_at, fetched_at) >= ?
        GROUP BY kind
        """,
        (iso(start),),
    ).fetchall()
    return {r["kind"]: r["n"] for r in rows}


# ---------------------------------------------------------------- known repos

def add_known_repo(
    conn: sqlite3.Connection, full_name: str | None, name: str, source: str = ""
) -> bool:
    """Record a repo as already-in-your-index. Returns True if newly added."""
    name = name.strip()
    if full_name:
        full_name = full_name.strip().strip("/")
        cur = conn.execute(
            "INSERT OR IGNORE INTO known_repos (full_name, name, source, added_at)"
            " VALUES (?, ?, ?, ?)",
            (full_name, name or full_name.split("/")[-1], source, iso(now_utc())),
        )
        conn.commit()
        return bool(cur.rowcount)
    if not name:
        return False
    exists = conn.execute(
        "SELECT 1 FROM known_repos WHERE name = ? LIMIT 1", (name,)
    ).fetchone()
    if exists:
        return False
    conn.execute(
        "INSERT INTO known_repos (full_name, name, source, added_at) VALUES (NULL, ?, ?, ?)",
        (name, source, iso(now_utc())),
    )
    conn.commit()
    return True


def known_repo_exists(
    conn: sqlite3.Connection, full_name: str | None = None, name: str | None = None
) -> bool:
    if full_name:
        row = conn.execute(
            "SELECT 1 FROM known_repos WHERE full_name = ? COLLATE NOCASE LIMIT 1",
            (full_name,),
        ).fetchone()
        if row:
            return True
    if name:
        row = conn.execute(
            "SELECT 1 FROM known_repos WHERE name = ? LIMIT 1", (name,)
        ).fetchone()
        if row:
            return True
    return False


def known_repo_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM known_repos").fetchone()["n"]


def known_repo_list(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM known_repos ORDER BY COALESCE(full_name, name) COLLATE NOCASE"
    ).fetchall()


# ---------------------------------------------------------------- feed state

def get_feed_state(conn: sqlite3.Connection, url: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM feed_state WHERE url = ?", (url,)).fetchone()


def save_feed_state(
    conn: sqlite3.Connection,
    url: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    status: str = "",
    error: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO feed_state (url, etag, last_modified, last_fetched_at,
                                last_status, last_error)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET
            etag = COALESCE(excluded.etag, feed_state.etag),
            last_modified = COALESCE(excluded.last_modified, feed_state.last_modified),
            last_fetched_at = excluded.last_fetched_at,
            last_status = excluded.last_status,
            last_error = excluded.last_error
        """,
        (url, etag, last_modified, iso(now_utc()), status, error),
    )
    conn.commit()


# ---------------------------------------------------------------- digest runs

def record_run(
    conn: sqlite3.Connection,
    issue_date: date,
    generated_by: str,
    path: str,
    stats: dict,
) -> None:
    conn.execute(
        "INSERT INTO digest_runs (issue_date, generated_by, created_at, path, stats)"
        " VALUES (?, ?, ?, ?, ?)",
        (issue_date.isoformat(), generated_by, iso(now_utc()), path, json.dumps(stats)),
    )
    conn.commit()


def runs_list(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM digest_runs ORDER BY issue_date DESC, created_at DESC"
    ).fetchall()


# ---------------------------------------------------------------- issues

def draft_issue(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM issues WHERE status = 'draft'").fetchone()


def get_issue(conn: sqlite3.Connection, issue_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()


def next_issue_number(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT MAX(number) AS n FROM issues").fetchone()
    return (row["n"] or 0) + 1


def create_issue(
    conn: sqlite3.Connection, *, number: int, issue_date: date, title: str, intro: str
) -> int:
    cur = conn.execute(
        "INSERT INTO issues (number, date, title, intro, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (number, issue_date.isoformat(), title, intro, iso(now_utc())),
    )
    conn.commit()
    return cur.lastrowid


def update_issue(conn: sqlite3.Connection, issue_id: int, **fields) -> None:
    allowed = {"title", "intro", "date", "subject"}
    sets, params = [], []
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"cannot update issue field {key!r}")
        sets.append(f"{key} = ?")
        params.append(value)
    if not sets:
        return
    params.append(issue_id)
    conn.execute(f"UPDATE issues SET {', '.join(sets)} WHERE id = ?", params)
    conn.commit()


def assign_to_issue(conn: sqlite3.Connection, ids: list[int], issue_id: int) -> None:
    conn.executemany(
        "UPDATE items SET issue_id = ? WHERE id = ?", [(issue_id, i) for i in ids]
    )
    conn.commit()


def issue_items(conn: sqlite3.Connection, issue_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM items WHERE issue_id = ? ORDER BY kept_at, id", (issue_id,)
    ).fetchall()


def publish_issue(conn: sqlite3.Connection, issue_id: int, subject: str) -> None:
    conn.execute(
        "UPDATE issues SET status = 'published', published_at = ?, subject = ?"
        " WHERE id = ?",
        (iso(now_utc()), subject, issue_id),
    )
    conn.commit()


def issues_list(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM issues ORDER BY number").fetchall()
