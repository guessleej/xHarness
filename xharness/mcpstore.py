"""MCP servers added on the web page or with `xharness mcp`, and who is signed in to them.

They live in mcp.json under the harness home (0600), next to the [mcp.servers] of xharness.toml
and never mixed with them. Header values, environment values, client secrets and sign-in tokens
are sealed with AES-256-GCM before they touch the disk; each is tied to its server (and person),
so one copied to another entry does not open.

A server that signs in with OAuth is signed in to per person: what an agent does there is done as
the person it works for, and somebody who has not signed in does not get its tools. A server with
a fixed key is the same for everyone.

The page can only add remote servers. A command is code to run on this machine, so it comes from
xharness.toml or the command line, where whoever writes it could run it anyway.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import tomllib
import urllib.parse
from typing import Any

from . import channels, mcp, mcp_oauth
from .llm import hosting_of, peer_context
from .modelstore import ModelError, check_ca_pem
from .redact import scrub
from .session import harness_home

STORE_FILE = "mcp.json"
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
HEADER = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
#: Set by the transport itself; a fixed value would break it.
OWN_HEADERS = {"accept", "content-type", "content-length", "host", "mcp-session-id", "mcp-protocol-version", "connection"}
MAX_SERVERS = 50
MAX_VALUE = 8192
FLOW_SECONDS = 600
#: Renewed this long before it expires, so a call never starts with a token about to lapse.
RENEW_BEFORE_SECONDS = 60
_store_lock = threading.RLock()
_renew_locks: dict[tuple[str, str], threading.Lock] = {}


class McpStoreError(ValueError):
    """A problem the person can fix, in words the page can show as is."""


class SignInNeeded(mcp.McpError):
    pass


def store_path() -> str:
    return os.environ.get("XHARNESS_MCP_FILE") or os.path.join(harness_home(), STORE_FILE)


def _seal(text: str, *owner: str) -> str:
    return channels.encrypt(text, aad="\0".join(("xharness-mcp", *owner)).encode())


def _unseal(value: str, *owner: str) -> str:
    try:
        return channels.decrypt(value, aad="\0".join(("xharness-mcp", *owner)).encode())
    except channels.ChannelError as error:
        raise mcp.McpError("金鑰解不開：加密金鑰檔換過或被改過，請到「外部工具」頁重新輸入或重新登入。") from error


def clean_server_url(value: Any) -> str:
    url = str(value or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise McpStoreError("網址要以https:// 開頭，例如https://mcp.example.com/mcp。")
    if parts.username or parts.password or parts.fragment:
        raise McpStoreError("網址裡不能放帳號密碼；金鑰請填在「金鑰」欄位。")
    if parts.query:
        raise McpStoreError("網址不能帶 ? 之後的參數：金鑰放在網址會被記錄檔留下，請填在「金鑰」或「標頭」欄位。")
    if parts.scheme == "http" and hosting_of(url) != "self-hosted":
        raise McpStoreError("外部的伺服器一定要用https://，否則金鑰和內容會被看到。")
    return url


def _secret_value(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_VALUE or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise McpStoreError(f"{label}太長，或裡面有換行。")
    return text


def _headers(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise McpStoreError("標頭格式不正確。")
    clean = {}
    for name, text in value.items():
        name = str(name).strip()
        if not HEADER.match(name) or name.lower() in OWN_HEADERS:
            raise McpStoreError(f"標頭名稱不能用：{name[:64]}")
        clean[name] = _secret_value(text, f"標頭{name}的內容")
        if not clean[name].isascii():
            raise McpStoreError(f"標頭{name}的內容只能是英文、數字與符號。")
    return clean


class McpStore:
    def __init__(self, configured: dict[str, dict[str, Any]] | None = None, path: str | None = None) -> None:
        #: [mcp.servers] of xharness.toml: shown, signed in to, never changed here.
        self.configured = configured or {}
        self.path = path or store_path()

    # ----- file ---------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            data = {}
        except (OSError, json.JSONDecodeError) as error:
            raise McpStoreError(f"外部工具設定檔{self.path}讀不出來，請檢查檔案或從備份還原。") from error
        for part in ("servers", "clients", "tokens"):
            data.setdefault(part, {})
        return data

    def _save(self, data: dict[str, Any]) -> None:
        channels._write_private(self.path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))

    def _row(self, name: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        row = self.configured.get(name) or (data or self._load())["servers"].get(name)
        if row is None:
            raise McpStoreError(f"沒有這台伺服器：{name}")
        return row

    # ----- reading ------------------------------------------------------------------

    def list(self, user: str | None) -> list[dict[str, Any]]:
        """Every server as this person may see it: no secret, and only their own sign-in."""
        data = self._load()
        rows = [(name, row, "config") for name, row in self.configured.items()]
        rows += [(name, row, "page") for name, row in data["servers"].items() if name not in self.configured]
        return [self._public(name, row, source, data, user) for name, row, source in rows]

    def _public(self, name: str, row: dict[str, Any], source: str, data: dict[str, Any], user: str | None) -> dict[str, Any]:
        oauth = auth_of(row) == "oauth"
        token = data["tokens"].get(name, {}).get(user or "")
        return {
            "name": name, "label": row.get("label") or name, "source": source,
            "transport": "http" if row.get("url") else "stdio",
            # A command line can carry a key in its arguments; only the program is shown.
            "where": row.get("url") or os.path.basename(str(row.get("command") or "")),
            "external": bool(row.get("url")) and hosting_of(row["url"]) != "self-hosted",
            "auth": auth_of(row), "enabled": not row.get("disabled"),
            "headers": sorted(row.get("headers") or {}), "env": sorted(row.get("env") or {}),
            "key_set": bool(row.get("token") or row.get("token_env")), "client_id": row.get("client_id") or "",
            "ca_pem": row.get("ca_pem") or "", "timeout_seconds": row.get("timeout_seconds"),
            "signed_in": bool(token) if oauth else None, "signed_in_at": token.get("at") if oauth and token else None,
            "people": len(data["tokens"].get(name, {})) if oauth else None,
            "last_test": row.get("last_test"), "created_by": row.get("created_by") or "",
        }

    def spec(self, name: str, user: str | None) -> dict[str, Any]:
        """What mcp.connection() needs to reach one server as this person, secrets opened."""
        data = self._load()
        row = self._row(name, data)
        spec = {k: row[k] for k in ("url", "command", "args", "cwd", "timeout_seconds", "ca_pem", "ca_file", "token_env", "disabled")
                if row.get(k) not in (None, "")}
        sealed = name not in self.configured
        for part in ("headers", "env"):
            spec[part] = {k: _unseal(v, name, part, k) if sealed else str(v) for k, v in (row.get(part) or {}).items()}
        if auth_of(row) == "oauth":
            spec["bearer"] = lambda refused=None: self.access_token(name, user, refused)
        elif row.get("token"):
            token = _unseal(row["token"], name, "token")
            spec["bearer"] = lambda _refused=None: token
        return spec

    def usable(self, user: str | None) -> dict[str, dict[str, Any]]:
        """Servers to connect for this person's conversations."""
        found = {}
        for row in self.list(user):
            if row["enabled"] and row["signed_in"] is not False:
                try:
                    found[row["name"]] = self.spec(row["name"], user)
                except mcp.McpError as error:
                    print(f"[xharness] mcp server {row['name']!r} skipped: {error}", file=sys.stderr)
        return found

    # ----- writing ------------------------------------------------------------------

    def save(self, name: str, fields: dict[str, Any], who: str, *, create: bool, token: str | None = None,
             headers: dict[str, Any] | None = None) -> None:
        """Add or change a remote server. token/headers None keep what is stored."""
        name = self._new_name(name) if create else name
        url = clean_server_url(fields.get("url"))
        auth = str(fields.get("auth") or "none")
        if auth not in ("none", "token", "oauth"):
            raise McpStoreError("登入方式只能是不用登入、金鑰或各自登入。")
        try:
            timeout = int(fields.get("timeout_seconds") or mcp.DEFAULT_TIMEOUT_SECONDS)
            ca_pem = check_ca_pem(fields.get("ca_pem"))
        except ModelError as error:
            raise McpStoreError(str(error)) from None
        except (TypeError, ValueError):
            raise McpStoreError("等待秒數要填數字。") from None
        if not 5 <= timeout <= 600:
            raise McpStoreError("等待秒數要在5到600之間。")
        plain = None if token is None else _secret_value(token, "金鑰")
        if plain and (not plain.isascii() or " " in plain):
            raise McpStoreError("金鑰裡有空白或中文，請只貼金鑰本身。")
        clean = None if headers is None else _headers(headers)
        client_secret = fields.get("client_secret")
        with _store_lock:
            data = self._load()
            if create and len(data["servers"]) >= MAX_SERVERS:
                raise McpStoreError(f"最多加入{MAX_SERVERS}台伺服器。")
            old = {} if create else self._editable(name, data)
            moved = bool(old) and mcp_oauth._origin(old.get("url") or "") != mcp_oauth._origin(url)
            # A key goes only to the host it was given for.
            if moved and ((old.get("token") and plain is None and auth == "token") or (old.get("headers") and clean is None)):
                raise McpStoreError("網址換了主機，請重新輸入金鑰與標頭，舊的不會送到新主機。")
            row = {**old, "label": str(fields.get("label") or "").strip()[:60], "url": url, "auth": auth, "ca_pem": ca_pem,
                   "timeout_seconds": timeout, "client_id": str(fields.get("client_id") or "").strip()[:300], "updated": time.time()}
            if create:
                row.update({"created": time.time(), "created_by": who})
            if plain:
                row["token"] = _seal(plain, name, "token")
            if auth != "token" or plain == "":
                row.pop("token", None)
            if auth == "token" and not row.get("token"):
                raise McpStoreError("請填金鑰。")
            if clean is not None:
                # An empty value keeps the one stored under that name: the page never receives values to send back.
                kept = {} if moved else old.get("headers") or {}
                missing = [k for k, v in clean.items() if not v and k not in kept]
                if missing:
                    raise McpStoreError(f"標頭{missing[0]}沒有填內容。")
                row["headers"] = {k: _seal(v, name, "headers", k) if v else kept[k] for k, v in clean.items()}
            if client_secret is not None:
                secret = _secret_value(client_secret, "用戶端密碼")
                row["client_secret"] = _seal(secret, name, "client") if secret else ""
            if old and (old.get("url"), old.get("auth"), old.get("client_id")) != (url, auth, row["client_id"]):
                data["tokens"].pop(name, None)      # issued for another address or another application
                data["clients"].pop(name, None)
            if moved and client_secret is None:
                row.pop("client_secret", None)
            if old and old.get("url") != url:
                row.pop("last_test", None)
            data["servers"][name] = row
            self._save(data)

    def add_command(self, name: str, command: str, args: list[str], env: dict[str, str], cwd: str, who: str) -> None:
        """A server run on this machine; only the command line calls this (see the module text)."""
        name = self._new_name(name)
        with _store_lock:
            data = self._load()
            data["servers"][name] = {"command": command, "args": list(args), "cwd": cwd or None, "created": time.time(), "created_by": who,
                                     "env": {k: _seal(str(v), name, "env", k) for k, v in env.items()}}
            self._save(data)

    def _new_name(self, name: Any) -> str:
        name = str(name or "").strip().lower()
        if not NAME.match(name):
            raise McpStoreError("代號只能用小寫英文、數字、- 與_，最多32字，例如notion。")
        if name in self.configured:
            raise McpStoreError(f"代號{name}已經用在設定檔xharness.toml，請換一個。")
        if name in self._load()["servers"]:
            raise McpStoreError(f"代號{name}已經有了，請換一個。")
        return name

    def _editable(self, name: str, data: dict[str, Any]) -> dict[str, Any]:
        if name in self.configured:
            raise McpStoreError("這台伺服器寫在設定檔xharness.toml，請到設定檔修改。")
        row = self._row(name, data)
        if not row.get("url"):
            raise McpStoreError("這台伺服器是在本機執行的指令，只能用xharness mcp指令修改。")
        return row

    def set_enabled(self, name: str, enabled: bool) -> None:
        with _store_lock:
            data = self._load()
            if name in self.configured:
                raise McpStoreError("這台伺服器寫在設定檔xharness.toml，請到設定檔修改。")
            self._row(name, data)["disabled"] = not enabled
            self._save(data)

    def delete(self, name: str) -> None:
        with _store_lock:
            data = self._load()
            if name in self.configured:
                raise McpStoreError("這台伺服器寫在設定檔xharness.toml，請到設定檔修改。")
            self._row(name, data)
            for part in ("servers", "clients", "tokens"):
                data[part].pop(name, None)
            self._save(data)

    def record_test(self, name: str, ok: bool, note: str, tools: int) -> None:
        with _store_lock:
            data = self._load()
            row = data["servers"].get(name)
            if row is not None:
                row["last_test"] = {"ok": ok, "note": note[:300], "tools": tools, "at": time.time()}
                self._save(data)

    def test(self, name: str, user: str | None) -> list[dict[str, Any]]:
        """Connect as this person and list the tools; remembers how it went."""
        try:
            tools = mcp.probe(name, self.spec(name, user))
        except (mcp.McpError, OSError, ValueError) as error:
            self.record_test(name, False, scrub(error), 0)
            raise
        self.record_test(name, True, "", len(tools))
        return tools

    # ----- sign-in ------------------------------------------------------------------

    def begin(self, name: str, user: str | None, redirect_uri: str) -> tuple[str, str, dict[str, Any]]:
        """Start one person's sign-in: (address to open, state, what finish() needs)."""
        row = self._row(name)
        if auth_of(row) != "oauth":
            raise McpStoreError("這台伺服器不需要登入。")
        meta = mcp_oauth.discover(row["url"], _trust(row))
        client = self._client(name, row, meta, redirect_uri)
        url, state, verifier = mcp_oauth.begin(meta, client, redirect_uri)
        return url, state, {"name": name, "user": user or "", "url": row["url"], "meta": meta, "client": client,
                            "verifier": verifier, "redirect_uri": redirect_uri, "until": time.time() + FLOW_SECONDS}

    def _client(self, name: str, row: dict[str, Any], meta: dict[str, Any], redirect_uri: str) -> dict[str, str]:
        if row.get("client_id"):
            secret = row.get("client_secret") or ""
            if secret and name not in self.configured:
                secret = _unseal(secret, name, "client")
            return {"client_id": str(row["client_id"]), "client_secret": secret, "method": ""}
        key = f"{meta['issuer']} {redirect_uri}"
        known = self._load()["clients"].get(name, {}).get(key)
        if known:
            return json.loads(_unseal(known, name, "client", key))
        client = mcp_oauth.register(meta, redirect_uri, _trust(row))
        with _store_lock:
            data = self._load()
            data["clients"].setdefault(name, {})[key] = _seal(json.dumps(client), name, "client", key)
            self._save(data)
        return client

    def finish(self, flow: dict[str, Any], code: str, issuer: str = "") -> None:
        name, row = flow["name"], self._row(flow["name"])
        if flow["until"] < time.time():
            raise McpStoreError("登入等太久了，請再按一次「登入」。")
        if row.get("url") != flow["url"]:
            raise McpStoreError("登入途中這台伺服器的網址被改過，請再按一次「登入」。")
        # RFC 9207: the answer must come from the service the person was sent to.
        if (issuer or flow["meta"]["iss_in_answer"]) and issuer != flow["meta"]["issuer"]:
            raise McpStoreError("回覆不是來自原本的登入服務，為了安全停止登入。")
        tokens = mcp_oauth.exchange(code, flow["verifier"], flow["redirect_uri"], flow["meta"], flow["client"], _trust(row))
        self._keep(name, flow["user"], tokens, signed_in=True)

    def _keep(self, name: str, user: str, tokens: dict[str, Any] | None, *, signed_in: bool = False) -> None:
        with _store_lock:
            data = self._load()
            people = data["tokens"].setdefault(name, {})
            if tokens is None:
                people.pop(user, None)
            elif signed_in or user in people:       # a renewal does not bring back somebody who just signed out
                at = time.time() if signed_in else people[user].get("at")
                people[user] = {"at": at, "sealed": _seal(json.dumps(tokens), name, "person", user)}
            self._save(data)

    def sign_out(self, name: str, user: str | None) -> None:
        self._row(name)
        self._keep(name, user or "", None)

    def forget_person(self, user: str) -> None:
        """Drop a removed account's sign-ins everywhere."""
        with _store_lock:
            data = self._load()
            held = [people for people in data["tokens"].values() if user in people]
            for people in held:
                del people[user]
            if held:
                self._save(data)

    def _tokens(self, name: str, user: str) -> dict[str, Any]:
        row = self._load()["tokens"].get(name, {}).get(user)
        if row is None:
            raise SignInNeeded(f"{name}: not signed in; the person signs in on the 外部工具 page")
        return json.loads(_unseal(row["sealed"], name, "person", user))

    def access_token(self, name: str, user: str | None, refused: str | None = None) -> str:
        """This person's token, renewed when it is about to expire or was just refused."""
        user = user or ""
        with _store_lock:
            lock = _renew_locks.setdefault((name, user), threading.Lock())
        with lock:      # a refresh token may work only once, so two conversations must not both use it
            tokens = self._tokens(name, user)
            expires = tokens.get("expires_at")
            if tokens["access_token"] != refused and (expires is None or expires > time.time() + RENEW_BEFORE_SECONDS):
                return tokens["access_token"]
            try:
                tokens = mcp_oauth.refresh(tokens, _trust(self._row(name)))
            except mcp_oauth.GrantRefused:
                self._keep(name, user, None)
                raise SignInNeeded(f"{name}: the sign-in has expired; the person signs in again on the 外部工具 page") from None
            self._keep(name, user, tokens)
            return tokens["access_token"]


