"""Chats: colleagues saved from the web, groups, the chat list and who has read what."""

import json
import os
import time

import pytest

from xharness import chats
from xharness.config import ResolvedConfig
from xharness.context import Harness
from xharness.discuss import discussion_plugin
from xharness.identity import User
from xharness.llm import AssistantTurn, Usage
from xharness.roles import (AVATAR_COLORS, AVATAR_EYES, AVATAR_SHAPES, Role, RoleError, avatar_of, delete_role,
                            parse_role, render_role, roles_plugin, save_role)
from xharness.session import SessionLog, session_plugin
from xharness.telemetry import telemetry_plugin
from xharness.tools import tools_plugin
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


def test_group_spec_checks_name_lead_members_and_models():
    spec = chats.group_spec({"name": "  軟體  開發組 ", "lead": "a", "members": ["b", "a", "b"]}, MATES, {"local"})
    assert spec == {"kind": "group", "name": "軟體 開發組", "lead": "a", "members": ["b"]}
    assert chats.people(spec) == ["a", "b"]
    for body, said in [({"lead": "a", "members": ["b"]}, "名字"), ({"name": "g", "members": ["a", "b"]}, "組長"),
                       ({"name": "g", "lead": "a", "members": ["a"]}, "1到5"),
                       ({"name": "g", "lead": "a", "members": ["ghost"]}, "找不到"),
                       ({"name": "g", "lead": "c", "members": ["a"]}, "地端"),
                       ({"name": "g", "lead": "a", "members": "b"}, "組員")]:
        with pytest.raises(chats.ChatError, match=said):
            chats.group_spec(body, MATES, {"local"})


def test_the_lead_is_told_who_its_members_are():
    brief = chats.lead_brief({"name": "開發組", "members": ["b", "x"]}, {"b": {"description": "寫測試"}})
    assert "「開發組」的組長" in brief and "「b」：寫測試" in brief and "「x」：（沒有說明）" in brief
    assert "subagent_batch" in brief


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
    alice.mark("20261206-010203-abcdef", None)     # put back to not seen
    alice.mark("20261206-010203-abcdef", None)
    assert alice.load() == {}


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
    assert resumed.title == "writer"


def test_the_list_shows_a_markdown_reply_as_plain_text(tmp_path):
    from xharness.session import plain_line

    assert plain_line("**個數：42**\n- 總和 `6321`\n## 結論 見[說明](http://x)") == "個數：42 總和 6321 結論 見說明"
    assert plain_line("| 方式 | 速度 |\n|---|:--|\n| 完整<br>Full | 慢 |") == "方式・速度 完整 Full・慢"
    assert plain_line("先用ask_user問 a | b") == "先用ask_user問 a | b"
    app, llm = make_app(tmp_path)
    llm.stream = lambda messages, tools, on_delta=None: AssistantTurn(content="**結果**：\n- 個數 **42**", usage=Usage(5, 5))
    app.save_colleague(ALICE, fields())
    conv = app.open_chat(ALICE, {"kind": "colleague", "colleague": "writer"})
    app.send(conv, "算一下")
    wait_idle(conv)
    live = next(i for i in app.chat_list(ALICE)["items"] if i["session"] == conv.session_id)
    again, _ = make_app(tmp_path)
    stored = next(i for i in again.chat_list(ALICE)["items"] if i["session"] == conv.session_id)
    assert live["last"] == stored["last"] == "結果： 個數 42"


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
        app.open_chat(ALICE, {"kind": "group", "name": "g", "lead": "a", "members": ["b"]})
    with pytest.raises(chats.ChatError):
        app.open_chat(ALICE, {"kind": "nonsense"})
    with pytest.raises(chats.ChatError, match="找不到"):
        app.open_chat(BOB, {"kind": "group", "name": "g", "lead": "a", "members": ["b"]})


class Lead(Fake):
    """The lead hands one piece to a member named only in `name`, one to the same member under
    a task label, and one to an outsider, then sums up."""

    def stream(self, messages, tools, on_delta=None):
        system = messages[0]["content"] if messages[0]["role"] == "system" else ""
        self.calls.append(system)
        if "的組長" in system and not any(m["role"] == "tool" for m in messages):
            tasks = [{"name": "b", "task": "寫測試"}, {"agent": "b", "name": "檢查計算", "task": "再看一次"},
                     {"agent": "outsider", "task": "看程式"}]
            return AssistantTurn(content="", usage=Usage(5, 5), tool_calls=[
                {"id": "call_1", "name": "subagent_batch", "arguments": json.dumps({"tasks": tasks})}])
        return AssistantTurn(content="組員交回了，整合如下。" if "的組長" in system else "測試寫好了。", usage=Usage(5, 5))


