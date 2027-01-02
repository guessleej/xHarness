import io
import threading
import time
import json
import zipfile
from datetime import date
from xml.etree import ElementTree

import pytest

from xharness import plans


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(plans, "today", lambda: date(2026, 12, 22))


def step(id_, action="整理資料", owner="王小明", after=(), due="", done_when=("交出清單",), **kw):
    return {"id": id_, "action": action, "owner": owner, "after": list(after), "due": due,
            "done_when": list(done_when), **kw}


def plan_of(*steps, roster=("王小明", "李大華"), deadline=None):
    return {"roster": plans.normalize_roster([{"name": n, "role": "成員"} for n in roster]),
            "steps": plans.normalize_steps(list(steps)), "deadline": deadline or {}}


def kinds(plan):
    return sorted(p["kind"] for p in plans.check(plan))


def test_clean_plan_passes():
    plan = plan_of(step("S1", due="2027-01-10"), step("S2", owner="李大華", after=["S1"], due="2027-01-12"),
                   deadline={"from": "2027-01-01", "to": "2027-01-31"})
    assert plans.check(plan) == []


def test_owner_off_roster_and_missing_criteria_are_caught():
    plan = plan_of(step("S1", owner="陌生人"), step("S2", done_when=()))
    assert kinds(plan) == ["done_when", "owner"]
    assert "陌生人" in plans.check(plan)[0]["text"]


def test_a_step_nobody_owns_cannot_be_issued():
    problems = plans.check(plan_of(step("S1", owner=plans.UNASSIGNED)))
    assert [p["kind"] for p in problems] == ["unassigned"]
    done = step("S1", owner=plans.UNASSIGNED)
    done["state"] = "done"
    assert plans.check(plan_of(done)) == []


def test_cycle_is_named_once():
    plan = plan_of(step("S1", after=["S3"]), step("S2", after=["S1"]), step("S3", after=["S2"]))
    problems = [p for p in plans.check(plan) if p["kind"] == "cycle"]
    assert len(problems) == 1
    assert "第1步" in problems[0]["text"] and "第3步" in problems[0]["text"]


def test_due_before_predecessor_and_outside_window():
    plan = plan_of(step("S1", due="2027-01-20"), step("S2", after=["S1"], due="2027-01-10"),
                   step("S3", due="2027-03-01"), deadline={"from": "2027-01-01", "to": "2027-01-31"})
    texts = " ".join(p["text"] for p in plans.check(plan))
    assert "早於前置步驟第1步" in texts and "晚於計畫期限" in texts


def test_draft_deadline_in_the_past_is_flagged_but_not_once_issued():
    plan = plan_of(step("S1", due="2026-01-05"))
    assert "已經過了" in plans.check(plan)[0]["text"]
    plan["status"] = "issued"
    assert plans.check(plan) == []


def test_unknown_predecessor_and_bad_date():
    assert kinds(plan_of(step("S1", after=["S9"], due="下週一"))) == ["after", "due"]


def test_derive_states_follow_predecessors():
    plan = plan_of(step("S1", state="done"), step("S2", after=["S1"]), step("S3", after=["S2"]),
                   step("S4", state="stuck"))
    view = plans.derive(plan)
    assert [view[s]["status"] for s in ("S1", "S2", "S3", "S4")] == ["done", "now", "blocked", "stuck"]
    assert view["S3"]["label"] == "還不能做：要先完成第2步"


def test_overdue_and_reminders_fire_once():
    today = date(2027, 1, 10)
    plan = plan_of(step("S1", due="2027-01-09"), step("S2", due="2027-01-11"), step("S3", due="2027-01-20"))
    plan["status"] = "issued"
    assert plans.derive(plan, today)["S1"]["overdue"]
    due = {(s["id"], kind) for s, kind in plans.reminders(plan, today)}
    assert due == {("S1", "overdue"), ("S2", "soon")}
    for s in plan["steps"]:
        s["sent"] += ["overdue", "soon"]
    assert plans.reminders(plan, today) == []