def usable_servers(configured: dict[str, dict[str, Any]], user: str | None) -> dict[str, dict[str, Any]]:
    """The servers of xharness.toml and of the page for one person; a damaged page file only costs its own."""
    try:
        return McpStore(configured).usable(user)
    except McpStoreError as error:
        print(f"[xharness] {error}", file=sys.stderr)
        return configured


def auth_of(row: dict[str, Any]) -> str:
    if row.get("auth"):
        return str(row["auth"])
    return "token" if row.get("token_env") else "none"


def _trust(row: dict[str, Any]) -> Any:
    return peer_context(row.get("ca_file"), row.get("ca_pem"))


# ----- taking over servers set up in another program ---------------------------------

SOURCES = {
    "claude-code": ("Claude Code", ("~/.claude.json",)),
    "claude-desktop": ("Claude桌面版", ("~/Library/Application Support/Claude/claude_desktop_config.json",
                                     "~/AppData/Roaming/Claude/claude_desktop_config.json", "~/.config/Claude/claude_desktop_config.json")),
    "codex": ("Codex", ("~/.codex/config.toml",)),
    "cursor": ("Cursor", ("~/.cursor/mcp.json",)),
}


def found_files() -> list[dict[str, str]]:
    """Settings of other programs on this machine."""
    rows = []
    for source, (label, places) in SOURCES.items():
        path = next((p for p in map(os.path.expanduser, places) if os.path.isfile(p)), None)
        if path:
            rows.append({"source": source, "label": label, "path": path})
    return rows


