import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from xharness.config import ResolvedConfig
from xharness.context import Harness
from xharness.llm import AssistantTurn, Usage
from xharness.telemetry import telemetry_plugin
from xharness.tools import Tool, ToolResult, tools_plugin
from xharness.web import CSRF_HEADER, WebApp, make_handler

CONFIG = ResolvedConfig(provider={"base_url": "http://localhost:1/v1", "model": "fake"}, provider_name="fake")


class ScriptedAdapter:
    def __init__(self, turns):
        self.model = "fake"
        self.turns = list(turns)

    def stream(self, messages, tools, on_delta=None):
        turn = self.turns.pop(0) if self.turns else AssistantTurn(content="(no more turns)")
        if on_delta and turn.content:
            on_delta(turn.content)
        return turn


def factory_with(turns):
    def factory(resume):
        harness = Harness()
        harness.use("tools", tools_plugin)
        harness.ctx.get("tools").register(
            Tool(
                name="mutate",
                description="needs approval",
                parameters={"type": "object", "properties": {}},
                execute=lambda args, ctx: ToolResult("mutated") if ctx.approve("mutate now") else ToolResult("denied", is_error=True),
                mutating=True,
            )
        )
        harness.use("telemetry", telemetry_plugin())
        harness.ctx.provide("llm", ScriptedAdapter(turns))
        return harness

    return factory


class Client:
    def __init__(self, port, token=None):
        self.port = port
        self.token = token

    def request(self, method, path, body=None, host=None, csrf=True, bearer=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        if csrf:
            headers[CSRF_HEADER] = "1"
        if self.token and bearer:
            headers["Authorization"] = f"Bearer {self.token}"
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        try:
            payload = json.loads(data.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = data.decode("utf-8", errors="replace")
        return response.status, payload

    def events(self, conv_id, until_types=("done", "error"), ticket=None, limit=40):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        path = f"/api/conversations/{conv_id}/events?after=0"
        if ticket:
            path += f"&ticket={ticket}"
        headers = {"Host": f"127.0.0.1:{self.port}"}
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        assert response.status == 200, response.read()
        seen = []
        while len(seen) < limit:
            line = response.readline().decode("utf-8")
            if not line:
                break
            if line.startswith("data: "):
                event = json.loads(line[6:])
                seen.append(event)
                if event["type"] in until_types:
                    break
        conn.close()
        return seen


@pytest.fixture()
def server_factory():
    servers = []

    def start(turns, approval_mode="auto", token=None):
        app = WebApp(CONFIG, approval_mode=approval_mode, harness_factory=factory_with(turns))
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token))
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, app))
        return Client(server.server_address[1], token), app

    yield start
    for server, app in servers:
        server.shutdown()
        server.server_close()
        app.dispose()


def test_index_and_meta(server_factory):
    client, _app = server_factory([])
    status, page = client.request("GET", "/")
    assert status == 200 and "xHarness" in page and "compositionstart" in page
    status, meta = client.request("GET", "/api/meta")
    assert status == 200 and meta["model"] == "fake" and meta["auth"] is False


def test_csrf_and_host_guards(server_factory):
    client, _app = server_factory([])
    status, payload = client.request("POST", "/api/conversations", body={}, csrf=False)
    assert status == 403 and CSRF_HEADER in payload["error"]
    status, _ = client.request("GET", "/api/meta", host="evil.example:80")
    assert status == 403
    status, _ = client.request("GET", "/", host="evil.example")
    assert status == 403


def test_conversation_streams_to_done(server_factory):
    client, _app = server_factory([AssistantTurn(content="hello from the model", usage=Usage(12, 4))])
    status, conv = client.request("POST", "/api/conversations", body={})
    assert status == 201
    status, _ = client.request("POST", f"/api/conversations/{conv['id']}/messages", body={"text": "hi"})
    assert status == 202
    events = client.events(conv["id"])
    types = [event["type"] for event in events]
    assert types[0] == "user" and "delta" in types and types[-1] == "done"
    done = events[-1]
    assert done["answer"] == "hello from the model" and done["usage"]["total_tokens"] == 16
    status, listing = client.request("GET", "/api/conversations")
    assert status == 200 and listing[0]["preview"] == "hi" and listing[0]["running"] is False


