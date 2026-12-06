"""Chats: colleagues saved from the web, groups, the chat list and who has read what."""

import json
import os
import time

import pytest

from xharness import chats
from xharness.agent import Agent, AgentOptions
from xharness.config import ResolvedConfig
from xharness.context import Harness
from xharness.discuss import discussion_plugin
from xharness.identity import User
from xharness.llm import AssistantTurn, Usage
from xharness.roles import (AVATAR_COLORS, AVATAR_EYES, AVATAR_SHAPES, Role, RoleError, avatar_of, delete_role,
                            parse_role, render_role, roles_plugin, save_role)
from xharness.session import SessionLog, session_plugin
from xharness.telemetry import telemetry_plugin
from xharness.tools import Tool, ToolResult, tools_plugin
from xharness.web import WebApp


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def fields(**over):
    base = {"name": "writer", "description": "寫新聞稿", "prompt": "你負責寫新聞稿。",
            "shape": AVATAR_SHAPES[0], "color": AVATAR_COLORS[0], "eyes": "sleepy", "section": "公關組"}
    return {**base, **over}


# --- colleague files -------------------------------------------------------------------------

def test_a_saved_colleague_loads_back_with_its_avatar_and_section(tmp_path):
    path = save_role(str(tmp_path / "agents"), fields(tools=["read_file"], max_turns="12"))
    with open(path, encoding="utf-8") as handle:
        role = parse_role(handle.read(), "", "x", path)
    assert (role.name, role.description, role.section, role.tools, role.max_turns) == \
        ("writer", "寫新聞稿", "公關組", ("read_file",), 12)
    assert avatar_of(role) == (AVATAR_SHAPES[0], AVATAR_COLORS[0], "sleepy")
    assert role.public()["avatar"] == {"shape": AVATAR_SHAPES[0], "color": AVATAR_COLORS[0], "eyes": "sleepy"}
    old = Role("w", "", "x", None, None, None, None, "", "", f"{AVATAR_SHAPES[1]} {AVATAR_COLORS[1]}")
    assert avatar_of(old)[:2] == (AVATAR_SHAPES[1], AVATAR_COLORS[1]) and avatar_of(old)[2] in AVATAR_EYES


@pytest.mark.parametrize("bad, said", [
    ({"name": "有 空格"}, "名字"), ({"name": "../x"}, "名字"), ({"prompt": "  "}, "負責的事"),
    ({"prompt": "---\nname: evil"}, "---"), ({"shape": "star"}, "頭像"), ({"color": "#ff0000"}, "頭像"), ({"eyes": "laser"}, "頭像"),
    ({"tools": ["rm -rf"]}, "工具"), ({"max_turns": "999"}, "輪數"), ({"max_turns": "abc"}, "輪數"),
])
def test_a_colleague_that_would_not_load_back_is_refused(bad, said):
    with pytest.raises(RoleError, match=said):
        render_role(fields(**bad))


def test_front_matter_cannot_be_smuggled_through_one_line_fields(tmp_path):
    path = save_role(str(tmp_path), fields(description="ok\nmodel: paid-cloud\ntools: shell", section="a\nb"))
    with open(path, encoding="utf-8") as handle:
        role = parse_role(handle.read(), "", "x", path)
    assert role.model is None and role.tools is None and role.section == "a b"


def test_rename_replaces_the_file_and_duplicates_are_refused(tmp_path):
    root = str(tmp_path)
    save_role(root, fields())
    save_role(root, fields(name="editor"))
    with pytest.raises(RoleError, match="已經有"):
        save_role(root, fields(name="editor"), replace="writer")
    save_role(root, fields(name="author"), replace="writer")
    assert sorted(os.listdir(root)) == ["author.md", "editor.md"]
    with pytest.raises(RoleError, match="找不到"):
        save_role(root, fields(name="poet"), replace="ghost")
    assert delete_role(root, "author") and not delete_role(root, "author") and not delete_role(root, "../editor")


def test_an_avatar_is_stable_without_one_set():
    role = Role("小明", "", "x", None, None, None, None, "", "")
    assert avatar_of(role) == avatar_of(Role("小明", "", "y", None, None, None, None, "", ""))
    assert avatar_of(role)[0] in AVATAR_SHAPES and avatar_of(role)[1] in AVATAR_COLORS and avatar_of(role)[2] in AVATAR_EYES


# --- groups ----------------------------------------------------------------------------------

MATES = {"a": {"model": "local"}, "b": {"model": None}, "c": {"model": "cloud"}}