def read_file(source: str) -> list[dict[str, Any]]:
    row = next((row for row in found_files() if row["source"] == source), None)
    if row is None:
        raise McpStoreError("這台機器上沒有這個程式的設定檔。")
    with open(row["path"], encoding="utf-8") as handle:
        return parse_settings(handle.read())


def parse_settings(text: str) -> list[dict[str, Any]]:
    """The MCP servers in a settings file of another program, pasted or read.

    Each row: name, url or command/args/env/cwd, headers, and `problem` when it cannot be taken over.
    JSON with mcpServers (Claude Code, Claude Desktop, Cursor), servers (VS Code), or Codex's TOML.
    """
    try:
        document = json.loads(text)
    except ValueError:
        try:
            document = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            raise McpStoreError("讀不懂這份設定：請貼上完整的JSON，或Codex的config.toml內容。") from None
    if not isinstance(document, dict):
        raise McpStoreError("這份設定裡沒有MCP伺服器。")
    tables = [document.get(key) for key in ("mcpServers", "mcp_servers", "servers")]
    projects = document.get("projects")
    tables += [p.get("mcpServers") for p in projects.values() if isinstance(p, dict)] if isinstance(projects, dict) else []
    rows: dict[str, dict[str, Any]] = {}
    for table in tables:
        for name, entry in table.items() if isinstance(table, dict) else ():
            row = _imported(str(name), entry)
            rows.setdefault(row["name"], row)
    if not rows:
        raise McpStoreError("這份設定裡沒有MCP伺服器。")
    return list(rows.values())


