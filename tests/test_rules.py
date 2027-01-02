"""Rules and the dispatch desk: a member asks, the person decides, the decision becomes a rule."""

import json
import threading
import time

import pytest

from xharness import rules
from xharness.llm import AssistantTurn, Usage
from xharness.report import format_report
from xharness.rules import RuleError, RuleStore
from xharness.subagent import subagent_plugin
from xharness.tools.ask import ask_tool_plugin

from test_chats import ADMIN, ALICE, BOB, Fake, fields, make_app, wait_idle


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


# --- the store -------------------------------------------------------------------------------

def test_rules_are_numbered_deduplicated_and_cleaned():
    store = RuleStore()
    first = store.add("  小額差異  100元以內照付 ", "alice", groups=["請款組", "請款組", " "])
    assert (first["id"], first["text"], first["groups"], first["hits"]) == ("R1", "小額差異 100元以內照付", ["請款組"], 0)
    assert store.add("小額差異 100元以內照付", "bob", groups=["請款組"])["id"] == "R1"
    assert store.add("月租費以合約編號核對", "alice")["id"] == "R2"
    store.remove("R2", "alice", False)
    assert store.add("第三條", "alice")["id"] == "R2"
    for bad, said in [("", "內容"), ("字" * 301, "300"), ]:
        with pytest.raises(RuleError, match=said):
            store.add(bad, "alice")
    with pytest.raises(RuleError, match="群組"):
        store.add("x", "alice", groups="請款組")


def test_only_the_author_or_an_admin_changes_a_rule():
    store = RuleStore()
    store.add("一條規則", "alice")
    with pytest.raises(PermissionError):
        store.update("R1", {"text": "改掉"}, "bob", False)
    with pytest.raises(PermissionError):
        store.remove("R1", "bob", False)
    assert store.update("R1", {"active": False}, "root", True)["active"] is False
    assert store.update("R1", {"text": "改過", "groups": ["甲組"]}, "alice", False)["text"] == "改過"
    with pytest.raises(KeyError):
        store.update("R9", {"text": "x"}, "alice", True)
    assert store.remove("R1", "alice", False) and not store.remove("R1", "alice", False)


def test_applicable_rules_and_counted_uses():
    store = RuleStore()
    store.add("全部群組", "a")
    store.add("只給甲組", "a", groups=["甲組"])
    store.add("停用的", "a")
    store.update("R3", {"active": False}, "a", False)
    assert [r["id"] for r in store.applicable("甲組")] == ["R1", "R2"]
    assert [r["id"] for r in store.applicable("乙組")] == ["R1"]
    assert rules.cited("依規則R2處理，並依規則 R12 註記；再依規則R2") == ["R2", "R12"]
    assert rules.cited("規則R1是") == ["R1"] and rules.cited("R1") == []
    assert store.record_hits(["R2", "R7"]) == ["R2"]
    assert store.get("R2")["hits"] == 1 and store.get("R2")["last_used"]


def test_the_brief_lists_rules_and_says_how_to_ask():
    assert "ask_user" in rules.brief([]) and "規則（" not in rules.brief([])
    text = rules.brief([{"id": "R2", "text": "乙", "hits": 0}, {"id": "R10", "text": "甲", "hits": 9}])
    assert text.index("R2：乙") < text.index("R10：甲") and "依規則R編號" in text


# --- a group: the member asks, the person decides and keeps it as a rule ---------------------