def test_group_spec_checks_name_members_models_mode_and_rounds():
    spec = chats.group_spec({"name": "  軟體  開發組 ", "members": ["a", "b", "a"], "mode": "debate", "rounds": "3"},
                            MATES, {"local"})
    assert spec == {"kind": "group", "name": "軟體 開發組", "members": ["a", "b"], "mode": "debate", "rounds": 3}
    for body, said in [({"members": ["a", "b"]}, "名字"), ({"name": "g", "members": ["a"]}, "2到6"),
                       ({"name": "g", "members": ["a", "ghost"]}, "找不到"),
                       ({"name": "g", "members": ["a", "c"]}, "地端"),
                       ({"name": "g", "members": ["a", "b"], "mode": "teams"}, "討論方式"),
                       ({"name": "g", "members": ["a", "b"], "rounds": 9}, "輪數"),
                       ({"name": "g", "members": "a,b"}, "成員")]:
        with pytest.raises(chats.ChatError, match=said):
            chats.group_spec(body, MATES, {"local"})


def test_a_group_message_carries_the_latest_conclusions_as_background():
    chat = {"kind": "group", "name": "g", "members": ["a", "b"], "mode": "review", "rounds": 2}
    task = chats.group_task(chat, "下一題", ["一", "二", "三", "四"])
    assert task["participants"] == [{"agent": "a"}, {"agent": "b"}]
    assert (task["topic"], task["mode"], task["rounds"]) == ("下一題", "review", 2)
    assert "一" not in task["context"] and task["context"].index("二") < task["context"].index("四")
    assert chats.group_task(chat, "x", [])["context"] == ""


def test_a_group_answers_with_the_conclusion_only():
    out = "Discussion ab (圓桌討論): 3 turns, ended because 輪數用完, 9 tokens.\n\n## Summary\n要加。\n\n## 定稿\n稿\n\n## Transcript\n甲：…"
    assert chats.group_answer(out) == "要加。\n\n## 定稿\n稿"
    assert chats.group_answer("no summary here") == "no summary here"


def test_sections_and_the_chat_event():
    mates = {"w": {"section": "公關組"}, "v": {}}
    assert chats.section_of({"kind": "colleague", "colleague": "w"}, mates) == "公關組"
    assert chats.section_of({"kind": "colleague", "colleague": "v"}, mates) == "助手"
    assert chats.section_of({"kind": "group"}, mates) == "群組"
    assert chats.section_of({"kind": "channel"}, mates) == "外部頻道"
    assert chats.section_of(None, mates) == "助手"
    events = [{"type": "meta"}, {"type": "chat", "kind": "group", "name": "g", "ts": "t", "agent": "main"}]
    assert chats.from_events(events) == {"kind": "group", "name": "g"}
    assert chats.from_events([{"type": "chat", "kind": "bogus"}]) is None


def test_seen_is_kept_per_person_and_ignores_bad_ids():
    alice, bob = chats.SeenStore("alice"), chats.SeenStore("bob")
    alice.mark("20261206-010203-abcdef", 50.0)
    alice.mark("20261206-010203-abcdef", 10.0)     # never goes back
    alice.mark("../../etc", 99.0)
    assert alice.load() == {"20261206-010203-abcdef": 50.0}
    assert bob.load() == {}


# --- run_tool --------------------------------------------------------------------------------

class Log:
    def __init__(self):
        self.events, self.id = [], "s1"

    def append(self, event):
        self.events.append(event)


def test_run_tool_logs_the_call_like_a_model_turn(tmp_path):
    seen = []
    h = Harness()
    h.use("tools", tools_plugin)
    h.use("telemetry", telemetry_plugin())
    h.ctx.get("tools").register(Tool("echo", "echo", {"type": "object", "properties": {}},
                                     lambda args, ctx: seen.append(args) or ToolResult("echoed " + args["x"])))
    log = Log()
    h.ctx.provide("session", log)
    agent = Agent(h.ctx, AgentOptions(cwd=str(tmp_path), approval_mode="auto"))
    assert agent.run_tool("hi", "echo", {"x": "1"}) == "echoed 1"
    assert seen == [{"x": "1"}]
    kinds = [(e["type"], e.get("role")) for e in log.events if e["type"] in ("message", "tool-result")]
    assert kinds == [("message", "user"), ("message", "assistant"), ("tool-result", None), ("message", "assistant")]
    call = next(e for e in log.events if e["type"] == "tool-result")["call_id"]
    assert [m["role"] for m in agent.messages[-4:]] == ["user", "assistant", "tool", "assistant"]
    assert agent.messages[-3]["tool_calls"][0]["id"] == call == agent.messages[-2]["tool_call_id"]


# --- the web app -----------------------------------------------------------------------------