def _imported(name: str, entry: Any) -> dict[str, Any]:
    clean = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")[:32] or "server"
    if not isinstance(entry, dict):
        return {"name": clean, "problem": "內容格式不正確"}
    strings = {key: {str(k): str(v) for k, v in entry[key].items()} for key in ("headers", "http_headers", "env")
               if isinstance(entry.get(key), dict)}
    if entry.get("url") or entry.get("serverUrl"):
        row = {"name": clean, "url": str(entry.get("url") or entry["serverUrl"]),
               "headers": {**strings.get("headers", {}), **strings.get("http_headers", {})}}
        if entry.get("type") == "sse":
            row["problem"] = "使用舊的SSE連線方式，請向對方要新的網址（通常以/mcp結尾）"
        elif any("${" in value or "$env:" in value for value in row["headers"].values()):
            row["problem"] = "標頭引用了環境變數，請手動加入並填上實際的金鑰"
        else:
            try:
                clean_server_url(row["url"])
                _headers(row["headers"])
            except McpStoreError as error:
                row["problem"] = str(error)
        return row
    if isinstance(entry.get("command"), str):
        args = entry.get("args") or []
        return {"name": clean, "command": entry["command"], "args": [str(a) for a in args] if isinstance(args, list) else [],
                "env": strings.get("env", {}), "cwd": str(entry.get("cwd") or "")}
    return {"name": clean, "problem": "沒有網址也沒有指令"}


def add_remote(store: McpStore, row: dict[str, Any], who: str) -> str:
    """Add one imported remote server; an Authorization header becomes the sealed key."""
    headers = dict(row.get("headers") or {})
    carried = next((name for name in headers if name.lower() == "authorization"), None)
    token = None
    if carried and headers[carried].lower().startswith("bearer "):
        token = headers.pop(carried)[7:].strip()
    fields = {"url": row["url"], "auth": "token" if token else "none"}
    store.save(row["name"], fields, who, create=True, token=token, headers=headers)
    return row["name"]


def needs_sign_in(url: str, ca_pem: str = "") -> bool:
    """Whether a server with no key set answers by asking for a sign-in."""
    client = mcp.HttpMcpClient("check", url, context=peer_context(None, ca_pem), timeout=mcp.CONNECT_TIMEOUT_SECONDS)
    try:
        client.start()
    except mcp.McpAuthRequired:
        return True
    client.close()
    return False
