"""RSS 2.0 / Atom / RSS 1.0 (RDF) parsing on the stdlib, namespace-insensitive.

Covers ordinary blog feeds and the arXiv API (which speaks Atom with
category/author extensions). Matching is by local tag name so content:encoded,
dc:date, etc. work without hardcoding namespace URIs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

from .textutils import parse_date, strip_html


class FeedParseError(Exception):
    pass


@dataclass
class Entry:
    title: str
    url: str
    summary: str = ""
    published: datetime | None = None
    authors: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)


@dataclass
class Feed:
    title: str
    entries: list[Entry]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _children(el: ET.Element | None, name: str) -> list[ET.Element]:
    if el is None:
        return []
    return [c for c in el if _local(c.tag) == name]


def _first(el: ET.Element | None, *names: str) -> ET.Element | None:
    if el is None:
        return None
    for name in names:
        for c in el:
            if _local(c.tag) == name:
                return c
    return None


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return "".join(el.itertext()).strip()


def _clean(value: str) -> str:
    # Feed titles/summaries may contain embedded HTML (CDATA) and entities.
    return strip_html(value)


def parse_feed(content: bytes, base_url: str = "") -> Feed:
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise FeedParseError(f"not valid XML: {exc}") from exc

    kind = _local(root.tag)
    if kind == "rss":
        channel = _first(root, "channel")
        if channel is None:
            raise FeedParseError("rss element without channel")
        return Feed(
            title=_clean(_text(_first(channel, "title"))),
            entries=[e for e in (_rss_item(i, base_url) for i in _children(channel, "item")) if e],
        )
    if kind == "feed":
        return Feed(
            title=_clean(_text(_first(root, "title"))),
            entries=[e for e in (_atom_entry(i, base_url) for i in _children(root, "entry")) if e],
        )
    if kind == "RDF":
        channel = _first(root, "channel")
        return Feed(
            title=_clean(_text(_first(channel, "title"))),
            entries=[e for e in (_rss_item(i, base_url) for i in _children(root, "item")) if e],
        )
    raise FeedParseError(f"unrecognized feed root element <{kind}>")


def _rss_item(item: ET.Element, base_url: str) -> Entry | None:
    link = _text(_first(item, "link"))
    if not link:
        guid = _first(item, "guid")
        if guid is not None and guid.get("isPermaLink", "true").lower() != "false":
            link = _text(guid)
    if not link:
        return None
    summary = _text(_first(item, "description", "encoded", "summary"))
    published = parse_date(_text(_first(item, "pubDate", "date", "published")))
    authors = [
        _clean(_text(a)) for a in _children(item, "creator") + _children(item, "author")
    ]
    categories = [_clean(_text(c)) for c in _children(item, "category")]
    return Entry(
        title=_clean(_text(_first(item, "title"))) or link,
        url=urljoin(base_url, link.strip()),
        summary=_clean(summary),
        published=published,
        authors=[a for a in authors if a],
        categories=[c for c in categories if c],
    )


def _atom_entry(entry: ET.Element, base_url: str) -> Entry | None:
    href = None
    links = _children(entry, "link")
    for l in links:
        if l.get("rel") in (None, "alternate"):
            href = l.get("href")
            break
    if href is None and links:
        href = links[0].get("href")
    if not href:
        id_text = _text(_first(entry, "id"))
        if id_text.startswith(("http://", "https://")):
            href = id_text
    if not href:
        return None
    summary = _text(_first(entry, "summary", "content"))
    published = parse_date(
        _text(_first(entry, "published", "updated", "issued"))
    )
    authors = []
    for a in _children(entry, "author"):
        name = _text(_first(a, "name")) or _text(a)
        if name:
            authors.append(_clean(name))
    categories = [
        c.get("term") or _clean(_text(c))
        for c in _children(entry, "category")
    ]
    return Entry(
        title=_clean(_text(_first(entry, "title"))) or href,
        url=urljoin(base_url, href.strip()),
        summary=_clean(summary),
        published=published,
        authors=authors,
        categories=[c for c in categories if c],
    )
