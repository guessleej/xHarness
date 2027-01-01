"""MCP client: connect servers and expose their tools and resources in the registry.

Speaks the Model Context Protocol as JSON-RPC 2.0 over either transport: a child process's stdio,
or Streamable HTTP for a server somewhere else. Tools become mcp__{server}__{tool}; resources are
read through three shared tools. A server that cannot be reached is skipped with a warning so the
harness stays usable, and servers are contacted side by side so one slow server costs its own
timeout once, not a place in a queue.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import queue
import re
import ssl
import subprocess  # nosec B404
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .context import Context, Plugin
from .llm import peer_context, resolve_key
from .tools import Tool, ToolContext, ToolResult, register_tools

PROTOCOL_VERSION = "2025-06-18"
MAX_OUTPUT = 50_000
MAX_RESPONSE_BYTES = 20_000_000
MAX_TOOL_NAME = 64          # the limit of the OpenAI and Anthropic interfaces
MAX_PAGES = 50
DEFAULT_TIMEOUT_SECONDS = 60
CONNECT_TIMEOUT_SECONDS = 15
MAX_CALL_SECONDS = 900


class McpError(RuntimeError):
    pass


class McpAuthRequired(McpError):
    """The server answered 401; `challenge` is its WWW-Authenticate header."""

    def __init__(self, message: str, challenge: str = "") -> None:
        super().__init__(message)
        self.challenge = challenge


class _SessionExpired(McpError):
    pass


class McpConnection:
    """What both transports share: handshake, tools, resources."""

    def __init__(self, name: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.name = name
        self.capabilities: dict[str, Any] = {}
        self._timeout = timeout
        self._next_id = 0
        self._id_lock = threading.Lock()

    def _exchange(self, message: dict[str, Any]) -> dict[str, Any]:
        """Send a request and return the JSON-RPC message that answers it."""
        raise NotImplementedError

    def _notify(self, method: str) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def start(self) -> None:
        usual, self._timeout = self._timeout, min(self._timeout, CONNECT_TIMEOUT_SECONDS)
        try:
            self._handshake()
        finally:
            self._timeout = usual

    def _handshake(self) -> None:
        result = self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "xharness", "version": _version()},
        })
        capabilities = result.get("capabilities")
        self.capabilities = capabilities if isinstance(capabilities, dict) else {}
        self._negotiated(str(result.get("protocolVersion") or PROTOCOL_VERSION))
        self._notify("notifications/initialized")

    def _negotiated(self, version: str) -> None:
        """Called with the protocol version the server chose."""

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        with self._id_lock:
            self._next_id += 1
            request_id = self._next_id
        message = self._exchange({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        if "error" in message:
            error = message["error"]
            raise McpError(f"{self.name}: {error.get('message', error) if isinstance(error, dict) else error}")
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        params: dict[str, Any] = {}
        for _ in range(MAX_PAGES):
            result = self._request("tools/list", params)
            page = result.get("tools", [])
            if not isinstance(page, list):
                raise McpError(f"{self.name}: tools/list returned no tool array")
            tools += [tool for tool in page if isinstance(tool, dict) and tool.get("name")]
            if not result.get("nextCursor"):
                break
            params = {"cursor": result["nextCursor"]}
        return tools

    def call(self, tool_name: str, arguments: dict[str, Any]) -> ToolResult:
        result = self._request("tools/call", {"name": tool_name, "arguments": arguments})
        parts = [_content_text(item) for item in result.get("content") or [] if isinstance(item, dict)]
        if not parts and result.get("structuredContent") is not None:
            parts = [json.dumps(result["structuredContent"], ensure_ascii=False)]
        return ToolResult(_clip("\n".join(parts) or "(no content)"), is_error=bool(result.get("isError")))

    def resources(self, method: str, params: dict[str, Any]) -> str:
        result = self._request(method, params)
        if method == "resources/read":
            return _clip("\n\n".join(_resource_text(item) for item in result.get("contents") or [] if isinstance(item, dict))
                         or "(empty resource)")
        return _clip(json.dumps(result, ensure_ascii=False, indent=1))


def _clip(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + "\n[truncated]"


def _resource_text(item: dict[str, Any]) -> str:
    if "text" in item:
        return f"[{item.get('uri')}]\n{item['text']}"
    return f"[{item.get('uri')}: binary {item.get('mimeType') or 'data'}, not shown]"


def _content_text(item: dict[str, Any]) -> str:
    kind = item.get("type")
    if kind == "text":
        return str(item.get("text", ""))
    if kind in ("image", "audio"):
        # Base64 is unreadable to the model and would fill its context.
        return f"[{kind} {item.get('mimeType') or ''}, {len(str(item.get('data') or '')) * 3 // 4} bytes, not shown]"
    if kind == "resource" and isinstance(item.get("resource"), dict):
        return _resource_text(item["resource"])
    return json.dumps(item, ensure_ascii=False)


def _reply_to_server(message: dict[str, Any]) -> dict[str, Any] | None:
    """The answer to a request the server sends us: alive to a ping, nothing else is offered."""
    if "method" not in message or "id" not in message:
        return None
    if message["method"] == "ping":
        return {"jsonrpc": "2.0", "id": message["id"], "result": {}}
    return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "not supported by this client"}}


class McpClient(McpConnection):
    """A server run as a child process, one JSON message per line."""

    def __init__(
        self,
        name: str,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        super().__init__(name, timeout)
        self._argv = [command] + list(args or [])
        self._env = {**os.environ, **(env or {})}
        self._cwd = cwd
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()

    def start(self) -> None:
        # The command comes from the operator's own config file or command line, same trust
        # level as the model endpoint; the web page cannot set one.
        self._proc = subprocess.Popen(  # nosec B603
            self._argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self._env,
            cwd=self._cwd,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        threading.Thread(target=self._read_loop, daemon=True).start()
        self._handshake()       # with the full timeout: npx and uvx download the server on first use

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise McpError(f"{self.name}: server not running")
        try:
            proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (ValueError, OSError) as error:
            raise McpError(f"{self.name}: server pipe closed: {error}") from error

    def _notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def _exchange(self, message: dict[str, Any]) -> dict[str, Any]:
        with self._lock:        # one pipe: answers are matched to the request that is waiting
            self._send(message)
            while True:
                try:
                    line = self._lines.get(timeout=self._timeout)
                except queue.Empty:
                    raise McpError(f"{self.name}: timed out waiting for {message['method']}") from None
                if line is None:
                    self._lines.put(None)
                    raise McpError(f"{self.name}: server exited during {message['method']}")
                try:
                    answer = json.loads(line)
                except json.JSONDecodeError:
                    continue  # not JSON-RPC (a stray log line); keep waiting
                if not isinstance(answer, dict):
                    continue
                reply = _reply_to_server(answer)
                if reply:
                    self._send(reply)
                elif answer.get("id") == message["id"]:
                    return answer


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the Authorization header to whatever host it names."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def http_opener(context: ssl.SSLContext | None) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=context))


class HttpMcpClient(McpConnection):
    """A remote server over Streamable HTTP: each message is a POST, answered as JSON or as an event stream."""

    def __init__(
        self,
        name: str,
        url: str,
        headers: dict[str, str] | None = None,
        bearer: Callable[[str | None], str] | None = None,
        context: ssl.SSLContext | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        """`bearer` returns the access token; given the token that was just refused, a newer one."""
        super().__init__(name, timeout)
        self._url = url
        self._headers = dict(headers or {})
        self._bearer = bearer
        self._opener = http_opener(context)
        self._session: str | None = None
        self._version: str | None = None
        self._start_lock = threading.Lock()

    def _negotiated(self, version: str) -> None:
        self._version = version

    def _open(self, method: str, body: dict[str, Any] | None, refused: str | None = None) -> http.client.HTTPResponse:
        headers = {**self._headers, "Accept": "application/json, text/event-stream"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        if self._version:
            headers["MCP-Protocol-Version"] = self._version
        token = self._bearer(refused) if self._bearer else None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self._url, data=data, headers=headers, method=method)
        try:
            return self._opener.open(request, timeout=self._timeout)  # nosec B310 - http(s) checked by clean_server_url
        except urllib.error.HTTPError as error:
            with error:
                detail = error.read(2000).decode("utf-8", "replace").strip()
            if error.code == 401 and token and refused is None:
                return self._open(method, body, refused=token)
            if error.code == 401:
                raise McpAuthRequired(f"{self.name}: the server asks for a sign-in (HTTP 401)",
                                      error.headers.get("WWW-Authenticate") or "") from None
            if error.code == 404 and self._session:
                raise _SessionExpired(f"{self.name}: session expired") from None
            if 300 <= error.code < 400:
                raise McpError(f"{self.name}: the server redirects to {error.headers.get('Location')}; "
                               "set that address as its url") from None
            raise McpError(f"{self.name}: HTTP {error.code} {detail[:300]}".rstrip()) from None
        except (OSError, http.client.HTTPException) as error:
            raise McpError(f"{self.name}: cannot reach the server: {getattr(error, 'reason', None) or error}") from None

    def _notify(self, method: str) -> None:
        self._open("POST", {"jsonrpc": "2.0", "method": method}).close()

    def _exchange(self, message: dict[str, Any]) -> dict[str, Any]:
        session = self._session
        try:
            return self._post(message)
        except _SessionExpired:
            # The server restarted or dropped us: open a new session and send the message once more.
            with self._start_lock:
                if self._session == session:
                    self._session = self._version = None
                    self._handshake()
            return self._post(message)

    def _post(self, message: dict[str, Any]) -> dict[str, Any]:
        try:
            with self._open("POST", message) as response:
                if message["method"] == "initialize":
                    self._session = response.headers.get("Mcp-Session-Id")
                if "text/event-stream" in (response.headers.get("Content-Type") or "").lower():
                    return self._from_stream(response, message["id"])
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except (OSError, http.client.HTTPException) as error:
            raise McpError(f"{self.name}: connection lost during {message['method']}: {error}") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise McpError(f"{self.name}: answer is larger than {MAX_RESPONSE_BYTES:,} bytes")
        try:
            answer = json.loads(raw)
        except ValueError:
            raise McpError(f"{self.name}: the address does not answer as an MCP server") from None
        if not isinstance(answer, dict) or answer.get("id") not in (message["id"], None):
            raise McpError(f"{self.name}: unexpected answer to {message['method']}")
        return answer

    def _from_stream(self, response: http.client.HTTPResponse, request_id: int) -> dict[str, Any]:
        deadline, size, data = time.monotonic() + max(self._timeout, MAX_CALL_SECONDS), 0, []
        while True:
            line = response.readline(MAX_RESPONSE_BYTES)
            size += len(line)
            if size > MAX_RESPONSE_BYTES or time.monotonic() > deadline:
                raise McpError(f"{self.name}: answer is too large or takes too long")
            if line.startswith(b"data:"):
                data.append(line[5:].strip())
                continue
            if line.strip():
                continue
            if data:        # a blank line, or the end of the stream, completes the event
                try:
                    answer = json.loads(b"\n".join(data))
                except ValueError:
                    answer = None
                data = []
                if isinstance(answer, dict):
                    reply = _reply_to_server(answer)
                    if reply:
                        self._open("POST", reply).close()
                    elif answer.get("id") == request_id:
                        return answer
            if not line:
                raise McpError(f"{self.name}: the server ended the stream without an answer")

    def close(self) -> None:
        if not self._session:
            return
        self._timeout = 3
        try:
            self._open("DELETE", None).close()
        except McpError:
            pass    # the server may not support ending a session; it expires there
        self._session = None


def _version() -> str:
    from . import __version__

    return __version__


def connection(name: str, spec: dict[str, Any]) -> McpConnection:
    """The client for one configured server: `command` for a child process, `url` for a remote one."""
    timeout = float(spec.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    if spec.get("url"):
        bearer = spec.get("bearer")
        if bearer is None and spec.get("token_env"):
            token = resolve_key(None, str(spec["token_env"]))
            if not token:
                raise McpError(f"{name}: token_env {spec['token_env']} is not set")
            bearer = lambda _refused: token  # noqa: E731 - one fixed token, nothing to refresh
        return HttpMcpClient(name, str(spec["url"]), headers={str(k): str(v) for k, v in (spec.get("headers") or {}).items()},
                             bearer=bearer, context=peer_context(spec.get("ca_file"), spec.get("ca_pem")), timeout=timeout)
    if not spec.get("command"):
        raise McpError(f"{name}: needs a command or a url")
    return McpClient(name, str(spec["command"]), args=[str(a) for a in spec.get("args", [])],
                     env={str(k): str(v) for k, v in (spec.get("env") or {}).items()}, cwd=spec.get("cwd"), timeout=timeout)


def tool_name(server: str, remote: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp__{server}__{remote}")
    if len(safe) <= MAX_TOOL_NAME:
        return safe
    return f"{safe[:MAX_TOOL_NAME - 9]}_{hashlib.sha256(remote.encode()).hexdigest()[:8]}"


def _bridge_tool(client: McpConnection, spec: dict[str, Any]) -> Tool:
    remote_name = str(spec["name"])
    annotations = spec.get("annotations") or {}
    # Unknown side effects are side effects: only an explicit readOnlyHint
    # exempts an MCP tool from the approval policy.
    mutating = not bool(annotations.get("readOnlyHint"))

    def execute(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if mutating and not ctx.approve(f"mcp {client.name}.{remote_name}: {json.dumps(args, ensure_ascii=False)[:200]}"):
            return ToolResult("denied by approval policy", is_error=True)
        try:
            return client.call(remote_name, args)
        except McpError as error:
            return ToolResult(str(error), is_error=True)

    return Tool(
        name=tool_name(client.name, remote_name),
        description=f"[MCP {client.name}] {spec.get('description', remote_name)}",
        mutating=mutating,
        parameters=spec.get("inputSchema") or {"type": "object", "properties": {}},
        execute=execute,
    )


RESOURCE_TOOLS = ("list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource")


def is_mcp_tool(name: str) -> bool:
    return name.startswith("mcp__") or name in RESOURCE_TOOLS


def _resource_tools(clients: dict[str, McpConnection]) -> list[Tool]:
    """Three tools shared by every server that has resources; the model names the server."""
    names = ", ".join(sorted(clients))

    def run(method: str, *fields: str) -> Callable[[dict[str, Any], ToolContext], ToolResult]:
        def execute(args: dict[str, Any], _ctx: ToolContext) -> ToolResult:
            client = clients.get(str(args.get("server") or ""))
            if client is None:
                return ToolResult(f"server must be one of: {names}", is_error=True)
            params = {field: str(args[field]) for field in fields if args.get(field)}
            if "uri" in fields and not params:
                return ToolResult("uri is required", is_error=True)
            try:
                return ToolResult(client.resources(method, params))
            except McpError as error:
                return ToolResult(str(error), is_error=True)
        return execute

    server = {"type": "string", "description": f"one of: {names}"}
    page = {"type": "object", "properties": {"server": server, "cursor": {
        "type": "string", "description": "nextCursor of the previous page"}}, "required": ["server"]}
    return [
        Tool(name="list_mcp_resources", description="List the resources (documents, records) an MCP server offers.",
             parameters=page, execute=run("resources/list", "cursor")),
        Tool(name="list_mcp_resource_templates", description="List the parameterized resource addresses of an MCP server.",
             parameters=page, execute=run("resources/templates/list", "cursor")),
        Tool(name="read_mcp_resource", description="Read one MCP resource by its URI, from a list or a filled-in template.",
             parameters={"type": "object", "properties": {"server": server, "uri": {"type": "string"}},
                         "required": ["server", "uri"]}, execute=run("resources/read", "uri")),
    ]


def _connect(name: str, spec: dict[str, Any]) -> tuple[McpConnection, list[dict[str, Any]]]:
    client = connection(name, spec)
    try:
        client.start()
        return client, client.list_tools() if "tools" in client.capabilities or not client.capabilities else []
    except BaseException:
        client.close()
        raise


def probe(name: str, spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Connect once and list what the server offers, for the management page and the CLI."""
    client, tools = _connect(name, spec)
    client.close()
    return tools


