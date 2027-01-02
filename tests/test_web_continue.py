"""Going on from a conversation: branches, side conversations, work a restart cut off, folders, the timeline."""
import http.client
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
from test_web_work import app_with as served, config, home, turn  # noqa: F401 - home is a fixture

from xharness import chats, turns
from xharness.llm import AssistantTurn
from xharness.session import SessionLog, search_sessions
from xharness.web import CSRF_HEADER, RESUME_TEXT, make_handler


def app_with(turns=(), cfg=None, **kw):
    """Without the title a model writes after the first request: it would take the next scripted answer."""
    return served(turns, cfg or config(sessions={"auto_title": False}), **kw)


def settle(conv, count=1):
    """Wait until `count` requests have finished since the conversation was opened."""
    deadline = time.time() + 20
    while time.time() < deadline:
        if not conv.running and sum(e["type"] in ("done", "error") for e in conv.events) >= count:
            break
        time.sleep(0.02)
    assert not [e for e in conv.events if e["type"] == "error"]
    return conv


def say(app, conv, *texts):
    for text in texts:
        before = sum(e["type"] == "done" for e in conv.events)
        assert app.send(conv, text)
        settle(conv, before + 1)
    return conv


def said(conv):
    return [m["content"].split("\n\n[")[0] for m in conv.agent.messages if m["role"] == "user"]


def shown(conv):
    return [(e["role"], e["text"]) for e in conv.events if e["type"] == "history"]


def answers(*texts):
    return [AssistantTurn(content=text) for text in texts]


def cut(app, conv, *events, age=0, **start):
    """What a stop in the middle of a request leaves in the log, and a fresh server over it."""
    log = SessionLog(conv.session_id, conv.user)
    log.append({"type": "turn-start", "turn": 2, "text": "寫報告", "pid": 0, "resumable": True, **start}, *events)
    path = log._file
    os.utime(path, (time.time() - age,) * 2)


def test_a_branch_has_the_chosen_part_and_leaves_the_original_alone():
    app = app_with(answers("一", "二", "三"))
    conv = say(app, app.create(), "第一題", "第二題")
    before = SessionLog.load(conv.session_id)
    fork = app.branch(conv, None, 1)
    assert said(fork) == ["第一題"] and shown(fork) == [("user", "第一題"), ("assistant", "一")]
    assert fork.requests == 1 and fork.title.endswith("（分支）") and fork.side_of is None
    say(app, fork, "換個方向")
    assert said(fork) == ["第一題", "換個方向"] and said(conv) == ["第一題", "第二題"]
    assert [e for e in SessionLog.load(conv.session_id)] == before
    assert not [e for e in SessionLog.load(fork.session_id) if e["type"] == "telemetry" and e.get("ts", "") <= before[-1]["ts"]]
    again = app_with().create(fork.session_id)
    assert said(again) == said(fork) and any(e["type"] == "branched" for e in again.events)
    with pytest.raises(chats.ChatError):
        app.branch(conv, None, 9)
    with pytest.raises(chats.ChatError):
        app.branch(app.create(), None)


def test_a_side_conversation_knows_the_main_one_and_stays_off_the_list():
    app = app_with(answers("主要的回覆", "側欄的回覆"))
    conv = say(app, app.create(), "找到鯨魚資料")
    side = settle(app.branch(conv, None, side="這是什麼意思"))
    assert side.side_of == conv.session_id and said(side) == ["找到鯨魚資料", "這是什麼意思"]
    assert "Side conversation" in side.agent.messages[0]["content"]
    rows = [r for r in app.chat_list(None)["items"] if r["session"]]
    assert [r["session"] for r in rows] == [conv.session_id] and [s["conv"] for s in rows[0]["sides"]] == [side.id]
    assert [r["id"] for r in search_sessions("鯨魚", None)] == [conv.session_id]
    assert search_sessions("什麼意思", None)[0]["side_of"] == conv.session_id
    with pytest.raises(chats.ChatError):
        app.branch(side, None, side="再開一個")
    back = app_with().create(side.session_id)
    assert shown(back) == [("user", "這是什麼意思"), ("assistant", "側欄的回覆")] and back.side_of == conv.session_id
    assert app.delete_chats(None, [conv.session_id]) == 2 and not SessionLog.list(None)


def test_a_branch_keeps_the_access_of_now_not_of_the_log():
    app = app_with(answers("一"))
    conv = app.create(access="review")
    say(app, conv, "第一題")
    app.set_access(conv, "prompt")
    assert app.branch(conv, None).agent.options.approval_mode == "prompt"


