"""Access control across the whole web API, the way an attacker would try it.

With [auth] on, one server is shared by a whole school: everyone signs in, every
conversation, transcript, upload and workspace file belongs to one person, and only
administrators manage accounts, channels, models and the reports. These tests go
route by route: nobody gets in without signing in, an ordinary account cannot
reach an administrator's surface, and nobody can read, steer or delete another
person's work by guessing or reusing an id (IDOR, the cross-tenant case).
"""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from xharness import web, workspace
from xharness.config import ResolvedConfig
from xharness.context import Harness
from xharness.llm import AssistantTurn
from xharness.memory import memory_dir
from xharness.presets import build_harness
from xharness.session import SessionLog
from xharness.tools import ToolContext, tools_plugin
from xharness.web import CSRF_HEADER, WebApp, make_handler

PASSWORD = "a-long-password"
# Built at run time so the secret scanners do not read made-up values as real ones.
SECRET = "-".join(("canary", "TEACHER1", "PRIVATE", "4242"))
KEY = "-".join(("canary", "CLOUDKEY", "9191"))
CONFIG = ResolvedConfig(
    provider={"base_url": "http://127.0.0.1:1/v1", "model": "fake"},
    provider_name="fake",
    auth={"backend": "local", "session_hours": 1, "pbkdf2_iterations": 1000},
)

GET_ROUTES = [
    "/api/meta", "/api/conversations", "/api/sessions", "/api/sessions/x/export", "/api/commands",
    "/api/workspace/files", "/api/models", "/api/skills", "/api/agents/roles", "/api/board", "/api/me",
    "/api/usage-report", "/api/security-check", "/api/users", "/api/files", "/api/channels",
    "/api/model-providers", "/api/superagent", "/api/access-audit", "/api/memory", "/api/tools", "/api/mcp",
    "/api/usage", "/api/fleet/usage", "/api/fleet", "/api/conversations/abc/events",
]
POST_ROUTES = [
    "/api/logout", "/api/tickets", "/api/users", "/api/channels", "/api/model-providers", "/api/superagent",
    "/api/mcp", "/api/files", "/api/tools/web_search", "/api/notify", "/api/conversations",
    "/api/conversations/abc/messages", "/api/conversations/abc/stop", "/api/nodes/n/conversations/c/stop",
]
ADMIN_GET = ["/api/usage-report", "/api/security-check", "/api/users", "/api/channels",
             "/api/model-providers", "/api/superagent", "/api/access-audit"]
ADMIN_POST = [
    ("/api/users", {"action": "add", "name": "mallory", "password": PASSWORD, "role": "admin"}),
    ("/api/channels", {"action": "delete", "id": "x"}),
    ("/api/model-providers", {"action": "settings", "cloud_enabled": True}),
    ("/api/model-providers", {"action": "auxiliary", "slot": "review", "name": "fake"}),
    ("/api/mcp", {"action": "create", "name": "x", "server": {"url": "https://mcp.example.com"}}),
    ("/api/mcp", {"action": "import", "source": "codex"}),
    ("/api/superagent", {"action": "pause"}),
    ("/api/notify", {"text": "spam to every channel"}),
    ("/api/nodes/n/conversations/c/stop", {}),
]
CONVERSATION_ACTIONS = [
    ("messages", {"text": "do it for me"}), ("approvals", {"id": "1", "allow": True}),
    ("answers", {"id": "1", "answer": "yes"}), ("stop", {}), ("commands", {"line": "/clear"}),
    ("model", {"provider": "fake"}), ("access", {"mode": "review"}), ("reminders", {"cancel": "x"}), ("jobs", {"stop": "x"}),
    ("agents", {"stop": "all"}), ("feedback", {"turn": 1, "rating": "down"}),
]


class Adapter:
    model = "fake"

    def stream(self, messages, tools, on_delta=None):
        return AssistantTurn(content="done")


def factory(resume, user=None):
    harness = Harness()
    harness.use("tools", tools_plugin)
    harness.ctx.provide("llm", Adapter())
    return harness


