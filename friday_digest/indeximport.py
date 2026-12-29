"""Import the existing repo index so the scan can diff against it.

Two shapes are understood:
- a workspace directory of checkouts: every */.git/config remote becomes a
  known repo with its true owner/name;
- an index markdown file (like continual-learning-agent/index.md): explicit
  github.com links become full names, and `| [name](./name/...) |` table rows
  become name-only entries (matched case-insensitively against search hits).
"""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

from . import UserError, store

_REMOTE_RE = re.compile(
    r"github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?\s*$"
)
_MD_LINK_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
_MD_ROW_RE = re.compile(r"^\|\s*\[([^\]]+)\]\(\./")


def _full_name_from_git_config(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("url = ") or line.startswith("url="):
            m = _REMOTE_RE.search(line)
            if m:
                return f"{m.group(1)}/{m.group(2)}"
    return None


def import_workspace(
    conn: sqlite3.Connection, root: Path, *, max_depth: int = 4
) -> tuple[int, int]:
    """Walk a directory of checkouts; each .git/config remote becomes a known
    repo. Returns (added, seen)."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise UserError(f"{root} is not a directory")
    added = seen = 0
    for dirpath, dirnames, _filenames in os.walk(root):
        rel_depth = len(Path(dirpath).relative_to(root).parts)
        if ".git" in dirnames:
            dirnames.remove(".git")
            config = Path(dirpath) / ".git" / "config"
            full = _full_name_from_git_config(config)
            name = Path(dirpath).name
            seen += 1
            if full:
                added += store.add_known_repo(conn, full, full.split("/")[-1], source=str(root))
            else:
                added += store.add_known_repo(conn, None, name, source=str(root))
        if rel_depth >= max_depth:
            dirnames.clear()
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
    return added, seen


def import_markdown(conn: sqlite3.Connection, path: Path) -> tuple[int, int]:
    """Parse an index markdown file. Returns (added, seen)."""
    path = path.expanduser()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise UserError(f"cannot read {path}: {exc}") from None
    added = seen = 0
    for owner, repo in _MD_LINK_RE.findall(text):
        seen += 1
        added += store.add_known_repo(
            conn, f"{owner}/{repo}", repo, source=str(path)
        )
    for line in text.splitlines():
        m = _MD_ROW_RE.match(line.strip())
        if m:
            seen += 1
            added += store.add_known_repo(conn, None, m.group(1), source=str(path))
    return added, seen


def import_path(conn: sqlite3.Connection, path: Path) -> tuple[int, int]:
    if path.is_dir():
        return import_workspace(conn, path)
    if path.suffix.lower() in (".md", ".markdown", ".txt"):
        return import_markdown(conn, path)
    raise UserError(f"don't know how to import {path} (directory or .md file)")