def test_approval_round_trip(server_factory):
    turns = [
        AssistantTurn(content="", tool_calls=[{"id": "m1", "name": "mutate", "arguments": "{}"}]),
        AssistantTurn(content="finished"),
    ]
    client, _app = server_factory(turns, approval_mode="prompt")
    _, conv = client.request("POST", "/api/conversations", body={})
    client.request("POST", f"/api/conversations/{conv['id']}/messages", body={"text": "mutate"})
    events = client.events(conv["id"], until_types=("approval_request",))
    request = events[-1]
    assert request["type"] == "approval_request" and "mutate now" in request["summary"]
    status, payload = client.request(
        "POST", f"/api/conversations/{conv['id']}/approvals", body={"id": request["id"], "allow": True}
    )
    assert status == 200 and payload["ok"] is True
    events = client.events(conv["id"])
    tool_end = next(event for event in events if event["type"] == "tool_end")
    assert tool_end["ok"] is True and "mutated" in tool_end["output"]
    assert events[-1]["type"] == "done" and events[-1]["answer"] == "finished"


def test_busy_conversation_rejects_second_message(server_factory):
    turns = [AssistantTurn(content="", tool_calls=[{"id": "m1", "name": "mutate", "arguments": "{}"}]), AssistantTurn(content="ok")]
    client, _app = server_factory(turns, approval_mode="prompt")
    _, conv = client.request("POST", "/api/conversations", body={})
    client.request("POST", f"/api/conversations/{conv['id']}/messages", body={"text": "one"})
    client.events(conv["id"], until_types=("approval_request",))
    status, payload = client.request("POST", f"/api/conversations/{conv['id']}/messages", body={"text": "two"})
    assert status == 409 and "busy" in payload["error"]


def test_token_mode_requires_bearer_and_tickets_for_sse(server_factory):
    client, _app = server_factory([AssistantTurn(content="secret ok")], token="s3cret")
    status, _ = client.request("GET", "/api/meta", bearer=False)
    assert status == 401
    status, meta = client.request("GET", "/api/meta", host="10.0.0.5:3080")
    assert status == 200 and meta["auth"] is True
    _, conv = client.request("POST", "/api/conversations", body={})
    client.request("POST", f"/api/conversations/{conv['id']}/messages", body={"text": "go"})
    status, ticket = client.request("POST", "/api/tickets", body={})
    assert status == 200 and ticket["ttl"] == 60
    events = client.events(conv["id"], ticket=ticket["ticket"])
    assert events[-1]["type"] == "done"
    with pytest.raises(AssertionError):
        client.events(conv["id"], ticket=ticket["ticket"])  # single use


def test_serve_refuses_non_loopback_without_token(capsys):
    from xharness.web import serve

    assert serve(CONFIG, host="0.0.0.0", port=0, open_browser=False) == 2
    assert "refusing to bind" in capsys.readouterr().err


def test_memory_endpoint_lists_memories(server_factory, tmp_path, monkeypatch):
    from xharness.memory import MemoryStore

    monkeypatch.setitem(CONFIG.memory, "dir", str(tmp_path))
    MemoryStore(str(tmp_path)).write("fav-editor", "User prefers vim", "vim")
    client, _app = server_factory([])
    status, payload = client.request("GET", "/api/memory")
    assert status == 200 and payload[0]["name"] == "fav-editor" and payload[0]["description"] == "User prefers vim"


