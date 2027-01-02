"""`xharness mcp`: manage the MCP servers of this machine from the command line.

The one place a server that runs as a command can be added without editing xharness.toml.
"""

from __future__ import annotations

import argparse
import getpass
import http.server
import sys
import time
import urllib.parse
import webbrowser

from .mcp import McpError
from .mcpstore import SOURCES, McpStore, McpStoreError, add_remote, found_files, needs_sign_in, parse_settings, read_file
from .redact import scrub

#: How often the wait for the browser looks at the clock.
POLL_SECONDS = 5


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xharness mcp", description="manage MCP servers (stored in $XHARNESS_HOME/mcp.json)")
    parser.add_argument("--config", help="config file, for the servers it defines")
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("list", help="every server and its state")
    add = verbs.add_parser("add", help="add a server: NAME URL, or NAME -- COMMAND ARGS")
    add.add_argument("name")
    add.add_argument("--key", action="store_true", help="ask for an access key (never given on the command line)")
    add.add_argument("--env", action="append", default=[], metavar="NAME", help="ask for the value of an environment variable of the command")
    add.add_argument("--cwd", default="", help="directory the command runs in")
    add.add_argument("target", nargs="+", help="https://... or a command with its arguments")
    for verb, text in (("remove", "forget a server and every sign-in to it"), ("enable", "offer it to new conversations"),
                       ("disable", "keep it but do not offer it"), ("test", "connect and list its tools"),
                       ("login", "sign in with the browser"), ("logout", "forget the sign-in")):
        verbs.add_parser(verb, help=text).add_argument("name")
    take = verbs.add_parser("import", help="take over servers set up in another program")
    take.add_argument("source", help=f"{', '.join(SOURCES)}, or a file")
    take.add_argument("names", nargs="*", help="which ones (default: show them and change nothing)")
    return parser


def _login(store: McpStore, name: str) -> None:
    answer: dict[str, str] = {}

    class Callback(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            url = urllib.parse.urlsplit(self.path)
            found = url.path == "/mcp/callback"
            if found:
                answer.update(urllib.parse.parse_qsl(url.query))
            body = ("登入完成，可以關閉這個分頁，回到終端機。" if found else "not found").encode("utf-8")
            self.send_response(200 if found else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            """The address carries the sign-in code."""

    with http.server.HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = POLL_SECONDS
        url, state, flow = store.begin(name, None, f"http://127.0.0.1:{server.server_port}/mcp/callback")
        print(f"請在瀏覽器完成登入：\n{url}")
        webbrowser.open(url)
        while not answer and time.time() < flow["until"]:
            server.handle_request()
    if not answer:
        raise McpStoreError("沒有等到登入結果，請再試一次。")
    if answer.get("state") != state:
        raise McpStoreError("登入回覆對不上這一次的要求，為了安全停止登入。")
    if not answer.get("code"):
        raise McpStoreError(f"登入沒有完成：{answer.get('error_description') or answer.get('error') or '沒有收到代碼'}")
    store.finish(flow, answer["code"], answer.get("iss", ""))


def _add(store: McpStore, args: argparse.Namespace, who: str) -> str:
    first = args.target[0]
    if not first.startswith(("http://", "https://")):
        env = {name: getpass.getpass(f"{name}：") for name in args.env}
        store.add_command(args.name, first, args.target[1:], env, args.cwd, who)
        return f"已加入{args.name}。用 xharness mcp test {args.name} 試連。"
    if len(args.target) > 1:
        raise McpStoreError("網址後面不需要其他參數。")
    token = getpass.getpass("金鑰：") if args.key else None
    auth = "token" if token else "oauth" if needs_sign_in(first) else "none"
    store.save(args.name, {"url": first, "auth": auth}, who, create=True, token=token)
    return f"已加入{args.name}。" + (f"這台要登入：xharness mcp login {args.name}" if auth == "oauth" else "")


def _import(store: McpStore, args: argparse.Namespace, who: str) -> None:
    if args.source in SOURCES:
        rows = read_file(args.source)
    else:
        try:
            with open(args.source, encoding="utf-8") as handle:
                rows = parse_settings(handle.read())
        except OSError as error:
            here = "、".join(row["source"] for row in found_files()) or "沒有"
            raise McpStoreError(f"讀不到{args.source}：{error.strerror}。這台機器上找得到的：{here}") from None
    for row in rows:
        what = row.get("url") or " ".join([row.get("command", ""), *row.get("args", [])[:1]]).strip()
        if row.get("problem"):
            print(f"  {row['name']:24} 不能匯入：{row['problem']}")
        elif row["name"] not in args.names:
            print(f"  {row['name']:24} {what}")
        elif row.get("url"):
            add_remote(store, row, who)
            print(f"  {row['name']:24} 已匯入")
        else:
            store.add_command(row["name"], row["command"], row["args"], row["env"], row["cwd"], who)
            print(f"  {row['name']:24} 已匯入")
    if not args.names:
        print(f"要匯入哪幾個，把代號接在後面：xharness mcp import {args.source} 代號 代號")


def main(argv: list[str]) -> int:
    from .config import load_config

    args = _parser().parse_args(argv)
    try:
        configured = load_config(args.config).mcp_servers
    except RuntimeError:        # no model set up yet: MCP servers can still be managed
        configured = {}
    except Exception as error:  # noqa: BLE001 - config errors are user-facing
        print(f"xharness: {error}", file=sys.stderr)
        return 1
    store, who = McpStore(configured), "cli"
    try:
        if args.verb == "list":
            rows = store.list(None)
            for row in rows:
                state = "停用" if not row["enabled"] else "需要登入" if row["signed_in"] is False else "啟用"
                print(f"{row['name']:24} {state:6} {row['where']}" + ("（設定檔）" if row["source"] == "config" else ""))
            if not rows:
                print("還沒有MCP伺服器。加入：xharness mcp add 代號 https://…")
        elif args.verb == "add":
            print(_add(store, args, who))
        elif args.verb == "import":
            _import(store, args, who)
        elif args.verb == "remove":
            store.delete(args.name)
        elif args.verb in ("enable", "disable"):
            store.set_enabled(args.name, args.verb == "enable")
        elif args.verb == "test":
            tools = store.test(args.name, None)
            print(f"連線正常，{len(tools)}個工具：{'、'.join(str(t['name']) for t in tools)}")
        elif args.verb == "login":
            _login(store, args.name)
            print("登入完成。")
        else:
            store.sign_out(args.name, None)
    except (McpStoreError, McpError, ValueError, OSError) as error:
        print(f"xharness: {scrub(str(error))}", file=sys.stderr)
        return 1
    return 0
