"""digest.toml loading, validation, and workspace discovery."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import UserError
from .textutils import WEEKDAY_NAMES

CONFIG_NAME = "digest.toml"


@dataclass
class Search:
    name: str
    query: str


@dataclass
class ArxivConfig:
    categories: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    max_papers: int = 12
    max_results: int = 800  # total fetch cap across pages, newest first
    api_base: str = "https://export.arxiv.org/api/query"

    @property
    def enabled(self) -> bool:
        return bool(self.categories)


@dataclass
class GithubConfig:
    searches: list[Search] = field(default_factory=list)
    watch: list[str] = field(default_factory=list)
    max_new_repos: int = 12
    max_releases: int = 10
    api_base: str = "https://api.github.com"
    token: str = ""

    def auth_token(self) -> str:
        return os.environ.get("GITHUB_TOKEN") or self.token


@dataclass
class FeedConfig:
    name: str
    url: str


@dataclass
class NewsletterConfig:
    unlock_streak: int = 4
    from_addr: str = ""
    to: list[str] = field(default_factory=list)
    subject_template: str = "{name} #{number} — {date}"


@dataclass
class Config:
    root: Path
    name: str = "The Friday Digest"
    author: str = ""
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))
    read_day: int = 4  # Friday
    max_radar: int = 10
    arxiv: ArxivConfig = field(default_factory=ArxivConfig)
    github: GithubConfig = field(default_factory=GithubConfig)
    feeds: list[FeedConfig] = field(default_factory=list)
    newsletter: NewsletterConfig = field(default_factory=NewsletterConfig)

    @property
    def db_path(self) -> Path:
        return self.root / "friday.db"

    @property
    def digests_dir(self) -> Path:
        return self.root / "digests"

    @property
    def newsletter_dir(self) -> Path:
        return self.root / "newsletter"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"


def find_workspace(start: Path | None = None) -> Path:
    """Locate the directory holding digest.toml: $FRIDAY_HOME, else walk up."""
    env = os.environ.get("FRIDAY_HOME")
    if env:
        root = Path(env).expanduser()
        if (root / CONFIG_NAME).is_file():
            return root
        raise UserError(f"$FRIDAY_HOME={env} but no {CONFIG_NAME} there")
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / CONFIG_NAME).is_file():
            return candidate
    raise UserError(
        f"no {CONFIG_NAME} found in {current} or any parent — run `friday init` first"
    )


def _expect(table: dict, key: str, types: type | tuple, where: str, default):
    value = table.get(key, default)
    if value is default:
        return default
    if not isinstance(value, types):
        raise UserError(f"{CONFIG_NAME}: [{where}] {key} has the wrong type")
    return value


def _str_list(table: dict, key: str, where: str) -> list[str]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise UserError(f"{CONFIG_NAME}: [{where}] {key} must be a list of strings")
    return value


def load_config(root: Path) -> Config:
    path = root / CONFIG_NAME
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise UserError(f"no {CONFIG_NAME} in {root}") from None
    except tomllib.TOMLDecodeError as exc:
        raise UserError(f"{path} is not valid TOML: {exc}") from None

    cfg = Config(root=root.resolve())

    digest = raw.get("digest", {})
    cfg.name = _expect(digest, "name", str, "digest", cfg.name)
    cfg.author = _expect(digest, "author", str, "digest", cfg.author)
    cfg.max_radar = _expect(digest, "max_radar", int, "digest", cfg.max_radar)

    tz_name = _expect(digest, "timezone", str, "digest", "UTC")
    try:
        cfg.timezone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise UserError(f"{CONFIG_NAME}: unknown timezone {tz_name!r}") from None

    read_day = _expect(digest, "read_day", str, "digest", "friday").lower()
    if read_day not in WEEKDAY_NAMES:
        raise UserError(f"{CONFIG_NAME}: read_day must be a weekday name, got {read_day!r}")
    cfg.read_day = WEEKDAY_NAMES.index(read_day)

    ax = raw.get("arxiv", {})
    cfg.arxiv = ArxivConfig(
        categories=_str_list(ax, "categories", "arxiv"),
        keywords=[k.lower() for k in _str_list(ax, "keywords", "arxiv")],
        max_papers=_expect(ax, "max_papers", int, "arxiv", 12),
        max_results=_expect(ax, "max_results", int, "arxiv", 200),
        api_base=_expect(ax, "api_base", str, "arxiv", ArxivConfig.api_base),
    )

    gh = raw.get("github", {})
    searches = []
    for i, s in enumerate(gh.get("searches", [])):
        if not isinstance(s, dict) or not s.get("query"):
            raise UserError(f"{CONFIG_NAME}: [github.searches] entry {i + 1} needs a query")
        searches.append(Search(name=s.get("name") or f"search {i + 1}", query=s["query"]))
    cfg.github = GithubConfig(
        searches=searches,
        watch=_str_list(gh, "watch", "github"),
        max_new_repos=_expect(gh, "max_new_repos", int, "github", 12),
        max_releases=_expect(gh, "max_releases", int, "github", 10),
        api_base=_expect(gh, "api_base", str, "github", GithubConfig.api_base),
        token=_expect(gh, "token", str, "github", ""),
    )
    for full in cfg.github.watch:
        if full.count("/") != 1:
            raise UserError(f"{CONFIG_NAME}: [github] watch entries are owner/repo, got {full!r}")

    feeds = []
    for i, f in enumerate(raw.get("feeds", [])):
        if not isinstance(f, dict) or not f.get("url"):
            raise UserError(f"{CONFIG_NAME}: [[feeds]] entry {i + 1} needs a url")
        feeds.append(FeedConfig(name=f.get("name") or f["url"], url=f["url"]))
    cfg.feeds = feeds

    nl = raw.get("newsletter", {})
    cfg.newsletter = NewsletterConfig(
        unlock_streak=_expect(nl, "unlock_streak", int, "newsletter", 4),
        from_addr=_expect(nl, "from", str, "newsletter", ""),
        to=_str_list(nl, "to", "newsletter"),
        subject_template=_expect(
            nl, "subject_template", str, "newsletter", NewsletterConfig.subject_template
        ),
    )
    return cfg


INIT_TEMPLATE = """\
# friday-digest workspace configuration.
# The ritual: cron scans and writes the digest; you read it Friday afternoon only.