def test_one_sided_keeps_only_real_speakers_and_needs_one_backer():
    transcript = [{"speaker": "正方", "text": "先盤點錄音同意"}, {"speaker": "反方", "text": "合約條款要查"}]
    steps = [{"action": "盤點現有會議流程與錄音同意範圍", "proposed_by": "正方 round1；反方 round1；成員1角色"}]
    plans.one_sided(steps, transcript)
    assert steps[0]["proposed_by"] == "反方、正方" and not steps[0]["one_sided"]


def test_one_sided_marks_a_step_only_its_proposer_raised():
    steps = plans.normalize_steps([step("S1", action="建立校務儀表板的權限分級"),
                                   step("S2", action="盤點歷年招生報表格式")])
    transcript = [{"speaker": "甲", "text": "我建議盤點歷年招生報表格式"},
                  {"speaker": "乙", "text": "同意先盤點招生報表格式"},
                  {"speaker": "甲", "text": "另外要建立校務儀表板的權限分級"}]
    plans.one_sided(steps, transcript)
    assert steps[0]["one_sided"] and steps[0]["proposed_by"] == "甲"
    assert not steps[1]["one_sided"]


def test_draft_never_shows_names_to_the_model_and_retries_once():
    seen = []
    replies = iter([
        json.dumps({"goal": "g", "steps": [{"id": "S1", "action": "整理資料", "owner": "成員1"}]}),
        json.dumps({"goal": "g", "steps": [{"id": "S1", "action": "整理資料", "owner": "成員1",
                                            "done_when": ["交出清單"], "due": "2027-01-05"}]}),
    ])

    def moderator(system, prompt):
        seen.append(prompt)
        return next(replies)

    setup = {"topic": "t", "roster": [{"name": "王小明", "role": "資料組"}], "deadline": {"to": "2027-01-31"}}
    draft = plans.draft_from_meeting(setup, [{"speaker": "甲", "text": "整理資料"}], "結論", moderator,
                                     lambda text: [], lambda e: f"{e['speaker']}：{e['text']}")
    assert len(seen) == 2 and all("王小明" not in p for p in seen)
    assert draft["steps"][0]["owner"] == "王小明"
    assert draft["problems"] == []


def test_made_up_owner_is_kept_so_the_check_flags_it():
    reply = json.dumps({"steps": [{"id": "S1", "action": "a", "owner": "張三", "done_when": ["x"]}]})
    draft = plans.draft_from_meeting({"roster": [{"name": "王小明"}]}, [], "", lambda s, p: reply,
                                     lambda t: [], str)
    assert [p["kind"] for p in draft["problems"]] == ["owner"]


def test_no_roster_means_unassigned():
    reply = json.dumps({"steps": [{"id": "S1", "action": "a", "owner": "張三", "done_when": ["x"]}]})
    asked = []
    draft = plans.draft_from_meeting({}, [], "", lambda s, p: asked.append(p) or reply, lambda t: [], str)
    assert draft["steps"][0]["owner"] == plans.UNASSIGNED
    # Nobody to pick from: the convener assigns, the moderator is not asked to rewrite.
    assert [p["kind"] for p in draft["problems"]] == ["unassigned"] and len(asked) == 1


def test_with_a_roster_the_moderator_is_sent_back_to_assign():
    replies = [{"steps": [{"id": "S1", "action": "a", "owner": "待指派", "done_when": ["x"]}]},
               {"steps": [{"id": "S1", "action": "a", "owner": "成員1", "done_when": ["x"]}]}]
    asked = []
    draft = plans.draft_from_meeting({"roster": [{"name": "王小明", "role": "分析"}]}, [], "",
                                     lambda s, p: asked.append(p) or json.dumps(replies[len(asked) - 1]),
                                     lambda t: [], str)
    assert draft["steps"][0]["owner"] == "王小明" and draft["problems"] == []
    assert "還沒有負責人" in asked[1] and "王小明" not in asked[1]


def test_unsourced_numbers_go_to_open():
    reply = json.dumps({"steps": [{"id": "S1", "action": "訪談 37 位老師", "owner": "待指派", "done_when": ["x"]}]})
    draft = plans.draft_from_meeting({}, [], "", lambda s, p: reply, lambda t: ["37"] if "37" in t else [], str)
    assert any("37" in item for item in draft["open"])