def test_a_group_lead_hands_work_to_its_members_only(tmp_path):
    from xharness.subagent import subagent_plugin
    app, _ = make_app(tmp_path)
    llm = Lead()
    factory = app.harness_factory

    def with_subagents(resume, user=None):
        h = factory(resume, user)
        h.use("subagent", subagent_plugin())
        h.ctx.replace("llm", llm)
        return h

    app.harness_factory = with_subagents
    app.save_colleague(ALICE, fields(name="a", prompt="你是甲。", tools=["discussion"]))
    app.save_colleague(ALICE, fields(name="b", prompt="你是乙。", section=""))
    app.save_colleague(ALICE, fields(name="outsider", prompt="你是外人。", section=""))
    conv = app.open_chat(ALICE, {"kind": "group", "name": "開發組", "lead": "a", "members": ["b"]})
    assert conv.title == "開發組"
    hidden = conv.agent.options.exclude_tools
    assert "subagent_batch" not in hidden and "subagent" not in hidden and "discussion_join" in hidden
    assert "outsider" not in conv.agent.messages[0]["content"]
    app.send(conv, "幫專案補測試")
    wait_idle(conv)
    asked = " ".join(llm.calls)
    assert "你是甲。" in asked and "你是乙。" in asked and "你是外人。" not in asked
    events = SessionLog.load(conv.session_id, "alice")
    result = next(e for e in events if e["type"] == "tool-result" and e["name"] == "subagent_batch")["output"]
    assert "## b\n測試寫好了。" in result and "only to your team members" in result
    assert "## b-2\n測試寫好了。" in result and "檢查計算" not in result
    assert conv.agent.messages[-1]["content"] == "組員交回了，整合如下。"
    row = next(i for i in app.chat_list(ALICE)["items"] if i["session"] == conv.session_id)
    assert row["section"] == "群組" and [m["name"] for m in row["members"]] == ["a", "b"]
    assert row["last"] == "組員交回了，整合如下。"
    again, _ = make_app(tmp_path)
    assert again.create(resume=conv.session_id, user=ALICE).title == "開發組"


class FailingLead(Fake):
    """The lead reads the plan, hands it to b, then its model fails while integrating (empty replies)
    until `healed`; b answers and remembers what it was told."""

    def __init__(self):
        super().__init__()
        self.lead_steps, self.member_prompts, self.healed = 0, [], False

    def stream(self, messages, tools, on_delta=None):
        system = messages[0]["content"] if messages[0]["role"] == "system" else ""
        if "的組長" not in system:
            self.member_prompts.append(system)
            return AssistantTurn(content="核對完畢：第3頁的總額少算100元。", usage=Usage(5, 5))
        self.lead_steps += 1
        if self.lead_steps == 1:
            return AssistantTurn(content="", tool_calls=[{"id": "r1", "name": "read", "arguments": '{"path": "plan.txt"}'}])
        if self.lead_steps == 2:
            return AssistantTurn(content="", tool_calls=[
                {"id": "s1", "name": "subagent_batch", "arguments": json.dumps({"tasks": [{"agent": "b", "task": "核對金額"}]})}])
        return AssistantTurn(content="整合好了：總額少算100元。" if self.healed else "", usage=Usage(5, 5))


def app_with_members(tmp_path, llm, user):
    from xharness.subagent import subagent_plugin
    from xharness.tools.fs import fs_tools_plugin
    app, _ = make_app(tmp_path)
    factory = app.harness_factory

    def with_subagents(resume, user=None):
        h = factory(resume, user)
        h.use("tool-fs", fs_tools_plugin)
        h.use("subagent", subagent_plugin())
        h.ctx.replace("llm", llm)
        return h

    app.harness_factory = with_subagents
    app.save_colleague(user, fields(name="a", prompt="你是甲。"))
    app.save_colleague(user, fields(name="b", prompt="你是乙。", section=""))
    return app


def test_a_member_is_done_even_without_accounts_and_a_workspace_of_ones_own(tmp_path, monkeypatch):
    from xharness.web import OPERATOR
    monkeypatch.chdir(tmp_path)
    app = app_with_members(tmp_path, FailingLead(), OPERATOR)
    conv = app.open_chat(OPERATOR, {"kind": "group", "name": "核對組", "lead": "a", "members": ["b"]})
    assert conv.agent.options.cwd is None
    app.send(conv, "核對計畫書的金額")
    wait_idle(conv)
    item = conv.current_work()[0]
    assert item["state"] == "done" and (tmp_path / item["file"]).is_file()


