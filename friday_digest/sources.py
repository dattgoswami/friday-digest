"""The scanners: arXiv, GitHub new repos + watched releases, radar feeds, capture.

Each scanner harvests into the items table (deduplicated by canonical URL) and
returns a small report; a failing source never blocks the others. API bases are
configurable so tests and offline demos can point at file:// fixtures.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode

from . import store
from .config import Config
from .feedparse import FeedParseError, parse_feed
from .net import FetchError, fetch, fetch_json
from .textutils import canonicalize_url, now_utc, parse_date, strip_html, truncate

# Harvest slightly more than the 7-day digest window; the digest itself
# excludes anything already shown in a previous digest.
LOOKBACK_DAYS = 10

GITHUB_API_VERSION = "2022-11-28"


@dataclass
class ScanReport:
    source: str
    new: int = 0
    dupes: int = 0
    note: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


def _cutoff(now: datetime) -> datetime:
    return now - timedelta(days=LOOKBACK_DAYS)


def _is_file_base(base: str) -> bool:
    return base.startswith("file://")


# ---------------------------------------------------------------- arXiv

_ARXIV_ID = re.compile(r"arxiv\.org/abs/(?P<id>[^?#]+)", re.I)


ARXIV_PAGE_SIZE = 200
ARXIV_PAGE_PAUSE = 3.0  # seconds; export.arxiv.org asks for this between calls


def _arxiv_pages(ax, cutoff: datetime):
    """Yield entry batches newest-first, paging until the cutoff is cleared."""
    if _is_file_base(ax.api_base):
        resp = fetch(ax.api_base)
        yield parse_feed(resp.data or b"", base_url=ax.api_base).entries
        return
    query = " OR ".join(f"cat:{c}" for c in ax.categories)
    start = 0
    while start < ax.max_results:
        url = ax.api_base + "?" + urlencode(
            {
                "search_query": query,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
                "start": start,
                "max_results": min(ARXIV_PAGE_SIZE, ax.max_results - start),
            }
        )
        resp = fetch(url)
        entries = parse_feed(resp.data or b"", base_url=url).entries
        if not entries:
            return
        yield entries
        oldest = min(
            (e.published for e in entries if e.published), default=None
        )
        if oldest is not None and oldest < cutoff:
            return
        start += len(entries)
        time.sleep(ARXIV_PAGE_PAUSE)


def scan_arxiv(conn: sqlite3.Connection, cfg: Config, now: datetime) -> ScanReport:
    report = ScanReport(source="arXiv")
    ax = cfg.arxiv
    if not ax.enabled:
        report.note = "disabled (no categories)"
        return report

    cutoff = _cutoff(now)
    entries = []
    try:
        for page in _arxiv_pages(ax, cutoff):
            entries.extend(page)
    except (FetchError, FeedParseError) as exc:
        report.error = str(exc)
        return report

    for entry in entries:
        if entry.published and entry.published < cutoff:
            continue  # pages are newest-first, but stay order-agnostic
        canonical = canonicalize_url(entry.url)
        arxiv_id = ""
        m = _ARXIV_ID.search(entry.url)
        if m:
            arxiv_id = m.group("id")
        primary = entry.categories[0] if entry.categories else ""
        _, created = store.add_item(
            conn,
            url=canonical,
            original_url=entry.url,
            kind="paper",
            title=entry.title,
            source=f"arXiv {primary}".strip(),
            summary=truncate(entry.summary, 2000),
            authors=entry.authors,
            extra={"arxiv_id": arxiv_id, "categories": entry.categories},
            published=entry.published,
            fetched=now,
        )
        report.new += created
        report.dupes += not created
    return report


# ---------------------------------------------------------------- GitHub

def _github_headers(cfg: Config) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
    }
    token = cfg.github.auth_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _github_hint(exc: FetchError) -> str:
    msg = str(exc)
    if "HTTP 403" in msg or "HTTP 429" in msg:
        msg += " (rate limited — set GITHUB_TOKEN or [github] token for higher limits)"
    return msg


def scan_github_searches(
    conn: sqlite3.Connection, cfg: Config, now: datetime
) -> list[ScanReport]:
    reports = []
    since = (now - timedelta(days=7)).date().isoformat()
    for search in cfg.github.searches:
        report = ScanReport(source=f"GitHub search: {search.name}")
        if _is_file_base(cfg.github.api_base):
            url = cfg.github.api_base
        else:
            q = f"{search.query} created:>={since}"
            url = cfg.github.api_base + "/search/repositories?" + urlencode(
                {"q": q, "sort": "stars", "order": "desc", "per_page": 30}
            )
        try:
            payload = fetch_json(url, headers=_github_headers(cfg))
        except FetchError as exc:
            report.error = _github_hint(exc)
            reports.append(report)
            continue
        repos = payload.get("items", []) if isinstance(payload, dict) else []
        known_hits = 0
        for repo in repos:
            if repo.get("fork") or repo.get("archived"):
                continue
            full_name = repo.get("full_name") or ""
            html_url = repo.get("html_url") or f"https://github.com/{full_name}"
            known = store.known_repo_exists(
                conn, full_name=full_name, name=repo.get("name") or ""
            )
            known_hits += known
            _, created = store.add_item(
                conn,
                url=canonicalize_url(html_url),
                original_url=html_url,
                kind="repo",
                title=full_name or html_url,
                source=f"GitHub search: {search.name}",
                summary=truncate(strip_html(repo.get("description") or ""), 500),
                extra={
                    "stars": repo.get("stargazers_count", 0),
                    "language": repo.get("language") or "",
                    "topics": (repo.get("topics") or [])[:6],
                    "known": bool(known),
                    "search": search.name,
                },
                published=parse_date(repo.get("created_at")),
                fetched=now,
            )
            report.new += created
            report.dupes += not created
        if known_hits:
            report.note = f"{known_hits} already in your index"
        reports.append(report)
    return reports


def scan_github_releases(
    conn: sqlite3.Connection, cfg: Config, now: datetime
) -> ScanReport:
    report = ScanReport(source="GitHub releases")
    watch = cfg.github.watch
    if not watch:
        report.note = "no watched repos"
        return report
    if len(watch) > 50 and not cfg.github.auth_token():
        report.note = "watch list >50 without a token; expect rate limits"
    cutoff = _cutoff(now)
    errors = []
    for full in watch:
        if _is_file_base(cfg.github.api_base):
            url = cfg.github.api_base
        else:
            url = f"{cfg.github.api_base}/repos/{full}/releases?per_page=5"
        try:
            releases = fetch_json(url, headers=_github_headers(cfg))
        except FetchError as exc:
            errors.append(f"{full}: {_github_hint(exc)}")
            continue
        if not isinstance(releases, list):
            continue
        for rel in releases:
            if rel.get("draft"):
                continue
            published = parse_date(rel.get("published_at"))
            if published is None or published < cutoff:
                continue
            tag = rel.get("tag_name") or ""
            name = rel.get("name") or tag
            html_url = rel.get("html_url") or f"https://github.com/{full}/releases"
            _, created = store.add_item(
                conn,
                url=canonicalize_url(html_url),
                original_url=html_url,
                kind="release",
                title=f"{full} {name}" if name else full,
                source=full,
                summary=truncate(strip_html(rel.get("body") or ""), 600),
                extra={
                    "repo": full,
                    "tag": tag,
                    "prerelease": bool(rel.get("prerelease")),
                },
                published=published,
                fetched=now,
            )
            report.new += created
            report.dupes += not created
    if errors:
        report.error = "; ".join(errors[:3]) + (
            f" (+{len(errors) - 3} more)" if len(errors) > 3 else ""
        )
    return report


# ---------------------------------------------------------------- radar feeds

def scan_radar(
    conn: sqlite3.Connection, cfg: Config, now: datetime, *, force: bool = False
) -> list[ScanReport]:
    reports = []
    cutoff = _cutoff(now)
    for feed_cfg in cfg.feeds:
        report = ScanReport(source=feed_cfg.name)
        state = store.get_feed_state(conn, feed_cfg.url)
        etag = last_modified = None
        if state is not None and not force:
            etag, last_modified = state["etag"], state["last_modified"]
        try:
            resp = fetch(feed_cfg.url, etag=etag, last_modified=last_modified)
        except FetchError as exc:
            report.error = str(exc)
            store.save_feed_state(conn, feed_cfg.url, status="error", error=str(exc))
            reports.append(report)
            continue
        if resp.status == 304:
            report.note = "not modified"
            store.save_feed_state(conn, feed_cfg.url, status="304")
            reports.append(report)
            continue
        try:
            feed = parse_feed(resp.data or b"", base_url=feed_cfg.url)
        except FeedParseError as exc:
            report.error = str(exc)
            store.save_feed_state(conn, feed_cfg.url, status="parse-error", error=str(exc))
            reports.append(report)
            continue
        for entry in feed.entries:
            if entry.published and entry.published < cutoff:
                continue
            _, created = store.add_item(
                conn,
                url=canonicalize_url(entry.url),
                original_url=entry.url,
                kind="radar",
                title=entry.title,
                source=feed_cfg.name,
                summary=truncate(entry.summary, 500),
                authors=entry.authors,
                published=entry.published,
                fetched=now,
            )
            report.new += created
            report.dupes += not created
        store.save_feed_state(
            conn,
            feed_cfg.url,
            etag=resp.header("ETag"),
            last_modified=resp.header("Last-Modified"),
            status="200",
        )
        reports.append(report)
    return reports


# ---------------------------------------------------------------- capture

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_OG_TITLE_RE = re.compile(
    r"""<meta[^>]+property=["']og:title["'][^>]+content=["'](.*?)["']""", re.I | re.S
)
_OG_TITLE_RE2 = re.compile(
    r"""<meta[^>]+content=["'](.*?)["'][^>]+property=["']og:title["']""", re.I | re.S
)