def test_fleet_view_and_stop(server_factory):
    turns = [AssistantTurn(content="", tool_calls=[{"id": "m1", "name": "mutate", "arguments": "{}"}]), AssistantTurn(content="ok")]
    client, _app = server_factory(turns, approval_mode="prompt")
    _, conv = client.request("POST", "/api/conversations", body={})
    client.request("POST", f"/api/conversations/{conv['id']}/messages", body={"text": "fleet me"})
    client.events(conv["id"], until_types=("approval_request",))
    status, fleet = client.request("GET", "/api/fleet")
    assert status == 200 and fleet["summary"]["waiting"] == 1 and fleet["summary"]["conversations"] == 1
    item = fleet["items"][0]
    assert item["state"] == "waiting" and item["pending_approvals"] and item["model"] == "fake"
    status, payload = client.request("POST", f"/api/conversations/{conv['id']}/stop", body={})
    assert status == 200 and payload["ok"] is True
    events = client.events(conv["id"])
    types = [e["type"] for e in events]
    assert "stop_requested" in types and events[-1]["type"] == "done"
    assert events[-1]["answer"] == "[stopped by operator]"
    status, fleet = client.request("GET", "/api/fleet")
    assert fleet["items"][0]["state"] == "idle"
    status, payload = client.request("POST", f"/api/conversations/{conv['id']}/stop", body={})
    assert status == 409


def test_usage_endpoints_local_and_hub(server_factory, tmp_path, monkeypatch):
    import json as _json
    from datetime import datetime, timedelta, timezone

    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    stamp = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    (sessions / "s1.jsonl").write_text(
        _json.dumps({"ts": stamp, "type": "telemetry", "total_tokens": 1234, "prompt_tokens": 1200, "completion_tokens": 34, "calls": 3, "tool_calls": 2}) + "\n",
        encoding="utf-8",
    )
    client, _app = server_factory([])
    status, report = client.request("GET", "/api/usage?since=24h")
    assert status == 200 and report["bucket"] == "hour" and report["totals"]["total_tokens"] == 1234
    assert sum(slot["total_tokens"] for slot in report["series"]) == 1234
    status, merged = client.request("GET", "/api/fleet/usage?since=7d")
    assert status == 200 and merged["history"]["bucket"] == "day" and merged["nodes"] == []
    assert merged["history"]["totals"]["tasks"] == 1


def test_favicon_is_served(server_factory):
    client, _app = server_factory([])
    import http.client

    for path in ("/favicon.svg", "/favicon.ico"):
        conn = http.client.HTTPConnection("127.0.0.1", client.port, timeout=5)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{client.port}"})
        response = conn.getresponse()
        body = response.read()
        conn.close()
        assert response.status == 200 and response.getheader("Content-Type") == "image/svg+xml"
        assert b"<svg" in body and b"#bf181f" in body
    status, page = client.request("GET", "/")
    assert 'rel="icon"' in page


def test_healthz_needs_no_token_and_says_nothing_else(server_factory):
    client, _app = server_factory([], token="node-secret")
    status, body = client.request("GET", "/healthz", bearer=False)
    assert status == 200 and body == {"status": "ok"}
    status, _ = client.request("GET", "/api/meta", bearer=False)
    assert status == 401


def test_tools_endpoint_lists_tools_and_flags_mutating(server_factory):
    client, _app = server_factory([])
    status, payload = client.request("GET", "/api/tools")
    assert status == 200
    names = {tool["name"]: tool for tool in payload["tools"]}
    assert "mutate" in names and names["mutate"]["mutating"] is True and names["mutate"]["source"] == "builtin"
    assert payload["mcp_servers"] == []


def test_notify_endpoint_requires_text_and_reports_reach(server_factory):
    client, app = server_factory([])
    assert client.request("POST", "/api/notify", {"text": ""})[0] == 400
    status, payload = client.request("POST", "/api/notify", {"text": "hello"})
    assert status == 503 and payload == {"reached": 0}  # no channel mounted

    class Channel:
        allowed = {1}

        def notify(self, text, chats=None):
            return 1 if text == "hello" else 0

        def stop(self):
            pass

    app.telegram = Channel()
    assert client.request("POST", "/api/notify", {"text": "hello"}) == (200, {"reached": 1})
    assert client.request("POST", "/api/notify", {"text": "hello"}, csrf=False)[0] == 403