class Team(Fake):
    """The lead hands one piece to member b; b asks the person, then follows the rule it was given."""

    def stream(self, messages, tools, on_delta=None):
        system = messages[0]["content"] if messages[0]["role"] == "system" else ""
        self.calls.append(system)
        replied = [m for m in messages if m["role"] == "tool"]
        if "的組長" in system:
            if not replied:
                return AssistantTurn(content="", usage=Usage(5, 5), tool_calls=[
                    {"id": "c1", "name": "subagent", "arguments": json.dumps({"agent": "b", "task": "核對第37張"})}])
            return AssistantTurn(content="第37張照付。", usage=Usage(5, 5))
        if not replied:
            return AssistantTurn(content="", usage=Usage(5, 5), tool_calls=[
                {"id": "c2", "name": "ask_user", "arguments": json.dumps({
                    "question": "發票比採購單多5%，要照付嗎？", "about": "第37張・大同文具",
                    "options": [{"label": "照付"}, {"label": "退回"}]})}])
        self.told = replied[-1]["content"]
        return AssistantTurn(content="依規則R1處理：照付。", usage=Usage(5, 5))


def team_app(tmp_path, llm=None):
    app, _ = make_app(tmp_path)
    app.approval_mode = "prompt"
    llm = llm or Team()
    factory = app.harness_factory

    def build(resume, user=None):
        h = factory(resume, user)
        h.use("subagent", subagent_plugin())
        h.use("tool-ask", ask_tool_plugin)
        h.ctx.replace("llm", llm)
        return h

    app.harness_factory = build
    app.save_colleague(ALICE, fields(name="a", prompt="你是組長甲。", section=""))
    app.save_colleague(ALICE, fields(name="b", prompt="你是組員乙。", section=""))
    return app, llm


def wait_for(check, seconds=10):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out")


def test_a_member_asks_and_the_answer_becomes_a_rule(tmp_path):
    RuleStore().add("全公司都適用的舊規則", "root")
    app, llm = team_app(tmp_path)
    conv = app.open_chat(ALICE, {"kind": "group", "name": "請款組", "lead": "a", "members": ["b"]})
    assert "R1：全公司都適用的舊規則" in conv.agent.messages[0]["content"]
    app.send(conv, "核對11月請款單")
    question = wait_for(lambda: (conv.summary()["pending_questions"] or [None])[0])
    assert (question["who"], question["about"]) == ("b", "第37張・大同文具")
    assert conv.work[0]["state"] == "waiting" and conv.work[0]["who"] == "b"
    desk = app.desk(ALICE)
    assert desk["waiting"][0]["kind"] == "question" and desk["waiting"][0]["title"] == "請款組"
    assert desk["work"][0]["counts"]["waiting"] == 1 and app.desk(BOB) == {"waiting": [], "work": []}
    made = app.decide(conv, question["id"], "照付", {"text": "含運費且差額5%以內照付", "scope": "group"})
    assert made["id"] == "R2" and made["groups"] == ["請款組"] and made["author"] == "alice"
    assert made["source"]["about"] == "第37張・大同文具" and made["source"]["answer"] == "照付"
    assert app.decide(conv, question["id"], "退回", {"text": "另一條"}) is None
    wait_idle(conv)
    assert "記成規則R2" in llm.told
    member_prompt = next(c for c in llm.calls if "你是組員乙。" in c)
    assert "R1：全公司都適用的舊規則" in member_prompt and "ask_user" in member_prompt
    assert conv.work[0]["state"] == "done" and conv.work_counts() == {"done": 1, "running": 0, "waiting": 0, "failed": 0}
    assert conv.rules_applied == {"R1": 1} and RuleStore().get("R1")["hits"] == 1
    assert app.desk(ALICE)["waiting"] == []
    decisions = app.usage_report("1d")["agents"]["decisions"]
    assert {k: decisions[k] for k in ("asked", "answered", "rules_applied", "rules", "rules_new")} == {
        "asked": 1, "answered": 1, "rules_applied": 1, "rules": 2, "rules_new": 2}
    assert "組員送來判斷1次、回答1次" in format_report(app.usage_report("1d"))
    app.send(conv, "沒有要派的事")
    wait_idle(conv)
    assert len(conv.work) == 1 and conv.summary()["work"] == [] and conv.work_counts()["done"] == 0
    again, _ = make_app(tmp_path)
    resumed = again.create(resume=conv.session_id, user=ALICE)
    assert [w["state"] for w in resumed.work] == ["done"] and resumed.rules_applied == {"R1": 1}
    assert resumed.requests == 2 and resumed.summary()["work"] == []