class Fake:
    """A model that answers every call with one line, and remembers who was asked."""

    def __init__(self):
        self.model, self.base_url, self.context_tokens, self.vision = "fake", "http://127.0.0.1:1/v1", None, False
        self.calls = []

    def stream(self, messages, tools, on_delta=None):
        self.calls.append(messages[0]["content"] if messages[0]["role"] == "system" else "")
        return AssistantTurn(content="我同意，出處：測試。", usage=Usage(5, 5))


def make_app(tmp_path):
    llm = Fake()

    def factory(resume, user=None):
        h = Harness()
        h.use("tools", tools_plugin)
        h.use("telemetry", telemetry_plugin())
        h.use("roles", roles_plugin({}, site_dir=str(tmp_path / "site")))
        h.use("discussion", discussion_plugin())
        h.use("session", session_plugin(resume, user.name if user else None, meta={"model": "fake"}))
        h.ctx.provide("llm", llm)
        return h

    config = ResolvedConfig(provider={"base_url": "http://127.0.0.1:1/v1", "model": "fake"}, provider_name="local",
                            providers={"local": {"base_url": "http://127.0.0.1:1/v1", "model": "fake"},
                                       "paid": {"base_url": "https://api.example.com/v1", "model": "big"}})
    return WebApp(config, approval_mode="auto", harness_factory=factory), llm


ALICE = User("alice")
BOB = User("bob")
ADMIN = User("root", administrator=True, role="admin")


def wait_idle(conv):
    deadline = time.time() + 10
    while time.time() < deadline and conv.running:
        time.sleep(0.02)
    assert not conv.running


def test_a_colleague_belongs_to_whoever_made_it(tmp_path):
    app, _ = make_app(tmp_path)
    app.save_colleague(ALICE, fields(shared=True))        # not an admin: lands in her own folder
    assert [i["name"] for i in app.colleagues(ALICE)["items"] if i["editable"]] == ["writer"]
    assert "writer" not in [i["name"] for i in app.colleagues(BOB)["items"]]
    assert "writer" not in [i["chat"].get("colleague") for i in app.chat_list(BOB)["items"]]
    with pytest.raises(RoleError):
        app.save_colleague(BOB, {"action": "delete", "name": "writer"})
    assert app.colleagues(ALICE)["can_share"] is False


def test_an_admin_shares_a_colleague_with_everyone(tmp_path):
    app, _ = make_app(tmp_path)
    app.save_colleague(ADMIN, fields(name="helpdesk", shared=True))
    row = next(i for i in app.colleagues(BOB)["items"] if i["name"] == "helpdesk")
    assert row["shared"] and not row["editable"]
    with pytest.raises(RoleError):
        app.save_colleague(BOB, {"action": "delete", "name": "helpdesk"})


def test_a_colleague_may_only_use_models_and_tools_its_maker_may(tmp_path):
    app, _ = make_app(tmp_path)
    limited = User("carol", allowed_providers=("local",))
    with pytest.raises(RoleError, match="模型"):
        app.save_colleague(limited, fields(model="paid"))
    with pytest.raises(RoleError, match="工具"):
        app.save_colleague(limited, fields(tools=["no_such_tool"]))
    app.save_colleague(limited, fields(model="local"))


def test_the_chat_list_shows_colleagues_before_the_first_message(tmp_path):
    app, _ = make_app(tmp_path)
    app.save_colleague(ALICE, fields())
    listing = app.chat_list(ALICE)
    row = next(i for i in listing["items"] if i["chat"].get("colleague") == "writer")
    assert row["session"] is None and row["last"] == "" and row["section"] == "公關組" and row["since"] > 0
    assert listing["sections"][:2] == ["助手", "群組"] and listing["sections"][-1] == "外部頻道"
    assert "公關組" in listing["sections"]


def test_talking_to_a_colleague_uses_its_instructions_and_survives_a_restart(tmp_path):
    app, llm = make_app(tmp_path)
    app.save_colleague(ALICE, fields())
    conv = app.open_chat(ALICE, {"kind": "colleague", "colleague": "writer"})
    app.send(conv, "寫一段")
    wait_idle(conv)
    assert "你是同事「writer」" in llm.calls[-1] and "你負責寫新聞稿。" in llm.calls[-1]
    rows = [i for i in app.chat_list(ALICE)["items"] if i["chat"].get("colleague") == "writer"]
    assert len(rows) == 1 and rows[0]["session"] == conv.session_id and rows[0]["last"]
    again, _ = make_app(tmp_path)
    resumed = again.create(resume=conv.session_id, user=ALICE)
    assert resumed.chat["kind"] == "colleague" and resumed.chat["colleague"] == "writer"


