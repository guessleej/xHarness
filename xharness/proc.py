"""Run another program for a tool call so that the person's stop reaches it."""

from __future__ import annotations

import os
import signal
import subprocess  # nosec B404 - callers decide what runs; this module only waits for it
import time
from dataclasses import dataclass
from typing import Any, Callable

POLL_SECONDS = 0.3
GRACE_SECONDS = 3


@dataclass
class Finished:
    code: int | None
    out: str
    err: str
    #: "" when it ended by itself, otherwise "timeout" or "stopped".
    cut: str = ""


def _end(process: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    """Ask the whole process group to end, then make it."""
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        try:
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            return process.communicate(timeout=GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            continue
    return b"", b""


def run_watched(argv: list[str], *, data: bytes = b"", timeout: float, stopping: Callable[[], bool] | None = None,
                cwd: str | None = None, env: dict[str, str] | None = None) -> Finished:
    group: dict[str, Any] = {} if os.name == "nt" else {"start_new_session": True}
    process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,  # nosec B603
                               cwd=cwd, env=env, **group)
    deadline, cut, send = time.monotonic() + timeout, "", data
    while True:
        try:
            out, err = process.communicate(send, timeout=POLL_SECONDS)
            break
        except subprocess.TimeoutExpired:
            send = None     # communicate() remembers what it still has to write
            cut = "stopped" if stopping and stopping() else "timeout" if time.monotonic() > deadline else ""
            if cut:
                out, err = _end(process)
                break
    return Finished(process.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), cut)
