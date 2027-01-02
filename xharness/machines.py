"""Other machines a conversation may work on, over SSH.

An administrator opens a machine on the web page (machines.json under the harness home) or in
xharness.toml ([[machines]]): where it is, the directory work starts in, whether commands may be
run there and who may use it. A person adds it to a conversation like a folder.

The system's own ssh does the connecting, with the service account's keys and ~/.ssh/config. No
password or key is ever asked for or kept here. A machine's host key has to be confirmed by a
person once; a key that later changes stops the connection. Nothing is forwarded to the far side.

Files are kept to the opened directory. Commands are not: on a machine that allows them they can
do what the remote account can do, so give that account no more than the work needs. Commands go
through the approval policy like local ones and name the machine.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess  # nosec B404 - ssh, ssh-keyscan and ssh-keygen with fixed options
from dataclasses import asdict, dataclass
from typing import Any

from .context import Context, Plugin
from .folders import Added, FolderError, OpenedStore, name_and_people
from .proc import Finished, run_watched
from .session import harness_home
from .tools import Tool, ToolContext, ToolResult, register_tools

HOST = re.compile(r"^(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}@)?[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$")
CONNECT_SECONDS = 10
FILE_SECONDS = 60
DEFAULT_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS = 120, 1800
MAX_FILE_BYTES = 1_000_000
MAX_OUTPUT = 1_000_000
READ_LINES = 2000
SSH_FAILED = 255
#: Exit codes of the scripts below, clear of the ones cat, cd and sh use.
OUTSIDE, MISSING, TOO_BIG, CHANGED, CUT_SHORT = 81, 82, 83, 84, 85
WHY = {OUTSIDE: "that path is outside the directory opened on this machine", MISSING: "no such file or directory",
       TOO_BIG: f"the file is larger than {MAX_FILE_BYTES} bytes; use remote_run to look at part of it",
       CHANGED: "the file changed on the machine in the meantime; read it again", CUT_SHORT: "the content did not arrive whole; nothing was written"}


@dataclass(frozen=True)
class Machine:
    name: str
    host: str
    port: int = 0
    dir: str = ""
    #: May commands be run and files changed; otherwise only looked at.
    run: bool = False
    users: tuple[str, ...] = ()
    source: str = "page"

    def allows(self, user: str | None) -> bool:
        return not self.users or user is None or user in self.users

    def usable(self) -> bool:
        return True

    def public(self) -> dict[str, Any]:
        return {**asdict(self), "users": list(self.users)}


class MachineStore(OpenedStore):
    file = "machines.json"
    noun = "機器"

    def make(self, form: dict[str, Any], source: str) -> Machine:
        name, people = name_and_people(form.get("name"), form.get("users"))
        host, folder = str(form.get("host") or "").strip(), str(form.get("dir") or "").strip()
        if not HOST.match(host):
            raise FolderError("主機請填位址，例如deploy@192.168.1.20，或~/.ssh/config裡的名稱。")
        if not folder.startswith("/") or any(ord(ch) < 32 for ch in folder):
            raise FolderError("資料夾要填那台機器上的完整路徑，例如/srv/app。")
        try:
            port = int(form.get("port") or 0)
        except (TypeError, ValueError):
            raise FolderError("連接埠要填數字。") from None
        if not 0 <= port <= 65535:
            raise FolderError("連接埠要在1到65535之間。")
        return Machine(name, host, port, folder, bool(form.get("run")), people, source)

    def restore(self, row: dict[str, Any]) -> Machine:
        return Machine(str(row["name"]), str(row["host"]), int(row.get("port") or 0), str(row["dir"]), bool(row.get("run")),
                       tuple(row.get("users") or ()))


# ----- connecting -------------------------------------------------------------------------


def known_hosts() -> str:
    return os.path.join(harness_home(), "known_hosts")


def _quoted(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ssh_argv(machine: Machine, script: str) -> list[str]:
    files = " ".join(_quoted(path) for path in (known_hosts(), os.path.expanduser("~/.ssh/known_hosts")))
    options = ["BatchMode=yes", "StrictHostKeyChecking=yes", f"UserKnownHostsFile={files}", "UpdateHostKeys=no", f"ConnectTimeout={CONNECT_SECONDS}",
               "ServerAliveInterval=15", "ServerAliveCountMax=3", "ForwardAgent=no", "ForwardX11=no", "ClearAllForwardings=yes",
               "PermitLocalCommand=no", "RequestTTY=no"]
    return ["ssh", *(part for option in options for part in ("-o", option)), *(["-p", str(machine.port)] if machine.port else []),
            "--", machine.host, f"sh -c {shlex.quote(script)}"]


def over_ssh(machine: Machine, script: str, *, data: bytes = b"", timeout: float = FILE_SECONDS, stopping: Any = None) -> Finished:
    try:
        return run_watched(ssh_argv(machine, script), data=data, timeout=timeout, stopping=stopping)
    except FileNotFoundError:
        raise FolderError("這台伺服器沒有安裝ssh指令。") from None


def explain(error: str) -> str:
    """ssh's own words for the common ways a connection fails, as something to act on."""
    for sign, words in (("IDENTIFICATION HAS CHANGED", "這台機器的主機金鑰跟確認過的不一樣。可能是重灌過，也可能有人冒充；查清楚後再到頁面重新確認主機金鑰。"),
                        ("Host key verification failed", "還沒有確認過這台機器的主機金鑰，請先按「確認主機金鑰」。"),
                        ("Permission denied", "對方不接受登入：把執行xHarness的帳號的SSH公鑰加進那台機器的authorized_keys。"),
                        ("Could not resolve", "找不到這個主機名稱。"), ("timed out", "連線逾時：機器沒開，或網路到不了。"),
                        ("refused", "對方沒有開SSH，或連接埠不對。"), ("No route to host", "網路到不了這台機器。")):
        if sign in error:
            return words
    return error.strip().splitlines()[-1][:300] if error.strip() else "連線中斷，沒有說明原因。"