def test_unread_until_opened(tmp_path):
    app, _ = make_app(tmp_path)
    app.save_colleague(ALICE, fields())
    conv = app.open_chat(ALICE, {"kind": "colleague", "colleague": "writer"})
    app.send(conv, "寫一段")
    wait_idle(conv)
    conv.last_activity = time.time() + 5
    row = next(i for i in app.chat_list(ALICE)["items"] if i["session"] == conv.session_id)
    assert row["unread"]
    chats.SeenStore("alice").mark(conv.session_id, time.time() + 10)
    row = next(i for i in app.chat_list(ALICE)["items"] if i["session"] == conv.session_id)
    assert not row["unread"]


def test_a_group_on_a_paid_model_is_refused(tmp_path):
    app, _ = make_app(tmp_path)
    app.save_colleague(ALICE, fields(name="a"))
    app.save_colleague(ALICE, fields(name="b", model="paid"))
    with pytest.raises(chats.ChatError, match="地端"):
        app.open_chat(ALICE, {"kind": "group", "name": "g", "members": ["a", "b"]})
    with pytest.raises(chats.ChatError):
        app.open_chat(ALICE, {"kind": "nonsense"})
    with pytest.raises(chats.ChatError, match="找不到"):
        app.open_chat(BOB, {"kind": "group", "name": "g", "members": ["a", "b"]})


def test_a_group_message_opens_a_discussion_among_its_members(tmp_path):
    app, llm = make_app(tmp_path)
    app.save_colleague(ALICE, fields(name="a", prompt="你是甲。"))
    app.save_colleague(ALICE, fields(name="b", prompt="你是乙。", section=""))
    conv = app.open_chat(ALICE, {"kind": "group", "name": "開發組", "members": ["a", "b"], "rounds": 1})
    assert conv.title == "開發組"
    app.send(conv, "要不要改版？")
    wait_idle(conv)
    asked = " ".join(llm.calls)
    assert "你是甲。" in asked and "你是乙。" in asked
    events = SessionLog.load(conv.session_id, "alice")
    chat = [e for e in events if e["type"] == "chat"]
    assert chat and chat[0]["members"] == ["a", "b"]
    call = next(e for e in events if e["type"] == "message" and e.get("tool_calls"))
    assert call["tool_calls"][0]["name"] == "discussion"
    assert json.loads(call["tool_calls"][0]["arguments"])["participants"] == [{"agent": "a"}, {"agent": "b"}]
    row = next(i for i in app.chat_list(ALICE)["items"] if i["session"] == conv.session_id)
    assert row["section"] == "群組" and [m["name"] for m in row["members"]] == ["a", "b"]
    assert not row["last"].startswith("Discussion") and "Transcript" not in conv.agent.messages[-1]["content"]


def test_the_chat_routes(tmp_path):
    import http.client
    import threading
    from http.server import ThreadingHTTPServer

    from xharness.web import CSRF_HEADER, make_handler

    app, _ = make_app(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def call(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request(method, path, body=json.dumps(body) if body is not None else None,
                     headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", CSRF_HEADER: "1"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        conn.close()
        return response.status, payload

    try:
        assert call("POST", "/api/colleagues", fields(name="bad name"))[0] == 400
        assert call("POST", "/api/colleagues", fields())[0] == 200
        status, listing = call("GET", "/api/chats")
        assert status == 200 and any(i["chat"].get("colleague") == "writer" for i in listing["items"])
        assert call("GET", "/api/colleagues")[1]["can_share"] is True
        status, conv = call("POST", "/api/chats", {"kind": "colleague", "colleague": "writer"})
        assert status == 201 and conv["chat"]["kind"] == "colleague"
        assert call("POST", "/api/chats", {"kind": "group", "name": "g", "members": ["writer"]})[0] == 400
        assert call("POST", "/api/chats/seen", {"session": "../x"}) == (200, {"ok": True})
    finally:
        server.shutdown()
        server.server_close()
        app.dispose()


def test_an_assistant_chat_left_empty_is_not_listed(tmp_path):
    app, _ = make_app(tmp_path)
    app.create(user=ALICE)
    assert not [i for i in app.chat_list(ALICE)["items"] if i["chat"]["kind"] == "assistant"]
    again, _ = make_app(tmp_path)
    assert not [i for i in again.chat_list(ALICE)["items"] if i["chat"]["kind"] == "assistant"]


def test_an_old_group_answer_lists_its_conclusion(tmp_path):
    from xharness.session import session_summary
    log = SessionLog(None, "alice")
    log.append({"type": "chat", "kind": "group", "name": "g", "members": ["a", "b"], "mode": "roundtable", "rounds": 1})
    log.append({"type": "message", "role": "user", "content": "要不要？"})
    log.append({"type": "message", "role": "assistant",
                "content": "Discussion x (圓桌討論): 2 turns.\n\n## Summary\n要加。\n\n## Transcript\n甲：不要"})
    assert session_summary(log.id, "alice")["last"] == "要加。"
