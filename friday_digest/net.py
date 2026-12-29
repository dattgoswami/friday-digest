"""HTTP on the stdlib: conditional GET, gzip, JSON, and file:// for fixtures."""

from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from . import __version__

USER_AGENT = f"friday-digest/{__version__} (personal weekly curation digest)"

DEFAULT_TIMEOUT = 25.0


class FetchError(Exception):
    pass


@dataclass
class Response:
    status: int
    data: bytes | None
    headers: dict[str, str] = field(default_factory=dict)

    def header(self, name: str) -> str | None:
        for k, v in self.headers.items():
            if k.lower() == name.lower():
                return v
        return None


def fetch(
    url: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = 1,
) -> Response:
    """GET a URL. Returns status 304 with no body when not modified.

    file:// URLs read from disk (used by tests and offline demos).
    """
    if url.startswith("file://"):
        path = Path(url2pathname(urlsplit(url).path))
        try:
            return Response(200, path.read_bytes())
        except OSError as exc:
            raise FetchError(f"{url}: {exc}") from exc

    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/atom+xml, application/rss+xml, application/xml, "
        "text/xml, application/json, text/html;q=0.8, */*;q=0.5",
    }
    if headers:
        request_headers.update(headers)
    if etag:
        request_headers["If-None-Match"] = etag
    if last_modified:
        request_headers["If-Modified-Since"] = last_modified

    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=request_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    data = gzip.decompress(data)
                return Response(resp.status, data, dict(resp.headers.items()))
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                return Response(304, None, dict(exc.headers.items()))
            body = ""
            try:
                body = exc.read()[:200].decode("utf-8", "replace")
            except OSError:
                pass
            raise FetchError(f"HTTP {exc.code} for {url}" + (f" — {body}" if body else "")) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(2.0)
                continue
            reason = getattr(exc, "reason", exc)
            raise FetchError(f"{url}: {reason}") from exc
    raise FetchError(f"{url}: {last_exc}")  # unreachable, satisfies control flow


def fetch_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> object:
    resp = fetch(url, headers=headers, timeout=timeout)
    if resp.data is None:
        raise FetchError(f"{url}: empty response (status {resp.status})")
    try:
        return json.loads(resp.data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FetchError(f"{url}: invalid JSON — {exc}") from exc
