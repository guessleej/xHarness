"""Chats: what the chat list shows, and what a group does with a message.

A chat is a conversation with a counterpart. Four kinds:
  assistant   the default model with the site's instructions (what a task was before 2.1)
  colleague   one agent role (roles.py), its instructions, tools and model
  group       a lead colleague and the members they lead: the lead takes each request, hands the
              pieces to members with the subagent tool (members only), and answers with the result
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
#: Members besides the lead.
MIN_MEMBERS, MAX_MEMBERS = 1, 5
MAX_NAME_CHARS = 40
MAX_SEEN = 2000


class ChatError(ValueError):
    """A chat that cannot be opened, said so the person can fix it."""


def group_spec(body: dict[str, Any], colleagues: dict[str, dict[str, Any]], usable: set[str]) -> dict[str, Any]:
    """A group from the form: a name, a lead and 1-5 members, all known colleagues on models this person may use.

    `usable` is the models this person may pick that stay inside this network; a colleague on another
    model would get the group's work, which only a per-member filter may allow."""
    name = " ".join(str(body.get("name") or "").split())[:MAX_NAME_CHARS]
    if not name:
        raise ChatError("請幫群組取個名字")
    lead = str(body.get("lead") or "").strip()
    if not lead:
        raise ChatError("請選一位組長")
    members = body.get("members")
    if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
        raise ChatError("請選組員")
    members = [m for m in dict.fromkeys(m.strip() for m in members if m.strip()) if m != lead]
    if not MIN_MEMBERS <= len(members) <= MAX_MEMBERS:
        raise ChatError(f"組長以外要有{MIN_MEMBERS}到{MAX_MEMBERS}位組員")
    for member in [lead, *members]:
        if member not in colleagues:
            raise ChatError(f"找不到同事「{member}」")
        model = colleagues[member].get("model")
        if model and model not in usable:
            raise ChatError(f"「{member}」用的模型{model}不在你可用的地端模型裡，先到同事頁換模型")
    return {"kind": "group", "name": name, "lead": lead, "members": members}


def lead_brief(chat: dict[str, Any], colleagues: dict[str, dict[str, Any]], parallel: int | None = None) -> str:
    """What the lead is told about the group: who is on it and how work is handed out.

    parallel: how many requests the model server answers at once. On a one-request server the members
    can only take turns, so every extra piece of work adds to the wait instead of running alongside."""
    roster = "\n".join(f"- 「{m}」：{(colleagues.get(m) or {}).get('description') or '（沒有說明）'}"
                       for m in chat["members"])
    return (f"## 你是「{chat['name']}」的組長\n\n"
            "使用者把工作交給你這個組。你的組員：\n\n"
            f"{roster}\n\n"
            "做法：\n"
            "1. 先想清楚這件事要拆成哪幾塊、各交給哪位組員最合適；一句話就能答的小事自己回答。\n"
            f"{_dispatch_step(parallel)}\n"
            "3. 只能派給上面這幾位組員。\n"
            "4. 收到成果後自己檢查，有缺漏或錯誤就再派一次。\n"
            "5. 最後由你整合成一份答覆，說明每位組員做了哪一塊。")


def people(chat: dict[str, Any]) -> list[str]:
    """Everyone in a group, lead first."""
    lead = chat.get("lead")
    return ([lead] if lead else []) + [m for m in chat.get("members") or [] if m != lead]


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

    def mark(self, session_id: str, when: float | None) -> None:
        """Opened at `when`; None puts the chat back to not seen."""
        if not SESSION_ID_RE.match(session_id or ""):
            return
        with self._lock:
            seen = self.load()
            if when is None:
                seen.pop(session_id, None)
            else:
                seen[session_id] = max(when, seen.get(session_id, 0.0))
            if len(seen) > MAX_SEEN:
                seen = dict(sorted(seen.items(), key=lambda kv: kv[1])[-MAX_SEEN:])
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(seen, handle)
            os.replace(tmp, self.path)


def _dispatch_step(parallel: int | None) -> str:
    step = ("2. 用subagent工具交辦，agent填組員的名字，task寫清楚要交出什麼；"
            "你已經讀過、整理過的重點（哪幾章、哪些數字要查）寫進context，組員就不必從頭摸索。")
    if parallel == 1:
        return step + ("這台模型伺服器一次只算一個請求，組員只能輪流做，多派一件就多等一件："
                       "只在需要不同組員的專長時才拆，同一位組員做得完的不要拆成好幾件；"
                       "用subagent_batch派出去，組員也會依序做。")
    if parallel:
        return step + f"彼此不相依的工作用subagent_batch一次派出去；模型伺服器一次能同時算{parallel}個請求，超過的會排隊。"
    return step + "彼此不相依的工作用subagent_batch一次派出去，讓組員同時做。"


def handoff_brief(files: list[tuple[str, int]]) -> str:
    """What a member is told about the files its lead already read: (path to read, line count)."""
    if not files:
        return ""
    lines = "\n".join(f"- {path}（{count}行）" for path, count in files)
    return ("## 組長已經讀過的檔案\n\n"
            f"{lines}\n\n"
            "Word、Excel、PowerPoint與PDF已經轉成上面的文字檔，直接讀文字檔。"
            "先用grep找出跟你這件工作有關的段落，再用read的offset與limit只讀那幾段；工作需要看全文時才整份讀。")
