"""A terminal in the browser: a real shell on this machine, for the people who may have one.

Off unless xharness.toml says `[terminal] enabled = true`, and with accounts only administrators
get it: the shell runs as the service account, outside the sandbox, and can read what that account
can. It is never given this process's environment, which may hold keys. Opening and closing go to
the audit log; what is typed does not, because people type passwords into terminals.
"""

from __future__ import annotations

import os
import secrets
import select
import shutil
import signal
import struct
import subprocess  # nosec B404 - a shell is this module's purpose
import threading
import time
from dataclasses import dataclass, field
from typing import Any

try:
    import fcntl
    import pty
    import termios
except ImportError:         # Windows has no pseudo-terminal in the standard library
    pty = None              # type: ignore[assignment]

KEPT = 400_000
MAX_EACH = 4
MAX_INPUT = 64_000
IDLE_SECONDS = 30 * 60
ENV_KEPT = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ")
#: The first terminal a session leader opens becomes its controlling terminal, so Ctrl-C and job
#: control work without running Python code between fork and exec.
ATTACH = 'exec <>"$XH_TTY" >&0 2>&0; unset XH_TTY; exec "$0" "$@"'


class TerminalError(ValueError):
    """A problem in words the page can show as is."""


@dataclass
class Session:
    id: str
    owner: str | None
    name: str
    master: int
    process: subprocess.Popen[bytes]
    ready: threading.Condition = field(default_factory=threading.Condition)
    #: Held while the master side is used, so it is never closed under a writer.
    gate: threading.Lock = field(default_factory=threading.Lock)
    data: bytearray = field(default_factory=bytearray)
    #: How many bytes were dropped from the front of `data`; positions given out never shift.
    dropped: int = 0
    viewers: int = 0
    seen: float = field(default_factory=time.monotonic)
    code: int | None = None

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "running": self.code is None, "code": self.code}

    def read(self, after: int, timeout: float) -> tuple[bytes, int, bool]:
        """(what came after that position, the new position, whether the shell is over)."""
        with self.ready:
            if after >= self.dropped + len(self.data) and self.code is None:
                self.ready.wait(timeout)
            self.seen = time.monotonic()
            start = max(0, after - self.dropped)
            chunk = bytes(self.data[start:])
            return chunk, self.dropped + len(self.data), self.code is not None


class Terminals:
    def __init__(self, settings: dict[str, Any] | None) -> None:
        self.settings = settings or {}
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()

    def why_not(self, admin: bool) -> str:
        """Why this person has no terminal here; empty when they do."""
        if not admin:
            return "終端機只給管理者使用。"
        if pty is None:
            return "Windows上沒有這個功能，請用電腦自己的終端機。"
        if not self.settings.get("enabled"):
            return "終端機沒有開啟。它等於用執行xHarness的帳號登入這台機器，所以要由管這台機器的人在xharness.toml加上[terminal] enabled = true，再重新啟動。"
        return ""

    def mine(self, owner: str | None) -> list[Session]:
        self.sweep()
        return [s for s in self.sessions.values() if s.owner == owner]

    def open(self, owner: str | None, cwd: str, rows: int = 24, cols: int = 80) -> Session:
        with self.lock:
            mine = self.mine(owner)
            if len(mine) >= MAX_EACH:
                raise TerminalError(f"最多同時開{MAX_EACH}個終端機，請先關掉不用的。")
            shell = str(self.settings.get("shell") or os.environ.get("SHELL") or "")
            shell = shell if os.path.isabs(shell) and os.access(shell, os.X_OK) else shutil.which("bash") or "/bin/sh"
            env = {key: os.environ[key] for key in ENV_KEPT if key in os.environ}
            env.setdefault("LANG", "C.UTF-8")
            master, slave = pty.openpty()
            os.set_blocking(master, False)
            try:
                _resize(master, rows, cols)
                process = subprocess.Popen(["/bin/sh", "-c", ATTACH, shell, "-i"], cwd=cwd, stdin=slave,  # nosec B603
                                           stdout=slave, stderr=slave, start_new_session=True,
                                           env={**env, "TERM": "xterm-256color", "SHELL": shell, "XH_TTY": os.ttyname(slave)})
            except (OSError, TerminalError) as error:
                os.close(master)
                raise TerminalError("這台機器開不了終端機。") from error
            finally:
                os.close(slave)
            used = {s.name for s in mine}
            name = next(n for i in range(1, MAX_EACH + 2) if (n := f"{os.path.basename(shell)} {i}") not in used)
            session = Session(secrets.token_hex(8), owner, name, master, process)
            self.sessions[session.id] = session
        threading.Thread(target=self._pump, args=(session,), daemon=True, name=f"terminal-{session.id}").start()
        return session

    def _pump(self, session: Session) -> None:
        while True:
            # A program left in the background can hold the terminal open after its shell is gone.
            if not select.select([session.master], [], [], 1)[0]:
                if session.process.poll() is None:
                    continue
                break
            try:
                chunk = os.read(session.master, 65536)
            except OSError:         # Linux reports the last close of the other side as an I/O error
                chunk = b""
            if not chunk:
                break
            with session.ready:
                session.data += chunk
                extra = len(session.data) - KEPT
                if extra > 0:
                    del session.data[:extra]
                    session.dropped += extra
                session.ready.notify_all()
        code = session.process.wait()
        with session.gate:
            with session.ready:
                session.code = code
                session.ready.notify_all()
            os.close(session.master)

    def get(self, owner: str | None, session_id: str) -> Session:
        session = self.sessions.get(session_id)
        if session is None or session.owner != owner:
            raise TerminalError("這個終端機已經關閉。")
        return session

    def write(self, session: Session, text: str) -> None:
        data = text.encode("utf-8", "surrogatepass")
        if len(data) > MAX_INPUT:
            raise TerminalError("一次貼上的內容太長。")
        session.seen = time.monotonic()
        with session.gate:
            while data and session.code is None:
                if not select.select([], [session.master], [], 3)[1]:
                    raise TerminalError("終端機裡的程式沒有在讀取輸入，請稍後再試。")
                try:
                    data = data[os.write(session.master, data):]
                except OSError as error:
                    raise TerminalError("這個終端機已經結束。") from error

    def resize(self, session: Session, rows: Any, cols: Any) -> None:
        with session.gate:
            if session.code is None:
                _resize(session.master, rows, cols)

    def close(self, session: Session) -> None:
        self.sessions.pop(session.id, None)
        if session.process.poll() is None:
            for sig in (signal.SIGHUP, signal.SIGKILL):
                try:
                    os.killpg(session.process.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    session.process.wait(2)
                    break
                except subprocess.TimeoutExpired:
                    continue

    def sweep(self) -> None:
        """Nobody has looked at it for half an hour: end it, as closing the window would."""
        now = time.monotonic()
        for session in [s for s in self.sessions.values() if not s.viewers and now - s.seen > IDLE_SECONDS]:
            self.close(session)

    def shutdown(self) -> None:
        for session in list(self.sessions.values()):
            self.close(session)


def _resize(master: int, rows: Any, cols: Any) -> None:
    try:
        size = (min(500, max(2, int(rows))), min(1000, max(10, int(cols))))
    except (TypeError, ValueError):
        raise TerminalError("視窗大小不正確。") from None
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", *size, 0, 0))