def test_revision_keeps_done_steps_untouched():
    old = plan_of(step("S1", action="原本的事", state="done", result="完成了"), step("S2", state="stuck"))
    new = plan_of(step("S1", action="被改掉"), step("S2", action="改做法"), step("S3"))
    merged, changed = plans.merge_revision(old, new)
    assert merged[0]["action"] == "原本的事" and merged[0]["result"] == "完成了"
    assert merged[1]["state"] == "todo"
    assert set(changed) == {"S2", "S3"}


def test_store_versions_and_visibility(tmp_path):
    store = plans.PlanStore(str(tmp_path))
    plan = store.create(plan_of(step("S1"), step("S2", owner="李大華", after=["S1"], result="")), "召集人")
    plan["steps"][0].update(state="done", result="清單在共用資料夾")
    store.save(plan, "王小明", "回報完成")
    assert store.get(plan["id"])["version"] == 1
    plan["steps"][1]["action"] = "改成另一件事"
    store.save(plan, "召集人", "重開會議", ["S2"], new_version=True)
    assert store.get(plan["id"])["version"] == 2
    assert [v["version"] for v in store.versions(plan["id"])] == [1]
    assert plans.can_see(plan, "李大華") and not plans.can_see(plan, "路人")
    seen_by_second = plans.public(plan, "李大華")
    assert seen_by_second["steps"][0]["result"] == "清單在共用資料夾"   # what their step waits for
    plan["steps"][1]["result"] = "我的結果"
    seen_by_first = plans.public(plan, "王小明")
    assert seen_by_first["steps"][1]["result"] == ""


def test_attach_keeps_files_inside_the_plan(tmp_path):
    store = plans.PlanStore(str(tmp_path))
    plan = store.create(plan_of(step("S1")), "c")
    info = store.attach(plan["id"], "S1", "../../etc/passwd", b"x")
    assert "/" not in info["stored"] and store.file_path(plan["id"], info["stored"])
    assert store.file_path(plan["id"], "../" + info["stored"]) is None


def test_exports():
    plan = plan_of(step("S1", due="2027-01-05"), step("S2", owner="李大華", after=["S1"]))
    plan.update(title="招生分析", goal="三月前交出報告", status="issued", version=1, history=[])
    text = plans.markdown(plan)
    assert "### 第2步" in text and "前置步驟：第1步" in text
    with zipfile.ZipFile(io.BytesIO(plans.docx(plan))) as archive:
        body = archive.read("word/document.xml").decode()
    assert "招生分析" in body and "Microsoft JhengHei" in body
    plan["title"] = 'A&B <草案> "v2" 的\'計畫\''
    with zipfile.ZipFile(io.BytesIO(plans.docx(plan))) as archive:
        for name in ("word/document.xml", "docProps/core.xml"):
            assert plan["title"] in "".join(ElementTree.fromstring(archive.read(name)).itertext())


def test_usage_counts_completion(tmp_path):
    store = plans.PlanStore(str(tmp_path))
    plan = store.create(plan_of(step("S1", state="done"), step("S2", due="2026-12-20")), "c")
    plan["status"] = "issued"
    store.save(plan, "c", "x")
    got = plans.usage(store.all(), 0)
    assert got["plans"] == 1 and got["done"] == 1 and got["completion"] == 0.5 and got["overdue"] == 1


# --- through the server: a meeting ends in a plan people carry out ---------------------------

from xharness.llm import AssistantTurn, Usage  # noqa: E402
from xharness.plan_desk import PlanError  # noqa: E402

from test_chats import ALICE, BOB, Fake, fields, make_app, wait_idle  # noqa: E402

PLAN_REPLY = {"goal": "三月前交出招生分析", "steps": [
    {"id": "S1", "action": "整理歷年招生資料", "owner": "成員1", "due": "2027-01-10", "done_when": ["交出整理後的表"]},
    {"id": "S2", "action": "撰寫分析報告", "owner": "成員2", "after": ["S1"], "due": "2027-01-20",
     "done_when": ["報告初稿", "主管看過"]}]}


