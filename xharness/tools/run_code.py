"""run_code: one Python program that calls the other tools, instead of one model round trip per call.

A local model waits on every reply, so reading twenty files or joining three searches costs
twenty or three rounds. Here the model writes the loop once and only what it prints comes back.

The program runs in a child process with the guards of python_run (sandbox, no secrets in the
environment, memory ceiling). It cannot run a tool by itself: `tools.name(...)` sends the request
back to this process, where the agent executes it exactly like a direct call -- hooks, approval,
plan mode, role limits, audit. Approving the program does not approve the calls inside it.

Protocol: one JSON object per line over the child's original stdin and stdout. The program's own
prints go to a separate pipe, so nothing it prints can be taken for a tool request.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess  # nosec B404 - running the program is this tool's purpose
import tempfile
import threading
import time
from typing import Any

from ..context import Context, Plugin
from ..sandbox import Sandbox
from . import Tool, ToolContext, ToolResult, register_tools
from .python_run import DEFAULT_MEMORY_MB, MAX_CODE, child_env, find_interpreter, memory_limit

NAME = "run_code"
DEFAULT_TIMEOUT_SECONDS = 120
MAX_TIMEOUT_SECONDS = 600
#: A program that calls more tools than this is almost always stuck in a loop.
MAX_CALLS = 300
MAX_OUTPUT = 200_000
POLL_SECONDS = 0.25

BOOTSTRAP = r'''
import json, os, sys, traceback
_in = os.fdopen(os.dup(0), "r", encoding="utf-8", newline="\n")
_out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
_null = os.open(os.devnull, os.O_RDONLY)
os.dup2(_null, 0)
os.dup2(2, 1)
sys.stdin = open(os.devnull, encoding="utf-8")
sys.stdout = os.fdopen(os.dup(2), "w", encoding="utf-8", errors="replace", buffering=1)
sys.stderr = sys.stdout


class ToolCallError(Exception):
    """A tool refused or failed; the message says why."""


class _Tools:
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self[name]

    def __getitem__(self, name):
        def call(*args, **kwargs):
            if args:
                if len(args) > 1 or kwargs or not isinstance(args[0], dict):
                    raise TypeError("call tools with keyword arguments: tools.%s(path='notes.md')" % name)
                kwargs = args[0]
            _out.write(json.dumps({"tool": name, "args": kwargs}, ensure_ascii=False) + "\n")
            _out.flush()
            line = _in.readline()
            if not line:
                raise SystemExit("the harness ended this program")
            reply = json.loads(line)
            if reply["error"]:
                raise ToolCallError(reply["output"])
            return reply["output"]
        return call


def _main(path):
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    scope = {"__name__": "__main__", "tools": _Tools(), "ToolCallError": ToolCallError}
    try:
        exec(compile(source, "<program>", "exec"), scope)
    except SystemExit as stop:
        code = stop.code
        if isinstance(code, str):
            print(code)
        return code if isinstance(code, int) else (1 if code else 0)
    except BaseException as error:
        frames = traceback.extract_tb(error.__traceback__)
        print("Traceback (most recent call last):")
        for frame in frames:
            if frame.filename == "<program>":
                text = source.splitlines()[frame.lineno - 1].strip()
                print('  line %d: %s' % (frame.lineno, text))
        print("".join(traceback.format_exception_only(type(error), error)).strip())
        return 1
    return 0


_code = _main(sys.argv[1])
sys.stdout.flush()
os._exit(_code)
'''


class _Output:
    """What the program printed, read on its own thread so a full pipe never blocks it."""

    def __init__(self, stream: Any) -> None:
        self.parts: list[str] = []
        self.size = 0
        self.thread = threading.Thread(target=self._read, args=(stream,), daemon=True)
        self.thread.start()

    def _read(self, stream: Any) -> None:
        for chunk in iter(lambda: stream.read(4096), ""):
            if self.size < MAX_OUTPUT:
                self.parts.append(chunk[:MAX_OUTPUT - self.size])
            self.size += len(chunk)

    def text(self) -> str:
        self.thread.join(timeout=2)
        text = "".join(self.parts).rstrip("\n")
        return text + f"\n[output cut at {MAX_OUTPUT:,} characters; print less]" if self.size > MAX_OUTPUT else text


def _requests(stream: Any) -> "queue.Queue[str | None]":
    lines: queue.Queue[str | None] = queue.Queue()

    def read() -> None:
        for line in stream:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    return lines


def _serve(proc: Any, ctx: ToolContext, timeout: float) -> tuple[str, int]:
    """Answer the program's tool calls until it ends: (why it was ended or "", calls made)."""
    lines = _requests(proc.stdout)
    deadline = time.monotonic() + timeout
    calls = 0
    while True:
        if ctx.stopping is not None and ctx.stopping():
            return "stopped by operator", calls
        try:
            line = lines.get(timeout=POLL_SECONDS)
        except queue.Empty:
            if time.monotonic() > deadline:
                return f"timed out after {timeout:g}s, not counting the time its tool calls took", calls
            continue
        if line is None:
            return "", calls
        calls += 1
        if calls > MAX_CALLS:
            return f"it made more than {MAX_CALLS} tool calls; check for an endless loop or split the work", calls - 1
        started = time.monotonic()
        try:
            request = json.loads(line)
            name, args = str(request["tool"]), request["args"]
        except (ValueError, KeyError, TypeError):
            return "it wrote to the harness's own channel", calls
        if name == NAME:
            result = ToolResult(f"{NAME} cannot call itself", is_error=True)
        else:
            result = ctx.call(name, args)
        # A person deciding an approval must not use up the program's time.
        deadline += time.monotonic() - started
        try:
            proc.stdin.write(json.dumps({"output": result.output, "error": result.is_error}, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except OSError:
            return "", calls


def _run(args: dict[str, Any], ctx: ToolContext, interpreter: str, sandbox: Sandbox | None, memory_mb: int) -> ToolResult:
    code = str(args.get("code") or "")
    if not code.strip():
        return ToolResult("code is required", is_error=True)
    if len(code) > MAX_CODE:
        return ToolResult(f"code is longer than {MAX_CODE} characters", is_error=True)
    if ctx.call is None:
        return ToolResult(f"{NAME} is not available here", is_error=True)
    try:
        timeout = min(max(float(args.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS), 1.0), MAX_TIMEOUT_SECONDS)
    except (TypeError, ValueError):
        return ToolResult("timeout_seconds must be a number", is_error=True)
    if not ctx.approve(f"{NAME}:\n{code}"):
        return ToolResult("denied by approval policy", is_error=True)
    workdir = tempfile.mkdtemp(prefix="xh-code-")
    proc = None
    try:
        program, runner = os.path.join(workdir, "program.py"), os.path.join(workdir, "runner.py")
        for path, text in ((program, code), (runner, BOOTSTRAP)):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        argv = [interpreter, "-u", runner, program]
        if sandbox is not None:
            argv = sandbox.wrap(argv, ctx.cwd)
        proc = subprocess.Popen(  # nosec B603 - approved program, fixed argv, no shell
            argv, cwd=ctx.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=child_env(), preexec_fn=memory_limit(memory_mb),
            start_new_session=os.name == "posix",
        )
        printed = _Output(proc.stderr)
        ended, calls = _serve(proc, ctx, timeout)
        if ended:
            _kill(proc)
        status = proc.wait(timeout=10)
        output = printed.text()
    except (OSError, subprocess.SubprocessError) as error:
        return ToolResult(f"cannot run the program: {error}", is_error=True)
    finally:
        if proc is not None:
            _kill(proc)
        shutil.rmtree(workdir, ignore_errors=True)
    if ended:
        done = f" The {calls} tool call(s) it already made are not undone." if calls else ""
        return ToolResult(f"{output}\n[the program was ended: {ended}.{done}]".strip(), is_error=True)
    if status != 0:
        return ToolResult(f"{output}\n[exit code {status}]".strip(), is_error=True)
    return ToolResult(output or "(no output: print what you want to see)")


def _kill(proc: Any) -> None:
    """The program and anything it started; its own children would otherwise outlive it."""
    if os.name == "posix":
        try:
            os.killpg(proc.pid, 9)
        except (ProcessLookupError, PermissionError):
            pass
    if proc.poll() is None:
        proc.kill()


def run_code_tool(interpreter: str, sandbox: Sandbox | None = None, memory_mb: int = DEFAULT_MEMORY_MB) -> Tool:
    confinement = f" It runs under {sandbox.name}." if sandbox else ""
    return Tool(
        name=NAME,
        description=(
            "Run a Python 3 program that can call your other tools, so that many calls cost one step. Use it when you "
            "would otherwise make three or more calls in a row: reading or searching many files, looping over a "
            "list, combining results, filtering long output. Inside the program:\n"
            "- call a tool with keyword arguments and get its text back: text = tools.read(path='notes.md'); "
            "names with dashes: tools['mcp__x__my-tool'](id=3)\n"
            "- a tool that fails or is refused raises ToolCallError; catch it to carry on\n"
            "- print() only what you need to see; nothing else enters the conversation\n"
            "- read plain text files with open() when you do not need line numbers; the program starts in the working directory\n"
            "- variables are not kept between programs\n"
            f"Example: for p in tools.glob(pattern='*.md').splitlines(): print(p, tools.read(path=p).count('TODO')).{confinement}"
        ),
        mutating=True,
        parameters={
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python source of the program"},
                "timeout_seconds": {"type": "number", "description": (
                    f"default {DEFAULT_TIMEOUT_SECONDS}, max {MAX_TIMEOUT_SECONDS}; time spent in tool calls is not counted")},
            },
            "required": ["code"],
        },
        execute=lambda args, tool_ctx: _run(args, tool_ctx, interpreter, sandbox, memory_mb),
    )


def run_code_plugin(configured: str | None = None, memory_mb: int = DEFAULT_MEMORY_MB) -> Plugin:
    def _apply(ctx: Context, _config: Any) -> None:
        interpreter = find_interpreter(configured)
        if interpreter:
            register_tools(ctx, [run_code_tool(interpreter, ctx.optional("sandbox"), memory_mb)])

    return Plugin("tool-run-code", _apply)