# --- the sign-in gate (1.7.2) -------------------------------------------
# These scan the page source rather than drive a browser, the same way the
# modal and IME guards elsewhere do: cheap, and they fail the moment someone
# reintroduces the pattern.

def _script() -> str:
    from xharness.web import INDEX_HTML
    return INDEX_HTML.split("<script>", 1)[1]


def test_no_native_prompt_for_credentials():
    """A native prompt() per failing request stacked two boxes on page load,
    and cancelling either left a bare "HTTP 401"."""
    import re
    assert not re.search(r"(?<![\w.])prompt\(", _script().replace("prompt() used", ""))


def test_saved_credential_is_loaded_before_the_first_request():
    """loadFiles() used to run before loadToken(), so a stored token was never
    sent and every reload asked for it again."""
    init = _script().split("async function init(){", 1)[1].split("})();", 1)[0]
    assert init.index("loadToken()") < init.index("await api(")
    assert init.index("loadToken()") < init.index("loadFiles()")


def test_gate_offers_a_token_field_for_token_mode():
    from xharness.web import INDEX_HTML
    assert 'id="gate-token"' in INDEX_HTML
    assert "showGate(true,d.auth==='users'?'users':'token')" in INDEX_HTML


def test_token_mode_401_tells_the_page_which_credential(server_factory):
    client, _ = server_factory([], token="node-secret")
    client.token = None
    status, payload = client.request("GET", "/api/meta")
    assert status == 401 and payload["auth"] == "token"


# --- 1.10 routes ----------------------------------------------------------------

def test_command_routes(server_factory):
    client, _app = server_factory([])
    status, listed = client.request("GET", "/api/commands")
    assert status == 200 and {"compact", "model", "skills", "title"} <= {c["name"] for c in listed}
    _, conv = client.request("POST", "/api/conversations", {})
    status, result = client.request("POST", f"/api/conversations/{conv['id']}/commands", {"line": "/title 測試標題"})
    assert status == 200 and result["ok"] and result["data"]["title"] == "測試標題"
    status, _ = client.request("POST", f"/api/conversations/{conv['id']}/commands", {"line": "not a command"})
    assert status == 404


def test_models_route_lists_without_secrets(server_factory):
    client, _app = server_factory([])
    status, payload = client.request("GET", "/api/models")
    assert status == 200 and payload["default"] == "fake" and "api_key" not in json.dumps(payload)


def test_feedback_route(server_factory):
    client, app = server_factory([AssistantTurn(content="答")])
    _, conv = client.request("POST", "/api/conversations", {})
    client.request("POST", f"/api/conversations/{conv['id']}/messages", {"text": "問"})
    client.events(conv["id"])
    status, payload = client.request("POST", f"/api/conversations/{conv['id']}/feedback", {"turn": 1, "rating": "up"})
    assert status == 200 and payload == {"ok": True, "turn": 1}
    status, _ = client.request("POST", f"/api/conversations/{conv['id']}/feedback", {"turn": "x", "rating": "up"})
    assert status == 200   # a bad number falls back to the latest reply
    status, _ = client.request("POST", f"/api/conversations/{conv['id']}/feedback", {"turn": 9, "rating": "up"})
    assert status == 400


def test_session_export_rejects_bad_ids(server_factory):
    client, _app = server_factory([])
    assert client.request("GET", "/api/sessions/..%2F..%2Fetc%2Fpasswd/export")[0] == 404
    assert client.request("GET", "/api/sessions/nope/export")[0] == 404
    status, hits = client.request("GET", "/api/sessions?q=zzz-not-there")
    assert status == 200 and hits == []