class Quiet(Team):
    """Member b never calls ask_user; it only writes that the person should confirm."""

    def stream(self, messages, tools, on_delta=None):
        system = messages[0]["content"] if messages[0]["role"] == "system" else ""
        if "的組長" in system:
            return super().stream(messages, tools, on_delta)
        last = messages[-1]["content"] if messages[-1]["role"] == "user" else ""
        if "只回一個JSON" in last:
            assert tools == []
            return AssistantTurn(content='好的：{"needs":[{"about":"第37張・大同文具","question":"多收5%運費，要照付嗎？",'
                                         '"options":["照付","退回"]},{"question":""}]}', usage=Usage(5, 5))
        if "使用者的判斷" in last:
            self.told = last
            return AssistantTurn(content="第37張退回。", usage=Usage(5, 5))
        return AssistantTurn(content="第37張多收5%，請使用者確認。", usage=Usage(5, 5))


def test_the_program_puts_what_a_quiet_member_left_undecided_to_the_person(tmp_path):
    app, llm = team_app(tmp_path, Quiet())
    conv = app.open_chat(ALICE, {"kind": "group", "name": "請款組", "lead": "a", "members": ["b"]})
    app.send(conv, "核對11月請款單")
    question = wait_for(lambda: (conv.summary()["pending_questions"] or [None])[0])
    assert (question["who"], question["about"]) == ("b", "第37張・大同文具")
    assert [o["label"] for o in question["options"]] == ["照付", "退回"]
    assert app.answer(conv, question["id"], "退回") is True
    wait_idle(conv)
    assert "第37張・大同文具：退回" in llm.told
    assert conv.work[0]["state"] == "done" and conv.summary()["pending_questions"] == []


def test_needs_are_read_tolerantly():
    from xharness.subagent import MAX_NEEDS, parse_needs
    assert parse_needs("沒有") == [] and parse_needs("{壞掉的") == [] and parse_needs('{"needs":"x"}') == []
    many = '{"needs":[' + ",".join('{"question":"q%d","options":["甲","乙"]}' % i for i in range(5)) + "]}"
    assert len(parse_needs(many)) == MAX_NEEDS
    assert parse_needs('{"needs":[{"question":"q","options":"甲"}]}') == []


def test_a_child_outside_a_group_still_cannot_ask():
    from xharness.subagent import CHILD_TOOLS
    assert "ask_user" in CHILD_TOOLS


def test_work_cut_off_by_a_restart_reads_as_not_finished(tmp_path):
    app, _ = team_app(tmp_path)
    conv = app.open_chat(ALICE, {"kind": "group", "name": "請款組", "lead": "a", "members": ["b"]})
    session = conv.harness.ctx.get("session")
    session.append({"type": "message", "role": "user", "content": "核對"})
    session.append({"type": "work", "id": 1, "agent": "b", "who": "b", "task": "核對", "state": "running"})
    again, _ = make_app(tmp_path)
    resumed = again.create(resume=conv.session_id, user=ALICE)
    assert resumed.work[0]["state"] == "failed" and resumed.work[0]["interrupted"] is True
    assert resumed.work[0]["turn"] == 1 and resumed.summary()["work_counts"]["failed"] == 1


def test_rule_routes_check_who_may_change_what(tmp_path):
    app, _ = make_app(tmp_path)
    made = app.save_rule(ALICE, {"text": "阿麗的規則"})
    with pytest.raises(PermissionError):
        app.save_rule(BOB, {"action": "update", "id": made["id"], "text": "改掉"})
    listing = app.rules(BOB)
    assert listing["items"][0]["can_edit"] is False and app.rules(ADMIN)["items"][0]["can_edit"] is True
    changed = app.save_rule(ADMIN, {"action": "update", "id": made["id"], "active": False})
    assert changed["active"] is False and changed["edited_by"] == ADMIN.name and changed["author"] == "alice"
    assert app.save_rule(ALICE, {"action": "delete", "id": made["id"]}) == {"id": made["id"], "deleted": True}
    with pytest.raises(KeyError):
        app.save_rule(ALICE, {"action": "delete", "id": made["id"]})
    with pytest.raises(RuleError):
        app.save_rule(ALICE, {"action": "rename"})