class Meeting(Fake):
    def __init__(self):
        super().__init__()
        self.plan_prompts = []

    def stream(self, messages, tools, on_delta=None):
        if "action plan" in messages[0]["content"]:
            self.plan_prompts.append(messages[-1]["content"])
            return AssistantTurn(content=json.dumps(PLAN_REPLY, ensure_ascii=False), usage=Usage(5, 5))
        return super().stream(messages, tools, on_delta)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    app, _ = make_app(tmp_path)
    llm = Meeting()
    factory = app.harness_factory

    def build(resume, user=None):
        h = factory(resume, user)
        h.ctx.replace("llm", llm)
        return h

    app.harness_factory = build
    for name in ("a", "b"):
        app.save_colleague(ALICE, fields(name=name, prompt=f"你是{name}。", section=""))
    sent = []
    app.plan_desk.notify = lambda people, title, text: sent.append((tuple(people), title))
    yield app, llm, sent
    app.dispose()


def meet(app):
    opened = app.plan_desk.meet(ALICE, {"topic": "招生分析怎麼做", "roster": [{"name": "alice"}, {"name": "bob"}],
                                        "participants": ["a", "b"], "rounds": 1})
    conv = app.get(opened["conv"])
    wait_idle(conv)
    # "plan" is taken: it switches plan mode on and off in the page.
    assert [e["type"] for e in conv.events if "plan" in e["type"]] == ["action_plan"]
    return app.plan_desk.listing("alice")["items"][0]["id"]


def test_meeting_to_issued_plan_to_done(desk):
    app, llm, sent = desk
    plan_id = meet(app)
    assert all("alice" not in p and "bob" not in p for p in llm.plan_prompts)
    assert "今天是2026-12-22" in llm.plan_prompts[0]
    assert [w["kind"] for w in app.plan_desk.waiting("alice")] == ["plan"]
    assert app.plan_desk.waiting("bob") == []                     # a draft reaches only its convener
    with pytest.raises(PermissionError):
        app.plan_desk.issue(plan_id, "bob")
    app.plan_desk.issue(plan_id, "alice")
    assert {p for p, _ in sent} >= {("alice",), ("bob",)}
    assert [(w["kind"], w["id"]) for w in app.plan_desk.waiting("alice")] == [("step", "S1")]
    with pytest.raises(PermissionError):
        app.plan_desk.update_step(plan_id, "S1", "bob", {"action": "done"})
    with pytest.raises(PlanError, match="完成標準"):
        app.plan_desk.update_step(plan_id, "S1", "alice", {"action": "done"})
    app.plan_desk.update_step(plan_id, "S1", "alice", {"action": "done", "checked": [True], "result": "表在共用資料夾"})
    assert ("bob",) in [p for p, t in sent if t.startswith("輪到你")]
    seen = app.plan_desk.detail(plan_id, "bob")
    assert seen["steps"][0]["result"] == "表在共用資料夾" and seen["steps"][1]["status"] == "now"
    with pytest.raises(KeyError):
        app.plan_desk.detail(plan_id, "carol")


def test_stuck_plan_goes_back_to_the_meeting_and_keeps_done_steps(desk):
    app, llm, _ = desk
    plan_id = meet(app)
    app.plan_desk.issue(plan_id, "alice")
    app.plan_desk.update_step(plan_id, "S1", "alice", {"action": "done", "checked": [True], "result": "完成"})
    with pytest.raises(PlanError, match="卡在哪"):
        app.plan_desk.update_step(plan_id, "S2", "bob", {"action": "stuck"})
    app.plan_desk.update_step(plan_id, "S2", "bob", {"action": "stuck", "reason": "缺主管名單"})
    assert ("stuck", "S2") in [(w["kind"], w["id"]) for w in app.plan_desk.waiting("alice")]
    PLAN_REPLY["steps"][0]["action"] = "改掉已完成的步驟"
    try:
        opened = app.plan_desk.reopen(plan_id, ALICE, {"participants": ["a", "b"], "rounds": 1, "note": "缺主管名單"})
        wait_idle(app.get(opened["conv"]))
    finally:
        PLAN_REPLY["steps"][0]["action"] = "整理歷年招生資料"
    assert "缺主管名單" in llm.plan_prompts[-1]
    plan = app.plan_desk.store.get(plan_id)
    assert plan["version"] == 2 and plan["status"] == "draft"
    assert plan["steps"][0]["action"] == "整理歷年招生資料" and plan["steps"][0]["state"] == "done"
    assert plan["steps"][1]["state"] == "todo"