def test_cut_off_work_goes_on_by_itself_as_the_same_request(monkeypatch):
    first = app_with(answers("一"))
    conv = say(first, first.create(), "第一題")
    call = {"id": "c9", "name": "bash", "arguments": json.dumps({"command": "make report"})}
    cut(first, conv, {"type": "message", "role": "user", "content": "寫報告"},
        {"type": "message", "role": "assistant", "content": "", "tool_calls": [call]})
    app = app_with(answers("寫好了"))
    monkeypatch.setattr(app, "_model_answers", lambda: True)
    assert app.resume_interrupted() == 1
    after = settle(next(iter(app.conversations.values())))
    assert said(after) == ["第一題", "寫報告", RESUME_TEXT] and after.requests == 2
    assert [m["content"] for m in after.agent.messages if m["role"] == "tool"] == [turns.NO_RESULT]
    log = SessionLog.load(conv.session_id)
    assert [t.state for t in turns.split(log)] == ["done", "done"]
    assert app_with().resume_interrupted() == 0



def test_a_file_made_before_the_restart_is_still_handed_over(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    first = app_with(answers("一"))
    conv = say(first, first.create(), "第一題")
    cut(first, conv, {"type": "message", "role": "user", "content": "寫報告"})
    (tmp_path / "報告.xlsx").write_text("x")
    time.sleep(0.05)
    app = app_with(answers("寫好了"))
    monkeypatch.setattr(app, "_model_answers", lambda: True)
    assert app.resume_interrupted() == 1
    after = settle(next(iter(app.conversations.values())))
    made = [e for e in after.events if e["type"] == "files"]
    assert [item["path"] for item in made[-1]["items"]] == ["報告.xlsx"]

def test_a_request_the_model_never_got_is_sent_as_it_was(monkeypatch):
    first = app_with(answers("一"))
    conv = say(first, first.create(), "第一題")
    cut(first, conv)
    app = app_with(answers("寫好了"))
    monkeypatch.setattr(app, "_model_answers", lambda: True)
    assert app.resume_interrupted() == 1
    assert said(settle(next(iter(app.conversations.values())))) == ["第一題", "寫報告"]


@pytest.mark.parametrize("why", ["too old", "tried enough", "not resumable", "model down"])
def test_work_that_is_not_taken_up_waits_for_the_button(monkeypatch, why):
    first = app_with(answers("一"))
    conv = say(first, first.create(), "第一題")
    cut(first, conv, age=13 * 3600 if why == "too old" else 0,
        **({"attempt": turns.MAX_ATTEMPTS} if why == "tried enough" else {}),
        **({"resumable": False} if why == "not resumable" else {}))
    app = app_with(answers("寫好了"))
    monkeypatch.setattr(app, "_model_answers", lambda: why != "model down")
    assert app.resume_interrupted() == 0
    opened = app.create(conv.session_id)
    assert any(e["type"] == "interrupted" for e in opened.events)
    assert opened.summary()["interrupted"] is (why != "not resumable")
    assert app.resume_turn(opened) is (why != "not resumable")
    if why != "not resumable":
        assert not settle(opened).summary()["interrupted"]


def test_a_closing_server_leaves_its_work_to_be_resumed():
    app = app_with(answers("一"))
    conv = app.create()
    app._closing = True
    say(app, conv, "第一題")
    assert turns.split(SessionLog.load(conv.session_id))[0].state == ""


def test_a_folder_reaches_the_model_the_tools_and_the_next_start(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "a.txt").write_text("內容", encoding="utf-8")
    path = os.path.realpath(shared / "a.txt")
    app = app_with([turn("read", path=path), AssistantTurn(content="不行"), turn("read", path=path),
                    AssistantTurn(content="好"), turn("write", path=path, content="x"), AssistantTurn(content="唯讀")],
                   approval_mode="auto")
    app.folder_store.save({"name": "共用", "path": str(shared)})
    conv = say(app, app.create(), "讀")
    app.use_opened(conv, "folders", ["共用"])
    assert os.path.realpath(shared) in conv.agent.messages[0]["content"]
    say(app, conv, "再讀", "寫")
    ends = [e for e in conv.events if e["type"] == "tool_end"]
    assert [e["ok"] for e in ends] == [False, True, False] and "內容" in ends[1]["output"] and "read only" in ends[2]["output"]
    assert app_with().create(conv.session_id).summary()["folders"] == ["共用"]
    app.folder_store.delete("共用")
    assert conv.summary()["folders"] == [] and app_with().create(conv.session_id).summary()["folders"] == []


def test_the_page_can_only_touch_what_belongs_to_the_person(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    cfg = config(auth={"enabled": True}, sessions={"auto_title": False})
    app = app_with(answers("一", "二"), cfg)
    for name, role in (("root", "admin"), ("amy", "user"), ("bob", "user")):
        app.users.add(name, "a-long-password", role)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(who, method, path, body=None):
        link = http.client.HTTPConnection(*server.server_address, timeout=20)
        token = app.users.issue(app.users.profile(who))
        link.request(method, path, json.dumps(body) if body is not None else None,
                     {"Authorization": f"Bearer {token}", "Content-Type": "application/json", CSRF_HEADER: "1"})
        answer = link.getresponse()
        return answer.status, json.loads(answer.read() or "null")

    try:
        conv = say(app, app.create(user=app.users.profile("amy")), "第一題")
        where = f"/api/conversations/{conv.id}"
        folder = {"name": "共用", "path": str(shared), "users": ["bob"]}
        assert call("amy", "POST", "/api/folders", {"action": "save", "folder": folder})[0] == 403
        assert call("root", "POST", "/api/folders", {"action": "save", "folder": folder})[0] == 200
        assert call("root", "POST", "/api/folders", {"action": "save", "folder": {"name": "x", "path": "/"}})[0] == 400
        assert call("amy", "GET", "/api/folders")[1] == {"usable": [], "admin": False, "all": []}
        assert call("bob", "GET", "/api/folders")[1]["usable"] == [{"name": "共用", "write": False}]
        assert call("amy", "POST", f"{where}/folders", {"names": ["共用"]})[0] == 400
        for path in ("branch", "resume", "folders"):
            assert call("bob", "POST", f"{where}/{path}", {})[0] == 404
            assert call("root", "POST", f"{where}/{path}", {})[0] == 403    # sees it, but it is not theirs to continue
        assert call("bob", "GET", f"{where}/timeline")[0] == 404
        assert call("amy", "GET", f"{where}/timeline")[1]["turns"][0]["calls"] == 1
        assert call("amy", "POST", f"{where}/resume", {})[0] == 409
        assert call("amy", "POST", f"{where}/branch", {"side": True, "text": " "})[0] == 400
        status, side = call("amy", "POST", f"{where}/branch", {"side": True, "text": "問一下"})
        assert status == 201 and side["side_of"] == conv.session_id and side["user"] == "amy"
        settle(app.get(side["id"]))
        assert {"folder-save", "folder-delete"} & {row["action"] for row in app.users.audit_tail()}
    finally:
        server.shutdown()
        server.server_close()


def test_a_finished_request_says_what_it_took():
    app = app_with(answers("一"))
    conv = say(app, app.create(), "第一題")
    spent = next(e for e in conv.events if e["type"] == "done")["spent"]
    assert spent["calls"] == 1 and spent["tokens"] is None      # this model reports no usage


def test_the_page_reconnects_after_a_restart_and_keeps_the_send_button_on_a_phone():
    from xharness.web import INDEX_HTML
    assert "source.readyState===EventSource.CLOSED" in INDEX_HTML and "async function reattach(" in INDEX_HTML
    assert ".replybar{flex-wrap:wrap}" in INDEX_HTML and ".cbar .modelsel{min-width:0;flex:0 1 auto}" in INDEX_HTML


def test_the_page_offers_every_way_to_continue():
    from xharness.commands import COMMANDS
    from xharness.web import INDEX_HTML
    for part in ('id="rv-side"', 'id="rv-time"', 'id="btn-folders"', 'id="adm-dir"', "從這裡分支", "接著做", "在側欄問這段"):
        assert part in INDEX_HTML
    for name in ("side", "branch"):
        assert COMMANDS[name].surfaces == ("web",)
    assert "imeSafeEnter(sideInput,sideSend)" in INDEX_HTML


def test_what_a_reply_changed_is_still_shown_after_a_restart(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app = app_with([turn("write", path="a.md", content="one\n"), AssistantTurn(content="寫好了")], approval_mode="auto")
    conv = say(app, app.create(), "寫一個檔")
    again = app_with().create(resume=conv.session_id)
    kinds = [e["type"] for e in again.events]
    assert kinds.count("change") == kinds.count("turn_changes") == 1
    change = next(e for e in again.events if e["type"] == "change")
    step = next(e for e in again.events if e["type"] == "tool_start")
    assert (change["call"], change["status"], change["added"], change["diff"][-1]) == (step["call"], "applied", 1, "+one")
    assert kinds[-4:] == ["change", "history", "files", "turn_changes"]
