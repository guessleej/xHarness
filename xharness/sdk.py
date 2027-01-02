"""Use xHarness from another Python program.

    from xharness.sdk import XHarness

    with XHarness(cwd="/srv/app", approve=lambda ask: ask.startswith("write")) as agent:
        first = agent.run("整理README")
        print(first.text, first.usage)
        agent.run("再短一點", session_id=first.session_id)

It starts `xharness acp` and talks to it over stdin and stdout, so the harness keeps its own process:
its memory, its environment and a crash stay there. Only the standard library is used and nothing else
of this package is imported; the file can be copied into a project that runs another Python.

What the agent wants to do that has side effects is put to `approve`; without one it is refused.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess  # nosec B404 - starts the harness itself
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

CLOSE_SECONDS = 10


class XHarnessError(RuntimeError):
    """The harness could not be started, ended early, or refused the request."""


@dataclass
class Result:
    session_id: str
    #: What the agent wrote after its last tool call: the answer.
    text: str = ""
    #: end_turn, max_turn_requests or cancelled.
    stop_reason: str = ""
    #: The tool calls in order: {title, kind, input, status, output}.
    tools: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class XHarness:
    def __init__(self, cwd: str = ".", *, config: str | None = None, home: str | None = None, provider: str | None = None,
                 approve: Callable[[str], bool] | None = None, command: list[str] | None = None) -> None:
        self.cwd, self.approve = os.path.abspath(cwd), approve
        argv = [*(command or [sys.executable, "-m", "xharness.cli"]), "acp"]
        argv += ["--config", os.path.abspath(config)] if config else []
        argv += ["--provider", provider] if provider else []
        env = {**os.environ, **({"XHARNESS_HOME": os.path.abspath(home)} if home else {})}
        self._ids, self._write, self._busy = 0, threading.Lock(), threading.Lock()
        self._lines: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._open: set[str] = set()
        self._current = ""
        try:
            self._process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,  # nosec B603
                                             encoding="utf-8", cwd=self.cwd, env=env)
        except OSError as error:
            raise XHarnessError(f"cannot start xharness: {error}") from error
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self._call("initialize", {"protocolVersion": 1}, None)
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> XHarness:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def run(self, task: str, *, session_id: str | None = None, timeout: float | None = None,
            on_text: Callable[[str], None] | None = None) -> Result:
        """Do one task and wait for the answer. With a session_id it continues that session, also one
        from an earlier program. After `timeout` seconds the task is stopped and TimeoutError raised."""
        with self._busy:
            if session_id is None:
                session_id = str(self._call("session/new", {"cwd": self.cwd, "mcpServers": []}, None)["sessionId"])
            elif session_id not in self._open:
                self._call("session/load", {"sessionId": session_id, "cwd": self.cwd, "mcpServers": []}, None)
            self._open.add(session_id)
            result, self._current = Result(session_id), session_id
            try:
                reply = self._call("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": task}]},
                                   lambda update: self._take(result, update, on_text), timeout)
            finally:
                self._current = ""
        result.stop_reason = str(reply.get("stopReason") or "")
        result.usage = dict((reply.get("_meta") or {}).get("usage") or {})
        return result

    def stop(self) -> None:
        """Stop the running task, from another thread; its run() returns with stop_reason "cancelled"."""
        if self._current:
            self._send({"method": "session/cancel", "params": {"sessionId": self._current}})

    def close(self) -> None:
        if self._process.stdin:
            try:
                self._process.stdin.close()
            except OSError:
                pass
        try:
            self._process.wait(CLOSE_SECONDS)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    # ----- the wire -----------------------------------------------------------------

    def _read(self) -> None:
        for line in self._process.stdout or ():
            try:
                self._lines.put(json.loads(line))
            except ValueError:
                continue
        self._lines.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        with self._write:
            try:
                self._process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False) + "\n")  # type: ignore[union-attr]
                self._process.stdin.flush()  # type: ignore[union-attr]
            except (OSError, ValueError) as error:
                raise XHarnessError("xharness is no longer running") from error

    def _call(self, method: str, params: dict[str, Any], on_update: Callable[[dict[str, Any]], None] | None,
              timeout: float | None = None) -> dict[str, Any]:
        self._ids += 1
        wanted, deadline, late = self._ids, time.monotonic() + timeout if timeout else None, False
        self._send({"id": wanted, "method": method, "params": params})
        while True:
            try:
                message = self._lines.get(timeout=max(0.0, deadline - time.monotonic()) if deadline and not late else None)
            except queue.Empty:
                late = True
                self.stop()
                continue
            if message is None:
                raise XHarnessError(f"xharness ended (exit code {self._process.wait()}); its own messages are on stderr")
            if message.get("method") == "session/update" and on_update:
                on_update(message["params"]["update"])
            elif message.get("method") == "session/request_permission":
                self._answer(message)
            elif message.get("id") == wanted and "method" not in message:
                if "error" in message:
                    raise XHarnessError(str(message["error"].get("message")))
                if late:
                    raise TimeoutError(f"not finished after {timeout:g} seconds; the task was stopped")
                return message.get("result") or {}

    def _answer(self, message: dict[str, Any]) -> None:
        try:
            allowed = bool(self.approve and self.approve(str(message["params"]["toolCall"]["title"])))
        except Exception as error:  # noqa: BLE001 - a broken callback must not count as a yes, nor leave the agent waiting
            print(f"xharness.sdk: approve failed: {error}", file=sys.stderr)
            allowed = False
        self._send({"id": message["id"], "result": {"outcome": {"outcome": "selected", "optionId": "allow-once" if allowed else "reject-once"}}})

    @staticmethod
    def _take(result: Result, update: dict[str, Any], on_text: Callable[[str], None] | None) -> None:
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            piece = str((update.get("content") or {}).get("text") or "")
            result.text += piece
            if on_text:
                on_text(piece)
        elif kind == "tool_call":
            result.text = ""
            result.tools.append({"id": update.get("toolCallId"), "title": update.get("title"), "kind": update.get("kind"),
                                 "input": update.get("rawInput"), "status": "in_progress", "output": ""})
        elif kind == "tool_call_update":
            for call in result.tools:
                if call["id"] == update.get("toolCallId"):
                    call["status"] = update.get("status")
                    call["output"] = "".join(str((c.get("content") or {}).get("text") or "") for c in update.get("content") or [])