def _tool(argv: list[str], data: str = "") -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, input=data, capture_output=True, text=True, errors="replace", timeout=CONNECT_SECONDS + 5)  # nosec B603
    except FileNotFoundError:
        raise FolderError(f"這台伺服器沒有安裝{argv[0]}指令。") from None
    except subprocess.TimeoutExpired:
        raise FolderError("等太久沒有回應：機器沒開，或網路到不了。") from None


def host_keys(machine: Machine) -> dict[str, Any]:
    """The keys the machine shows now: {lines, fingerprints, known, changed}."""
    resolved = dict(line.split(" ", 1) for line in _tool(["ssh", "-G", *(["-p", str(machine.port)] if machine.port else []), "--", machine.host])
                    .stdout.splitlines() if " " in line)
    host, port = resolved.get("hostname", machine.host), resolved.get("port", "22")
    if resolved.get("proxyjump", "none") != "none" or resolved.get("proxycommand", "none") != "none":
        raise FolderError("這台要經過跳板機，網頁讀不到它的主機金鑰。請用執行xHarness的帳號在伺服器上ssh連一次並確認。")
    lines = sorted(line for line in _tool(["ssh-keyscan", "-T", str(CONNECT_SECONDS), "-p", port, "--", host]).stdout.splitlines()
                   if line and not line.startswith("#"))
    if not lines:
        raise FolderError("讀不到主機金鑰：機器沒開、沒有開SSH，或網路到不了。")
    prints = [line.split() for line in _tool(["ssh-keygen", "-l", "-f", "-"], "\n".join(lines) + "\n").stdout.splitlines()]
    entry = host if port == "22" else f"[{host}]:{port}"
    held = {tuple(line.split()[1:3]) for path in (known_hosts(), os.path.expanduser("~/.ssh/known_hosts")) if os.path.isfile(path)
            for line in _tool(["ssh-keygen", "-F", entry, "-f", path]).stdout.splitlines() if line and not line.startswith("#")}
    shown = {tuple(line.split()[1:3]) for line in lines}
    return {"entry": entry, "lines": lines, "fingerprints": [{"kind": row[-1].strip("()"), "print": row[1]} for row in prints if len(row) > 2],
            "known": bool(held & shown), "changed": bool(held) and not held & shown}


def trust_host(machine: Machine, fingerprints: list[str]) -> None:
    """Remember the machine's keys, if they are still the ones the person looked at."""
    now = host_keys(machine)
    if not fingerprints or {row["print"] for row in now["fingerprints"]} != set(fingerprints):
        raise FolderError("主機金鑰跟剛才顯示的不一樣，請重新讀取再確認。")
    path = known_hosts()
    if os.path.isfile(path):
        _tool(["ssh-keygen", "-R", now["entry"], "-f", path])
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600), "a", encoding="utf-8") as handle:
        handle.write("\n".join(now["lines"]) + "\n")


def try_out(machine: Machine) -> str:
    """Connect and look at the opened directory; what the machine calls itself."""
    done = over_ssh(machine, f"cd -- {shlex.quote(machine.dir)} && uname -n", timeout=CONNECT_SECONDS + 10)
    if done.code == SSH_FAILED or done.cut:
        raise FolderError(explain(done.err or "timed out"))
    if done.code:
        raise FolderError(f"連得上，但打不開{machine.dir}：那台機器沒有這個資料夾，或登入的帳號看不到。")
    return done.out.strip()[:100]


# ----- the tools --------------------------------------------------------------------------


def _inside(machine: Machine, path: str) -> str:
    """Shell lines that leave the real path in $p, or stop when it is not under the opened directory."""
    return (f"d=$(cd -- {shlex.quote(machine.dir)} && pwd -P) || exit {MISSING}\n"
            f'cd -- "$d" || exit {MISSING}\n'
            f"p={shlex.quote(path)}\n"
            # readlink -f refuses a file that is not there yet on macOS and the BSDs.
            'if [ -e "$p" ] || [ -L "$p" ]; then p=$(readlink -f -- "$p"); '
            'else q=$(cd -- "$(dirname -- "$p")" && pwd -P) && p="$q/$(basename -- "$p")"; fi '
            f"|| exit {MISSING}\n"
            f'case "$p/" in "${{d%/}}"/*) ;; *) exit {OUTSIDE} ;; esac\n')


READ = f"""if [ -d "$p" ]; then echo dir; ls -lA -- "$p"; exit; fi
[ -f "$p" ] || exit {MISSING}
[ "$(wc -c < "$p")" -le {MAX_FILE_BYTES} ] || exit {TOO_BIG}
cksum < "$p"; cat -- "$p"
"""


def _write(size: int, mark: str) -> str:
    """Everything arrives in a file beside the target first: a connection cut half way changes nothing.
    Copying it over the target, rather than moving it there, keeps the target's owner and mode."""
    return f"""t=$(mktemp "$p.XXXXXX") || exit 1
trap 'rm -f -- "$t"' EXIT
cat > "$t"
[ "$(wc -c < "$t")" -eq {size} ] || exit {CUT_SHORT}
[ -z {shlex.quote(mark)} ] || [ "$(cksum < "$p")" = {shlex.quote(mark)} ] || exit {CHANGED}
cat "$t" > "$p"
"""


def _failed(machine: Machine, done: Finished, changes: bool) -> ToolResult | None:
    if done.code == 0 and not done.cut:
        return None
    if done.cut or done.code == SSH_FAILED:
        why = {"stopped": "the person stopped it", "timeout": "no answer in time"}.get(done.cut) or explain(done.err)
        unsure = " It may have taken effect or still be running there: look before doing it again." if changes else ""
        return ToolResult(f"[{machine.name}] {why}{unsure}", is_error=True)
    why = WHY.get(done.code or 0) or done.err.strip()[:500] or f"exit code {done.code}"
    return ToolResult(f"[{machine.name}] {why}", is_error=True)


class ConversationMachines(Added):
    def brief(self) -> str:
        rows = [f"- {m.name}: {m.dir} ({'commands and changes allowed' if m.run else 'look only'})" for m in self.items()]
        if not rows:
            return ""
        return ("## Other machines in this conversation\n\nReach these with the remote_ tools, naming the machine. The other tools only see "
                "this computer, and the files here are not the files there. Relative paths start in the directory shown:\n" + "\n".join(rows))

    def find(self, args: dict[str, Any], change: bool) -> Machine | ToolResult:
        machine = next((m for m in self.items() if m.name == str(args.get("machine") or "")), None)
        if machine is None:
            return ToolResult(f"no such machine in this conversation; there are: {', '.join(m.name for m in self.items()) or '(none)'}", is_error=True)
        if change and not machine.run:
            return ToolResult(f"{machine.name} may only be looked at", is_error=True)
        return machine

    def tools(self) -> list[Tool]:
        def read(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
            machine = self.find(args, False)
            if isinstance(machine, ToolResult):
                return machine
            done = over_ssh(machine, _inside(machine, str(args.get("path") or ".")) + READ, stopping=ctx.stopping)
            if failed := _failed(machine, done, False):
                return failed
            head, _, body = done.out.partition("\n")
            if head == "dir":
                return ToolResult(body[:MAX_OUTPUT] or "(empty directory)")
            lines, first = body.splitlines(), max(1, int(args.get("offset") or 1))
            part = lines[first - 1:first - 1 + min(int(args.get("limit") or READ_LINES), READ_LINES)]
            left = len(lines) - (first - 1 + len(part))
            return ToolResult("\n".join(f"{first + i:6}\t{line}" for i, line in enumerate(part)) + (f"\n[{left} more lines]" if left > 0 else "")
                              or "(empty file)")

        def put(machine: Machine, path: str, text: str, mark: str, ctx: ToolContext) -> ToolResult | None:
            data = text.encode("utf-8")
            if len(data) > MAX_FILE_BYTES:
                return ToolResult(f"content is larger than {MAX_FILE_BYTES} bytes", is_error=True)
            return _failed(machine, over_ssh(machine, _inside(machine, path) + _write(len(data), mark), data=data, stopping=ctx.stopping), True)

        def write(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
            machine, path = self.find(args, True), str(args.get("path") or "")
            if isinstance(machine, ToolResult):
                return machine
            if not path:
                return ToolResult("path is required", is_error=True)
            text = str(args.get("content") or "")
            if not ctx.approve(f"remote_write: [{machine.name}] {path}（{len(text)}字）"):
                return ToolResult("denied by approval policy", is_error=True)
            return put(machine, path, text, "", ctx) or ToolResult(f"wrote {path} on {machine.name}")

        def edit(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
            machine, path = self.find(args, True), str(args.get("path") or "")
            if isinstance(machine, ToolResult):
                return machine
            old, new = str(args.get("old_string") or ""), str(args.get("new_string") or "")
            if not path or not old:
                return ToolResult("path and old_string are required", is_error=True)
            done = over_ssh(machine, _inside(machine, path) + READ, stopping=ctx.stopping)
            if failed := _failed(machine, done, False):
                return failed
            mark, _, body = done.out.partition("\n")
            if mark == "dir" or "\ufffd" in body:
                return ToolResult(f"{path} is not a UTF-8 text file", is_error=True)
            found = body.count(old)
            if found == 0 or (found > 1 and not args.get("replace_all")):
                return ToolResult("old_string not found" if not found else f"old_string occurs {found} times; give more context or replace_all",
                                  is_error=True)
            if not ctx.approve(f"remote_edit: [{machine.name}] {path}\n- {old[:300]}\n+ {new[:300]}"):
                return ToolResult("denied by approval policy", is_error=True)
            return put(machine, path, body.replace(old, new), mark, ctx) or ToolResult(f"edited {path} on {machine.name}")

        def run(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
            machine, command = self.find(args, True), str(args.get("command") or "")
            if isinstance(machine, ToolResult):
                return machine
            if not command:
                return ToolResult("command is required", is_error=True)
            if not ctx.approve(f"remote_run: [{machine.name}] {command}"):
                return ToolResult("denied by approval policy", is_error=True)
            timeout = min(float(args.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS)
            done = over_ssh(machine, f"cd -- {shlex.quote(machine.dir)} || exit {MISSING}\n{command}", timeout=timeout, stopping=ctx.stopping)
            if done.cut or done.code == SSH_FAILED:
                return _failed(machine, done, True) or ToolResult("")
            output = "\n--- stderr ---\n".join(part for part in (done.out, done.err) if part)[:MAX_OUTPUT]
            return ToolResult(f"{output}\n[exit code {done.code}]".strip() if done.code else output or "(no output)", is_error=bool(done.code))

        text = lambda about: {"type": "string", "description": about}  # noqa: E731
        where = {"machine": text("The machine's name"), "path": text("Path on that machine")}

        def tool(name: str, about: str, more: dict[str, Any], required: list[str], execute: Any, change: bool) -> Tool:
            return Tool(name=name, description=about, mutating=change, execute=execute,
                        parameters={"type": "object", "properties": more, "required": ["machine", *required]},
                        offered=lambda: any(m.run or not change for m in self.items()))

        return [
            tool("remote_read", "Read a file on another machine with line numbers, or list a directory there.",
                 {**where, "offset": {"type": "integer", "description": "First line, from 1"}, "limit": {"type": "integer"}}, ["path"], read, False),
            tool("remote_write", "Create or replace a file on another machine.", {**where, "content": text("The whole content")},
                 ["path", "content"], write, True),
            tool("remote_edit", "Replace an exact piece of text in a file on another machine. Read the file first.",
                 {**where, "old_string": text("Text to replace, exactly"), "new_string": text("What to put there"),
                  "replace_all": {"type": "boolean"}}, ["path", "old_string", "new_string"], edit, True),
            tool("remote_run", "Run a shell command on another machine, starting in its opened directory. Use it to search, build, test and "
                 "look after services there.", {"machine": where["machine"], "command": text("The command"),
                 "timeout_seconds": {"type": "number", "description": f"Default {DEFAULT_TIMEOUT_SECONDS}, at most {MAX_TIMEOUT_SECONDS}"}},
                 ["command"], run, True),
        ]


def machines_plugin(configured: list[dict[str, Any]] | None, user: str | None) -> Plugin:
    def apply(ctx: Context, _config: Any) -> None:
        added = ConversationMachines(MachineStore(configured), user)
        ctx.provide("machines", added)
        register_tools(ctx, added.tools())

    return Plugin("machines", apply)
