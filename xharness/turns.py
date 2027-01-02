"""One request and everything done for it, read back from a conversation's log.

The web server marks where a request starts and ends (`turn-start`, `turn-end`). Logs written
before those marks, and by the command line, have none: there every message from the person
starts a turn. Branching, side conversations, the timeline and going on after a restart all
count turns here, so "the third request" is the same one everywhere.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any

#: What a copy of a conversation takes along. Spending (telemetry), ratings, reminders and the
#: traffic of other agents belong to the original; what the copy may do is decided afresh.
COPIED = ("message", "tool-result", "change", "pictures", "compaction", "work", "turn-start", "turn-end")
#: How often the service takes a cut-off turn up again by itself: the turn may be what stops it.
MAX_ATTEMPTS = 2
MAX_STEPS = 300
NO_RESULT = ("[no result was recorded: the service stopped while this was under way. It may or may not have taken "
             "effect; look before doing it again]")
LEFT_OPEN = "（這件工作在原本的交談裡還沒做完，這裡不接手。）"


@dataclass
class Turn:
    number: int
    start: int                      # index of its first event
    end: int                        # index after its last event
    text: str
    marked: bool = False
    state: str = ""                 # done, error, stopped; empty while it runs or when it was cut off
    opened: dict[str, Any] | None = None


def is_main(event: dict[str, Any]) -> bool:
    return event.get("agent") in (None, "main")


def split(events: list[dict[str, Any]]) -> list[Turn]:
    turns: list[Turn] = []
    for index, event in enumerate(events):
        if not is_main(event):
            continue
        kind, current = event.get("type"), turns[-1] if turns else None
        under_way = current is not None and current.marked and not current.state
        if kind == "turn-start" and event.get("attempt") and under_way and current is not None:
            current.opened = event      # the same request, taken up again after a restart
        elif kind == "turn-start":
            turns.append(Turn(len(turns) + 1, index, index + 1, str(event.get("text") or ""), marked=True, opened=event))
        elif kind == "message" and event.get("role") == "user" and not event.get("source") and not under_way:
            turns.append(Turn(len(turns) + 1, index, index + 1, str(event.get("content") or ""), state="done"))
        elif kind == "turn-end" and under_way and current is not None:
            current.state = str(event.get("state") or "done")
    for turn, after in zip(turns, turns[1:] + [None]):
        turn.end = after.start if after else len(events)
    return turns


def unanswered_calls(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The main agent's last tool calls that have no result in the log."""
    calls: dict[str, dict[str, Any]] = {}
    for event in events:
        if not is_main(event):
            continue
        if event.get("type") == "message":
            calls = {str(call.get("id")): call for call in event.get("tool_calls") or []}
        elif event.get("type") == "tool-result":
            calls.pop(str(event.get("call_id")), None)
    return list(calls.values())


def branch(events: list[dict[str, Any]], upto: int | None = None) -> list[dict[str, Any]]:
    """The log of a copy: turns 1 to `upto`, or everything so far. A turn still under way is closed in the copy."""
    turns = split(events)
    if not turns or (upto is not None and not 1 <= upto <= len(turns)):
        raise ValueError("no such turn")
    last = turns[upto - 1] if upto else turns[-1]
    kept = [event for event in events[:last.end] if is_main(event) and event.get("type") in COPIED]
    if last.marked and not last.state:
        kept += [{"type": "tool-result", "call_id": call.get("id"), "name": call.get("name"), "output": NO_RESULT,
                  "is_error": True} for call in unanswered_calls(kept)]
        kept += [{"type": "message", "role": "assistant", "content": LEFT_OPEN}, {"type": "turn-end", "state": "stopped"}]
    return kept