def test_work_handed_to_a_group_comes_back_for_the_convener(desk):
    app, _, sent = desk
    plan_id = meet(app)
    app.plan_desk.issue(plan_id, "alice")

    class Conv:
        id, session_id, user, chat, title, requests = "g1", "s1", "alice", {"kind": "group", "name": "分析組"}, "", 0

    group = Conv()
    app.get = lambda conv_id: group if conv_id == "g1" else None
    app.send = lambda conv, text, **kw: setattr(conv, "requests", conv.requests + 1) or True
    with pytest.raises(PlanError, match="還不能做"):
        app.plan_desk.delegate(plan_id, ALICE, {"steps": ["S2"], "conv": "g1"})
    app.plan_desk.delegate(plan_id, ALICE, {"steps": ["S1"], "conv": "g1"})
    assert app.plan_desk.waiting("alice") == []
    app.plan_desk.task_finished(group, 1, "整理好了")
    step = app.plan_desk.store.get(plan_id)["steps"][0]
    assert step["result"] == "整理好了" and step["state"] == "todo" and step["task"]["state"] == "returned"
    assert [w["kind"] for w in app.plan_desk.waiting("alice")] == ["returned"]
    told = []
    app.send = lambda conv, text, **kw: told.append(text) or setattr(conv, "requests", conv.requests + 1) or True
    app.plan_desk.delegate(plan_id, ALICE, {"steps": ["S1"], "conv": "g1", "note": "表裡少了112學年"})
    assert "被召集人退回，原因：表裡少了112學年" in told[0]
    assert app.plan_desk.store.get(plan_id)["steps"][0]["task"]["state"] == "running"


def test_a_saved_group_is_opened_again_and_someone_elses_is_refused(desk):
    app, _, _ = desk
    plan_id = meet(app)
    app.plan_desk.issue(plan_id, "alice")

    class Conv:
        id, session_id, user, chat, title, requests = "g9", "s9", "alice", {"kind": "group", "name": "分析組"}, "", 0

    opened = []
    app.get = lambda conv_id: None
    app.chat_list = lambda who: {"items": [{"session": "s9", "conv": None, "chat": {"kind": "group"}}]}
    app.create = lambda resume=None, user=None, **kw: opened.append(resume) or Conv()
    app.send = lambda conv, text, **kw: setattr(conv, "requests", conv.requests + 1) or True
    with pytest.raises(PlanError, match="找不到這個群組"):
        app.plan_desk.delegate(plan_id, ALICE, {"steps": ["S1"], "session": "not-mine"})
    assert opened == []
    app.plan_desk.delegate(plan_id, ALICE, {"steps": ["S1"], "session": "s9"})
    assert opened == ["s9"]


def test_work_cut_off_by_a_restart_can_be_handed_out_again(desk):
    app, _, _ = desk
    plan_id = meet(app)
    app.plan_desk.issue(plan_id, "alice")

    class Conv:
        id, session_id, user, chat, title, requests = "g1", "s1", "alice", {"kind": "group", "name": "分析組"}, "", 0

    group = Conv()
    app.get = lambda conv_id: group
    app.send = lambda conv, text, **kw: setattr(conv, "requests", conv.requests + 1) or True
    app.plan_desk.delegate(plan_id, ALICE, {"steps": ["S1"], "conv": "g1"})
    app.plan_desk.tasks.clear()    # the server stopped: nobody is working on it any more
    app.plan_desk.recover()
    assert app.plan_desk.store.get(plan_id)["steps"][0]["task"]["state"] == "lost"
    assert [w["kind"] for w in app.plan_desk.waiting("alice")] == ["lost"]
    app.plan_desk.delegate(plan_id, ALICE, {"steps": ["S1"], "conv": "g1"})
    assert app.plan_desk.store.get(plan_id)["steps"][0]["task"]["state"] == "running"


