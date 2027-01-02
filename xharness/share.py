"""Read-only links to a conversation, for people without an account.

Whoever holds the link reads what was asked and answered, as it stands now, until it expires or is taken
back. What the tools returned, files and folder names are never part of it. The link's secret sits after
the `#`, which browsers do not send; the page hands it over in the Authorization header, and only its
hash is kept here.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from typing import Any

from . import channels, turns
from .redact import scrub
from .session import SessionLog, harness_home, session_summary

STORE_FILE = "shares.json"
DAYS = (1, 7, 30)
MAX_LINKS = 20
_lock = threading.RLock()


class ShareError(ValueError):
    """A problem the person can fix, in words the page can show as is."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class ShareStore:
    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(harness_home(), STORE_FILE)

    def _load(self) -> dict[str, dict[str, Any]]:
        """The links still good, by the hash of their secret."""
        try:
            with open(self.path, encoding="utf-8") as handle:
                rows: dict[str, dict[str, Any]] = json.load(handle)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            raise ShareError("分享連結的紀錄檔讀不出來，請管理者檢查或從備份還原。") from error
        return {key: row for key, row in rows.items() if row["expires"] > time.time()}

    def _save(self, rows: dict[str, dict[str, Any]]) -> None:
        channels._write_private(self.path, json.dumps(rows, ensure_ascii=False, indent=1).encode("utf-8"))

    def create(self, user: str | None, session: str, days: Any, steps: bool) -> tuple[str, dict[str, Any]]:
        if days not in DAYS:
            raise ShareError("期限請選1天、7天或30天。")
        token = secrets.token_urlsafe(32)
        now = time.time()
        row = {"id": secrets.token_hex(6), "user": user, "session": session, "steps": steps, "created": now,
               "expires": now + days * 86400}
        with _lock:
            rows = self._load()
            if sum(r["user"] == user and r["session"] == session for r in rows.values()) >= MAX_LINKS:
                raise ShareError(f"一段交談最多{MAX_LINKS}條分享連結，請先收回不用的。")
            rows[_hash(token)] = row
            self._save(rows)
        return token, row

    def find(self, token: str) -> dict[str, Any] | None:
        return self._load().get(_hash(token)) if token else None

    def listing(self, user: str | None, session: str) -> list[dict[str, Any]]:
        mine = [r for r in self._load().values() if r["user"] == user and r["session"] == session]
        return [{key: r[key] for key in ("id", "steps", "created", "expires")} for r in sorted(mine, key=lambda r: -r["created"])]

    def revoke(self, user: str | None, link: str) -> None:
        with _lock:
            rows = self._load()
            left = {key: r for key, r in rows.items() if (r["user"], r["id"]) != (user, link)}
            if len(left) == len(rows):
                raise ShareError("這條連結已經收回或過期了。")
            self._save(left)

    def drop(self, user: str | None, sessions: list[str] | None = None) -> None:
        """The conversations are gone, or with None the person is: nothing of theirs stays open."""
        with _lock:
            rows = self._load()
            left = {key: r for key, r in rows.items() if r["user"] != user or (sessions is not None and r["session"] not in sessions)}
            if len(left) != len(rows):
                self._save(left)


def view(row: dict[str, Any]) -> dict[str, Any] | None:
    """The conversation as the link shows it; None when it no longer exists."""
    try:
        events = SessionLog.load(row["session"], row["user"])
    except FileNotFoundError:
        return None
    items: list[dict[str, Any]] = []
    for turn in turns.split(events):
        items.append({"who": "user", "text": scrub(turn.text)})
        for event in events[turn.start:turn.end]:
            if not turns.is_main(event) or event.get("type") != "message" or event.get("role") != "assistant":
                continue
            calls = [str(call.get("name") or "") for call in event.get("tool_calls") or []]
            if row["steps"] and calls:
                items.append({"who": "steps", "names": calls})
            if event.get("content"):
                items.append({"who": "assistant", "text": scrub(event["content"])})
    mark = hashlib.sha256(json.dumps(items).encode()).hexdigest()[:24]
    return {"title": scrub(session_summary(row["session"], row["user"])["title"]), "expires": row["expires"], "mark": mark, "items": items}