class Client:
    """Sends the bearer token only and keeps no cookies, so the sign-in cookie can never
    carry one of the anonymous checks after an earlier sign-in."""

    def __init__(self, port):
        self.port = port
        self.token = None

    def call(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json", CSRF_HEADER: "1"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = conn.getresponse()
        raw = response.read().decode("utf-8", errors="replace")
        conn.close()
        try:
            return response.status, json.loads(raw)
        except json.JSONDecodeError:
            return response.status, raw

    def sign_in(self, user):
        self.token = None
        status, payload = self.call("POST", "/api/login", {"user": user, "password": PASSWORD})
        assert status == 200, payload
        self.token = payload["token"]


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    monkeypatch.delenv("XHARNESS_CHANNELS_KEY_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(web, "chat_test", lambda entry: (True, "OK", 1))
    app = WebApp(CONFIG, approval_mode="auto", harness_factory=factory)
    app.bound_host = "127.0.0.1"
    for name, role in (("admin1", "admin"), ("teacher1", "user"), ("teacher2", "user")):
        app.users.add(name, PASSWORD, role=role)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield Client(httpd.server_address[1]), app
    httpd.shutdown()
    httpd.server_close()
    app.dispose()


def test_every_api_route_refuses_the_anonymous(server):
    client, _ = server
    for path in GET_ROUTES:
        assert client.call("GET", path)[0] == 401, path
    for path in POST_ROUTES:
        assert client.call("POST", path, {})[0] == 401, path


def test_a_forged_or_revoked_token_is_anonymous(server):
    client, _ = server
    client.token = "0" * 64
    assert client.call("GET", "/api/conversations")[0] == 401
    client.sign_in("teacher1")
    client.call("POST", "/api/logout", {})
    assert client.call("GET", "/api/me")[0] == 401


def test_an_ordinary_account_cannot_reach_administrator_surfaces(server):
    client, app = server
    client.sign_in("teacher1")
    for path in ADMIN_GET:
        assert client.call("GET", path)[0] == 403, path
    for path, body in ADMIN_POST:
        assert client.call("POST", path, body)[0] == 403, path
    assert app.users.profile("mallory") is None
    assert client.call("GET", "/api/me")[1]["admin"] is False


def test_another_persons_conversation_cannot_be_seen_or_steered(server):
    client, _ = server
    client.sign_in("teacher1")
    status, conv = client.call("POST", "/api/conversations", {})
    assert status == 201
    conv_id = conv["id"]

    client.sign_in("teacher2")
    assert all(row["id"] != conv_id for row in client.call("GET", "/api/conversations")[1])
    assert client.call("GET", f"/api/conversations/{conv_id}/events")[0] == 404
    for action, body in CONVERSATION_ACTIONS:
        assert client.call("POST", f"/api/conversations/{conv_id}/{action}", body)[0] == 404, action

    client.sign_in("admin1")
    assert any(row["id"] == conv_id for row in client.call("GET", "/api/conversations")[1])


def test_another_persons_transcript_cannot_be_read_searched_or_resumed(server):
    client, _ = server
    log = SessionLog(user="teacher1")
    log.append({"type": "message", "role": "user", "content": SECRET})

    client.sign_in("teacher2")
    status, sessions = client.call("GET", "/api/sessions")
    assert status == 200 and all(row["id"] != log.id for row in sessions)
    status, hits = client.call("GET", f"/api/sessions?q={SECRET}")
    assert status == 200 and SECRET not in json.dumps(hits)
    assert client.call("GET", f"/api/sessions/{log.id}/export")[0] == 404
    status, payload = client.call("POST", "/api/conversations", {"resume": log.id})
    assert SECRET not in json.dumps(payload)
    assert client.call("GET", f"/api/sessions/..%2Fteacher1%2F{log.id}/export")[0] == 404

    client.sign_in("teacher1")
    status, text = client.call("GET", f"/api/sessions/{log.id}/export")
    assert status == 200 and SECRET in text
    assert SECRET in json.dumps(client.call("GET", f"/api/sessions?q={SECRET}")[1])


def test_another_persons_files_cannot_be_listed_or_deleted(server):
    client, app = server
    workspace.ensure("teacher1")
    workspace.store("teacher1", "grades.txt", SECRET.encode(), app.file_rules)

    client.sign_in("teacher2")
    assert SECRET not in json.dumps(client.call("GET", "/api/files")[1])
    assert "grades" not in json.dumps(client.call("GET", "/api/workspace/files")[1])
    assert client.call("POST", "/api/files", {"action": "delete", "name": "grades.txt"})[0] == 404
    assert client.call("POST", "/api/files", {"action": "delete", "name": "../teacher1/uploads/grades.txt"})[0] == 404

    client.sign_in("teacher1")
    names = [row["name"] for row in client.call("GET", "/api/files")[1]["files"]]
    assert any("grades" in name for name in names)


def run_tool(harness, name, args):
    tool = harness.ctx.get("tools").get(name)
    return tool.execute(args, ToolContext(cwd=".", approve=lambda _summary: True))


def system_prompt_seen_by_the_model(harness):
    payload = {"messages": [{"role": "system", "content": "base"}, {"role": "user", "content": "hi"}]}
    return harness.ctx.invoke("llm/stream", payload, lambda final: final)["messages"][0]["content"]


def test_another_persons_agent_memory_cannot_be_read_or_reach_their_prompt(server):
    client, app = server
    teacher1 = build_harness(CONFIG, no_session=True, user=app.users.profile("teacher1"))
    teacher2 = build_harness(CONFIG, no_session=True, user=app.users.profile("teacher2"))
    try:
        saved = run_tool(teacher1, "memory_write", {
            "name": "exam-answers", "description": SECRET, "content": SECRET, "kind": "project"})
        assert not saved.is_error, saved.output
        assert SECRET in system_prompt_seen_by_the_model(teacher1)

        assert SECRET not in system_prompt_seen_by_the_model(teacher2)
        assert run_tool(teacher2, "memory_read", {"name": "exam-answers"}).is_error
        for name, args in (("memory_search", {"query": "canary"}), ("memory_list", {})):
            assert SECRET not in run_tool(teacher2, name, args).output, name
        assert teacher1.ctx.get("memory").directory != teacher2.ctx.get("memory").directory
    finally:
        teacher1.dispose()
        teacher2.dispose()

    for user, sees in (("teacher2", False), ("admin1", False), ("teacher1", True)):
        client.sign_in(user)
        status, rows = client.call("GET", "/api/memory")
        assert status == 200 and (SECRET in json.dumps(rows)) is sees, user


@pytest.mark.parametrize("name", ["..", ".", "../teacher1", "a/b", ""])
def test_a_crafted_account_name_cannot_climb_out_of_its_memory_directory(name, tmp_path):
    if not name:
        assert memory_dir({"dir": str(tmp_path)}, name) == str(tmp_path)
        return
    with pytest.raises(ValueError):
        memory_dir({"dir": str(tmp_path)}, name)


def test_a_cloud_model_key_never_reaches_an_ordinary_account(server):
    client, _ = server
    client.sign_in("admin1")
    model = {"preset": "anthropic", "model": "claude-opus-5-5", "label": "Claude"}
    assert client.call("POST", "/api/model-providers", {"action": "create", "name": "claude", "model": model, "key": KEY})[0] == 200
    client.call("POST", "/api/model-providers", {"action": "settings", "cloud_enabled": True})

    client.sign_in("teacher1")
    for path in ("/api/models", "/api/meta", "/api/me", "/api/tools"):
        status, payload = client.call("GET", path)
        assert status == 200, path
        assert KEY not in json.dumps(payload) and "enc:v1:" not in json.dumps(payload), path


def test_every_response_carries_the_browser_hardening(server):
    client, _ = server
    conn = http.client.HTTPConnection("127.0.0.1", client.port, timeout=10)
    # One kept-alive connection, page first: the page's looser policy must not carry over to the next response.
    for method, path in (("GET", "/"), ("GET", "/api/conversations"), ("GET", "/nope"), ("POST", "/")):
        conn.request(method, path, body=b"" if method == "POST" else None)
        response = conn.getresponse()
        response.read()
        assert response.getheader("X-Frame-Options") == "DENY", path
        assert response.getheader("X-Content-Type-Options") == "nosniff", path
        assert response.getheader("Server") == "xharness", path
        csp = response.getheader("Content-Security-Policy") or ""
        page = method == "GET" and path == "/"
        assert ("script-src" in csp) is page, (method, path, csp)
        assert page or csp.startswith("default-src 'none'"), (method, path, csp)
    conn.close()


def raw(port, method, path, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    sent = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", CSRF_HEADER: "1", **(headers or {})}
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=sent)
    response = conn.getresponse()
    response.read()
    conn.close()
    return response.status, response.getheader("Set-Cookie") or ""


def cookie_sign_in(port, **headers):
    status, set_cookie = raw(port, "POST", "/api/login", headers, {"user": "teacher1", "password": PASSWORD})
    assert status == 200
    return set_cookie, set_cookie.split(";")[0]


def test_sign_in_sets_a_session_cookie_a_scanner_can_keep(server):
    client, _ = server
    set_cookie, _ = cookie_sign_in(client.port)
    flags = [part.strip().lower() for part in set_cookie.split(";")]
    assert flags[0].startswith(web.SESSION_COOKIE + "=") and len(flags[0]) > 40
    assert {"httponly", "samesite=strict", "path=/"} <= set(flags)
    assert "secure" not in flags and not any(f.startswith(("max-age", "expires")) for f in flags)
    set_cookie, _ = cookie_sign_in(client.port, **{"X-Forwarded-Proto": "https"})
    assert "secure" in [part.strip().lower() for part in set_cookie.split(";")]


def test_the_cookie_alone_signs_in_but_writes_need_this_sites_origin(server):
    client, _ = server
    _, cookie = cookie_sign_in(client.port)
    own = {"Cookie": cookie, "Origin": f"http://127.0.0.1:{client.port}"}
    assert raw(client.port, "GET", "/api/me", {"Cookie": cookie})[0] == 200
    assert raw(client.port, "POST", "/api/conversations", {"Cookie": cookie}, {})[0] == 403
    assert raw(client.port, "POST", "/api/conversations", {"Cookie": cookie, "Origin": "https://evil.example"}, {})[0] == 403
    assert raw(client.port, "POST", "/api/conversations", {"Cookie": cookie, "Origin": "null"}, {})[0] == 403
    assert raw(client.port, "POST", "/api/conversations", own, {})[0] == 201
    no_client_header = {**own, CSRF_HEADER: ""}
    assert raw(client.port, "POST", "/api/conversations", no_client_header, {})[0] == 403


def test_the_header_wins_over_the_cookie(server):
    client, _ = server
    _, cookie = cookie_sign_in(client.port)
    assert raw(client.port, "GET", "/api/me", {"Cookie": cookie, "Authorization": "Bearer " + "0" * 43})[0] == 401
    assert raw(client.port, "GET", "/api/me", {"Cookie": cookie, "Authorization": ""})[0] == 401
    client.sign_in("teacher2")
    assert raw(client.port, "POST", "/api/conversations", {"Authorization": "Bearer " + client.token}, {})[0] == 201


def test_sign_out_clears_the_cookie_and_ends_the_session(server):
    client, _ = server
    _, cookie = cookie_sign_in(client.port)
    own = {"Cookie": cookie, "Origin": f"http://127.0.0.1:{client.port}"}
    status, set_cookie = raw(client.port, "POST", "/api/logout", own, {})
    assert status == 200
    assert set_cookie.startswith(web.SESSION_COOKIE + "=;") and "max-age=0" in set_cookie.lower()
    assert raw(client.port, "GET", "/api/me", {"Cookie": cookie})[0] == 401
