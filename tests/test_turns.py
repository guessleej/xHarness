"""Requests read back from a log: counting, copying, replaying, timing, and what a restart cut off."""
import json
import os
import sys
import threading

import pytest

from xharness import turns
from xharness.session import messages_from_events


def at(seconds):
    return f"2027-01-01T00:{seconds // 60:02d}:{seconds % 60:02d}+00:00"


def user(text, ts=0, **kw):
    return {"ts": at(ts), "type": "message", "role": "user", "content": text, **kw}


def reply(text, ts=0, calls=(), usage=(10, 2), **kw):
    event = {"ts": at(ts), "type": "message", "role": "assistant", "content": text, **kw}
    if calls:
        event["tool_calls"] = [{"id": i, "name": n, "arguments": json.dumps(a)} for i, n, a in calls]
    if usage:
        event["usage"] = {"prompt_tokens": usage[0], "completion_tokens": usage[1]}
    return event


def result(call, ts=0, **kw):
    return {"ts": at(ts), "type": "tool-result", "call_id": call, "name": "read", "output": "ok", **kw}


def start(text, ts=0, **kw):
    return {"ts": at(ts), "type": "turn-start", "text": text, "pid": 1, "resumable": True, **kw}


def end(ts=0, state="done"):
    return {"ts": at(ts), "type": "turn-end", "state": state}


def test_marked_turns_hold_every_message_and_old_logs_count_the_persons():
    log = [user("old"), reply("a"), user("hook note", source="hook"), user("child", agent="sub-1"),
           start("goal"), user("Goal: x"), reply("b"), user("Continue"), reply("c"), end()]
    found = turns.split(log)
    assert [(t.number, t.text, t.state) for t in found] == [(1, "old", "done"), (2, "goal", "done")]
    assert found[0].end == 4 and found[1].end == len(log)


def test_a_copy_stops_after_the_chosen_turn_and_leaves_spending_behind():
    log = [{"type": "meta"}, start("1"), user("1"), {"type": "telemetry"}, reply("a"), end(), {"type": "feedback"},
           start("2"), user("2"), reply("b"), end()]
    kept = turns.branch(log, 1)
    assert [e["type"] for e in kept] == ["turn-start", "message", "message", "turn-end"]
    for bad in (0, 3):
        with pytest.raises(ValueError):
            turns.branch(log, bad)
    with pytest.raises(ValueError):
        turns.branch([], None)


def test_a_copy_of_work_under_way_closes_its_open_calls():
    log = [start("1"), user("1"), reply("", calls=[("c1", "read", {}), ("c2", "bash", {})]), result("c1")]
    kept = turns.branch(log)
    assert turns.split(kept)[0].state == "stopped"
    messages = messages_from_events(kept)
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "tool", "assistant"]
    assert messages[3]["tool_call_id"] == "c2" and messages[3]["content"] == turns.NO_RESULT


def test_a_log_cut_in_a_tool_call_is_still_a_valid_history():
    messages = messages_from_events([user("1"), reply("", calls=[("c1", "read", {})]), user("again")])
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "user"]


def test_only_a_resumable_last_turn_of_a_dead_process_counts_as_interrupted(monkeypatch):
    log = [start("1"), user("1")]
    monkeypatch.setattr(turns, "_alive", lambda pid: False)
    assert turns.interrupted(log).text == "1"
    assert turns.interrupted(log + [end()]) is None
    assert turns.interrupted([start("1", resumable=False)]) is None
    assert turns.interrupted([user("from the command line")]) is None
    monkeypatch.setattr(turns, "_alive", lambda pid: True)
    assert turns.interrupted(log) is None


def test_a_reused_process_number_does_not_hide_interrupted_work():
    assert not turns._alive(os.getpid())
    assert turns._alive(os.getppid())


def test_taking_a_turn_up_again_keeps_it_one_turn(monkeypatch):
    monkeypatch.setattr(turns, "_alive", lambda pid: False)
    log = [start("1"), user("1"), start("1", attempt=1), user("go on")]
    assert len(turns.split(log)) == 1
    assert turns.interrupted(log).opened["attempt"] == 1