def mcp_plugin(servers: dict[str, dict[str, Any]]) -> Plugin:
    def _apply(ctx: Context, _config: Any) -> None:
        wanted = {name: spec for name, spec in servers.items() if not spec.get("disabled")}
        if not wanted:
            return
        with ThreadPoolExecutor(max_workers=min(8, len(wanted)), thread_name_prefix="mcp") as pool:
            pending = {name: pool.submit(_connect, name, spec) for name, spec in wanted.items()}
        with_resources: dict[str, McpConnection] = {}
        for name, future in pending.items():
            try:
                client, specs = future.result()
            except (McpError, OSError, ValueError) as error:
                print(f"[xharness] mcp server {name!r} skipped: {error}", file=sys.stderr)
                ctx.emit("mcp/failed", {"server": name, "error": str(error)})
                continue
            ctx.on_dispose(client.close)
            registry = ctx.get("tools")
            tools = {tool.name: tool for tool in (_bridge_tool(client, spec) for spec in specs) if registry.get(tool.name) is None}
            register_tools(ctx, list(tools.values()))
            if "resources" in client.capabilities:
                with_resources[name] = client
            ctx.emit("mcp/connected", {"server": name, "tools": len(tools)})
        if with_resources:
            register_tools(ctx, _resource_tools(with_resources))

    return Plugin("mcp", _apply)
