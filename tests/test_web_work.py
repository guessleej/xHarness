"""The working view's data: how far a conversation may go unasked, what was reviewed, which step
belongs to which program, every file of a patch -- and the external tools page."""
import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
from test_mcp_remote import Remote

from xharness.chats import SeenStore
from xharness.config import ResolvedConfig, _web
from xharness.llm import AssistantTurn
from xharness.presets import build_harness
from xharness.web import CSRF_HEADER, WebApp, make_handler

PATCH = """*** Begin Patch
*** Add File: new.txt
+one
*** Delete File: old.txt
*** Update File: n.md
@@
-a
+b
*** End Patch"""
PASSWORD = "a-long-password"


def config(**kw):
    return ResolvedConfig(provider={"base_url": "http://localhost:1/v1", "model": "fake"}, provider_name="fake",
                          providers={"fake": {"base_url": "http://localhost:1/v1", "model": "fake"},
                                     "small": {"base_url": "http://localhost:2/v1", "model": "tiny"}}, **kw)


class Scripted:
    model = "fake"

    def __init__(self, turns):
        self.turns = list(turns)

    def stream(self, messages, tools, on_delta=None):
        if tools and tools[0].get("name") == "verdict":
            call = {"id": "v", "name": "verdict", "arguments": json.dumps(
                {"reason": "刪掉沒有備份的資料", "relation": "own_choice", "risk": "medium"}, ensure_ascii=False)}
            return AssistantTurn(content="", tool_calls=[call])
        return self.turns.pop(0) if self.turns else AssistantTurn(content="done")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


def app_with(turns=(), cfg=None, **kw):
    cfg = cfg or config()
    adapter = Scripted(turns)

    def factory(resume, user=None):
        harness = build_harness(cfg, resume, user=user)
        harness.ctx.replace("llm", adapter)
        return harness
    return WebApp(cfg, harness_factory=factory, **kw)


def turn(name, **arguments):
    return AssistantTurn(content="", tool_calls=[{"id": "c1", "name": name, "arguments": json.dumps(arguments)}])


def finish(app, conv, text="go"):
    app.send(conv, text)
    deadline = time.time() + 20
    while time.time() < deadline and not any(e["type"] in ("done", "error") for e in conv.events):
        time.sleep(0.02)
    assert not [e for e in conv.events if e["type"] == "error"]
    return conv.events


def test_access_is_offered_by_the_server_and_kept_with_the_conversation():
    app = app_with()
    assert app.access_modes() == ["prompt", "review"]
    assert app_with(approval_mode="auto").access_modes() == ["prompt", "review", "auto"]
    assert app_with(cfg=config(web={"approval_modes": []})).access_modes() == ["prompt"]
    conv = app.create(access="auto")
    assert conv.summary()["access"] == "prompt"     # not offered here
    assert not app.set_access(conv, "auto") and app.set_access(conv, "review")
    assert conv.agent.options.approval_mode == "review" and conv.events[-1]["mode"] == "review"
    finish(app, conv)
    assert app.create(conv.session_id).summary()["access"] == "review"
    assert app.create().summary()["access"] == "prompt"
    # A conversation that ran unasked elsewhere does not bring that along.
    loose = app_with(approval_mode="auto")
    wide = loose.create(access="review")
    loose.set_access(wide, "auto")
    finish(loose, wide)
    assert app.create(wide.session_id).summary()["access"] == "prompt"


def test_approval_modes_in_the_config_are_checked():
    assert _web({"approval_modes": ["prompt", "auto"]})
    with pytest.raises(ValueError, match="approval_modes"):
        _web({"approval_modes": ["yolo"]})


def test_every_file_of_a_patch_is_shown(home):
    (home / "old.txt").write_text("x\n", encoding="utf-8")
    (home / "n.md").write_text("a\n", encoding="utf-8")
    app = app_with([turn("apply_patch", input=PATCH)], approval_mode="auto")
    events = finish(app, app.create())
    changes = {e["path"]: e for e in events if e["type"] == "change"}
    assert set(changes) == {"new.txt", "old.txt", "n.md"} and {c["call"] for c in changes.values()} == {1}
    assert changes["new.txt"]["created"] and changes["old.txt"]["deleted"] and "+b" in changes["n.md"]["diff"]
    assert (home / "n.md").read_text(encoding="utf-8") == "b\n" and not (home / "old.txt").exists()


def test_calls_of_a_program_sit_under_it(home):
    (home / "n.md").write_text("a\n", encoding="utf-8")
    code = "tools.read(path='n.md')\ntools.write(path='m.md', content='hi')\nprint('ok')"
    app = app_with([turn("run_code", code=code)], config(run_code=True), approval_mode="auto")
    events = finish(app, app.create())
    starts = [(e["name"], e["call"], e["parent"]) for e in events if e["type"] == "tool_start"]
    assert starts == [("run_code", 1, None), ("read", 2, 1), ("write", 3, 1)]
    assert [e["call"] for e in events if e["type"] == "tool_end"] == [2, 3, 1]
    assert next(e for e in events if e["type"] == "change")["call"] == 3


def test_a_review_is_shown_on_the_step_it_judged(home):
    (home / "data").mkdir()
    app = app_with([turn("bash", command="rm -r data")], approval_mode="review")
    events = finish(app, app.create())
    review = next(e for e in events if e["type"] == "review")
    assert (review["call"], review["outcome"], review["risk"]) == (1, "refuse", "medium") and "備份" in review["reason"]
    assert (home / "data").is_dir()


# --- over HTTP ------------------------------------------------------------------------