def test_large_message_bodies_need_a_credential_first(server_factory):
    """Messages may carry images, so their limit is 30 MB -- but only once the
    caller is known; an anonymous request is refused before the body is read."""
    import base64
    client, _app = server_factory([AssistantTurn(content="ok")], token="node-secret")
    _, conv = client.request("POST", "/api/conversations", {})
    png = base64.b64encode(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")).decode()
    body = {"text": "看圖", "images": [{"name": "a.png", "type": "image/png", "data": png}]}
    assert client.request("POST", f"/api/conversations/{conv['id']}/messages", body, bearer=False)[0] == 401
    assert client.request("POST", f"/api/conversations/{conv['id']}/messages", body)[0] == 202
    bad = {"text": "x", "images": [{"type": "image/svg+xml", "data": png}]}
    status, payload = client.request("POST", f"/api/conversations/{conv['id']}/messages", bad)
    assert status in (400, 409) and ("unsupported" in json.dumps(payload) or "busy" in json.dumps(payload))


def test_web_search_endpoint_returns_structured_results(server_factory, monkeypatch):
    from xharness import web as web_module

    seen = {}

    def fake_search(self, query, limit):
        seen.update(base=self.base_url, query=query, limit=limit)
        return [{"title": "國立臺灣藝術大學", "url": "https://www.ntua.edu.tw/", "snippet": "校首頁"}]

    monkeypatch.setattr(web_module.Browser, "search", fake_search)
    client, app = server_factory([], token="s3cret")
    status, payload = client.request("POST", "/api/tools/web_search", body={"query": "台藝大"})
    assert status == 404  # no [tools] browser on this node
    app.config = ResolvedConfig(provider=CONFIG.provider, provider_name="fake", browser="http://127.0.0.1:9377")
    status, _ = client.request("POST", "/api/tools/web_search", body={"query": "台藝大"}, bearer=False)
    assert status == 401
    status, _ = client.request("POST", "/api/tools/web_search", body={"query": "  "})
    assert status == 400
    status, _ = client.request("POST", "/api/tools/web_search", body={"query": "x" * 301})
    assert status == 400
    status, payload = client.request("POST", "/api/tools/web_search", body={"query": " 台藝大  校友會 ", "max_results": 99})
    assert status == 200
    assert payload["engine"] == "DuckDuckGo" and payload["results"][0]["url"] == "https://www.ntua.edu.tw/"
    assert seen == {"base": "http://127.0.0.1:9377", "query": "台藝大 校友會", "limit": 10}


def test_web_search_endpoint_reports_a_browser_failure(server_factory, monkeypatch):
    from xharness import web as web_module

    def broken(self, query, limit):
        raise OSError("connection refused")

    monkeypatch.setattr(web_module.Browser, "search", broken)
    client, app = server_factory([])
    app.config = ResolvedConfig(provider=CONFIG.provider, provider_name="fake", browser="http://127.0.0.1:9377")
    status, payload = client.request("POST", "/api/tools/web_search", body={"query": "台藝大"})
    assert status == 502 and "connection refused" in payload["error"]


def test_the_sign_in_box_keeps_the_cursor_where_the_person_is_typing():
    import re

    from xharness.web import INDEX_HTML

    timers = re.findall(r"setInterval\(\(\)=>\{if\(([^)]*)\)", INDEX_HTML)
    assert timers and all("!gateOn" in cond for cond in timers)
    gate = INDEX_HTML.split("function showGate(on,mode){", 1)[1].split("\n  }", 1)[0]
    assert "$('#gate').contains(document.activeElement)" in gate


def test_the_token_count_moves_with_every_step_not_only_when_the_task_ends():
    import inspect

    from xharness import web

    assert '"usage": conv.usage()}' in inspect.getsource(web.WebApp).split("def tool_start", 1)[1].split("def tool_end", 1)[0]
    assert "else if(t==='tool_start'){toolStart(ev);setUsage(ev.usage);}" in web.INDEX_HTML


def test_saved_token_is_loaded_before_the_first_view_polls():
    from xharness.web import INDEX_HTML

    init = INDEX_HTML.split("(async function init(){", 1)[1]
    assert init.index("loadToken();") < init.index("showView(HOME());")