def _alive(pid: int) -> bool:
    """Is another process with this number running? A wrong yes only means the turn waits for the person."""
    if pid <= 0 or pid == os.getpid():
        return False        # this process has just started, so its number on an old turn is a reused one
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)     # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
        return bool(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    try:
        # A thread answers to its own number too; in a container that is how the old number comes back.
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as status:
            return f"\nTgid:\t{pid}\n" in status.read()
    except OSError:
        return True


def interrupted(events: list[dict[str, Any]]) -> Turn | None:
    """The last turn, when the service stopped in the middle of it and it can be taken up again."""
    turns = split(events)
    if not turns:
        return None
    last = turns[-1]
    if not last.marked or last.state or not (last.opened or {}).get("resumable"):
        return None
    return None if _alive(int((last.opened or {}).get("pid") or 0)) else last


def when(event: dict[str, Any]) -> float | None:
    try:
        return datetime.fromisoformat(str(event.get("ts"))).timestamp()
    except ValueError:
        return None


def begun(events: list[dict[str, Any]], turn: Turn) -> bool:
    """Did the model get the request before the service stopped?"""
    return any(is_main(event) and event.get("type") == "message" for event in events[turn.start:turn.end])


def brief_args(raw: Any) -> str:
    """The argument that says what a call was about, on one line."""
    try:
        args = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return ""
    if not isinstance(args, dict):
        return ""
    for key in ("path", "command", "pattern", "query", "url", "task", "question", "name"):
        if args.get(key):
            return " ".join(str(args[key]).split())[:120]
    return ""


def timeline(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Every turn with what it did, how long each step took and what it used.

    A step is timed from the previous entry of the same agent, so waiting for an approval counts
    as part of the step that asked."""
    rows, todos = [], []
    for turn in split(events):
        steps: list[dict[str, Any]] = []
        total = {"calls": 0, "tools": 0, "prompt_tokens": 0, "completion_tokens": 0}
        metered = True
        first = next((at for e in events[turn.start:turn.end] if (at := when(e)) is not None), None)
        ended, previous, arguments = first, {}, {}
        for event in events[turn.start:turn.end]:
            at, agent, kind = when(event), str(event.get("agent") or "main"), event.get("type")
            if at is None or kind not in ("turn-start", "turn-end", "context", "message", "tool-result", "compaction"):
                continue
            ended = at
            since, previous[agent] = previous.get(agent, at), at
            step = {"agent": "" if agent == "main" else agent, "at": round(since - (first or since), 1),
                    "seconds": round(at - since, 1)}
            if kind == "message" and event.get("role") == "assistant":
                usage = event.get("usage") or {}
                spent = {key: int(usage.get(key) or 0) for key in ("prompt_tokens", "completion_tokens")}
                total["calls"] += 1
                metered = metered and bool(event.get("usage"))
                for key, count in spent.items():
                    total[key] += count
                calls = event.get("tool_calls") or []
                steps.append({"kind": "model", **step, **spent, "tools": len(calls)})
                for call in calls:
                    arguments[(agent, call.get("id"))] = call.get("arguments")
                    if call.get("name") == "todo_write" and agent == "main":
                        todos = _todos(call.get("arguments")) or todos
            elif kind == "tool-result":
                total["tools"] += 1
                steps.append({"kind": "tool", **step, "name": str(event.get("name") or ""), "ok": not event.get("is_error"),
                              "about": brief_args(arguments.get((agent, event.get("call_id"))))})
            elif kind == "compaction":
                steps.append({"kind": "compaction", **step})
        rows.append({"turn": turn.number, "text": " ".join(turn.text.split())[:200], "start": first, "state": turn.state,
                     "seconds": round((ended or 0) - (first or 0), 1), **total, "metered": metered,
                     "steps": steps[:MAX_STEPS], "more": max(0, len(steps) - MAX_STEPS)})
    return {"turns": rows, "todos": todos}


def _todos(raw: Any) -> list[dict[str, str]]:
    try:
        items = json.loads(raw or "{}").get("todos")
    except (TypeError, ValueError, AttributeError):
        return []
    return [{"content": str(i.get("content") or "")[:200], "status": str(i.get("status") or "pending")}
            for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def spent(row: dict[str, Any]) -> dict[str, Any]:
    """The one-line total shown under a reply; no token count when a model call did not report its own."""
    return {"calls": row["calls"], "tools": row["tools"], "seconds": row["seconds"],
            "tokens": row["prompt_tokens"] + row["completion_tokens"] if row["metered"] else None}


def _member(shown: list[dict[str, Any]], members: dict[str, dict[str, Any]], event: dict[str, Any]) -> None:
    """One logged event of an agent the main one started, as the page's events."""
    kind = event.get("type")
    name = str(event.get("name") if kind == "agent-run" else event.get("agent") or "")
    if kind == "agent-run":
        if name in members:
            done = event.get("status") == "done"
            shown.append({"type": "subagent_end", "name": name, "ok": done, "seconds": event.get("seconds"), "replay": True})
            del members[name]
        return
    # A discussion's speakers ("room/name") have their own card.
    if "/" in name or kind not in ("message", "tool-result") or event.get("role") == "user":
        return
    if name not in members:
        members[name] = {"calls": {}, "count": 0, "at": when(event)}
        shown.append({"type": "subagent_start", "name": name, "role": "", "task": "", "replay": True})
    member, at = members[name], when(event)
    if kind == "message":
        member["calls"] = {str(call.get("id")): call for call in event.get("tool_calls") or []}
        if event.get("content"):
            shown.append({"type": "subagent_step", "step": "say", "name": name, "text": str(event["content"]) + "\n\n"})
    else:
        call = member["calls"].get(str(event.get("call_id"))) or {}
        member["count"] += 1
        step = {"type": "subagent_step", "name": name, "call": member["count"], "tool": str(event.get("name") or ""), "replay": True}
        shown.append({**step, "step": "tool_start", "args": str(call.get("arguments") or "")[:2000]})
        shown.append({**step, "step": "tool_end", "ok": not event.get("is_error"), "output": str(event.get("output") or "")[:2000],
                      "seconds": round(at - member["at"], 1) if at and member["at"] else None})
    member["at"] = at


def replay(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A saved conversation as the page's events: requests, replies, steps and summaries, in order.
    What a side conversation inherited is left out: it is on the page next to it."""
    shown: list[dict[str, Any]] = []
    rows = timeline(events)["turns"]
    for turn, row in zip(split(events), rows):
        if events[turn.start].get("inherited"):
            continue
        shown.append({"type": "history", "role": "user", "text": turn.text, "turn": turn.number})
        reply, calls, previous, changes, changed = None, {}, None, [], False
        members: dict[str, dict[str, Any]] = {}
        made: dict[str, Any] | None = None
        pictures: list[dict[str, Any]] = []
        for event in events[turn.start:turn.end]:
            if not is_main(event) or event.get("type") == "agent-run":
                _member(shown, members, event)
                continue
            kind, at = event.get("type"), when(event)
            if kind == "message" and event.get("role") == "assistant":
                calls = {str(call.get("id")): call for call in event.get("tool_calls") or []}
                if event.get("content"):
                    reply = {"type": "history", "role": "assistant", "text": str(event["content"]), "turn": None}
                    shown.append(reply)
            elif kind == "change":
                changes.append({k: v for k, v in event.items() if k not in ("ts", "user")})
            elif kind == "tool-result":
                call = calls.get(str(event.get("call_id"))) or {}
                number = f"h{len(shown)}"
                shown.append({"type": "tool_start", "call": number, "parent": None, "replay": True,
                              "name": str(event.get("name") or ""), "args": str(call.get("arguments") or "")[:2000]})
                shown.append({"type": "tool_end", "call": number, "replay": True, "name": str(event.get("name") or ""),
                              "ok": not event.get("is_error"), "output": str(event.get("output") or "")[:2000],
                              "seconds": round(at - previous, 1) if at and previous else None})
                # Logged as they were made, so they stand before the result of the call that made them.
                shown += [{**change, "call": number, "status": "applied"} for change in changes]
                changed, changes = changed or bool(changes), []
            elif kind == "files":
                made = {"type": "files", "items": event.get("items") or [], "replay": True}
            elif kind == "pictures":
                pictures.append({k: v for k, v in event.items() if k not in ("ts", "user")} | {"replay": True})
            elif kind == "compaction":
                shown.append({"type": "compacted", "reason": "history", "replaced": int(event.get("replaced") or 0),
                              "kept": int(event.get("kept") or 0), "summary": str(event.get("summary") or "")})
            elif kind == "branch" and not event.get("side"):
                shown.append({"type": "branched", "of": str(event.get("of") or ""), "title": str(event.get("title") or "")})
            elif kind in ("error", "budget-stop") and event.get("message"):
                shown.append({"type": "history", "role": "error", "text": str(event["message"]), "turn": None})
            previous = at if at and kind in ("turn-start", "message", "tool-result") else previous
        if turn.marked and not turn.state:
            shown.append({"type": "interrupted", "turn": turn.number})
        if reply is not None:
            reply.update(turn=turn.number, spent=spent(row))
        # Whoever was still at work when the service stopped did not finish.
        shown += [{"type": "subagent_end", "name": name, "ok": False, "replay": True} for name in members]
        shown += pictures
        if made:
            shown.append(made)
        if changed:
            shown.append({"type": "turn_changes"})
    return shown
