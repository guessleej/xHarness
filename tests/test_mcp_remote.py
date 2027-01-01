"""Remote MCP servers: the HTTP transport, resources, sign-in, the store and the page's API."""

import base64
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from xharness import mcp_cli, mcp_oauth, mcpstore
from xharness.context import Harness
from xharness.mcp import HttpMcpClient, McpAuthRequired, McpError, mcp_plugin, probe, tool_name
from xharness.mcpstore import McpStore, McpStoreError, SignInNeeded
from xharness.tools import ToolContext, tools_plugin

TOOLS = [{"name": "add", "description": "Add.", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}},
         {"name": "send", "description": "Send.", "inputSchema": {"type": "object"}}]


class Remote:
    """An MCP server and, beside it, the authorization server that guards it."""

    def __init__(self):
        self.stream, self.protected, self.session, self.pkce, self.resource = False, False, "s1", ["S256"], None
        self.seen, self.registered, self.codes, self.tokens, self.refreshes = [], [], {}, set(), {}
        self.issued, self.lifetime, self.key, self.redirect = 0, 3600, None, None
        remote = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def out(self, status, body=b"", kind="application/json", **headers):
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if self.path == "/.well-known/oauth-protected-resource/mcp":
                    return self.out(200, {"resource": remote.resource or remote.url, "authorization_servers": [remote.base],
                                          "scopes_supported": ["read"]})
                if self.path == "/.well-known/oauth-authorization-server":
                    return self.out(200, {"issuer": remote.base, "authorization_endpoint": remote.base + "/authorize",
                                          "token_endpoint": remote.base + "/token", "registration_endpoint": remote.base + "/register",
                                          "code_challenge_methods_supported": remote.pkce})
                return self.out(404)

            def do_DELETE(self):  # noqa: N802
                remote.seen.append(("DELETE", dict(self.headers)))
                self.out(200)

            def do_POST(self):  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/register":
                    remote.registered.append(json.loads(raw))
                    return self.out(201, {"client_id": "client-1", "token_endpoint_auth_method": "none"})
                if self.path == "/token":
                    return self.token(dict(urllib.parse.parse_qsl(raw.decode())))
                if self.path != "/mcp":
                    return self.out(404)
                if remote.redirect:
                    return self.out(307, Location=remote.redirect)
                message = json.loads(raw)
                sent = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                remote.seen.append((message.get("method"), dict(self.headers)))
                if (remote.protected and sent not in remote.tokens) or (remote.key and sent != remote.key):
                    return self.out(401, {}, WWW_Authenticate='Bearer error="invalid_token"')
                if message.get("method") != "initialize" and self.headers.get("Mcp-Session-Id") != remote.session:
                    return self.out(404)
                if "id" not in message or "method" not in message:
                    return self.out(202)
                answer = {"jsonrpc": "2.0", "id": message["id"], "result": remote.result(message)}
                extra = {"Mcp_Session_Id": remote.session} if message["method"] == "initialize" else {}
                if remote.stream:
                    ping = {"jsonrpc": "2.0", "id": 99, "method": "ping"}
                    text = f": hello\n\ndata: {json.dumps(ping)}\n\nevent: message\ndata: {json.dumps(answer)}\n\n"
                    return self.out(200, text.encode(), "text/event-stream", **extra)
                return self.out(200, answer, **extra)

            def token(self, form):
                if form["grant_type"] == "authorization_code":
                    challenge, redirect = remote.codes.pop(form["code"])
                    digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                    assert digest == challenge and form["redirect_uri"] == redirect and form["resource"] == remote.url
                elif remote.refreshes.pop(form["refresh_token"], None) is None:
                    return self.out(400, {"error": "invalid_grant"})
                remote.issued += 1
                access, refresh = f"at-{remote.issued}", f"rt-{remote.issued}"
                remote.tokens, remote.refreshes[refresh] = {access}, True
                return self.out(200, {"access_token": access, "token_type": "Bearer", "expires_in": remote.lifetime, "refresh_token": refresh})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.url = self.base + "/mcp"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def result(self, message):
        method, params = message["method"], message["params"]
        if method == "initialize":
            return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}}}
        if method == "tools/list":
            return {"tools": TOOLS[1:]} if params.get("cursor") else {"tools": TOOLS[:1], "nextCursor": "2"}
        if method == "tools/call":
            return {"content": [{"type": "text", "text": json.dumps(params["arguments"])}, {"type": "image", "mimeType": "image/png", "data": "QUJD"}]}
        if method == "resources/list":
            return {"resources": [{"uri": "doc://1", "name": "One"}]}
        return {"contents": [{"uri": params["uri"], "text": "hello"}, {"uri": "doc://b", "blob": "QUJD"}]}

    def approve(self, url):
        """What the person's browser does: agree, and come back with a code."""
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        assert query["resource"] == self.url and query["code_challenge_method"] == "S256"
        self.codes["code-1"] = (query["code_challenge"], query["redirect_uri"])
        return query["state"]