def test_members_results_survive_a_failed_integration_and_can_be_integrated_again(tmp_path):
    from xharness.agent import EMPTY_REPLY_STOP
    llm = FailingLead()
    app = app_with_members(tmp_path, llm, ALICE)
    conv = app.open_chat(ALICE, {"kind": "group", "name": "核對組", "lead": "a", "members": ["b"]})
    cwd = conv.agent.options.cwd
    with open(os.path.join(cwd, "plan.txt"), "w", encoding="utf-8") as handle:
        handle.write("第一行\n第二行\n第三行")
    app.send(conv, "核對計畫書的金額")
    wait_idle(conv)
    logged = SessionLog.load(conv.session_id, "alice")
    assert [e["attempt"] for e in logged if e["type"] == "empty-reply"] == [1, 2]
    assert next(e for e in reversed(conv.events) if e["type"] == "done")["answer"] == EMPTY_REPLY_STOP
    told = llm.member_prompts[0]
    assert "組長已經讀過的檔案" in told and "plan.txt（3行）" in told
    item = conv.current_work()[0]
    assert item["state"] == "done" and item["answer"].startswith("核對完畢")
    with open(os.path.join(cwd, item["file"]), encoding="utf-8") as handle:
        assert "核對金額" in handle.read()
    assert item["file"].startswith(os.path.join(".xharness", "results"))

    llm.healed, asked_members = True, len(llm.member_prompts)
    assert app.send(conv, "請讀組員的成果重新整合", keep_work=True)
    wait_idle(conv)
    assert conv.agent.messages[-1]["content"] == "整合好了：總額少算100元。"
    assert [w["id"] for w in conv.current_work()] == [item["id"]] and len(llm.member_prompts) == asked_members
    resumed, _ = make_app(tmp_path)
    again = resumed.create(resume=conv.session_id, user=ALICE)
    assert [w["file"] for w in again.current_work()] == [item["file"]]


def test_the_lead_is_told_how_many_requests_its_model_server_takes():
    chat = {"name": "g", "members": ["b"]}
    assert "輪流做" in chats.lead_brief(chat, {}, 1) and "同時做" not in chats.lead_brief(chat, {}, 1)
    assert "同時算4個請求" in chats.lead_brief(chat, {}, 4)
    assert "讓組員同時做" in chats.lead_brief(chat, {}) and "寫進context" in chats.lead_brief(chat, {})
    assert chats.handoff_brief([]) == ""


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
        assert call("POST", "/api/chats/delete", {"sessions": [conv["session"]]}) == (200, {"deleted": 1})
        assert call("POST", "/api/chats/delete", {"sessions": "all"})[0] == 400
    finally:
        server.shutdown()
        server.server_close()
        app.dispose()


def test_a_deleted_chat_is_gone_for_good_and_only_its_owner_may_delete_it(tmp_path):
    app, _ = make_app(tmp_path)
    keep, drop = app.create(user=ALICE), app.create(user=ALICE)
    for conv in (keep, drop):
        app.send(conv, "測試一下")
        wait_idle(conv)
    assert app.delete_chats(BOB, [drop.session_id]) == 0       # Bob's folder has no such chat
    drop.running = True
    with pytest.raises(chats.ChatError):
        app.delete_chats(ALICE, [drop.session_id])
    drop.running = False
    assert app.delete_chats(ALICE, [drop.session_id, drop.session_id, "../keep"]) == 1
    sessions = {i["session"] for i in app.chat_list(ALICE)["items"]}
    assert keep.session_id in sessions and drop.session_id not in sessions
    assert drop.id not in app.conversations
    again, _ = make_app(tmp_path)
    assert drop.session_id not in {i["session"] for i in again.chat_list(ALICE)["items"]}
    for bad in ([], "x", ["s"] * 201):
        with pytest.raises(chats.ChatError):
            app.delete_chats(ALICE, bad)


def test_an_assistant_chat_left_empty_is_not_listed(tmp_path):
    app, _ = make_app(tmp_path)
    app.create(user=ALICE)
    assert not [i for i in app.chat_list(ALICE)["items"] if i["chat"]["kind"] == "assistant"]
    again, _ = make_app(tmp_path)
    assert not [i for i in again.chat_list(ALICE)["items"] if i["chat"]["kind"] == "assistant"]


def test_an_approval_nobody_answers_is_refused_and_no_longer_pending(tmp_path, monkeypatch):
    import xharness.web as web
    monkeypatch.setattr(web, "APPROVAL_TIMEOUT_SECONDS", 0.01)
    app, _ = make_app(tmp_path)
    conv = app.create(user=ALICE)
    assert conv.agent.options.prompt("[阿哲] bash: ls") is False
    assert conv.summary()["pending_approvals"] == []
