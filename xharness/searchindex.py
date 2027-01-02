"""Search over conversation transcripts: titles, requests, replies, tool calls and their output.

The transcripts stay the only source of truth. Their searchable text is kept in a SQLite file per
person next to them, caught up just before each search: transcripts are append-only, so only the
bytes added since last time are read. Deleting a conversation deletes its text here at once, and
a damaged file is rebuilt instead of reported.

Matching is by substring, not by SQLite's full-text tokenizers: those do not split Chinese, and
would not find 「Harness」 inside 「xHarness」.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
from contextlib import closing
from typing import Any

INDEX_FILE = "search.sqlite3"
#: Bumped when what is indexed changes; an index of another version is rebuilt.
VERSION = 1
MAX_TEXT = 20_000
MAX_PARTS = 8
_lock = threading.Lock()


def searchable(event: dict[str, Any]) -> list[tuple[str, str]]:
    """(kind, text) worth finding in one logged event; kind is title, request, reply or tool."""
    if event.get("agent") not in (None, "main") or event.get("inherited"):
        return []       # what a side conversation inherited is found in the conversation it came from
    kind, found = event.get("type"), []
    if kind == "title":
        found = [("title", event.get("title"))]
    elif kind == "message" and not event.get("source") and not event.get("internal"):
        role = {"user": "request", "assistant": "reply"}.get(str(event.get("role")))
        found = [(role, event.get("content"))] if role else []
        found += [("tool", f"{call.get('name')} {call.get('arguments') or ''}") for call in event.get("tool_calls") or []]
    elif kind == "tool-result":
        found = [("tool", event.get("output"))]
    elif kind == "nested-call":
        found = [("tool", f"{event.get('name')} {event.get('arguments') or ''}\n{event.get('output') or ''}")]
    return [(name, str(text).strip()) for name, text in found if str(text or "").strip()]


def parts_of(query: str) -> list[str]:
    """Space-separated parts of a query; a text matches when it contains all of them."""
    return query.lower().split()[:MAX_PARTS]


def contains(text: str, query: str) -> bool:
    low = text.lower()
    return all(part in low for part in parts_of(query))


def snippet(text: str, query: str, before: int = 30, after: int = 60) -> str:
    """The text around the first place a part of the query occurs, on one line."""
    flat = " ".join(text.split())
    low = flat.lower()
    at = min((place for place in map(low.find, parts_of(query)) if place >= 0), default=0)
    start, end = max(0, at - before), at + after
    return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")


def _open(path: str) -> sqlite3.Connection:
    if not os.path.exists(path):
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))    # as private as the transcripts it copies
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("BEGIN IMMEDIATE")       # the CLI and the web server may share one person's index
        if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
            for statement in (
                "DROP TABLE IF EXISTS files", "DROP TABLE IF EXISTS entries",
                "CREATE TABLE files (session TEXT PRIMARY KEY, offset INTEGER NOT NULL)",
                "CREATE TABLE entries (session TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL)",
                "CREATE INDEX entries_session ON entries (session)",
                f"PRAGMA user_version = {VERSION}",
            ):
                db.execute(statement)
    except sqlite3.Error:
        db.close()
        raise
    return db


def _forget(db: sqlite3.Connection, session: str) -> None:
    db.execute("DELETE FROM entries WHERE session = ?", (session,))
    db.execute("DELETE FROM files WHERE session = ?", (session,))


def _catch_up(db: sqlite3.Connection, directory: str) -> None:
    known = dict(db.execute("SELECT session, offset FROM files"))
    present = {name[:-len(".jsonl")] for name in os.listdir(directory) if name.endswith(".jsonl")}
    for session in known.keys() - present:
        _forget(db, session)
    for session in present:
        path, offset = os.path.join(directory, f"{session}.jsonl"), known.get(session, 0)
        try:
            size = os.path.getsize(path)
            if size == offset:
                continue
            if size < offset:       # rewritten, not appended to
                _forget(db, session)
                offset = 0
            with open(path, "rb") as handle:
                handle.seek(offset)
                data = handle.read()
        except OSError:
            continue
        data = data[: data.rfind(b"\n") + 1]    # a line still being written waits for next time
        for line in data.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                db.executemany("INSERT INTO entries (session, kind, text) VALUES (?, ?, ?)",
                               [(session, kind, text[:MAX_TEXT]) for kind, text in searchable(event)])
        db.execute("INSERT OR REPLACE INTO files (session, offset) VALUES (?, ?)", (session, offset + len(data)))


def _query(db: sqlite3.Connection, query: str) -> dict[str, tuple[str, str]]:
    """The entry to show for each matching conversation: what people said before what tools did."""
    parts = [part.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for part in parts_of(query)]
    where = " AND ".join(["text LIKE ? ESCAPE '\\'"] * len(parts))
    sql = ("SELECT session, kind, text, MIN(CASE kind WHEN 'title' THEN 0 WHEN 'request' THEN 1 WHEN 'reply' THEN 2 "
           f"ELSE 3 END) FROM entries WHERE {where} GROUP BY session")  # nosec B608 - only the number of placeholders varies
    return {session: (kind, text) for session, kind, text, _ in db.execute(sql, [f"%{part}%" for part in parts])}


def search(directory: str, query: str) -> dict[str, dict[str, str]]:
    """Conversations of one transcript directory that contain the query, as id -> kind and snippet."""
    if not parts_of(query) or not os.path.isdir(directory):
        return {}
    path = os.path.join(directory, INDEX_FILE)
    with _lock:
        for attempt in range(2):
            try:
                with closing(_open(path)) as db:
                    _catch_up(db, directory)
                    db.execute("COMMIT")
                    hits = _query(db, query)
                break
            except sqlite3.DatabaseError as error:
                if attempt or isinstance(error, sqlite3.OperationalError):
                    raise
                print(f"[xharness] search index {path} is damaged, rebuilding it: {error}", file=sys.stderr)
                os.remove(path)
    return {session: {"kind": kind, "snippet": snippet(text, query)} for session, (kind, text) in hits.items()}


def forget(directory: str, session: str) -> None:
    """Remove a deleted conversation's text now, not at the next search."""
    path = os.path.join(directory, INDEX_FILE)
    if not os.path.exists(path):
        return
    with _lock:
        try:
            with closing(_open(path)) as db:
                _forget(db, session)
                db.execute("COMMIT")
        except sqlite3.DatabaseError as error:
            print(f"[xharness] search index {path} could not be updated, removing it: {error}", file=sys.stderr)
            os.remove(path)