@pytest.fixture()
def remote():
    remote = Remote()
    yield remote
    remote.server.shutdown()
    remote.server.server_close()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    return tmp_path


def signed_in(remote, user="alice"):
    remote.protected = True
    store = McpStore()
    if "r" not in {row["name"] for row in store.list(user)}:
        store.save("r", {"url": remote.url, "auth": "oauth"}, "admin", create=True)
    url, state, flow = store.begin("r", user, "http://127.0.0.1:1/mcp/callback")
    assert remote.approve(url) == state
    store.finish(flow, "code-1")
    return store


# --- transport ------------------------------------------------------------------------

@pytest.mark.parametrize("stream", [False, True])
def test_tools_and_resources_over_http(remote, stream):
    remote.stream = stream
    harness = Harness()
    harness.use("tools", tools_plugin)
    harness.use("mcp", mcp_plugin({"r": {"url": remote.url}}))
    tools = harness.ctx.get("tools")
    ctx = ToolContext(cwd=".", approve=lambda _s: False)
    done = tools.get("mcp__r__add").execute({"a": 1}, ctx)
    assert '{"a": 1}' in done.output and "image/png, 3 bytes, not shown" in done.output and "QUJD" not in done.output
    assert tools.get("mcp__r__send").execute({}, ctx).output == "denied by approval policy"      # second page of tools/list
    assert "doc://1" in tools.get("list_mcp_resources").execute({"server": "r"}, ctx).output
    read = tools.get("read_mcp_resource").execute({"server": "r", "uri": "doc://1"}, ctx).output
    assert "hello" in read and "binary" in read
    assert tools.get("read_mcp_resource").execute({"server": "other", "uri": "x"}, ctx).is_error
    harness.dispose()
    assert remote.seen[-1][0] == "DELETE" and remote.seen[-1][1]["Mcp-Session-Id"] == "s1"


def test_a_server_that_restarted_gets_a_new_session(remote):
    client = HttpMcpClient("r", remote.url)
    client.start()
    remote.session = "s2"
    assert client.call("add", {"b": 2}).output.startswith('{"b": 2}')


def test_a_redirect_is_refused_and_named(remote):
    remote.redirect = "https://elsewhere.example/mcp"
    with pytest.raises(McpError, match="elsewhere.example"):
        probe("r", {"url": remote.url, "bearer": lambda _r=None: "secret"})


def test_an_unreachable_server_costs_nothing_but_itself(remote, capsys):
    harness = Harness()
    harness.use("tools", tools_plugin)
    harness.use("mcp", mcp_plugin({"gone": {"url": "http://127.0.0.1:9/mcp"}, "bad": {}, "r": {"url": remote.url}}))
    assert harness.ctx.get("tools").get("mcp__r__add") and "'gone' skipped" in capsys.readouterr().err
    harness.dispose()


def test_long_tool_names_stay_within_the_limit_and_apart():
    a, b = tool_name("server", "x" * 80 + "a"), tool_name("server", "x" * 80 + "b")
    assert len(a) == len(b) == 64 and a != b


# --- sign-in --------------------------------------------------------------------------