class Browser:
    def __init__(self, port):
        self.port, self.token = port, None

    def call(self, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json", CSRF_HEADER: "1"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        conn.request("GET" if body is None else "POST", path, json.dumps(body) if body is not None else None, headers)
        response = conn.getresponse()
        status, raw = response.status, response.read()
        conn.close()
        return status, json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode("utf-8")

    def sign_in(self, user):
        self.token = self.call("/api/login", {"user": user, "password": PASSWORD})[1]["token"]
        return self


@pytest.fixture()
def server():
    app = app_with(cfg=config(auth={"backend": "local", "session_hours": 1, "pbkdf2_iterations": 1000}))
    app.users.add("boss", PASSWORD, role="admin")
    app.users.add("amy", PASSWORD)
    app.users.add("bob", PASSWORD)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield app, lambda user: Browser(httpd.server_address[1]).sign_in(user)
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture()
def remote():
    remote = Remote()
    yield remote
    remote.server.shutdown()
    remote.server.server_close()


def test_external_tools_page_signs_in_only_who_asked_and_once(server, remote):
    _app, person = server
    boss, amy, bob = person("boss"), person("amy"), person("bob")
    remote.protected = True
    assert boss.call("/api/mcp", {"action": "create", "name": "r", "server": {"url": remote.url, "auth": "oauth"}})[0] == 200
    mine = amy.call("/api/mcp")[1]
    assert not mine["admin"] and mine["servers"][0]["signed_in"] is False and "where" not in mine["servers"][0]
    assert amy.call("/api/mcp", {"action": "signin", "name": "r", "origin": "https://evil.example"})[0] == 400
    status, begun = amy.call("/api/mcp", {"action": "signin", "name": "r", "origin": f"http://127.0.0.1:{amy.port}"})
    assert status == 200, begun
    answer = {"action": "finish", "state": remote.approve(begun["url"]), "code": "code-1"}
    assert bob.call("/api/mcp", answer)[0] == 400
    assert amy.call("/api/mcp", answer) == (200, {"ok": True, "name": "r"})
    assert amy.call("/api/mcp", answer)[0] == 400
    assert amy.call("/api/mcp")[1]["servers"][0]["signed_in"] and not bob.call("/api/mcp")[1]["servers"][0]["signed_in"]
    assert "<title" in amy.call("/mcp/callback?code=x&state=y")[1]


def test_side_jobs_get_their_own_model_from_the_page(server):
    app, person = server
    boss = person("boss")
    assert boss.call("/api/model-providers", {"action": "auxiliary", "slot": "title", "name": "small"})[0] == 200
    page = boss.call("/api/model-providers")[1]
    assert {x["slot"]: x["model"] for x in page["auxiliary"]} == {"title": "small", "compaction": "", "review": ""}
    assert boss.call("/api/model-providers", {"action": "auxiliary", "slot": "title", "name": "nope"})[0] == 400
    app.config.auxiliary = {"review": "small"}
    assert boss.call("/api/model-providers", {"action": "auxiliary", "slot": "review", "name": "fake"})[0] == 400


def test_access_over_http(server):
    _app, person = server
    amy = person("amy")
    assert amy.call("/api/meta")[1]["access_modes"] == ["prompt", "review"]
    conv = amy.call("/api/conversations", {"access": "review"})[1]
    assert conv["access"] == "review"
    assert amy.call(f"/api/conversations/{conv['id']}/access", {"mode": "auto"})[0] == 400
    assert amy.call(f"/api/conversations/{conv['id']}/access", {"mode": "prompt"})[0] == 200


def test_no_two_functions_of_the_page_share_a_name():
    # Every part of the page lives in one scope, where the later one silently replaces the earlier.
    import collections
    import re

    from xharness.web import INDEX_HTML

    names = collections.Counter(re.findall(r"^  (?:async )?function (\w+)", INDEX_HTML, re.M))
    assert [name for name, count in names.items() if count > 1] == []


def test_what_got_finished_is_each_persons_own(server):
    app, person = server
    amy, bob = person("amy"), person("bob")
    conv = amy.call("/api/conversations", {})[1]
    amy.call(f"/api/conversations/{conv['id']}/messages", {"text": "hi"})
    end = time.time() + 10
    while time.time() < end and not amy.call("/api/desk/finished")[1]["done"]:
        time.sleep(0.05)
    mine, other = amy.call("/api/desk/finished")[1], bob.call("/api/desk/finished")[1]
    assert mine["days"][-1]["tasks"] == 1 and list(mine["done"]) == [conv["session"]]
    assert other["done"] == {} and sum(day["tasks"] for day in other["days"]) == 0
    nobody = Browser(amy.port)
    assert nobody.call("/api/desk/finished")[0] == 401
    assert nobody.call("/api/chats/seen", {"session": conv["session"], "seen": False})[0] == 401


def test_a_finished_chat_can_be_put_back_to_not_seen(server):
    _app, person = server
    amy, bob = person("amy"), person("bob")
    conv = amy.call("/api/conversations", {})[1]

    def store(user):
        return SeenStore(user).load()

    assert amy.call("/api/chats/seen", {"session": conv["session"]})[0] == 200
    assert conv["session"] in store("amy") and store("bob") == {}
    bob.call("/api/chats/seen", {"session": conv["session"], "seen": False})
    assert conv["session"] in store("amy")
    amy.call("/api/chats/seen", {"session": conv["session"], "seen": False})
    assert store("amy") == {}


def test_an_open_chat_counts_as_seen_only_while_the_person_looks_at_it():
    from xharness.web import INDEX_HTML

    poll = INDEX_HTML[INDEX_HTML.index("async function refreshTasks("):].split("function markSeen(", 1)[0]
    told = next(line for line in poll.splitlines() if "markSeen(convSession)" in line)
    assert "view==='chat'" in told and "!document.hidden" in told