def page_title(url: str) -> str:
    """Best-effort <title>/og:title fetch for captured links."""
    try:
        resp = fetch(url, timeout=15.0)
    except FetchError:
        return ""
    if not resp.data:
        return ""
    head = resp.data[:120_000].decode("utf-8", "replace")
    for pattern in (_OG_TITLE_RE, _OG_TITLE_RE2, _TITLE_RE):
        m = pattern.search(head)
        if m:
            title = strip_html(m.group(1))
            if title:
                return title
    return ""


def capture(
    conn: sqlite3.Connection,
    url: str,
    *,
    note: str = "",
    title: str = "",
    now: datetime | None = None,
) -> tuple[int, bool, str]:
    """Capture a link deliberately (the compulsion outlet). Returns
    (item_id, created, title_used)."""
    now = now or now_utc()
    resolved = title or page_title(url) or url
    item_id, created = store.add_item(
        conn,
        url=canonicalize_url(url),
        original_url=url,
        kind="link",
        title=resolved,
        source="captured",
        note=note,
        fetched=now,
    )
    if not created and note:
        conn.execute(
            "UPDATE items SET note = ? WHERE id = ? AND note = ''", (note, item_id)
        )
        conn.commit()
    return item_id, created, resolved


# ---------------------------------------------------------------- scan all

def scan_all(
    conn: sqlite3.Connection, cfg: Config, *, force: bool = False, now: datetime | None = None
) -> list[ScanReport]:
    now = now or now_utc()
    reports = [scan_arxiv(conn, cfg, now)]
    reports.extend(scan_github_searches(conn, cfg, now))
    reports.append(scan_github_releases(conn, cfg, now))
    reports.extend(scan_radar(conn, cfg, now, force=force))
    return reports