[digest]
name = "The Friday Digest"
author = "Your Name"
timezone = "UTC"  # any IANA name, such as "Europe/Berlin"
read_day = "friday"
max_radar = 10

[arxiv]
# Empty categories disables the arXiv scan.
categories = ["cs.LG", "cs.AI"]
# A paper appears in the digest only if it matches at least one keyword
# (title hits weigh double). Keep this list honest — it is the boundedness.
keywords = [
    "continual learning",
    "lifelong learning",
    "agent memory",
]
max_papers = 12

[github]
# Repos whose releases you want to hear about (owner/repo).
watch = []
max_new_repos = 12
max_releases = 10
# Optional: token = "ghp_..." (or set GITHUB_TOKEN) for higher API limits.

[[github.searches]]
name = "continual learning"
query = "topic:continual-learning stars:>3"

# Radar: ordinary RSS/Atom feeds, capped at max_radar items per digest.
[[feeds]]
name = "Hacker News"
url = "https://hnrss.org/frontpage"

[newsletter]
# The public stage. Locked until `unlock_streak` consecutive Fridays have a
# cron-generated digest.
unlock_streak = 4
from = "Your Name <you@example.com>"
to = []
subject_template = "{name} #{number} — {date}"
"""


def init_workspace(root: Path) -> Path:
    """Create digest.toml and the standard directories. Refuses to overwrite."""
    path = root / CONFIG_NAME
    if path.exists():
        raise UserError(f"{path} already exists")
    root.mkdir(parents=True, exist_ok=True)
    path.write_text(INIT_TEMPLATE, encoding="utf-8")
    for sub in ("digests", "newsletter", "logs"):
        (root / sub).mkdir(exist_ok=True)
    return path
