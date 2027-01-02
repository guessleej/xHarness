"""Hand a piece of work to Codex or Claude Code, installed and signed in on this machine.

Each task is one unattended run of the program in the conversation's working directory; only its
final answer comes back. The program brings its own model and account, so what it reads goes to
that company's service and is paid from that account. Both are off until an administrator switches
them on, and every hand-over goes through the approval policy.

Nobody is there to answer the program's own questions, so it is started in a mode that does not
ask and keeps to the working directory: Codex under its sandbox, Claude Code in its restricted
mode, which has no shell. The environment it gets leaves out every variable but the ones below, so
the keys of this service are not handed along.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from typing import Any

from . import channels
from .context import Context, Plugin
from .proc import run_watched
from .redact import scrub
from .session import harness_home
from .tools import Tool, ToolContext, ToolResult, register_tools

STORE_FILE = "outside-agents.json"
AGENTS = {"codex": ("Codex", "OpenAI"), "claude": ("Claude Code", "Anthropic")}
ENV_KEPT = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TERM", "SHELL", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR",
            "CODEX_HOME", "CLAUDE_CONFIG_DIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
            "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "PATHEXT", "TEMP", "TMP")
DEFAULT_MINUTES, MAX_MINUTES = 30, 120
MAX_ANSWER = 30_000
_lock = threading.RLock()


class OutsideError(ValueError):
    """A problem the person can fix, in words the page can show as is."""


class OutsideStore:
    @property
    def path(self) -> str:
        return os.path.join(harness_home(), STORE_FILE)

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            raise OutsideError(f"設定檔{self.path}讀不出來，請檢查檔案。") from error

    def list(self) -> list[dict[str, Any]]:
        saved = self._load()
        return [{"id": key, "label": label, "company": company, "found": bool(shutil.which(key)),
                 "enabled": bool(saved.get(key, {}).get("enabled")), "write": bool(saved.get(key, {}).get("write")),
                 "model": str(saved.get(key, {}).get("model") or ""), "minutes": int(saved.get(key, {}).get("minutes") or DEFAULT_MINUTES)}
                for key, (label, company) in AGENTS.items()]

    def usable(self) -> dict[str, dict[str, Any]]:
        try:
            return {row["id"]: row for row in self.list() if row["enabled"] and row["found"]}
        except OutsideError:
            return {}

    def save(self, agent: str, form: dict[str, Any]) -> None:
        if agent not in AGENTS:
            raise OutsideError("沒有這個程式。")
        if form.get("enabled") and not shutil.which(agent):
            raise OutsideError(f"這台伺服器上找不到{agent}指令，請先用服務的帳號安裝並登入。")
        model = str(form.get("model") or "").strip()
        if model.startswith("-") or len(model) > 80 or any(ch.isspace() for ch in model):
            raise OutsideError("模型名稱不正確。")
        try:
            minutes = int(form.get("minutes") or DEFAULT_MINUTES)
        except (TypeError, ValueError):
            raise OutsideError("最長時間要填數字。") from None
        if not 1 <= minutes <= MAX_MINUTES:
            raise OutsideError(f"最長時間要在1到{MAX_MINUTES}分鐘之間。")
        with _lock:
            data = self._load()
            data[agent] = {"enabled": bool(form.get("enabled")), "write": bool(form.get("write")), "model": model, "minutes": minutes}
            channels._write_private(self.path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def command(agent: str, program: str, row: dict[str, Any], cwd: str, answer: str) -> list[str]:
    """The task itself goes in on stdin, where no shell or option parser can read it as anything else."""
    model = ["--model", row["model"]] if row["model"] else []
    if agent == "codex":
        return [program, "exec", "--sandbox", "workspace-write" if row["write"] else "read-only", "--skip-git-repo-check", "--ephemeral",
                "--cd", cwd, "--output-last-message", answer, *model, "-"]
    return [program, "--print", "--output-format", "json", "--restricted", "--strict-mcp-config", "--no-session-persistence",
            *(["--permission-mode", "acceptEdits"] if row["write"] else ["--tools", "Read,Grep,Glob"]), *model]


def _answer(agent: str, out: str, path: str) -> tuple[str, bool]:
    if agent == "codex":
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                return handle.read().strip(), False
        except OSError:
            return "", True
    try:
        reply = json.loads(out)
        return str(reply.get("result") or "").strip(), bool(reply.get("is_error"))
    except (ValueError, AttributeError):
        return "", True


def hand_over(row: dict[str, Any], task: str, ctx: ToolContext) -> ToolResult:
    agent, program = row["id"], shutil.which(row["id"])
    if program is None:
        return ToolResult(f"{row['label']} is no longer installed on this machine", is_error=True)
    env = {key: os.environ[key] for key in ENV_KEPT if key in os.environ}
    with tempfile.TemporaryDirectory(prefix="xh-outside-") as scratch:
        answer = os.path.join(scratch, "answer.txt")
        try:
            done = run_watched(command(agent, program, row, ctx.cwd, answer), data=task.encode("utf-8"), timeout=row["minutes"] * 60,
                               stopping=ctx.stopping, cwd=ctx.cwd, env=env)
        except OSError as error:
            return ToolResult(f"cannot start {row['label']}: {error}", is_error=True)
        text, failed = _answer(agent, done.out, answer)
    if done.cut:
        why = "the person stopped it" if done.cut == "stopped" else f"it did not finish within {row['minutes']} minutes"
        return ToolResult(f"{row['label']}: {why}. It may have changed files already; check before doing the work again.", is_error=True)
    if failed or done.code or not text:
        reason = scrub((text or done.err or done.out).strip()[-1500:]) or "no answer"
        return ToolResult(f"{row['label']} failed (exit code {done.code}). If it says it is not signed in, an administrator signs it in on "
                          f"the server.\n{reason}", is_error=True)
    return ToolResult(text if len(text) <= MAX_ANSWER else text[:MAX_ANSWER] + "\n[truncated]")


def outside_agents_plugin() -> Plugin:
    def apply(ctx: Context, _config: Any) -> None:
        store = OutsideStore()

        def run(args: dict[str, Any], tool_ctx: ToolContext) -> ToolResult:
            usable, task = store.usable(), str(args.get("task") or "").strip()
            row = usable.get(str(args.get("agent") or ""))
            if row is None:
                return ToolResult(f"not available; available: {', '.join(usable) or '(none)'}", is_error=True)
            if not task:
                return ToolResult("task is required", is_error=True)
            if not tool_ctx.approve(f"hand_over: {row['label']}（內容會送到{row['company']}）: {task}"):
                return ToolResult("denied by approval policy", is_error=True)
            return hand_over(row, task, tool_ctx)

        register_tools(ctx, [Tool(
            name="hand_over",
            description=("Hand one self-contained coding task to another company's coding agent installed on this machine (codex or claude). "
                         "It works in the same working directory, cannot ask questions and remembers nothing, so the task must say "
                         "everything: goal, files, constraints, how to check. What it reads leaves this machine. Use it only when the "
                         "person asks for that agent. Check its changes yourself afterwards."),
            mutating=True,
            parameters={"type": "object", "properties": {
                "agent": {"type": "string", "enum": list(AGENTS), "description": "Which one"},
                "task": {"type": "string", "description": "The whole task"}}, "required": ["agent", "task"]},
            execute=run,
            offered=lambda: bool(store.usable()),
        )])

    return Plugin("outside-agents", apply)