def test_sign_in_is_per_person_and_the_token_is_sealed(remote, home):
    store = signed_in(remote)
    assert remote.registered[0]["redirect_uris"] == ["http://127.0.0.1:1/mcp/callback"]
    assert [t["name"] for t in probe("r", store.spec("r", "alice"))] == ["add", "send"]
    assert list(store.usable("alice")) == ["r"] and store.usable("bob") == {}
    with pytest.raises(SignInNeeded):
        store.access_token("r", "bob")
    with open(home / "mcp.json", encoding="utf-8") as handle:
        text = handle.read()
    assert "at-1" not in text and "rt-1" not in text and os.stat(home / "mcp.json").st_mode & 0o077 == 0
    data = json.loads(text)
    data["tokens"]["r"]["bob"] = data["tokens"]["r"]["alice"]
    (home / "mcp.json").write_text(json.dumps(data))
    with pytest.raises(McpError, match="金鑰解不開"):        # a copied token does not open for somebody else
        store.access_token("r", "bob")


def test_tokens_are_renewed_before_they_lapse_and_when_refused(remote):
    remote.lifetime = 60
    store = signed_in(remote)
    assert store.access_token("r", "alice") == "at-2"       # about to lapse
    remote.lifetime = 3600
    assert store.access_token("r", "alice") == "at-3" == store.access_token("r", "alice")
    remote.tokens = set()       # revoked on the other side
    assert probe("r", store.spec("r", "alice")) and remote.issued == 4


def test_a_dead_sign_in_is_forgotten_and_asked_for_again(remote):
    store = signed_in(remote)
    remote.tokens, remote.refreshes = set(), {}
    with pytest.raises(SignInNeeded, match="signs in again"):
        probe("r", store.spec("r", "alice"))
    assert store.list("alice")[0]["signed_in"] is False


def test_changing_the_address_or_removing_a_person_drops_the_tokens(remote):
    store = signed_in(remote)
    signed_in(remote, "bob")
    store.forget_person("bob")
    assert store.list("bob")[0]["signed_in"] is False and store.list("alice")[0]["signed_in"] is True
    store.save("r", {"url": remote.base + "/other", "auth": "oauth"}, "admin", create=False)
    assert store.list("alice")[0]["signed_in"] is False


def test_sign_in_refuses_a_service_it_cannot_trust(remote, monkeypatch):
    remote.protected, remote.pkce = True, ["plain"]
    with pytest.raises(mcp_oauth.OAuthError, match="PKCE"):
        mcp_oauth.discover(remote.url)
    remote.pkce, remote.resource = ["S256"], "https://bank.example/mcp"
    with pytest.raises(mcp_oauth.OAuthError, match="不同"):
        mcp_oauth.discover(remote.url)
    with pytest.raises(mcp_oauth.OAuthError, match="不是https"):
        mcp_oauth.check_url("http://login.example.com/token", "https://mcp.example.com/mcp")
    monkeypatch.setattr(mcp_oauth.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("192.168.11.50", 443))])
    with pytest.raises(mcp_oauth.OAuthError, match="內部位址"):
        mcp_oauth.check_url("https://login.example.com/token", "https://mcp.example.com/mcp")


def test_an_answer_from_another_service_or_too_late_is_refused(remote):
    remote.protected = True
    store = McpStore()
    store.save("r", {"url": remote.url, "auth": "oauth"}, "admin", create=True)
    _url, _state, flow = store.begin("r", "alice", "http://127.0.0.1:1/mcp/callback")
    with pytest.raises(McpStoreError, match="原本的登入服務"):
        store.finish(flow, "code-1", "https://evil.example")
    with pytest.raises(McpStoreError, match="太久"):
        store.finish({**flow, "until": time.time() - 1}, "code-1")


# --- store ----------------------------------------------------------------------------

def test_a_key_is_sealed_write_only_and_stays_with_its_host(remote, home):
    remote.key = "k-SECRET-1"
    store = McpStore()
    store.save("k", {"url": remote.url, "auth": "token"}, "admin", create=True, token="k-SECRET-1", headers={"X-Team": "t-SECRET-2"})
    assert len(store.test("k", None)) == 2 and remote.seen[0][1]["X-Team"] == "t-SECRET-2"
    assert "SECRET" not in (home / "mcp.json").read_text() + json.dumps(store.list(None))
    store.save("k", {"url": remote.url, "auth": "token", "label": "新名字"}, "admin", create=False, headers={"X-Team": ""})
    assert len(store.test("k", None)) == 2      # both kept
    with pytest.raises(McpStoreError, match="換了主機"):
        store.save("k", {"url": "https://evil.example/mcp", "auth": "token"}, "admin", create=False)