def test_the_page_is_told_what_a_member_says_and_does(tmp_path):
    from xharness.context import Harness
    from xharness.subagent import Progress

    seen, doing, harness = [], [], Harness()
    harness.ctx.on("subagent/step", seen.append)
    progress = Progress(harness.ctx, "乙", doing.append)
    progress.said("先")
    progress.said("看檔")          # within the pause: sent together with what follows
    progress.tool_start("run_code", "{}")
    progress.tool_start("read", "{}")
    progress.tool_end("read", "x", False)
    progress.tool_end("run_code", "y", True)
    steps = [(e["step"], e.get("text") or e.get("call")) for e in seen]
    assert steps == [("say", "先"), ("say", "看檔"), ("tool_start", 1), ("tool_start", 2), ("tool_end", 2), ("tool_end", 1)]
    assert doing == ["run_code", "read", "", ""]


def test_a_rule_that_cannot_be_saved_leaves_the_question_open(tmp_path):
    app, _ = team_app(tmp_path)
    conv = app.open_chat(ALICE, {"kind": "group", "name": "請款組", "lead": "a", "members": ["b"]})
    app.send(conv, "核對")
    question = wait_for(lambda: (conv.summary()["pending_questions"] or [None])[0])
    with pytest.raises(RuleError):
        app.decide(conv, question["id"], "照付", {"text": "字" * 400})
    assert conv.summary()["pending_questions"]
    assert app.answer(conv, question["id"], "照付") is True
    wait_idle(conv)


def test_the_routes(tmp_path):
    import http.client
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
        assert call("POST", "/api/rules", {"text": ""})[0] == 400
        status, rule = call("POST", "/api/rules", {"text": "一條規則", "groups": ["甲組"]})
        assert status == 200 and rule["id"] == "R1"
        assert call("GET", "/api/rules")[1]["items"][0]["text"] == "一條規則"
        assert call("POST", "/api/rules", {"action": "delete", "id": "R9"})[0] == 404
        assert call("GET", "/api/desk") == (200, {"waiting": [], "work": []})
        status, conv = call("POST", "/api/conversations", {})
        assert call("POST", f"/api/conversations/{conv['id']}/answers", {"id": "nope", "answer": "x"})[0] == 404
    finally:
        server.shutdown()
        server.server_close()
        app.dispose()


def test_the_lead_is_told_what_the_person_decided_for_a_member(tmp_path):
    class Watching(Team):
        def stream(self, messages, tools, on_delta=None):
            handed = [m for m in messages if m["role"] == "tool"]
            if handed and "的組長" in messages[0]["content"]:
                self.lead_saw = handed[-1]["content"]
            return super().stream(messages, tools, on_delta)

    app, llm = team_app(tmp_path, Watching())
    conv = app.open_chat(ALICE, {"kind": "group", "name": "請款組", "lead": "a", "members": ["b"]})
    app.send(conv, "核對11月請款單")
    question = wait_for(lambda: (conv.summary()["pending_questions"] or [None])[0])
    assert app.answer(conv, question["id"], "退回")
    wait_idle(conv)
    # Without this the lead reads "the person said so" as the member's own claim and asks again.
    assert llm.lead_saw.startswith("依規則R1處理：照付。")
    assert "Recorded by the system" in llm.lead_saw
    assert "問：發票比採購單多5%，要照付嗎？" in llm.lead_saw and "答：退回" in llm.lead_saw
