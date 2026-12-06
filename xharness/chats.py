"""Chats: what the chat list shows, and what a group does with a message.

A chat is a conversation with a counterpart. Four kinds:
  assistant   the default model with the site's instructions (what a task was before 2.1)
  colleague   one agent role (roles.py), its instructions, tools and model
  group       several colleagues; every message opens a discussion among them (discuss.py)
              in the group's way of talking, with what the group concluded before as background
  channel     a Telegram chat that drives a conversation

The kind and its members are logged once, as a `chat` event at the top of the session, so a
chat comes back from its log alone. Who has read what is kept per person in `seen.json`
next to their sessions; a chat is unread when it changed after the person last opened it.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any

from .roles import MAX_SECTION_CHARS
from .session import SESSION_ID_RE, sessions_dir

KINDS = ("assistant", "colleague", "group", "channel")
#: Ways a group talks; teams needs another conversation to join, so it stays a discussion-tool feature.
GROUP_MODES = {"roundtable": "圓桌討論", "debate": "辯論", "review": "審查", "free": "自由討論"}
MIN_MEMBERS, MAX_MEMBERS = 2, 6
DEFAULT_ROUNDS, MAX_ROUNDS = 2, 6
MAX_NAME_CHARS = 40
#: Earlier conclusions handed to a group's next discussion, newest last.
BACKGROUND_SUMMARIES, BACKGROUND_CHARS = 3, 6000
MAX_SEEN = 2000


class ChatError(ValueError):
    """A chat that cannot be opened, said so the person can fix it."""


def group_spec(body: dict[str, Any], colleagues: dict[str, dict[str, Any]], usable: set[str]) -> dict[str, Any]:
    """A group from the form: name, 2-6 known colleagues on models this person may use, a way of talking.

    `usable` is the models this person may pick that stay inside this network; a colleague on another
    model would get the group's conversation, which only a per-member filter may allow."""
    name = " ".join(str(body.get("name") or "").split())[:MAX_NAME_CHARS]
    if not name:
        raise ChatError("請幫群組取個名字")
    members = body.get("members")
    if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
        raise ChatError("請選群組成員")
    members = list(dict.fromkeys(m.strip() for m in members if m.strip()))
    if not MIN_MEMBERS <= len(members) <= MAX_MEMBERS:
        raise ChatError(f"群組要有{MIN_MEMBERS}到{MAX_MEMBERS}位成員")
    for member in members:
        if member not in colleagues:
            raise ChatError(f"找不到同事「{member}」")
        model = colleagues[member].get("model")
        if model and model not in usable:
            raise ChatError(f"「{member}」用的模型{model}不在你可用的地端模型裡，先到同事頁換模型")
    mode = str(body.get("mode") or "roundtable")
    if mode not in GROUP_MODES:
        raise ChatError("請選群組的討論方式")
    try:
        rounds = int(body.get("rounds") or DEFAULT_ROUNDS)
    except (TypeError, ValueError):
        raise ChatError("輪數要是數字") from None
    if not 1 <= rounds <= MAX_ROUNDS:
        raise ChatError(f"輪數要在1到{MAX_ROUNDS}之間")
    return {"kind": "group", "name": name, "members": members, "mode": mode, "rounds": rounds}


def colleague_spec(name: Any, colleagues: dict[str, dict[str, Any]]) -> dict[str, Any]:
    name = str(name or "").strip()
    if name not in colleagues:
        raise ChatError(f"找不到同事「{name}」")
    return {"kind": "colleague", "name": name, "colleague": name}


def from_events(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The chat a session was opened as, from its log."""
    for event in events:
        if event.get("type") == "chat" and event.get("kind") in KINDS:
            return {k: v for k, v in event.items() if k not in ("type", "ts", "agent")}
    return None


def group_task(chat: dict[str, Any], text: str, earlier: list[str]) -> dict[str, Any]:
    """The discussion a group message opens."""
    background = ""
    if earlier:
        kept = earlier[-BACKGROUND_SUMMARIES:]
        background = ("What this group concluded in earlier discussions, oldest first:\n\n"
                      + "\n\n---\n\n".join(kept))[-BACKGROUND_CHARS:]
    return {"topic": text, "mode": chat["mode"], "rounds": chat["rounds"],
            "participants": [{"agent": member} for member in chat["members"]], "context": background}


def group_answer(output: str) -> str:
    """What a group says back: the discussion's conclusion, without its header and transcript."""
    start = output.find("## Summary\n")
    if start < 0:
        return output
    end = output.find("\n\n## Transcript", start)
    return output[start + len("## Summary\n"):end if end >= 0 else None].strip() or output


def section_of(chat: dict[str, Any] | None, colleagues: dict[str, dict[str, Any]]) -> str:
    """The list section: a colleague's own section, else by kind."""
    chat = chat or {"kind": "assistant"}
    if chat["kind"] == "colleague":
        own = str((colleagues.get(chat.get("colleague") or "") or {}).get("section") or "")[:MAX_SECTION_CHARS]
        return own or "助手"
    return {"group": "群組", "channel": "外部頻道"}.get(chat["kind"], "助手")


class SeenStore:
    """When each person last opened each chat, by session id."""

    _lock = threading.Lock()

    def __init__(self, user: str | None) -> None:
        self.path = os.path.join(sessions_dir(user), "seen.json")

    def load(self) -> dict[str, float]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))} if isinstance(data, dict) else {}

    def mark(self, session_id: str, when: float) -> None:
        if not SESSION_ID_RE.match(session_id or ""):
            return
        with self._lock:
            seen = self.load()
            seen[session_id] = max(when, seen.get(session_id, 0.0))
            if len(seen) > MAX_SEEN:
                seen = dict(sorted(seen.items(), key=lambda kv: kv[1])[-MAX_SEEN:])
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(seen, handle)
            os.replace(tmp, self.path)