@pytest.mark.parametrize("url", ["ftp://x", "http://mcp.example.com/mcp", "https://u:p@x.example/mcp", "https://x.example/mcp?key=1", "x"])
def test_addresses_that_would_leak_are_refused(url):
    with pytest.raises(McpStoreError):
        McpStore().save("a", {"url": url}, "admin", create=True)


def test_servers_in_the_config_file_are_shown_and_left_alone():
    store = McpStore({"fs": {"command": "/usr/bin/npx", "args": ["--key", "SECRET"]}})
    row = store.list(None)[0]
    assert row["where"] == "npx" and "SECRET" not in json.dumps(row)
    for change in (lambda: store.delete("fs"), lambda: store.set_enabled("fs", False),
                   lambda: store.save("fs", {"url": "https://x.example/mcp"}, "admin", create=True)):
        with pytest.raises(McpStoreError, match="設定檔"):
            change()


def test_taking_over_settings_of_other_programs(remote):
    rows = {row["name"]: row for row in mcpstore.parse_settings(json.dumps({
        "mcpServers": {"My Notes": {"type": "http", "url": remote.url, "headers": {"Authorization": "Bearer k1"}},
                       "old": {"type": "sse", "url": "https://x.example/sse"}, "fs": {"command": "npx", "args": ["fs"], "env": {"A": "1"}},
                       "var": {"url": "https://x.example/mcp", "headers": {"Authorization": "Bearer ${KEY}"}}},
        "projects": {"/p": {"mcpServers": {"local": {"command": "uvx"}}}}}))}
    assert rows["fs"]["env"] == {"A": "1"} and "local" in rows
    assert "SSE" in rows["old"]["problem"] and "環境變數" in rows["var"]["problem"]
    store, remote.key = McpStore(), "k1"
    mcpstore.add_remote(store, rows["my-notes"], "admin")
    assert store.list(None)[0]["auth"] == "token" and len(store.test("my-notes", None)) == 2
    codex = mcpstore.parse_settings('[mcp_servers.docs]\nurl = "https://x.example/mcp"\n[mcp_servers.run]\ncommand = "uvx"\n')
    assert [row["name"] for row in codex] == ["docs", "run"]
    for text in ("nonsense {", "{}", "[]"):
        with pytest.raises(McpStoreError):
            mcpstore.parse_settings(text)


# --- command line ---------------------------------------------------------------------

def test_the_command_line_adds_commands_and_signs_in(remote, home, monkeypatch, capsys):
    (home / "config.toml").write_text('[providers.p]\nbase_url = "http://127.0.0.1:9/v1"\nmodel = "m"\n')
    monkeypatch.chdir(home)
    monkeypatch.setattr(mcp_cli.getpass, "getpass", lambda _prompt: "VALUE-SECRET")
    assert mcp_cli.main(["add", "tool", "--env", "KEY", "--", "python", "-m", "x"]) == 0
    spec = McpStore().spec("tool", None)
    assert spec["command"] == "python" and spec["args"] == ["-m", "x"] and spec["env"] == {"KEY": "VALUE-SECRET"}
    assert "VALUE-SECRET" not in (home / "mcp.json").read_text()
    remote.protected = True
    assert mcp_cli.main(["add", "r", remote.url]) == 0 and "xharness mcp login r" in capsys.readouterr().out

    def browser(url):
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        state = remote.approve(url)
        back = f"{query['redirect_uri']}?code=code-1&state={state}"
        threading.Thread(target=lambda: urllib.request.urlopen(back).read(), daemon=True).start()

    monkeypatch.setattr(mcp_cli.webbrowser, "open", browser)
    assert mcp_cli.main(["login", "r"]) == 0 and mcp_cli.main(["test", "r"]) == 0
    assert "2個工具" in capsys.readouterr().out
    assert mcp_cli.main(["remove", "tool"]) == 0 and mcp_cli.main(["remove", "tool"]) == 1