def test_routes_export_and_refuse(desk, tmp_path):
    import http.client
    from http.server import ThreadingHTTPServer

    from xharness.web import CSRF_HEADER, make_handler

    app, _, _ = desk
    plan_id = meet(app)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def call(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request(method, path, body=json.dumps(body) if body is not None else None,
                     headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", CSRF_HEADER: "1"})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, response.getheader("Content-Disposition") or "", data

    try:
        status, _, data = call("GET", "/api/plans")
        assert status == 200 and json.loads(data)["items"][0]["id"] == plan_id
        status, disposition, data = call("GET", f"/api/plans/{plan_id}/export?format=docx")
        assert status == 200 and "filename*=UTF-8''" in disposition and data[:2] == b"PK"
        assert call("GET", "/api/plans/0123456789")[0] == 404
        assert call("POST", f"/api/plans/{plan_id}/steps/S1", {"action": "done"})[0] == 400   # still a draft
        assert call("POST", "/api/plans/meet", {"topic": "x", "participants": ["a"]})[0] == 400
        assert call("POST", f"/api/plans/{plan_id}/issue", {})[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_nobody_is_up_before_the_plan_is_issued():
    plan = {**plan_of(step("S1", owner="alice"), roster=("alice",)), "id": "p1", "status": "draft"}
    assert plans.summary_row(plan, "alice")["my_now"] == 0
    plan["status"] = "issued"
    assert plans.summary_row(plan, "alice")["my_now"] == 1


def test_only_drafts_and_closed_plans_can_be_deleted(desk):
    app, _, _ = desk
    plan_id = meet(app)
    app.plan_desk.issue(plan_id, "alice")
    with pytest.raises(PlanError, match="不能刪除"):
        app.plan_desk.delete(plan_id, "alice")
    with pytest.raises(PermissionError):
        app.plan_desk.delete(plan_id, "bob")
    app.plan_desk.close(plan_id, "alice")
    app.plan_desk.delete(plan_id, "alice")
    assert app.plan_desk.listing("alice")["items"] == []


def test_dark_page_heads_cannot_be_scrolled_sideways():
    from xharness.web import INDEX_HTML
    rule = INDEX_HTML[INDEX_HTML.index(".page-head{position:relative"):].split("}", 1)[0]
    # The drifting glow is wider than the band; overflow:hidden alone still scrolls on focus.
    assert "overflow:clip" in rule


def test_a_long_request_cannot_push_the_desk_wider_than_the_page():
    from xharness.web import INDEX_HTML
    # Titles do not wrap; without shrinkable columns one long request widens the whole grid.
    for grid in (".dgrid{", ".board{"):
        rule = INDEX_HTML[INDEX_HTML.index(grid):].split("}", 1)[0]
        assert "minmax(0,1fr)" in rule
    assert "min-width:0" in INDEX_HTML[INDEX_HTML.index(".gcard{"):].split("}", 1)[0]


def test_two_people_reporting_at_once_both_land(desk):
    app, _, _ = desk
    plan_id = meet(app)
    app.plan_desk.issue(plan_id, "alice")
    store, save = app.plan_desk.store, app.plan_desk.store.save
    entered = threading.Event()

    def slow_save(plan, *args, **kwargs):
        entered.set()
        time.sleep(0.2)    # long enough for the other report to load the plan, if nothing held it back
        return save(plan, *args, **kwargs)

    store.save = slow_save
    first = threading.Thread(target=app.plan_desk.update_step, args=(plan_id, "S1", "alice", {"result": "甲的結果"}))
    first.start()
    entered.wait(2)
    app.plan_desk.update_step(plan_id, "S2", "bob", {"action": "save", "result": "乙的結果"})
    first.join()
    assert [s["result"] for s in store.get(plan_id)["steps"]] == ["甲的結果", "乙的結果"]


def test_a_meeting_shows_while_it_runs_and_leaves_when_the_draft_arrives(desk):
    app, _, _ = desk
    seen = []
    send = app.send
    app.send = lambda conv, text, **kw: seen.append(app.plan_desk.listing("alice")["meetings"]) or send(conv, text, **kw)
    plan_id = meet(app)
    assert [(m["state"], m["revise"]) for m in seen[0]] == [("running", False)]
    assert app.plan_desk.listing("alice")["meetings"] == [] and app.plan_desk.store.get(plan_id)
    assert app.plan_desk.listing("bob")["meetings"] == []


def test_a_meeting_without_a_plan_can_be_held_again_or_put_away(desk):
    app, llm, sent = desk
    reply = llm.stream
    llm.stream = lambda messages, tools, on_delta=None: (_ for _ in ()).throw(RuntimeError("模型沒有回應")) \
        if "action plan" not in messages[0]["content"] else reply(messages, tools, on_delta)
    opened = app.plan_desk.meet(ALICE, {"topic": "招生分析怎麼分工", "participants": ["a", "b"], "rounds": 1,
                                        "roster": [{"name": "alice", "role": "資料"}, {"name": "bob", "role": "撰稿"}]})
    wait_idle(app.get(opened["conv"]))
    failed = app.plan_desk.listing("alice")["meetings"]
    assert [m["state"] for m in failed] == ["failed"] and app.plan_desk.store.all() == []
    assert [w["kind"] for w in app.plan_desk.waiting("alice")] == ["meeting"]
    with pytest.raises(KeyError):
        app.plan_desk.meeting_action(failed[0]["id"], BOB, "dismiss")
    llm.stream = reply
    again = app.plan_desk.meeting_action(failed[0]["id"], ALICE, "retry")
    wait_idle(app.get(again["conv"]))
    assert app.plan_desk.listing("alice")["meetings"] == [] and len(app.plan_desk.store.all()) == 1


def test_a_meeting_cut_off_by_a_restart_is_reported(desk):
    app, _, _ = desk
    app.plan_desk.store.save_meetings({"c1": {"user": "alice", "title": "會議：招生", "state": "running", "started": 1.0,
                                              "body": {"topic": "招生"}}})
    app.plan_desk.recover()
    row = app.plan_desk.listing("alice")["meetings"][0]
    assert row["state"] == "failed" and "重新啟動" in row["why"]
    app.plan_desk.meeting_action("c1", ALICE, "dismiss")
    assert app.plan_desk.listing("alice")["meetings"] == []


def test_the_code_names_the_moderator_used_never_reach_the_reader():
    reply = json.dumps({"steps": [
        {"id": "S1", "action": "整理資料後交給成員2", "owner": "成員1", "done_when": ["成員2確認收到", "成員12不存在就原樣保留"]}],
        "risks": ["成員1請假時沒有代理人"]}, ensure_ascii=False)
    roster = [{"name": "alice", "display": "王小明", "role": "資料"}, {"name": "bob", "display": "李大華", "role": "撰稿"}]
    draft = plans.draft_from_meeting({"roster": roster}, [], "", lambda s, p: reply, lambda t: [], str)
    step = draft["steps"][0]
    assert step["owner"] == "alice" and step["action"] == "整理資料後交給李大華"
    assert step["done_when"] == ["李大華確認收到", "成員12不存在就原樣保留"] and draft["risks"] == ["王小明請假時沒有代理人"]


def test_a_reopened_meeting_sees_no_names_even_where_a_step_mentions_one():
    plan = plan_of(step("S1", action="整理資料後交給李大華", owner="王小明"))
    plan["steps"][0].update(state="stuck", stuck_reason="李大華請假")
    brief = plans.progress_brief({**plan, "steps": plans.normalize_steps(plan["steps"])})
    assert "王小明" not in brief and "李大華" not in brief and "成員2" in brief


def test_the_chat_poll_carries_the_plan_items_the_badge_counts(desk):
    app, _, _ = desk
    assert app.chat_list(ALICE)["plan_waiting"] == 0
    plan_id = meet(app)
    assert app.chat_list(ALICE)["plan_waiting"] == 1 and app.chat_list(BOB)["plan_waiting"] == 0
    app.plan_desk.issue(plan_id, "alice")
    assert app.chat_list(ALICE)["plan_waiting"] == len(app.plan_desk.waiting("alice")) == 1


def test_a_meeting_conversation_shows_minutes_not_the_tool_header():
    from xharness.plan_desk import meeting_minutes
    report = "Discussion ab12 (圓桌討論): 2 turns, ended because 輪數用完, 5,800 tokens.\n\n## Summary\n先備份\n\n## Transcript\n甲：好"
    shown = meeting_minutes(report)
    assert shown.startswith("## 會議結論\n先備份") and "## 發言紀錄" in shown and "Discussion" not in shown
