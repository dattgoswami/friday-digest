"""Digest assembly: 7-day window selection, keyword scoring, Markdown render,
run recording, and the consecutive-cron-Friday streak that gates the newsletter.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from . import store
from .config import Config
from .textutils import (
    display_date,
    from_iso,
    last_friday_before,
    next_friday,
    now_utc,
    short_date,
    truncate,
)

# The digest window is generous (harvest lookback covers it); repeats are
# prevented by digest_date bookkeeping, not by window arithmetic.
WINDOW_DAYS = 8


@dataclass
class Shown:
    id: int
    kind: str
    title: str
    url: str
    source: str
    summary: str
    authors: list[str]
    extra: dict
    published: datetime | None
    note: str
    blurb: str = ""
    featured: bool = False
    score: int = 0


@dataclass
class Digest:
    issue_date: date
    window_start: datetime
    window_end: datetime
    papers: list[Shown] = field(default_factory=list)
    new_repos: list[Shown] = field(default_factory=list)
    releases: list[Shown] = field(default_factory=list)
    links: list[Shown] = field(default_factory=list)
    radar: list[Shown] = field(default_factory=list)
    scanned: dict[str, int] = field(default_factory=dict)
    known_excluded: int = 0
    streak: int = 0
    unlock_required: int = 4
    runs_total: int = 0

    def all_shown(self) -> list[Shown]:
        return self.papers + self.new_repos + self.releases + self.links + self.radar

    def stats(self) -> dict:
        return {
            "papers_scanned": self.scanned.get("paper", 0),
            "papers_shown": len(self.papers),
            "repos_found": self.scanned.get("repo", 0),
            "repos_shown": len(self.new_repos),
            "repos_known_excluded": self.known_excluded,
            "releases_shown": len(self.releases),
            "links_shown": len(self.links),
            "radar_scanned": self.scanned.get("radar", 0),
            "radar_shown": len(self.radar),
        }


def _hydrate(row: sqlite3.Row) -> Shown:
    return Shown(
        id=row["id"],
        kind=row["kind"],
        title=row["title"],
        url=row["url"],
        source=row["source"],
        summary=row["summary"],
        authors=json.loads(row["authors"] or "[]"),
        extra=json.loads(row["extra"] or "{}"),
        published=from_iso(row["published_at"]),
        note=row["note"],
        blurb=row["blurb"],
        featured=bool(row["is_featured"]),
    )


hydrate_row = _hydrate  # public name for other stages (newsletter)


# ---------------------------------------------------------------- scoring

def _phrase_pattern(phrase: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(phrase.lower()) + r"(?!\w)")


def keyword_score(title: str, summary: str, keywords: list[str]) -> int:
    """2 points per keyword phrase present in the title, 1 per phrase in the
    summary. A paper enters the digest only when the score is positive."""
    title_l, summary_l = title.lower(), summary.lower()
    score = 0
    for phrase in keywords:
        pattern = _phrase_pattern(phrase)
        if pattern.search(title_l):
            score += 2
        if pattern.search(summary_l):
            score += 1
    return score


# ---------------------------------------------------------------- selection

def window_for(issue_date: date) -> tuple[datetime, datetime]:
    end = datetime.combine(issue_date + timedelta(days=1), time.min, timezone.utc)
    start = end - timedelta(days=WINDOW_DAYS + 1)
    return start, end


def select_digest(
    conn: sqlite3.Connection, cfg: Config, issue_date: date, today: date
) -> Digest:
    start, end = window_for(issue_date)
    digest = Digest(
        issue_date=issue_date,
        window_start=start,
        window_end=end,
        unlock_required=cfg.newsletter.unlock_streak,
    )
    rows = store.digest_candidates(conn, start, end, issue_date)

    papers, repos, releases, links, radar = [], [], [], [], []
    for row in rows:
        item = _hydrate(row)
        digest.scanned[item.kind] = digest.scanned.get(item.kind, 0) + 1
        if item.kind == "paper":
            item.score = keyword_score(item.title, item.summary, cfg.arxiv.keywords)
            if item.score > 0:
                papers.append(item)
        elif item.kind == "repo":
            if item.extra.get("known"):
                digest.known_excluded += 1
            else:
                repos.append(item)
        elif item.kind == "release":
            releases.append(item)
        elif item.kind == "link":
            links.append(item)
        elif item.kind == "radar":
            radar.append(item)

    far_past = datetime.min.replace(tzinfo=timezone.utc)
    papers.sort(key=lambda i: i.published or far_past, reverse=True)
    papers.sort(key=lambda i: i.score, reverse=True)
    digest.papers = papers[: cfg.arxiv.max_papers]
    repos.sort(key=lambda i: i.extra.get("stars", 0), reverse=True)
    digest.new_repos = repos[: cfg.github.max_new_repos]
    releases.sort(key=lambda i: i.published or far_past, reverse=True)
    digest.releases = releases[: cfg.github.max_releases]
    links.sort(key=lambda i: i.published or far_past, reverse=True)
    digest.links = links
    radar.sort(key=lambda i: i.published or far_past, reverse=True)
    digest.radar = radar[: cfg.max_radar]

    digest.streak, digest.runs_total = _streak_from_store(conn, today)
    return digest


# ---------------------------------------------------------------- streak

def cron_streak(runs: list[tuple[date, str]], today: date) -> int:
    """Consecutive weekly cron-generated digests, counted back from the most
    recent cron run. Broken (0) when a Friday since then was missed or covered
    only manually. The current week's Friday is not yet due on that Friday
    itself — cron gets the day to fire.
    """
    cron_dates = {d for d, by in runs if by == "cron"}
    if not cron_dates:
        return 0
    latest = max(cron_dates)
    if latest < last_friday_before(today):
        return 0
    streak, cursor = 1, latest - timedelta(days=7)
    while cursor in cron_dates:
        streak += 1
        cursor -= timedelta(days=7)
    return streak


def _streak_from_store(conn: sqlite3.Connection, today: date) -> tuple[int, int]:
    rows = store.runs_list(conn)
    runs = [(date.fromisoformat(r["issue_date"]), r["generated_by"]) for r in rows]
    return cron_streak(runs, today), len(rows)


def unlock_state(conn: sqlite3.Connection, cfg: Config, today: date) -> tuple[int, int, bool]:
    """(streak, required, unlocked) for the newsletter gate."""
    streak, _ = _streak_from_store(conn, today)
    required = cfg.newsletter.unlock_streak
    return streak, required, streak >= required


# ---------------------------------------------------------------- render

def _authors_line(authors: list[str], limit: int = 3) -> str:
    if not authors:
        return ""
    shown = ", ".join(authors[:limit])
    more = len(authors) - limit
    return shown + (f" (+{more})" if more > 0 else "")


def _meter(streak: int, required: int) -> str:
    filled = min(streak, required)
    bar = "●" * filled + "○" * max(required - filled, 0)
    if streak >= required:
        return (
            f"**Unlock meter:** {bar} {streak}/{required} consecutive cron Fridays — "
            "**the newsletter stage is unlocked.** (`friday newsletter build`)"
        )
    return (
        f"**Unlock meter:** {bar} {streak}/{required} consecutive cron Fridays. "
        "The public newsletter unlocks at "
        f"{required}."
    )


def render_markdown(digest: Digest, cfg: Config, generated_by: str) -> str:
    d = digest

    def sd(dt: datetime | None) -> str:
        return short_date(dt.astimezone(cfg.timezone)) if dt else ""

    out: list[str] = []
    out.append(f"# {cfg.name} — {display_date(d.issue_date)}")
    out.append("")
    out.append(
        f"*Generated by {generated_by} · window {sd(d.window_start)} → "
        f"{short_date(d.issue_date)} · read Friday afternoon, then close the tab.*"
    )
    out.append("")

    bits = []
    if cfg.arxiv.enabled:
        bits.append(
            f"{d.scanned.get('paper', 0)} papers scanned → {len(d.papers)} matched"
        )
    repo_bit = f"{len(d.new_repos)} new repos"
    if d.known_excluded:
        repo_bit += f" ({d.known_excluded} more already in your index)"
    bits.append(repo_bit)
    if d.releases:
        bits.append(f"{len(d.releases)} releases")
    if d.links:
        bits.append(f"{len(d.links)} captured")
    if d.radar or d.scanned.get("radar"):
        bits.append(f"{d.scanned.get('radar', 0)} radar → {len(d.radar)}")
    out.append("**This week:** " + " · ".join(bits) + ".")
    out.append("")

    if d.papers:
        out.append(f"## 📄 Papers ({len(d.papers)})")
        out.append("")
        for n, p in enumerate(d.papers, 1):
            date_bit = f" · {sd(p.published)}" if p.published else ""
            out.append(
                f"**{n}. [{p.title}]({p.url})**  \n"
                f"{p.source}{date_bit} · match {p.score} · `id {p.id}`"
            )
            authors = _authors_line(p.authors)
            if authors:
                out.append(f"*{authors}*")
            if p.summary:
                out.append(f"> {truncate(p.summary, 350)}")
            out.append("")

    if d.new_repos:
        header = f"## 🆕 New repos ({len(d.new_repos)})"
        if d.known_excluded:
            header += f" — {d.known_excluded} matches already in your index were left out"
        out.append(header)
        out.append("")
        for r in d.new_repos:
            stars = r.extra.get("stars", 0)
            lang = r.extra.get("language") or ""
            lang_bit = f" · {lang}" if lang else ""
            date_bit = f" · {sd(r.published)}" if r.published else ""
            out.append(f"- **[{r.title}]({r.url})** ★{stars}{lang_bit}{date_bit} · `id {r.id}`")
            if r.summary:
                out.append(f"  {truncate(r.summary, 240)}")
        out.append("")

    if d.releases:
        out.append(f"## 📦 Releases from the watch list ({len(d.releases)})")
        out.append("")
        for r in d.releases:
            pre = " · prerelease" if r.extra.get("prerelease") else ""
            date_bit = f" · {sd(r.published)}" if r.published else ""
            out.append(f"- **[{r.title}]({r.url})**{date_bit}{pre} · `id {r.id}`")
            if r.summary:
                out.append(f"  {truncate(r.summary, 240)}")
        out.append("")

    if d.links:
        out.append(f"## 🔗 Captured this week ({len(d.links)})")
        out.append("")
        for l in d.links:
            out.append(f"- **[{l.title}]({l.url})** · `id {l.id}`")
            if l.note:
                out.append(f"  {l.note}")
        out.append("")

    if d.radar:
        out.append(f"## 📡 Radar ({len(d.radar)})")
        out.append("")
        for r in d.radar:
            date_bit = f" · {sd(r.published)}" if r.published else ""
            out.append(f"- [{r.title}]({r.url}) — {r.source}{date_bit} · `id {r.id}`")
        out.append("")

    if not d.all_shown():
        out.append("*A quiet week: nothing crossed the thresholds. Enjoy the silence.*")
        out.append("")

    out.append("---")
    out.append("")
    out.append(_meter(d.streak, d.unlock_required))
    out.append("")
    out.append(
        "Keep something for the newsletter: `friday keep <id> --blurb \"why it matters\"` · "
        "details: `friday show <id>` · capture midweek: `friday add <url>`"
    )
    out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- generate

def generate(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    generated_by: str,
    now: datetime | None = None,
    date_override: date | None = None,
    dry: bool = False,
) -> tuple[Path | None, Digest, str]:
    """Assemble and (unless dry) write the digest file and record the run."""
    now = now or now_utc()
    today = now.astimezone(cfg.timezone).date()
    issue_date = date_override or next_friday(today)
    digest = select_digest(conn, cfg, issue_date, today)
    markdown = render_markdown(digest, cfg, generated_by)
    if dry:
        return None, digest, markdown

    cfg.digests_dir.mkdir(parents=True, exist_ok=True)
    path = cfg.digests_dir / f"{issue_date.isoformat()}.md"
    path.write_text(markdown, encoding="utf-8")
    store.mark_digested(conn, [i.id for i in digest.all_shown()], issue_date)
    store.record_run(conn, issue_date, generated_by, str(path), digest.stats())
    # Streak may have just changed (e.g. this run is the 4th cron Friday).
    digest.streak, digest.runs_total = _streak_from_store(conn, today)
    updated_meter = render_markdown(digest, cfg, generated_by)
    path.write_text(updated_meter, encoding="utf-8")
    return path, digest, updated_meter
