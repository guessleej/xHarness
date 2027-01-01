"""The transcript search: what it finds, how it keeps up, and that deleted text is gone."""

import json
import os
import stat

import pytest

from xharness import searchindex
from xharness.session import delete_session, search_sessions, sessions_dir


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    os.makedirs(sessions_dir(None), exist_ok=True)


def append(session, *events, user=None):
    os.makedirs(sessions_dir(user), exist_ok=True)
    with open(os.path.join(sessions_dir(user), f"{session}.jsonl"), "a", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def said(text, role="user", **more):
    return {"type": "message", "role": role, "content": text, **more}


def ids(query, user=None):
    return sorted(hit["id"] for hit in search_sessions(query, user))


def index_path(user=None):
    return os.path.join(sessions_dir(user), searchindex.INDEX_FILE)


def test_finds_chinese_parts_of_words_and_tool_output():
    append("a", said("請整理xHarness的校慶通知"), {"type": "tool-result", "name": "bash", "output": "disk 93% used_by root"})
    append("b", said("無關的事"))
    assert ids("校慶") == ids("harness") == ids("通知 xharness") == ["a"]
    assert ids("校慶 沒有這個") == []
    hit = search_sessions("93%", None)[0]
    assert hit["kind"] == "tool" and "93%" in hit["snippet"] and hit["preview"].startswith("請整理")
    assert ids("usedXby") == [] and ids("9%%") == []      # LIKE wildcards are ordinary characters


def test_what_people_said_is_shown_before_tool_output():
    append("a", {"type": "tool-result", "name": "bash", "output": "報價"}, said("查報價"))
    assert search_sessions("報價", None)[0]["kind"] == "request"


def test_text_the_person_never_saw_as_theirs_is_left_out():
    append("a", said("內部提示", internal=True), said("子代理的話", agent="helper"), said("看得到"))
    assert ids("內部提示") == ids("子代理") == [] and ids("看得到") == ["a"]


def test_keeps_up_with_appends_partial_lines_and_rewrites():
    append("a", said("第一句"))
    assert ids("第一句") == ["a"]
    path = os.path.join(sessions_dir(None), "a.jsonl")
    line = json.dumps(said("第二句"), ensure_ascii=False).encode()
    with open(path, "ab") as handle:
        handle.write(line[:30])
    assert ids("第二句") == []
    with open(path, "ab") as handle:
        handle.write(line[30:] + b"\n")
    assert ids("第二句") == ["a"]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(said("短"), ensure_ascii=False) + "\n")
    assert ids("第一句") == [] and ids("短") == ["a"]


def test_deleted_text_is_gone_from_the_file_at_once():
    append("a", said("SECRET-MARKER-42"))
    append("b", said("其他"))
    assert ids("secret-marker") == ["a"]
    assert delete_session("a", None)
    with open(index_path(), "rb") as handle:
        assert b"SECRET-MARKER-42" not in handle.read()
    assert ids("secret-marker") == [] and ids("其他") == ["b"]


def test_people_do_not_find_each_others_conversations_and_the_file_is_private():
    append("a", said("機密專案"), user="alice")
    append("b", said("別的"), user="bob")
    assert ids("機密", "alice") == ["a"] and ids("機密", "bob") == ids("機密") == []
    assert stat.S_IMODE(os.stat(index_path("alice")).st_mode) == 0o600


def test_a_damaged_index_is_rebuilt():
    append("a", said("還在"))
    assert ids("還在") == ["a"]
    with open(index_path(), "wb") as handle:
        handle.write(b"not a database" * 200)
    assert ids("還在") == ["a"]
