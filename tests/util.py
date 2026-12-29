"""Shared test helpers: fixture paths, a pinned clock, config builders."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from friday_digest.config import ArxivConfig, Config, FeedConfig, GithubConfig, Search

FIXTURES = Path(__file__).parent / "fixtures"

# The pinned clock: Saturday 2026-07-11 noon UTC -> next Friday is 2026-07-17.
NOW = datetime(2026, 7, 11, 12, 0, tzinfo=timezone.utc)
TODAY = NOW.date()
NEXT_FRIDAY = date(2026, 7, 17)
LAST_FRIDAY = date(2026, 7, 10)


def fixture_url(name: str) -> str:
    return (FIXTURES / name).resolve().as_uri()


def make_config(root: Path, **overrides) -> Config:
    cfg = Config(root=root, timezone=ZoneInfo("UTC"))
    cfg.arxiv = ArxivConfig(
        categories=["cs.LG", "cs.AI"],
        keywords=["continual learning", "lifelong learning", "agent memory"],
        max_papers=12,
        api_base=fixture_url("arxiv.atom"),
    )
    cfg.github = GithubConfig(
        searches=[Search(name="cl", query="topic:continual-learning")],
        watch=[],
        api_base=fixture_url("github_search.json"),
    )
    cfg.feeds = [FeedConfig(name="Blog", url=fixture_url("rss2.xml"))]
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg
