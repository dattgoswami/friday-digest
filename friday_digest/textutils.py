"""Dates, URLs, HTML stripping, inline markdown, terminal color."""

from __future__ import annotations

import html
import os
import re
import sys
import textwrap
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# ---------------------------------------------------------------- time

FRIDAY = 4  # datetime.weekday(): Monday=0 .. Friday=4

WEEKDAY_NAMES = [
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
]

MONTHS = [
    "", "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
]


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return parse_date(value)


def parse_date(value: str | None) -> datetime | None:
    """Parse RFC 822 (RSS) or ISO 8601 (Atom) dates into aware UTC datetimes."""
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    dt: datetime | None = None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        dt = None
    if dt is None:
        candidate = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        try:
            dt = datetime.fromisoformat(candidate)
        except ValueError:
            try:
                dt = datetime.fromisoformat(value[:10])
            except ValueError:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def next_friday(today: date) -> date:
    """The upcoming Friday; today itself when today is a Friday."""
    return today + timedelta(days=(FRIDAY - today.weekday()) % 7)


def last_friday_before(today: date) -> date:
    """The most recent Friday strictly before today."""
    delta = (today.weekday() - FRIDAY) % 7
    return today - timedelta(days=delta or 7)


def display_date(d: date) -> str:
    return f"{MONTHS[d.month]} {d.day}, {d.year}"


def short_date(dt: date | datetime | None) -> str:
    if dt is None:
        return ""
    return f"{MONTHS[dt.month][:3]} {dt.day}"


# ---------------------------------------------------------------- urls

_TRACKING_EXACT = {
    "fbclid", "gclid", "yclid", "igshid", "mc_cid", "mc_eid", "_hsenc", "_hsmi",
    "cmpid", "guccounter",
}

_ARXIV_ABS = re.compile(r"^https?://(?:www\.)?arxiv\.org/abs/(?P<id>[^?#]+?)(?:v\d+)?$", re.I)


def canonicalize_url(url: str) -> str:
    """Normalize a URL for deduplication: lowercase scheme/host, drop fragment,
    strip tracking params, sort the query, normalize arXiv abs links."""
    url = url.strip()
    m = _ARXIV_ABS.match(url)
    if m:
        return f"https://arxiv.org/abs/{m.group('id')}"
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        return url
    netloc = (parts.hostname or "").lower()
    if parts.port and not (
        (parts.scheme.lower() == "http" and parts.port == 80)
        or (parts.scheme.lower() == "https" and parts.port == 443)
    ):
        netloc += f":{parts.port}"
    pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.startswith("utm_") and k not in _TRACKING_EXACT
    ]
    pairs.sort()
    return urlunsplit(
        (parts.scheme.lower(), netloc, parts.path or "/", urlencode(pairs), "")
    )


# ---------------------------------------------------------------- text

_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_html(text: str | None) -> str:
    """Reduce HTML (or HTML-ish feed content) to collapsed plain text.

    Entities are decoded first so entity-encoded markup (Atom type="html")
    is stripped like literal markup.
    """
    if not text:
        return ""
    text = html.unescape(text)
    text = _SCRIPT_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def truncate(text: str, limit: int = 300) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:—-")
    return cut + "…"


_MD_CODE = re.compile(r"`([^`]+)`")
_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_MD_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_MD_EM = re.compile(r"(?<!\*)\*([^*\s][^*]*)\*(?!\*)")


def inline_markdown_to_html(text: str) -> str:
    """Render the tiny markdown subset used in blurbs ([link](url), **bold**,
    *em*, `code`) to HTML, escaping everything else."""
    out = html.escape(text, quote=False)
    out = _MD_CODE.sub(lambda m: f"<code>{m.group(1)}</code>", out)
    # The captured URL is already entity-escaped by the pass above; decode it
    # before attribute-escaping so & does not become &amp;amp;.
    out = _MD_LINK.sub(
        lambda m: '<a href="'
        + html.escape(html.unescape(m.group(2)), quote=True)
        + f'">{m.group(1)}</a>',
        out,
    )
    out = _MD_BOLD.sub(r"<strong>\1</strong>", out)
    out = _MD_EM.sub(r"<em>\1</em>", out)
    return out


def slugify(text: str, limit: int = 60) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "untitled"


def wrap(text: str, width: int = 88, indent: str = "") -> str:
    return textwrap.fill(
        text, width=width, initial_indent=indent, subsequent_indent=indent
    )


def plural(n: int, word: str, plural_word: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural_word or word + 's')}"


# ---------------------------------------------------------------- color

def _use_color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(code: str, text: str) -> str:
    if not _use_color():
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def bold(t: str) -> str:
    return _c("1", t)


def dim(t: str) -> str:
    return _c("2", t)


def green(t: str) -> str:
    return _c("32", t)


def yellow(t: str) -> str:
    return _c("33", t)


def red(t: str) -> str:
    return _c("31", t)


def cyan(t: str) -> str:
    return _c("36", t)