def test_the_timeline_times_steps_and_adds_up_usage():
    todo = {"todos": [{"content": "看檔案", "status": "completed"}, {"content": "寫報告", "status": "in_progress"}]}
    log = [start("1", 0), user("1", 0), reply("", 4, calls=[("c1", "read", {"path": "a.md"}), ("c2", "todo_write", todo)]),
           result("c1", 5), result("c2", 5), reply("done", 9, usage=(20, 5)), end(9)]
    view = turns.timeline(log)
    row = view["turns"][0]
    assert [(s["kind"], s["seconds"]) for s in row["steps"]] == [("model", 4), ("tool", 1), ("tool", 0), ("model", 4)]
    assert row["steps"][1]["about"] == "a.md"
    assert turns.spent(row) == {"calls": 2, "tools": 2, "seconds": 9, "tokens": 37}
    assert [t["status"] for t in view["todos"]] == ["completed", "in_progress"]


def test_no_token_total_when_a_model_call_did_not_report_one():
    row = turns.timeline([start("1"), user("1"), reply("a"), reply("b", usage=None), end()])["turns"][0]
    assert turns.spent(row)["tokens"] is None


def test_replay_shows_steps_and_hides_what_a_side_conversation_inherited():
    log = [start("1"), user("1"), reply("", 1, calls=[("c1", "read", {"path": "a"})]), result("c1", 2), reply("ok", 3), end(3)]
    shown = turns.replay(log)
    assert [e["type"] for e in shown] == ["history", "tool_start", "tool_end", "history"]
    assert shown[2]["seconds"] == 1 and shown[2]["ok"] and shown[3]["turn"] == 1 and shown[3]["spent"]["calls"] == 2
    inherited = [{**e, "inherited": True} for e in log]
    side = inherited + [{"type": "branch", "side": True, "of": "x"}, start("2"), user("2"), reply("b"), end()]
    assert [(e["text"], e["turn"]) for e in turns.replay(side)] == [("2", 2), ("b", 2)]


def test_what_members_said_and_did_comes_back_with_the_conversation():
    log = [{"type": "turn-start", "text": "比較", "ts": "2027-01-02T00:00:00+00:00"},
           {"type": "message", "role": "assistant", "content": "先看檔", "agent": "乙", "ts": "2027-01-02T00:00:02+00:00",
            "tool_calls": [{"id": "1", "name": "read", "arguments": "{}"}]},
           {"type": "tool-result", "agent": "乙", "call_id": "1", "name": "read", "output": "x", "ts": "2027-01-02T00:00:05+00:00"},
           {"type": "telemetry", "agent": "乙", "tool_calls": 1},
           {"type": "message", "role": "assistant", "content": "發言", "agent": "room/甲"},
           {"type": "agent-run", "name": "乙", "status": "done", "seconds": 5},
           {"type": "message", "role": "assistant", "content": "好了"},
           {"type": "turn-end", "state": "done"},
           {"type": "files", "items": [{"path": "a.xlsx", "bytes": 1}]}]
    shown = turns.replay(log)
    assert [(e["type"], e.get("step")) for e in shown if e["type"].startswith("subagent")] == [
        ("subagent_start", None), ("subagent_step", "say"), ("subagent_step", "tool_start"), ("subagent_step", "tool_end"), ("subagent_end", None)]
    assert shown[-1] == {"type": "files", "items": [{"path": "a.xlsx", "bytes": 1}], "replay": True}


@pytest.mark.skipif(sys.platform != "linux", reason="thread numbers share the process numbers on Linux only")
def test_a_thread_with_the_old_number_is_not_the_old_process():
    assert turns._alive(os.getppid())
    done = threading.Event()
    thread = threading.Thread(target=done.wait)
    thread.start()
    try:
        assert thread.native_id != os.getpid() and not turns._alive(thread.native_id)
    finally:
        done.set()
        thread.join()


def test_a_member_cut_off_by_a_restart_is_not_shown_as_still_working():
    log = [{"type": "turn-start", "text": "比較"}, {"type": "message", "role": "assistant", "content": "先看檔", "agent": "乙"},
           {"type": "turn-start", "text": "比較", "attempt": 1}, {"type": "message", "role": "assistant", "content": "好了"},
           {"type": "turn-end", "state": "done"}]
    assert [e["ok"] for e in turns.replay(log) if e["type"] == "subagent_end"] == [False]
