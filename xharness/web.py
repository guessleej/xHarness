"""Local Web UI: a standard-library HTTP server that runs conversations in
threads and streams them to the browser with Server-Sent Events.

Security posture (see docs/ssdlc.md):
- binds 127.0.0.1 by default; binding elsewhere requires a bearer token
- every request must carry a loopback Host header unless a token is set
  (defeats DNS rebinding); every POST must carry X-XHarness-Client
  (defeats cross-site form posts; fetch with a custom header needs CORS,
  which is never granted)
- tokens travel in the Authorization header; the SSE stream, which
  cannot set headers, uses a 60-second single-use ticket instead
- sign-in also sets an HttpOnly, SameSite=Strict session cookie so a crawler
  such as AppScan or ZAP stays signed in; the header wins over the cookie, and
  a POST carried by the cookie alone must come with this site's Origin
"""

from __future__ import annotations

import base64
import difflib
import inspect
import ipaddress
import itertools
import json
import os
import re
import secrets
import ssl
import sys
import threading
import time
import urllib.error
import webbrowser
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlsplit

from . import __version__
from .agent import Agent, AgentOptions
from .config import APPROVAL_MODES, ResolvedConfig
from .context import Harness
from .fleet import forward, load_nodes, node_name, poll_all, poll_usage_all
from .identity import User, UserStore
from .usage import choose_bucket, finished, history, parse_since
from .memory import MemoryStore, memory_dir
from .presets import build_harness
from .quota import QuotaGuard
from .redact import scrub
from . import chats, lang, multipart, turns, workspace
from .connectors import form_of, offered
from .folders import FolderError, FolderStore
from .machines import MachineStore, host_keys, trust_host, try_out
from .outside import OutsideError, OutsideStore
from .pairing import Pairing, device_name
from .plugins import PluginError, PluginStore
from .report import collect as collect_report
from . import seccheck, share, triggers
from .sandbox import resolve_sandbox
from .commands import CommandHost, CommandResult, dispatch as dispatch_command, generate_title, listing as command_listing
from .commands import MAX_FEEDBACK_NOTE, providers_for, routing_on, switch_model
from .roles import exclusions
from .rules import RuleError, RuleStore, brief as rules_brief, cited as rules_cited
from .speech import SpeechStore
from .subagent import DECIDED
from .goal import run_goal
from .forge import ForgeStore
from .mentions import delivered, expand as expand_mentions, list_files
from .hall import HallRegistry
from .board import board_snapshot
from .vision import describer_from_config, save_images
from .session import (SessionLog, clean_title, delete_session, export_markdown, messages_from_events,
                      plain_line, search_sessions, session_owners, session_summary, sessions_dir)
from .telegram import TelegramBridge, load_token, telegram_settings
from .plan_desk import Download, PlanDesk, PlanError
from .channels import EVENTS as CHANNEL_EVENTS, TYPES as CHANNEL_TYPES, ChannelError, ChannelHub, crypto_available
from .telemetry import BudgetExceeded
from .llm import endpoint_host, make_adapter
from .auxiliary import SLOTS, choices as auxiliary_choices
from .mcp import McpError
from .mcpstore import McpStore, McpStoreError, add_remote, clean_server_url, found_files, needs_sign_in, parse_settings, read_file
from .modelstore import ModelError, ModelStore, check_ca_pem, clean_url, where_of
from .providers import ORIGINS, PRESETS, chat_test, probe_provider
from .tools import fs
from .tools.browser import MAX_RESULTS as SEARCH_MAX_RESULTS, Browser
from .tools.patch import PatchError, parse_patch, plan as plan_patch
from .webterm import Terminals
from . import workroutes

#: `POST /api/tools/web_search`: how long a query may be, and how many searches run at once
#: (each one opens tabs in the one shared browser).
MAX_SEARCH_QUERY = 300
MAX_DELETE_CHATS = 200
#: "auto" is offered only where the operator asked for it: on a shared server it is a decision about the machine.
DEFAULT_ACCESS_MODES = ("prompt", "review")
#: Where another site sends the browser back to after a sign-in to an MCP server.
MCP_CALLBACK = "/mcp/callback"
MAX_MCP_FLOWS = 10
SEARCH_SLOTS = threading.BoundedSemaphore(2)

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
#: Callers that are not a signed-in person: the single-operator install with
#: no [auth] at all, and a hub forwarding an action with the node token.
OPERATOR = "operator"
NODE = "node"
APPROVAL_TIMEOUT_SECONDS = 600
#: Longer than an approval: answering takes thought, a yes/no does not.
QUESTION_TIMEOUT_SECONDS = 900
TICKET_TTL_SECONDS = 60
MAX_BODY_BYTES = 1_000_000
#: A message may carry up to four 5 MB images as base64; read only after the
#: caller is authenticated, so nobody unknown can make the server read 30 MB.
MAX_MESSAGE_BYTES = 30_000_000
CSRF_HEADER = "X-XHarness-Client"
SESSION_COOKIE = "xh_s"
#: Change previews: files larger than this are named, not diffed, and a diff
#: longer than this is cut. Enough to judge an edit, not a code review tool.
MAX_CHANGE_SOURCE_BYTES = 512_000
MAX_DIFF_LINES = 400
MAX_DIFF_LINE_CHARS = 400
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#bf181f"/>'
    '<path d="M19 19 L45 45 M45 19 L19 45" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>'
    "</svg>"
)


def preview_changes(name: str, raw_args: str, cwd: str) -> list[dict[str, Any]]:
    """What a write, edit or apply_patch is about to do, one unified diff per file.

    Called when the tool starts, before its approval: the person deciding sees
    the lines that will change, not just "write: notes.md". Empty when there is
    nothing to show (another tool, bad arguments, or an edit that does not fit
    the file -- the tool will refuse it anyway).
    """
    if name not in ("write", "edit", "apply_patch"):
        return []
    try:
        args = json.loads(raw_args or "{}")
    except json.JSONDecodeError:
        return []
    if not isinstance(args, dict):
        return []
    if name == "apply_patch":
        try:
            files = plan_patch(parse_patch(str(args.get("input") or "")), cwd)
        except PatchError:
            return []
        return [_change(file.path, file.before, file.after, cwd) for file in files]
    path = str(args.get("path") or "")
    if not path:
        return []
    full = path if os.path.isabs(path) else os.path.join(cwd, path)
    try:
        if os.path.getsize(full) > MAX_CHANGE_SOURCE_BYTES:
            return [{**_change(full, "", "", cwd), "note": "檔案太大，不顯示差異"}]
        with open(full, encoding="utf-8", errors="replace") as handle:
            before: str | None = handle.read()
    except FileNotFoundError:
        before = None
    except OSError:
        return []
    if name == "write":
        return [_change(full, before, str(args.get("content") or ""), cwd)]
    old, new = str(args.get("old_string") or ""), str(args.get("new_string") or "")
    if before is None or not old or old == new or old not in before:
        return []   # the tool refuses these; there is nothing to preview
    return [_change(full, before, before.replace(old, new) if args.get("replace_all") else before.replace(old, new, 1), cwd)]


def _change(full: str, before: str | None, after: str | None, cwd: str) -> dict[str, Any]:
    """One file's diff for the page; None means the file does not exist on that side."""
    shown = os.path.relpath(full, cwd) if os.path.realpath(full).startswith(os.path.realpath(cwd) + os.sep) else full
    # [2:] drops the ---/+++ file headers; the path is shown separately.
    lines = list(difflib.unified_diff((before or "").splitlines(), (after or "").splitlines(), lineterm="", n=3))[2:]
    return {"path": shown, "created": before is None, "deleted": after is None,
            "added": sum(1 for line in lines if line.startswith("+")),
            "removed": sum(1 for line in lines if line.startswith("-")),
            "truncated": len(lines) > MAX_DIFF_LINES,
            # The same masking as every other surface: a diff of an .env is still an .env.
            "diff": [scrub(line[:MAX_DIFF_LINE_CHARS]) for line in lines[:MAX_DIFF_LINES]]}


def is_admin(principal: Any) -> bool:
    """Operators and hubs see everything; among signed-in people only admins do."""
    return principal in (OPERATOR, NODE) or bool(getattr(principal, "is_admin", False))


def principal_name(principal: Any) -> str | None:
    """The user name to file work under, or None for a shared (unattributed) store."""
    return getattr(principal, "name", None)


@dataclass
class Approval:
    summary: str
    event: threading.Event = field(default_factory=threading.Event)
    decision: bool | None = None


@dataclass
class Question:
    """A question from the ask_user tool, waiting for the person."""

    question: str
    options: list[dict[str, str]]
    event: threading.Event = field(default_factory=threading.Event)
    answer: str | None = None
    settled: bool = False
    #: In a group: the member asking, its child agent's name, and which piece of work it is about.
    who: str = ""
    agent: str = ""
    about: str = ""
    created: float = field(default_factory=time.time)

    def public(self, key: str) -> dict[str, Any]:
        return {"id": key, "question": self.question, "options": self.options, "who": self.who,
                "about": self.about, "created": self.created}


def save_member_result(cwd: str, session_id: str, conv: Any, agent: str, answer: str) -> dict[str, Any]:
    """Write one member's result to the workspace; the work item gets its path and text."""
    with conv.work_lock:
        item = next((w for w in reversed(conv.work) if w["agent"] == agent), None)
    if item is None:
        return {}
    who = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", str(item.get("who") or agent))[:40]
    rel = os.path.join(RESULTS_DIR, re.sub(r"[^\w-]+", "_", session_id), f"{item['id']:02d}-{who}.md")
    try:
        path = os.path.join(cwd, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(f"# 第{item['id']}件・{item.get('who') or agent}\n\n## 交辦\n\n{item.get('task', '')}\n\n## 成果\n\n{answer}\n")
    except OSError:
        return {"answer": answer}
    return {"answer": answer, "file": rel}


#: Said to a model that takes up a request the service was stopped in the middle of.
RESUME_TEXT = "服務剛才重新啟動，上面那件工作還沒做完，請接著做。"
RESUME_NOTE = ("The service restarted in the middle of this request; nobody typed this message. What was done so far is above. "
               "An action without a recorded result may or may not have taken effect: check the actual state before you repeat "
               "it. Then finish the request and answer it as a whole.")
#: A cut-off request older than this waits for the person to press the button.
RESUME_WITHIN_SECONDS = 12 * 3600
MAX_RESUMED = 10
#: How long the model server may take to come back after the machine restarted.
MODEL_WAIT_SECONDS = 600
SIDE_BRIEF = ("## Side conversation\n\nThis is a side conversation next to the person's main one; you can see what was said "
              "there up to the moment this one was opened. Answer what is asked here. Do not carry on with the work of the main "
              "conversation, which goes on without you, unless the person asks for it here.")


class Conversation:
    def __init__(
        self,
        conv_id: str,
        harness: Harness,
        agent: Agent,
        session_id: str,
        user: str | None = None,
    ) -> None:
        self.id = conv_id
        self.harness = harness
        self.agent = agent
        self.session_id = session_id
        self.user = user
        self.events: list[dict[str, Any]] = []
        self.cond = threading.Condition()
        self.running = False
        self.approvals: dict[str, Approval] = {}
        self.questions: dict[str, Question] = {}
        self.preview = ""
        self.created = time.time()
        self.started_at: float | None = None
        self.last_activity = time.time()
        self.children: dict[str, str] = {}  # active subagents: name -> task
        self.turns = 0
        self.title = ""
        #: Requests sent so far, counting resumed history: a reply is rated by
        #: the number of the request it answered.
        self.requests = 0
        self.ratings: dict[int, str] = {}
        self.provider = ""
        #: How the person reached this server (scheme://host:port), for hall invites.
        self.origin = ""
        #: "telegram" when a Telegram chat drives it: that chat already sees every step.
        self.channel = ""
        #: What this conversation is in the chat list (see chats.py).
        self.chat: dict[str, Any] = {"kind": "assistant"}
        #: A group's pieces of work, one per task handed to a member, in the order given.
        self.work: list[dict[str, Any]] = []
        self.work_lock = threading.Lock()
        #: Rule id -> times a member said it followed it in this conversation.
        self.rules_applied: dict[str, int] = {}
        #: The session this is a side conversation of.
        self.side_of: str | None = None
        #: The last request, when the service stopped in the middle of it.
        self.cut_off: turns.Turn | None = None

    def current_work(self) -> list[dict[str, Any]]:
        """The pieces of work handed out for the latest request; earlier requests stay in the log."""
        return [w for w in self.work if w.get("turn", 0) == self.requests]

    def work_counts(self) -> dict[str, int]:
        counts = {"done": 0, "running": 0, "waiting": 0, "failed": 0}
        for item in self.current_work():
            counts[item["state"] if item["state"] in counts else "failed"] += 1
        return counts

    def set_work(self, agent: str, **changes: Any) -> dict[str, Any] | None:
        """Update the latest piece of work of one child agent and tell the page."""
        with self.work_lock:
            item = next((w for w in reversed(self.work) if w["agent"] == agent), None)
            if item is None:
                return None
            item.update(changes)
            snapshot = dict(item)
        self.push({"type": "work", **snapshot})
        return snapshot

    def push(self, event: dict[str, Any]) -> None:
        with self.cond:
            event["seq"] = len(self.events) + 1
            event.setdefault("at", round(time.time(), 1))
            self.events.append(event)
            self.last_activity = time.time()
            if event.get("type") == "tool_start" and not event.get("replay"):
                self.turns += 1
            self.cond.notify_all()

    def wait(self, after: int, timeout: float) -> list[dict[str, Any]]:
        with self.cond:
            if len(self.events) <= after:
                self.cond.wait(timeout)
            return self.events[after:]

    def usage(self) -> dict[str, Any] | None:
        telemetry = self.harness.ctx.optional("telemetry")
        return telemetry.report() if telemetry else None

    def summary(self) -> dict[str, Any]:
        pending = [
            {"id": key, "summary": approval.summary}
            for key, approval in self.approvals.items()
            if approval.decision is None
        ]
        asking = [q.public(key) for key, q in self.questions.items() if not q.settled]
        if self.running:
            state = "waiting" if (pending or asking) else "running"
        else:
            state = "idle"
        quota = self.harness.ctx.optional("quota")
        folders, machines = self.harness.ctx.optional("folders"), self.harness.ctx.optional("machines")
        return {
            "id": self.id,
            "session": self.session_id,
            "side_of": self.side_of,
            "interrupted": self.cut_off is not None,
            "folders": list(folders.roots()) if folders is not None else [],
            "machines": [machine.name for machine in machines.items()] if machines is not None else [],
            "user": self.user,
            "chat": self.chat,
            "quota": quota.report() if quota is not None and quota.active else None,
            "running": self.running,
            "state": state,
            "preview": self.preview,
            "title": self.title,
            "provider": self.provider,
            "model": getattr(self.harness.ctx.optional("llm"), "model", ""),
            "requests": self.requests,
            "access": self.agent.options.approval_mode,
            "plan_mode": bool(getattr(self.agent, "plan_mode", False)),
            "goal": (self.harness.ctx.optional("goal").public() if self.harness.ctx.optional("goal") else None),
            "jobs": [job.public() for job in (self.harness.ctx.optional("jobs").jobs.values()
                                              if self.harness.ctx.optional("jobs") else [])],
            "reminders": [r.public() for r in (self.harness.ctx.optional("schedule").pending()
                                               if self.harness.ctx.optional("schedule") else [])],
            "ratings": {str(k): v for k, v in self.ratings.items()},
            "usage": self.usage(),
            "created": self.created,
            "started_at": self.started_at,
            "last_activity": self.last_activity,
            "elapsed": round(time.time() - self.started_at, 1) if self.running and self.started_at else None,
            "children": [{"name": name, "task": task[:120]} for name, task in self.children.items()],
            "agents": self.harness.ctx.optional("agents").public() if self.harness.ctx.optional("agents") else [],
            "tool_calls": self.turns,
            "pending_approvals": pending,
            "pending_questions": asking,
            "work": [dict(w) for w in self.current_work()],
            "work_counts": self.work_counts(),
            "rules_applied": dict(self.rules_applied),
        }


WORK_TASK_CHARS = 300
#: of a member's own words, when it hands its work back
WORK_ANSWER_CHARS = 20_000
#: Where a group member's result is kept, under the conversation's workspace: if the lead fails while
#: putting the answer together, the members' work is still there to read and to integrate again.
RESULTS_DIR = os.path.join(".xharness", "results")


def folder_roots(conv: Conversation) -> dict[str, str]:
    added = conv.harness.ctx.optional("folders")
    return added.roots() if added is not None else {}


def restore_work(conv: Conversation, logged: list[dict[str, Any]]) -> None:
    """A group's pieces of work and rule uses from its log; work cut off by a restart did not finish."""
    items: dict[int, dict[str, Any]] = {}
    requests = 0    # work logged before 2.2.0 carries no request number: count the person's messages instead
    for event in logged:
        if (event.get("type") == "message" and event.get("role") == "user" and not event.get("agent")
                and not event.get("internal") and not event.get("blocked")):
            requests += 1
        elif event.get("type") == "work" and isinstance(event.get("id"), int):
            turn = items.get(event["id"], {}).get("turn", requests)
            items[event["id"]] = {"turn": turn, **{k: v for k, v in event.items() if k not in ("type", "ts", "user")}}
        elif event.get("type") == "rules-applied":
            for rule_id in event.get("ids") or []:
                conv.rules_applied[str(rule_id)] = conv.rules_applied.get(str(rule_id), 0) + 1
    for item in items.values():
        if item.get("state") in ("running", "waiting"):
            item["state"] = "failed"
            item["interrupted"] = True
    conv.work = [items[k] for k in sorted(items)]


class WebApp:
    """Conversation manager independent of HTTP, so it can be tested directly."""

    def __init__(
        self,
        config: ResolvedConfig,
        approval_mode: str = "prompt",
        harness_factory: Callable[..., Harness] | None = None,
    ) -> None:
        self.config = config
        self.approval_mode = approval_mode
        self.harness_factory = harness_factory or (
            lambda resume, user=None: build_harness(config, resume=resume, user=user)
        )
        # Tests and embedders may pass a one-argument factory; keep working with both.
        try:
            self._factory_takes_user = len(inspect.signature(self.harness_factory).parameters) >= 2
        except (TypeError, ValueError):
            self._factory_takes_user = False
        self.conversations: dict[str, Conversation] = {}
        self.lock = threading.Lock()
        self.tickets: dict[str, float] = {}
        self.node_name = node_name(config.fleet)
        self.halls = HallRegistry()
        self.nodes = {node.name: node for node in load_nodes(config.fleet)}
        self.telegram: TelegramBridge | None = None
        self._telegram_lock = threading.Lock()
        self.channels = ChannelHub()
        self.channels.on_telegram_change = self._mount_telegram
        self.channels.telegram_offer = self._offer_approval
        self.users = UserStore(getattr(config, "auth", {}) or {})
        self.plan_desk = PlanDesk(self)
        managed = config.managed
        #: Page models taken away since start: conversations still on one move to the default.
        self.retired_models: set[str] = set()
        self.model_store = ModelStore(getattr(config, "models", {}) or {},
                                      reserved=[name for name in config.providers if name not in managed])
        self.mcp_store = McpStore(getattr(config, "mcp_servers", None) or {})
        #: Sign-ins to MCP servers that are under way, by OAuth state.
        self.mcp_flows: dict[str, dict[str, Any]] = {}
        self.folder_store = FolderStore(getattr(config, "folders", None))
        self.machine_store = MachineStore(getattr(config, "machines", None))
        self.plugin_store = PluginStore(getattr(config, "plugin_store", None))
        self.outside_store = OutsideStore()
        self.forge_store = ForgeStore()
        self.shares = share.ShareStore()
        self.triggers = triggers.Desk(self)
        self.terminals = Terminals(getattr(config, "web_terminal", None))
        self.speech_store = SpeechStore(lambda: list(self.model_store.settings()["deny_origins"]))
        self.pairing = Pairing()
        self.file_rules = workspace.FileRules.from_config(getattr(config, "files", None))
        #: Recorded for the security self-check, which has to know how we are exposed.
        self.bound_host: str | None = None
        self.has_token = False
        #: The served certificate (tls.CertManager) when this app listens on https.
        self.certs: Any = None
        self._closing = False
        #: The resident agent, when [superagent] enabled = true (see superagent/webhost.py).
        self.superagent: Any = None

    def start_superagent(self) -> None:
        if not (getattr(self.config, "superagent", None) or {}).get("enabled") or self.superagent is not None:
            return
        from .superagent.webhost import mount
        self.superagent = mount(self)

    def tick_reminders(self) -> int:
        """Send due reminders to idle conversations; returns how many fired."""
        with self.lock:
            convs = list(self.conversations.values())
        fired = 0
        for conv in convs:
            scheduler = conv.harness.ctx.optional("schedule")
            if scheduler is None or conv.running:
                continue
            due = scheduler.take_due()
            if not due:
                continue
            text = "\n".join(f"[提醒 {r.id}] {r.message}" for r in due)
            note = ("This request is a reminder you set earlier with schedule_add; nobody typed it just now. "
                    "Do what it says, then report briefly, in the language and script of the reminder text.")
            if self.send(conv, text, note=note):
                fired += len(due)
            else:   # became busy in between: put them back for the next tick
                for r in due:
                    scheduler.add(r.message, r.due, r.every_minutes, r.remaining, record=False)
        return fired

    def start_reminders(self, interval: float = 15.0) -> None:
        def loop() -> None:
            while not self._closing:
                try:
                    self.tick_reminders()
                    self.plan_desk.recover()
                    self.plan_desk.tick()
                    self.terminals.sweep()
                except Exception as error:  # noqa: BLE001 - the ticker must outlive a bad reminder
                    print(f"[xharness] reminders: {scrub(error)}", file=sys.stderr)
                time.sleep(interval)

        threading.Thread(target=loop, name="xharness-reminders", daemon=True).start()

    def start_resuming(self) -> None:
        """Take up the requests the last stop cut off, without holding up the start."""
        def work() -> None:
            try:
                self.resume_interrupted()
            except Exception as error:  # noqa: BLE001 - the server runs on; the person can press the button
                print(f"[xharness] resuming interrupted work: {scrub(error)}", file=sys.stderr)

        if (getattr(self.config, "sessions", None) or {}).get("auto_resume", True):
            threading.Thread(target=work, name="xharness-resume", daemon=True).start()

    def _model_answers(self) -> bool:
        """The model server may share the machine and start slower than this one."""
        deadline = time.time() + MODEL_WAIT_SECONDS
        while not self._closing:
            if probe_provider(self.config.provider_name, self.config.provider).ok:
                return True
            if time.time() > deadline:
                return False
            time.sleep(10)
        return False

    def resume_interrupted(self) -> int:
        found: list[tuple[str, User | None]] = []
        for owner, _directory in session_owners():
            user = self.users.profile(owner) if owner else None
            if (owner is None) == self.users.enabled or (owner and user is None):
                continue    # nobody's, or an account that was closed
            for entry in SessionLog.list(owner):
                if entry["mtime"] < time.time() - RESUME_WITHIN_SECONDS:
                    break
                turn = turns.interrupted(SessionLog.load(entry["id"], owner))
                if turn is not None and int((turn.opened or {}).get("attempt") or 0) < turns.MAX_ATTEMPTS:
                    found.append((entry["id"], user))
        if not found or not self._model_answers():
            return 0
        resumed = 0
        for session_id, user in found[:MAX_RESUMED]:
            try:
                resumed += self.resume_turn(self.create(resume=session_id, user=user))
            except Exception as error:  # noqa: BLE001 - one that cannot be opened must not stop the others
                print(f"[xharness] could not resume {session_id}: {scrub(error)}", file=sys.stderr)
        return resumed

    def resume_turn(self, conv: Conversation) -> bool:
        """Go on with the request that was cut off."""
        cut = conv.cut_off
        return cut is not None and self.send(conv, cut.text, goal=(cut.opened or {}).get("goal"),
                                             note=(cut.opened or {}).get("note"), again=cut)

    def start_channels(self) -> None:
        """Mount the Telegram bot: the one saved on the web page wins over [channels.telegram].

        A bad [channels.telegram] in the config file is fatal on purpose; a bad saved
        channel is only logged, since an admin can fix it on the page.
        """
        if self.channels.telegram() is None:
            settings = telegram_settings(self.config)
            if settings:
                self.telegram = TelegramBridge(self, settings)
                self.telegram.start()
                print(f"telegram channel on for {len(self.telegram.allowed)} chat(s)", file=sys.stderr)
            return
        self._mount_telegram()

    def _mount_telegram(self) -> None:
        """(Re)start the bridge from the saved channel; called again after every edit to it."""
        with self._telegram_lock:
            old, self.telegram = self.telegram, None
            if old is not None:
                old.stop()
            try:
                settings = self.channels.telegram_settings()
            except ChannelError as error:
                print(f"[xharness] telegram channel not mounted: {error}", file=sys.stderr)
                return
            if not settings:
                return
            bridge = TelegramBridge(self, {**settings, "pairing": True})
            if old is not None:   # keep the chats' conversations and any pairing requests
                bridge.chats, bridge.strangers = old.chats, old.strangers
            bridge.start()
            self.telegram = bridge
            print(f"telegram channel (web) on for {len(bridge.allowed)} chat(s)", file=sys.stderr)

    def _offer_approval(self, chat: int, conv: Any, approval_id: str, text: str) -> bool:
        bridge = self.telegram
        return bool(bridge) and bridge.offer_approval(chat, conv, approval_id, text)

    def notify(self, text: str, chats: list[int] | None = None) -> int:
        """Push a message from another system; returns chats plus channels reached.

        With `chats`, only those Telegram chats of the mounted bot; otherwise every
        channel that asked for "external" (and the config-file bot's chats, if that
        is the bot in use).
        """
        bridge = self.telegram
        if chats is not None:
            return bridge.notify(text, chats) if bridge else 0
        reached = bridge.notify(text) if bridge and self.channels.telegram() is None else 0
        return reached + self.channels.dispatch("external", "xHarness通知", text, wait=True)

    def channel_overview(self) -> dict[str, Any]:
        """The notification page: saved channels (never their secrets) and who asked to pair."""
        config_bot = telegram_settings(self.config)
        bridge = self.telegram
        strangers = ([s for s in sorted(bridge.strangers.values(), key=lambda s: -s["at"]) if s["chat"] not in bridge.allowed]
                     if bridge is not None and bridge.pairing else [])
        return {
            "available": crypto_available(),
            "types": CHANNEL_TYPES,
            "events": CHANNEL_EVENTS,
            "channels": self.channels.list_public(),
            "config_telegram": ({"chats": len(config_bot.get("allowed_chats") or [])}
                                if config_bot and self.channels.telegram() is None else None),
            "telegram_running": bridge is not None,
            "strangers": strangers,
        }

    def access_modes(self) -> list[str]:
        """How much a conversation may do unasked, for the menu under the message box: what the server was
        started with, plus [web] approval_modes."""
        offered = (getattr(self.config, "web", None) or {}).get("approval_modes", DEFAULT_ACCESS_MODES)
        return [mode for mode in APPROVAL_MODES if mode in offered or mode == self.approval_mode]

    def set_access(self, conv: Conversation, mode: str) -> bool:
        """Takes effect at the next action, also in the middle of a task."""
        if mode not in self.access_modes():
            return False
        if conv.agent.options.approval_mode != mode:
            conv.agent.options.approval_mode = mode
            conv.push({"type": "access", "mode": mode})
            session = conv.harness.ctx.optional("session")
            if session:
                session.append({"type": "access", "mode": mode})
        return True

    def mcp_overview(self, viewer: Any) -> dict[str, Any]:
        """The MCP servers as this person sees them; where to import from is the administrator's business."""
        admin = is_admin(viewer)
        rows = self.mcp_store.list(principal_name(viewer))
        if not admin:
            kept = ("name", "label", "external", "auth", "enabled", "signed_in", "signed_in_at")
            rows = [{key: row[key] for key in kept} for row in rows if row["enabled"]]
        return {"admin": admin, "servers": rows, "connectors": offered(rows) if admin else [], "sources": [{"source": f["source"], "label": f["label"]} for f in found_files()]
                if admin else [], "encryption": crypto_available()}

    def mcp_sign_in(self, name: str, owner: str | None, origin: str) -> str:
        """Start a sign-in and remember it until the person comes back; returns the address to send them to."""
        url, state, flow = self.mcp_store.begin(name, owner, origin + MCP_CALLBACK)
        with self.lock:
            now = time.time()
            self.mcp_flows = {key: value for key, value in self.mcp_flows.items() if value["until"] > now}
            if sum(value["user"] == flow["user"] for value in self.mcp_flows.values()) >= MAX_MCP_FLOWS:
                raise McpStoreError("同時進行的登入太多，請先完成或等十分鐘。")
            self.mcp_flows[state] = flow
        return url

    def mcp_finish(self, owner: str | None, answer: dict[str, Any]) -> str:
        """The person is back from the other site. The sign-in counts only for who started it, and once."""
        with self.lock:
            flow = self.mcp_flows.get(str(answer.get("state") or ""))
            if flow is None or flow["user"] != (owner or ""):
                raise McpStoreError("找不到這次登入的紀錄，請回到「外部工具」頁再按一次「登入」。")
            del self.mcp_flows[str(answer["state"])]
        if not answer.get("code"):
            raise McpStoreError(f"登入沒有完成：{str(answer.get('error') or '沒有收到代碼')[:200]}")
        self.mcp_store.finish(flow, str(answer["code"]), str(answer.get("iss") or ""))
        return flow["name"]

    def mcp_import(self, body: dict[str, Any], who: str) -> dict[str, Any]:
        """Servers from another program's settings: a preview without `pick`, the picked ones added with it."""
        text = str(body.get("text") or "")
        rows = parse_settings(text) if text.strip() else read_file(str(body.get("source") or ""))
        taken = {row["name"] for row in self.mcp_store.list(None)}
        pick = body.get("pick")
        if not isinstance(pick, list):
            return {"found": [{"name": row["name"], "where": row.get("url") or os.path.basename(row.get("command") or ""),
                               "headers": sorted(row.get("headers") or {}),
                               "problem": row.get("problem") or ("這是在本機執行的指令，只能在伺服器上用xharness mcp import匯入"
                                                                 if row.get("command") else
                                                                 "已經有同樣代號的伺服器" if row["name"] in taken else "")} for row in rows]}
        added = [add_remote(self.mcp_store, row, who) for row in rows
                 if row["name"] in pick and row.get("url") and not row.get("problem") and row["name"] not in taken]
        return {"ok": True, "added": added}

    def reset_tools(self) -> None:
        """The next look at the tool list builds it anew."""
        probe, self._probe = getattr(self, "_probe", None), None
        if probe is not None:
            probe.dispose()

    def model_overview(self) -> dict[str, Any]:
        """The model page: models added here (never their keys) and the ones from xharness.toml."""
        managed = self.config.managed
        file_models = []
        for name, entry in self.config.providers.items():
            if name in managed:
                continue
            env = str(entry.get("api_key_env") or "")
            mounted = bool(env) and any(os.path.isfile(path) for path in
                                        (os.environ.get(f"{env}_FILE") or "", os.path.join("/run/secrets", env.lower())))
            key_from = ("inline" if entry.get("api_key") else "file" if mounted
                        else "env" if env and os.environ.get(env) else "none")
            file_models.append({"name": name, "model": entry.get("model") or "", "endpoint": endpoint_host(entry.get("base_url")),
                                "where": where_of(entry.get("base_url")), "key_from": key_from})
        return {
            "available": crypto_available(),
            "settings": self.model_store.settings(),
            "presets": [{"id": key, "label": value.get("label") or key, "base_url": value.get("base_url") or "",
                         "api": value.get("api") or "openai", "origin": value.get("origin") or "",
                         "key_hint": value.get("api_key_env") or "", "notes": value.get("notes") or ""}
                        for key, value in PRESETS.items()],
            "origins": ORIGINS,
            "models": self.model_store.list(),
            "file_models": file_models,
            "auxiliary": [{"slot": slot, "label": label, "model": auxiliary_choices(self.config).get(slot, ""),
                           "locked": slot in (getattr(self.config, "auxiliary", None) or {})} for slot, label in SLOTS.items()],
            "usable": list(self.config.providers),
            "default": self.config.provider_name,
            "routed": sorted((self.config.routing or {}).get("models") or {}) if routing_on(self.config) else None,
        }

    def reload_models(self) -> None:
        """Put the page's models into config.providers in place: routers and pickers hold that dict."""
        active = self.model_store.active()
        providers, managed = self.config.providers, self.config.managed
        default_was_managed = self.config.provider_name in managed
        self.retired_models |= managed - set(active)
        self.retired_models -= set(active)
        for name in managed:
            providers.pop(name, None)
        providers.update(active)
        managed.clear()
        managed.update(active)
        if self.config.provider_name in active:
            self.config.provider = active[self.config.provider_name]
        elif default_was_managed and providers:
            self.config.provider_name = next(iter(providers))
            self.config.provider = providers[self.config.provider_name]
        with self.lock:
            convs = list(self.conversations.values())
        for conv in convs:
            with conv.cond:
                if conv.running:
                    continue    # send() catches up before its next request
                self.follow_models(conv)

    def follow_models(self, conv: Conversation) -> None:
        """A conversation on a page model picks up a new key, or moves to the default when it was taken away."""
        name = conv.provider
        if name in self.config.managed:
            entry, llm = self.config.providers[name], conv.harness.ctx.optional("llm")
            if (getattr(llm, "api_key", None), getattr(llm, "model", None), getattr(llm, "base_url", None)) != \
                    (entry.get("api_key"), entry.get("model"), str(entry.get("base_url") or "").rstrip("/")):
                conv.harness.ctx.replace("llm", make_adapter(entry))
            return
        if name not in self.retired_models:
            return
        adapter = make_adapter(self.config.provider)
        conv.harness.ctx.replace("llm", adapter)
        conv.agent.refresh_system_prompt()
        conv.provider = self.config.provider_name
        conv.push({"type": "model", "provider": conv.provider, "model": adapter.model,
                   "note": f"管理者停用了模型{name}，這段對話改用{conv.provider}（{adapter.model}）。"})

    def models_would_remain(self, settings: dict[str, Any] | None = None, without: str = "") -> bool:
        """Would anything be left to answer with after this change?"""
        managed = self.config.managed
        if self.config.provider_name not in managed or any(name not in managed for name in self.config.providers):
            return True
        return any(name != without for name in self.model_store.active(settings))

    def announce(self, conv: Conversation, event: str, detail: str, approval_id: str | None = None) -> int:
        """Tell the notification channels that a task finished, failed or is waiting for a person."""
        seconds = time.time() - conv.started_at if conv.started_at else None
        head = {"done": "任務完成", "error": "任務失敗", "approval": "需要你核准"}[event]
        subject = conv.title or conv.preview or "對話"
        lines = ["・".join(part for part in (f"節點 {self.node_name}", conv.user or "",
                                                f"{int(seconds)} 秒" if seconds is not None else "") if part)]
        url = self.host_url(conv)
        if url:
            lines.append(("到網頁核准：" if event == "approval" else "網頁：") + url)
        try:
            return self.channels.dispatch(event, f"{head}：{subject[:60]}", "\n".join(lines),
                                          detail=scrub(detail).strip()[:800] or "（沒有文字）", seconds=seconds,
                                          skip_telegram=conv.channel == "telegram",
                                          approval=(conv, approval_id) if approval_id else None)
        except Exception as error:  # noqa: BLE001 - a notification must never break the task
            print(f"[xharness] notification failed: {scrub(error)}", file=sys.stderr)
            return 0

    def create(
        self,
        resume: str | None = None,
        extra_system: str | None = None,
        user: User | None = None,
        provider: str | None = None,
        cwd: str | None = None,
        chat: dict[str, Any] | None = None,
        access: str | None = None,
        folders: list[str] | None = None,
        machines: list[str] | None = None,
    ) -> Conversation:
        if resume:
            # A session still open in a live conversation is that conversation: a second
            # one would append to the same log and the two transcripts would interleave.
            with self.lock:
                live = next((c for c in self.conversations.values() if c.session_id == resume
                             and c.user == principal_name(user)), None)
            if live is not None:
                return live
        harness = self.harness_factory(resume, user) if self._factory_takes_user else self.harness_factory(resume)
        session = harness.ctx.optional("session")
        session_id = session.id if session else "-"
        conv_id = secrets.token_hex(6)
        logged = SessionLog.load(resume, principal_name(user)) if resume else []
        initial = messages_from_events(logged)
        chat = (chats.from_events(logged) if resume else chat) or {"kind": "assistant"}
        wanted = access or next((str(e.get("mode")) for e in reversed(logged) if e.get("type") == "access"), "")
        mode = wanted if wanted in self.access_modes() else self.approval_mode
        branched = next((e for e in logged if e.get("type") == "branch"), None)
        side_of = str(branched.get("of")) if branched and branched.get("side") else None
        if side_of:
            extra_system = "\n\n".join(part for part in (extra_system, SIDE_BRIEF) if part)
        opened = {"folders": folders, "machines": machines}
        for kind, names in opened.items():
            added = harness.ctx.optional(kind)
            if added is not None and names:
                added.set(names)
            elif added is not None:
                # Only names are logged; what they open is looked up again, so what was closed stays closed.
                added.names = next((list(e.get("names") or []) for e in reversed(logged) if e.get("type") == kind), [])
        holder: dict[str, Conversation] = {}
        cwd = cwd or workspace.ensure(principal_name(user))
        here = cwd or os.getcwd()
        role = None
        read_by_lead: list[str] = []     # files the lead read, handed to members so they do not start over
        if chat["kind"] in ("colleague", "group"):
            store = harness.ctx.optional("roles")
            # A group is its lead's conversation; resumed old groups without one are led by the first member.
            name = str(chat.get("colleague") or "") if chat["kind"] == "colleague" else \
                str(chat.get("lead") or (chat.get("members") or [""])[0])
            role = store.get(name, here) if store is not None else None
            if role is None:
                raise ValueError(f"找不到同事「{name}」")
            parts = [extra_system, f"## 你是同事「{role.name}」\n\n在這段交談裡，你以「{role.name}」的身分回答，"
                                   f"照下面的說明做事。\n\n{role.prompt}"]
            if chat["kind"] == "group":
                members = [m for m in chat.get("members") or [] if m != role.name]
                found = {m: r.public() for m in members if (r := store.get(m, here)) is not None}
                served = self.config.providers.get(provider or role.model or self.config.provider_name) or {}
                parts.append(chats.lead_brief({**chat, "members": members}, found, served.get("parallel")))
                group_rules = RuleStore()
                parts.append(rules_brief(group_rules.applicable(chat.get("name"))))
                harness.ctx.provide("team", tuple(members))
                # Read when each member starts, so a rule made a minute ago reaches the next piece of work.
                harness.ctx.provide("team_rules", lambda: rules_brief(group_rules.applicable(chat.get("name"))))
                harness.ctx.provide("team_handoff", lambda: chats.handoff_brief(
                    [known for path in read_by_lead if (known := fs.file_lines(path, here))]))
            extra_system = "\n\n".join(part for part in parts if part)
            provider = provider or role.model
        hidden = exclusions(harness.ctx.get("tools"), role, set()) if role is not None else set()
        if chat["kind"] == "group":
            hidden -= {"subagent", "subagent_batch"}    # a lead hands out work whatever its own tool list says
        describer = describer_from_config(self.config)
        #: Calls under way, innermost last. They run one at a time, so an approval, a change
        #: preview or a tool_end belongs to the last one; a run_code program's calls sit on top of it.
        calls: list[int] = []
        #: what the calls under way will have changed, kept in the log once they succeed
        drafts: dict[int, list[dict[str, Any]]] = {}
        numbers = itertools.count(1)

        def tool_start(name: str, args: str) -> None:
            conv = holder["conv"]
            parent = calls[-1] if calls else None
            calls.append(next(numbers))
            conv.push({"type": "tool_start", "call": calls[-1], "parent": parent, "name": name, "args": args[:2000],
                       "usage": conv.usage()})
            if name == "read" and chat["kind"] == "group":
                try:
                    path = str(json.loads(args or "{}").get("path") or "")
                except (ValueError, AttributeError):
                    path = ""
                if path and path not in read_by_lead:
                    read_by_lead.append(path)
            try:
                # Without accounts there is no per-user workspace and the agent
                # works in the server's directory.
                changes = preview_changes(name, args, here)
            except Exception as error:  # noqa: BLE001 - a preview is cosmetic and must never stop the task
                print(f"[xharness] change preview failed: {error}", file=sys.stderr)
                changes = []
            drafts[calls[-1]] = [{"type": "change", "tool": name, **change} for change in changes]
            for change in drafts[calls[-1]]:
                conv.push({**change, "call": calls[-1]})

        def tool_end(name: str, output: str, is_error: bool) -> None:
            conv, call = holder["conv"], calls.pop()
            conv.push({"type": "tool_end", "call": call, "name": name, "ok": not is_error, "output": output[:2000]})
            changes, log = drafts.pop(call, []), conv.harness.ctx.optional("session")
            if log and changes and not is_error:
                log.append(*changes)

        def ask(question: str, options: list[dict[str, str]], meta: dict[str, str] | None = None) -> str | None:
            conv = holder["conv"]
            meta = meta or {}
            question_id = secrets.token_hex(4)
            pending = Question(question=question, options=options, who=str(meta.get("who") or ""),
                               agent=str(meta.get("agent") or ""), about=str(meta.get("about") or ""))
            conv.questions[question_id] = pending
            if pending.agent:
                conv.set_work(pending.agent, state="waiting", about=pending.about)
            conv.push({"type": "question", **pending.public(question_id)})
            if pending.who:
                self.announce(conv, "approval", f"組員「{pending.who}」需要你判斷：{question}")
            pending.event.wait(QUESTION_TIMEOUT_SECONDS)
            pending.settled = True
            if pending.agent:
                conv.set_work(pending.agent, state="running")
                log = conv.harness.ctx.optional("session")
                if log:
                    log.append({"type": "judgement", "who": pending.who, "about": pending.about,
                                "answered": pending.answer is not None, "waited": round(time.time() - pending.created)})
            conv.push({"type": "question_resolved", "id": question_id, "answer": pending.answer})
            return pending.answer

        def prompt(summary: str) -> bool:
            conv = holder["conv"]
            approval_id = secrets.token_hex(4)
            approval = Approval(summary=summary)
            conv.approvals[approval_id] = approval
            conv.push({"type": "approval_request", "id": approval_id, "call": calls[-1] if calls else None, "summary": summary})
            self.announce(conv, "approval", summary, approval_id)
            approval.event.wait(APPROVAL_TIMEOUT_SECONDS)
            if approval.decision is None:
                approval.decision = False   # unanswered in time is a refusal, not still waiting
            decision = approval.decision
            conv.push({"type": "approval_resolved", "id": approval_id, "allowed": decision})
            return decision

        agent = Agent(
            harness.ctx,
            AgentOptions(
                cwd=cwd,
                # The operator's AGENTS.md lives where the server was started;
                # with per-user workspaces nobody would see it otherwise.
                site_instructions_dir=os.getcwd(),
                system_prompt=self.config.system_prompt,
                system_suffix=extra_system,
                max_turns=self.config.max_turns or AgentOptions.max_turns,
                approval_mode=mode,
                project_instructions=self.config.project_instructions,
                prompt=prompt,
                ask=ask,
                unasked=lambda: holder["conv"].agent.options.approval_mode != "prompt",
                initial_messages=initial,
                compaction=getattr(self.config, "compaction", None) or {"auto": True, "threshold": 0.8},
                describe_image=describer[1] if describer else None,
                describer_name=describer[0] if describer else "",
                on_delta=lambda text: holder["conv"].push({"type": "delta", "text": text}),
                on_tool_start=tool_start,
                on_tool_end=tool_end,
                exclude_tools=hidden,
            ),
        )
        conv = Conversation(conv_id, harness, agent, session_id, principal_name(user))
        conv.chat = chat
        conv.side_of = side_of
        if chat["kind"] == "channel":
            conv.channel = "telegram"
        holder["conv"] = conv
        if session and not resume and chat["kind"] != "assistant":
            session.append({"type": "chat", **chat})
        if session and access and mode != self.approval_mode:
            session.append({"type": "access", "mode": mode})
        for kind, names in opened.items():
            if session and names and harness.ctx.optional(kind) is not None:
                session.append({"type": kind, "names": harness.ctx.get(kind).names})
        harness.ctx.on("agent/review", lambda record: conv.push(
            {"type": "review", "call": calls[-1] if calls else None, **record}))

        def child_start(payload: Any) -> None:
            name, task = str(payload.get("name")), str(payload.get("task") or "")
            conv.children[name] = task
            conv.push({"type": "subagent_start", "name": payload.get("name"), "task": task[:600],
                       "role": str(payload.get("role") or "")})
            if chat["kind"] != "group" or payload.get("parent") != "main":
                return
            with conv.work_lock:
                item = {"id": len(conv.work) + 1, "turn": conv.requests, "agent": name, "who": str(payload.get("role") or name),
                        "task": task[:WORK_TASK_CHARS], "state": "running", "about": "", "start": time.time(), "end": None}
                conv.work.append(item)
            conv.push({"type": "work", **item})
            if session:
                session.append({"type": "work", **item})

        def child_end(payload: Any) -> None:
            name = str(payload.get("name"))
            conv.children.pop(name, None)
            conv.push({"type": "subagent_end", "name": payload.get("name"), "ok": bool(payload.get("ok")),
                       "answer": str(payload.get("answer") or "")[:WORK_ANSWER_CHARS]})
            if chat["kind"] != "group":
                return
            answer = str(payload.get("answer") or "")
            saved = save_member_result(here, session_id, conv, name, answer) if answer else {}
            item = conv.set_work(name, state="done" if payload.get("ok") else "failed", end=time.time(), **saved)
            if item is not None and session:
                session.append({"type": "work", **item})
            # Only what the member wrote counts as following a rule, not the decisions recorded after it.
            used = RuleStore().record_hits(rules_cited(answer.split(DECIDED)[0]))
            if used:
                for rule_id in used:
                    conv.rules_applied[rule_id] = conv.rules_applied.get(rule_id, 0) + 1
                conv.push({"type": "rules_applied", "counts": dict(conv.rules_applied)})
                if session:
                    session.append({"type": "rules-applied", "ids": used})

        harness.ctx.on("subagent/start", child_start)
        harness.ctx.on("subagent/end", child_end)
        harness.ctx.on("subagent/step", lambda info: conv.push({"type": "subagent_step", **info}))
        # Team-against-team halls: hosted here, joined from anywhere that can reach this address.
        harness.ctx.provide("halls", self.halls)
        harness.ctx.provide("host_url", lambda: self.host_url(conv))
        harness.ctx.provide("plan_sink", self.plan_desk.sink(conv))
        harness.ctx.provide("node_name", self.node_name)
        harness.ctx.on("router/decision", lambda info: conv.push({"type": "route", **info}))
        for state in ("invite", "joined"):
            harness.ctx.on(f"discussion/{state}", lambda info, state=state: conv.push({"type": "discussion", "state": state, **info}))
        live = harness.ctx.optional("agents")
        if live is not None:
            harness.ctx.on("agents/changed", lambda _info: conv.push({"type": "agents", "items": live.public()}))
        for state in ("start", "turn", "end"):
            harness.ctx.on(f"discussion/{state}", lambda info, state=state: conv.push(
                {"type": "discussion", "state": state, **{k: v for k, v in info.items() if k != "ts"}}))
        harness.ctx.on("jobs/changed", lambda job: conv.push({"type": "job", **job}))

        def pictures(info: dict[str, Any]) -> None:
            conv.push({"type": "pictures", **info})
            if session := harness.ctx.optional("session"):
                session.append({"type": "pictures", **info})

        harness.ctx.on("pictures/found", pictures)
        harness.ctx.on("workflow/start", lambda info: conv.push({"type": "workflow", "state": "start", "steps": info["steps"]}))
        harness.ctx.on("workflow/end", lambda info: conv.push({"type": "workflow", "state": "end", "ok": info["ok"]}))
        scheduler = harness.ctx.optional("schedule")
        if scheduler is not None:
            scheduler.deliverable = True    # this server delivers them (see tick_reminders)
            scheduler.on_change = lambda items: conv.push({"type": "reminders", "items": items})
            if resume:
                scheduler.restore(SessionLog.load(resume, principal_name(user)))
        harness.ctx.on("agent/compacted", lambda result: conv.push({
            "type": "compacted", "reason": result["reason"], "replaced": result["replaced"],
            "kept": result["kept"], "summary": result["summary"]}))
        conv.provider = "auto" if harness.ctx.optional("router") is not None else self.config.provider_name
        if provider and provider != conv.provider:
            outcome = switch_model(self._command_host(conv, user), provider)
            if not outcome.ok:
                raise ValueError(outcome.text)
            conv.provider = provider
        if logged and chat["kind"] == "group":
            restore_work(conv, logged)
        if logged:
            own = [turn for turn in turns.split(logged) if not logged[turn.start].get("inherited")]
            conv.requests = len(turns.split(logged))
            conv.preview = own[0].text[:80] if own else ""
            # A colleague's or group's name is only held in memory when opened, so after a restart it comes from the log.
            conv.title = session_summary(session_id, principal_name(user))["title"] or (
                str(chat.get("name") or "") if chat["kind"] in ("colleague", "group") else "")
            conv.cut_off = turns.interrupted(logged)
            for event in turns.replay(logged):
                conv.push(event)
        with self.lock:
            self.conversations[conv_id] = conv
        return conv

    def get(self, conv_id: str) -> Conversation | None:
        with self.lock:
            return self.conversations.get(conv_id)

    def visible(self, conv: Conversation, viewer: Any) -> bool:
        """A signed-in person sees their own conversations; admins see everyone's."""
        if not self.users.enabled or is_admin(viewer):
            return True
        return conv.user == principal_name(viewer)

    def list(self, viewer: Any = OPERATOR) -> list[dict[str, Any]]:
        with self.lock:
            convs = sorted(self.conversations.values(), key=lambda c: c.created, reverse=True)
        return [conv.summary() for conv in convs if self.visible(conv, viewer)]

    def save_images(self, conv: Conversation, items: Any) -> list[str]:
        if not isinstance(items, list) or not items:
            return []
        return save_images([i for i in items if isinstance(i, dict)], conv.agent.options.cwd or os.getcwd())

    def send(self, conv: Conversation, text: str, images: list[str] | None = None,
             goal: dict[str, Any] | None = None, note: str | None = None, keep_work: bool = False,
             work: Callable[[], str] | None = None, resumable: bool = True, again: turns.Turn | None = None) -> bool:
        """keep_work: this request works on the members' results of the last one (integrating them again),
        so those pieces of work stay on the board instead of being cleared for a new request.
        work: run this instead of the agent (a meeting opened from the plan page), shown as `text`.
        resumable: a request cut off by a restart may be taken up again; False where the sender has its own way.
        again: this is that request, going on."""
        with conv.cond:
            if conv.running:
                return False
            conv.running = True
            conv.started_at = time.time()
        self.follow_models(conv)
        conv.preview = text[:80]
        kept = conv.current_work() if keep_work or again else []
        conv.cut_off = None
        if again is None:
            conv.requests += 1
        turn = conv.requests
        session = conv.harness.ctx.optional("session")
        with conv.work_lock:
            for item in kept:
                item["turn"] = turn
        for item in kept:
            if session:
                session.append({"type": "work", **item})
        if session:
            session.append({"type": "turn-start", "turn": turn, "text": text, "pid": os.getpid(),
                            "resumable": resumable and work is None and conv.chat["kind"] != "channel",
                            **({"goal": goal} if goal else {}), **({"note": note} if note else {}),
                            **({"attempt": int((again.opened or {}).get("attempt") or 0) + 1} if again else {})})
        if again:
            conv.push({"type": "resumed", "turn": turn})
        else:
            conv.push({"type": "user", "text": text, "turn": turn, "images": len(images or []), "goal": bool(goal),
                       "reminder": bool(note), "keep_work": bool(kept)})
        before = SessionLog.load(session.id, conv.user) if again and session else []
        started = bool(again and before and turns.begun(before, again))
        # What was made before the restart belongs to this request too.
        asked = (turns.when(before[again.start]) if again and before else None) or conv.started_at or time.time()

        def run() -> None:
            finished = False
            try:
                cwd = conv.agent.options.cwd or os.getcwd()
                attached, files, pictures = expand_mentions(text, cwd, folder_roots(conv))
                if files:
                    conv.push({"type": "attached", "files": files})
                if work is not None:
                    answer = work()
                elif goal is not None:
                    answer = run_goal(conv.agent, text, int(goal.get("rounds") or 0) or 5, on_event=conv.push,
                                      note=RESUME_NOTE if started else "")
                elif started:
                    answer = conv.agent.run(RESUME_TEXT, extra_context=RESUME_NOTE)
                else:
                    extra = "\n\n".join(part for part in (note, attached) if part) or None
                    answer = conv.agent.run(text, extra_context=extra, images=(images or []) + pictures)
                spent = self._end_turn(conv, "stopped" if work is None and conv.agent.stop_requested else "done")
                made = delivered(cwd, asked, answer)
                if made:
                    conv.push({"type": "files", "items": made})
                    log = conv.harness.ctx.optional("session")
                    if log:
                        log.append({"type": "files", "items": made})
                conv.push({"type": "done", "answer": answer, "usage": conv.usage(), "turn": turn, "spent": spent})
                self.announce(conv, "done", answer)
                self.plan_desk.task_finished(conv, turn, answer)
                finished = True
            except Exception as error:  # noqa: BLE001 - surfaced to the browser
                # An exception often repeats the URL or header that failed, which
                # is exactly where a token would be.
                detail = scrub(f"{type(error).__name__}: {error}")
                session = conv.harness.ctx.optional("session")
                if session:
                    kind = "budget-stop" if isinstance(error, BudgetExceeded) else "error"
                    session.append({"type": kind, "message": detail[:500]})
                self._end_turn(conv, "error")
                conv.push({"type": "error", "message": detail, "usage": conv.usage()})
                self.announce(conv, "error", detail)
                self.plan_desk.task_finished(conv, turn, "", detail)
            finally:
                with conv.cond:
                    conv.running = False
                    conv.children.clear()
                    conv.cond.notify_all()
            # Naming asks the model once more; the next message must not have to wait for it.
            if finished and not conv.title and (getattr(self.config, "sessions", None) or {}).get("auto_title", True):
                self._name(conv, text)

        threading.Thread(target=run, name=f"xharness-web-{conv.id}", daemon=True).start()
        return True

    def _end_turn(self, conv: Conversation, state: str) -> dict[str, Any] | None:
        """Mark the request finished; returns what it took. While the server closes nothing is marked:
        what fails then was cut off, not finished."""
        session = conv.harness.ctx.optional("session")
        if session is None or self._closing:
            return None
        session.append({"type": "turn-end", "state": state})
        try:
            return turns.spent(turns.timeline(SessionLog.load(session.id, conv.user))["turns"][-1])
        except (OSError, IndexError):
            return None     # the log could not be written; that was already reported

    def branch(self, conv: Conversation, user: User | None, upto: int | None = None, side: str = "") -> Conversation:
        """A new conversation that starts from this one's first `upto` requests (all by default).
        `side` opens a side conversation with that as its first request."""
        session = conv.harness.ctx.optional("session")
        if session is None:
            raise chats.ChatError("這台伺服器沒有保存交談，不能分支")
        if side and conv.side_of:
            raise chats.ChatError("側欄對話裡不能再開側欄對話")
        logged = SessionLog.load(session.id, conv.user)
        try:
            kept = turns.branch(logged, upto)
        except ValueError:
            raise chats.ChatError("找不到要接續的那一則") from None
        chat = dict(conv.chat)
        if chat["kind"] == "channel":
            chat = {"kind": "assistant"}
        elif chat["kind"] == "group" and side:      # asking on the side is a word with the lead, not work for the group
            lead = str(chat.get("lead") or (chat.get("members") or [""])[0])
            chat = {"kind": "colleague", "name": lead, "colleague": lead}
        if side:
            kept = [{**event, "inherited": True} for event in kept if event.get("type") != "work"]
        title = clean_title(side) if side else clean_title(f"{conv.title or conv.preview or '交談'}（分支）")
        opened = {kind: conv.harness.ctx.optional(kind) for kind in ("folders", "machines")}
        log = SessionLog(None, conv.user)
        log.append(*({k: v for k, v in event.items() if k != "ts"} for event in logged if event.get("type") == "meta"),
                   *([{"type": "chat", **chat}] if chat["kind"] != "assistant" else []), *kept,
                   {"type": "branch", "of": conv.session_id, "title": conv.title or conv.preview, "turn": upto, "side": bool(side)},
                   {"type": "access", "mode": conv.agent.options.approval_mode},
                   *({"type": kind, "names": added.names} for kind, added in opened.items() if added is not None and added.names),
                   {"type": "title", "title": title})
        known = conv.provider == "auto" or conv.provider in self.config.providers
        try:
            made = self.create(resume=log.id, user=user, provider=conv.provider if known else None)
        except Exception:
            delete_session(log.id, conv.user)
            raise
        made.origin = conv.origin
        if side:
            self.send(made, side)
        return made

    def use_opened(self, conv: Conversation, kind: str, names: Any) -> list[str]:
        """Which opened folders or machines this conversation may use, from its next request on."""
        added = conv.harness.ctx.optional(kind)
        if added is None:
            raise FolderError("這台伺服器沒有開放這項功能。")
        with conv.cond:
            if conv.running:
                raise FolderError("任務還在進行，等它結束再改。")
            chosen = added.set(names)
        conv.agent.refresh_system_prompt()
        session = conv.harness.ctx.optional("session")
        if session:
            session.append({"type": kind, "names": chosen})
        conv.push({"type": kind, "names": chosen})
        return chosen

    def folders(self, viewer: Any) -> dict[str, Any]:
        """The folders this person may add; an administrator also sees where each is and who may use it."""
        name, admin = principal_name(viewer), is_admin(viewer)
        usable = [{"name": f.name, "write": f.write} for f in self.folder_store.list(name) if f.usable()]
        return {"usable": usable, "admin": admin,
                "all": [folder.public() for folder in self.folder_store.list()] if admin else []}

    def machines(self, viewer: Any) -> dict[str, Any]:
        """The machines this person may add; an administrator also sees where each is and who may use it."""
        admin = is_admin(viewer)
        return {"usable": [{"name": m.name, "write": m.run} for m in self.machine_store.list(principal_name(viewer))], "admin": admin,
                "all": [machine.public() for machine in self.machine_store.list()] if admin else []}

    def plugin_overview(self) -> dict[str, Any]:
        """What the plugin page shows. Plugins written into xharness.toml are listed, not managed, here."""
        return {"plugins": self.plugin_store.list(), "sources": self.plugin_store.sources(), "agents": self.outside_store.list(),
                "configured": [{"id": str(row.get("id") or ""), "on": not row.get("disabled")} for row in self.config.plugins]}

    def plugin_action(self, action: str, body: dict[str, Any], who: str) -> tuple[dict[str, Any], str]:
        """One change from the plugin page: (the answer, what to write in the audit log)."""
        store, plugin_id = self.plugin_store, str(body.get("id") or "")[:48]
        if action == "market":
            return store.market(), ""
        if action in ("upload", "install"):
            if action == "upload":
                try:
                    data = base64.b64decode(str(body.get("data") or ""), validate=True)
                except ValueError:
                    raise PluginError("檔案沒有完整傳上來，請再試一次。") from None
                row = store.install(data, who, str(body.get("name") or "上傳的檔案")[:120])
            else:
                row = store.install_offer(str(body.get("source") or ""), plugin_id, str(body.get("version") or ""), who)
            result: dict[str, Any] = {"plugin": row}
            detail = f"{row['id']} {row['version']} {row['digest'][:16]}"
        elif action in ("enable", "disable"):
            store.set_enabled(plugin_id, action == "enable")
            result, detail = {}, plugin_id
        elif action == "remove":
            store.remove(plugin_id)
            result, detail = {}, plugin_id
        elif action == "source-add":
            detail = str(body.get("url") or "")[:200]
            result = {"name": store.add_source(body.get("url"), check_ca_pem(body.get("ca_pem")))["name"]}
        elif action == "source-remove":
            detail = str(body.get("url") or "")[:200]
            store.remove_source(str(body.get("url") or ""))
            result = {}
        elif action == "agent":
            form = body.get("form") if isinstance(body.get("form"), dict) else {}
            self.outside_store.save(plugin_id, form)
            result, detail = {}, f"{plugin_id} {'開' if form.get('enabled') else '關'} {'可改' if form.get('write') else '只讀'}"
        else:
            raise PluginError("沒有這個動作。")
        self.reset_tools()
        if action in ("enable", "upload", "install"):
            self.tools(None)        # loads it once now, so a plugin that will not start says so on this page
        return {"ok": True, **result}, detail

    def _name(self, conv: Conversation, request: str) -> None:
        """Title the conversation from its first request, with its own model."""
        try:
            title = generate_title(conv.harness.ctx, request)
        except Exception as error:  # noqa: BLE001 - a title is a convenience
            print(f"[xharness] title failed: {scrub(error)}", file=sys.stderr)
            return
        if title and not conv.title:
            self.set_title(conv, title)

    def set_title(self, conv: Conversation, title: str) -> None:
        conv.title = clean_title(title)
        session = conv.harness.ctx.optional("session")
        if session:
            session.append({"type": "title", "title": conv.title})
        conv.push({"type": "title", "title": conv.title})

    def rate(self, conv: Conversation, turn: int | None, rating: str | None, note: str = "") -> int | None:
        """Rate the reply to request number `turn` (default: the latest). The
        rating is a record for people, kept out of what the model sees."""
        turn = turn or conv.requests
        if not turn or turn > conv.requests or rating not in ("up", "down", None):
            return None
        session = conv.harness.ctx.optional("session")
        if session:
            session.append({"type": "feedback", "turn": turn, "rating": rating, "note": str(note or "")[:MAX_FEEDBACK_NOTE]})
        if rating:
            conv.ratings[turn] = rating
        else:
            conv.ratings.pop(turn, None)
        return turn

    def _command_host(self, conv: Conversation, user: Any) -> CommandHost:
        allowed = tuple(getattr(user, "allowed_providers", ()) or ())
        return CommandHost(
            agent=conv.agent, ctx=conv.harness.ctx, config=self.config, running=conv.running,
            allowed_providers=allowed,
            model_switch=bool((getattr(self.config, "web", None) or {}).get("model_switch", True)),
            set_title=lambda title: self.set_title(conv, title),
            get_title=lambda: conv.title,
            rate=lambda rating, note: self.rate(conv, None, rating, note),
        )

    def command(self, conv: Conversation, line: str, user: Any) -> CommandResult | None:
        result = dispatch_command(self._command_host(conv, user), line, surface="web")
        if result is not None:
            session = conv.harness.ctx.optional("session")
            if session:
                session.append({"type": "command", "line": line[:200], "ok": result.ok})
            if result.ok and "plan_mode" in result.data:
                conv.push({"type": "plan", "on": result.data["plan_mode"]})
            if result.ok and result.data.get("provider"):
                conv.provider = result.data["provider"]
                conv.push({"type": "model", "provider": conv.provider, "model": result.data.get("model")})
        return result

    def models(self, user: Any) -> dict[str, Any]:
        allowed = tuple(getattr(user, "allowed_providers", ()) or ())
        return {
            "default": "auto" if routing_on(self.config) else self.config.provider_name,
            "switchable": bool((getattr(self.config, "web", None) or {}).get("model_switch", True)),
            "providers": providers_for(self.config, allowed),
            # A model that describes images for models that cannot see (see vision.py).
            "describer": str((getattr(self.config, "vision", None) or {}).get("provider") or ""),
        }

    def skills(self, user: Any) -> list[dict[str, str]]:
        from .skills import SkillStore

        store = SkillStore(getattr(self.config, "skills", None))
        return [{"name": s.name, "description": s.description, "source": s.source}
                for s in store.discover(workspace.ensure(principal_name(user)) or os.getcwd())]

    def host_url(self, conv: Conversation) -> str:
        """Where other conversations reach this node: [web] public_url, else how the person reached it."""
        configured = str((getattr(self.config, "web", None) or {}).get("public_url") or "").rstrip("/")
        return configured or conv.origin

    def roles(self, user: Any) -> list[dict[str, Any]]:
        from .roles import RoleStore

        store = RoleStore(getattr(self.config, "agents", None), providers=self.config.providers,
                          allowed=tuple(getattr(user, "allowed_providers", ()) or ()))
        return [r.public() for r in store.discover(workspace.ensure(principal_name(user)) or os.getcwd())]

    def colleagues(self, user: Any) -> dict[str, Any]:
        """The colleague page: everyone this person can talk to, and what a new one may use."""
        from .roles import AVATAR_COLORS, AVATAR_EYES, AVATAR_SHAPES

        own, shared = self._colleague_roots(user)
        items = []
        for role in self._role_store(user).discover(workspace.ensure(principal_name(user)) or os.getcwd()):
            row = role.public()
            row["prompt"] = role.prompt
            folder = os.path.dirname(role.path)
            row["editable"] = folder == own or (shared is not None and folder == shared)
            row["shared"] = folder != own
            items.append(row)
        usable = [p for p in providers_for(self.config, tuple(getattr(user, "allowed_providers", ()) or ()))
                  if p["name"] != "auto"]
        tools = sorted(t["name"] for t in self.tools(user)["tools"])
        return {"items": items, "models": usable, "shapes": list(AVATAR_SHAPES), "colors": list(AVATAR_COLORS),
                "eyes": list(AVATAR_EYES),
                "tools": tools, "can_share": shared is not None}

    def _role_store(self, user: Any) -> Any:
        from .roles import RoleStore

        return RoleStore(getattr(self.config, "agents", None), providers=self.config.providers,
                         allowed=tuple(getattr(user, "allowed_providers", ()) or ()))

    def _colleague_roots(self, user: Any) -> tuple[str, str | None]:
        """(this person's own folder, the folder everyone shares if this person may write it)."""
        from .roles import ROLE_DIR
        from .session import harness_home

        own = os.path.join(workspace.ensure(principal_name(user)) or os.getcwd(), ".xharness", ROLE_DIR)
        shared = os.path.join(harness_home(), ROLE_DIR) if is_admin(user) else None
        return own, shared

    def save_colleague(self, user: Any, body: dict[str, Any]) -> dict[str, Any]:
        from .roles import RoleError, delete_role, save_role

        own, shared = self._colleague_roots(user)
        root = shared if body.get("shared") and shared is not None else own
        if body.get("action") == "delete":
            if not delete_role(root, str(body.get("name") or "")):
                raise RoleError("找不到這位同事，或你不能刪除他")
            return {"ok": True}
        model = str(body.get("model") or "")
        usable = {p["name"] for p in providers_for(self.config, tuple(getattr(user, "allowed_providers", ()) or ()))}
        if model and model not in usable - {"auto"}:
            raise RoleError("只能選你可以用的模型")
        tools = body.get("tools")
        if tools:
            known = {t["name"] for t in self.tools(user)["tools"]}
            if not isinstance(tools, list) or not set(tools) <= known:
                raise RoleError("工具清單裡有不認得的工具")
        replace = str(body.get("replace") or "") or None
        save_role(root, body, replace)
        return {"ok": True, "name": str(body.get("name") or "").strip()}

    def chat_list(self, viewer: Any) -> dict[str, Any]:
        """Every chat of this person, newest first; colleagues never talked to are listed too."""
        owner = principal_name(viewer)
        roles = {r.name: r for r in self._role_store(viewer).discover(workspace.ensure(owner) or os.getcwd())}
        colleagues = {name: role.public() for name, role in roles.items()}
        seen = chats.SeenStore(owner).load()
        rows: dict[str, dict[str, Any]] = {}
        for entry in SessionLog.list(owner)[:200]:
            summary = session_summary(entry["id"], owner)
            chat = summary["chat"] or {"kind": "assistant"}
            if chat["kind"] == "assistant" and not (summary["last"] or summary["preview"]):
                continue    # opened and left without a word
            rows[entry["id"]] = {"session": entry["id"], "conv": None, "chat": chat, "title": summary["title"],
                                 "last": summary["last"] or summary["preview"], "time": entry["mtime"],
                                 "state": "idle", "pending": 0, "side_of": summary["side_of"], "sides": [], "folder": summary["folder"]}
        with self.lock:
            live = [c for c in self.conversations.values() if c.user == owner]
        for conv in live:
            info = conv.summary()
            if conv.chat["kind"] == "assistant" and not conv.requests:
                continue    # an empty new task is not a chat yet
            row = rows.get(conv.session_id) or {"session": conv.session_id, "last": conv.preview, "side_of": conv.side_of, "sides": []}
            row.update({"conv": conv.id, "chat": conv.chat, "title": conv.title or row.get("title", ""),
                        "time": max(conv.last_activity, float(row.get("time") or 0)), "state": info["state"],
                        "folder": next(iter(info["folders"]), ""),
                        "pending": len(info["pending_approvals"]) + len(info["pending_questions"])})
            last = next((e for e in reversed(conv.events) if e.get("type") in ("done", "user")), None)
            if last:
                row["last"] = plain_line(last.get("answer") or last.get("text") or "")
            rows[conv.session_id] = row
        for row in sorted(rows.values(), key=lambda r: float(r["time"] or 0)):
            parent = rows.get(row["side_of"] or "")
            if parent is not None:      # a side conversation waiting for the person shows on the one it belongs to
                parent["sides"].append({k: row[k] for k in ("session", "conv", "title", "last", "state", "pending")})
                parent["pending"] += row["pending"]
        talked = set()
        for row in rows.values():
            chat = row["chat"]
            row["section"] = chats.section_of(chat, colleagues)
            if chat["kind"] == "assistant":
                row["section"] = row.pop("folder", "") or row["section"]
            row["unread"] = row["time"] > seen.get(row["session"], 0) + 1 and row["state"] == "idle" and bool(row.get("last"))
            if chat["kind"] == "colleague":
                talked.add(chat.get("colleague"))
                row["colleague"] = colleagues.get(chat.get("colleague") or "")
            elif chat["kind"] == "group":
                row["members"] = [colleagues.get(m) or {"name": m, "missing": True} for m in chats.people(chat)]
        items = sorted((r for r in rows.values() if not r["side_of"]),
                       key=lambda r: (-int(r["pending"] > 0), -float(r["time"] or 0)))
        for name, info in colleagues.items():
            if name not in talked:
                path = roles[name].path
                since = os.path.getmtime(path) if os.path.isfile(path) else None
                items.append({"session": None, "conv": None, "chat": {"kind": "colleague", "name": name, "colleague": name},
                              "colleague": info, "section": chats.section_of({"kind": "colleague", "colleague": name}, colleagues),
                              "title": "", "last": "", "time": None, "since": since, "state": "idle", "pending": 0,
                              "unread": False})
        sections = list(dict.fromkeys(["助手", "群組"] + [i["section"] for i in items] + ["外部頻道"]))
        # The desk badge is drawn from this poll, so plan items count here too and it has one source.
        return {"sections": sections, "items": items, "limits": {"members": [chats.MIN_MEMBERS, chats.MAX_MEMBERS]},
                "plan_waiting": len(self.plan_desk.waiting(owner))}

    def delete_chats(self, viewer: Any, sessions: Any) -> int:
        """Remove the viewer's own chats; a chat still at work is refused so its log is not rewritten."""
        if not isinstance(sessions, list) or not 1 <= len(sessions) <= MAX_DELETE_CHATS:
            raise chats.ChatError(f"一次刪除1到{MAX_DELETE_CHATS}段交談")
        owner = principal_name(viewer)
        ids = list(dict.fromkeys(str(s) for s in sessions))
        ids += [entry["id"] for entry in SessionLog.list(owner)
                if entry["id"] not in ids and session_summary(entry["id"], owner)["side_of"] in ids]
        with self.lock:
            live = [c for c in self.conversations.values() if c.user == owner and c.session_id in ids]
            if any(c.running for c in live):
                raise chats.ChatError("有交談還在進行，先按停止再刪除")
            for conv in live:
                self.conversations.pop(conv.id, None)
        for conv in live:       # its background jobs, shells, reminders and browser tabs end here
            if session := conv.harness.ctx.optional("session"):
                session.closed = True
            conv.harness.dispose()
        self.shares.drop(owner, ids)
        return sum(delete_session(session_id, owner) for session_id in ids)

    def open_chat(self, user: Any, body: dict[str, Any]) -> Conversation:
        owner = user if isinstance(user, User) else None
        roles = {r.name: r.public() for r in self._role_store(user).discover(workspace.ensure(principal_name(user)) or os.getcwd())}
        kind = str(body.get("kind") or "assistant")
        if kind == "colleague":
            spec = chats.colleague_spec(body.get("colleague"), roles)
        elif kind == "group":
            usable = {p["name"] for p in providers_for(self.config, tuple(getattr(user, "allowed_providers", ()) or ()))
                      if p.get("hosting") == "self-hosted"}
            spec = chats.group_spec(body, roles, usable)
        elif kind == "assistant":
            spec = None
        else:
            raise chats.ChatError("不認得這種交談")
        conv = self.create(user=owner, chat=spec, access=str(body.get("access") or ""))
        if spec:
            conv.title = spec["name"]
            conv.push({"type": "chat", **spec})
        return conv

    def agents_action(self, conv: Conversation, body: dict[str, Any]) -> int:
        """Stop one agent (stop: id), a discussion (room: id) or all of this conversation's agents."""
        live = conv.harness.ctx.optional("agents")
        if live is None:
            return 0
        if body.get("all"):
            return live.stop_all()
        if body.get("room"):
            return live.stop_room(str(body["room"]))
        return int(live.stop(str(body.get("stop") or "")))

    def approve(self, conv: Conversation, approval_id: str, allow: bool) -> bool:
        approval = conv.approvals.get(approval_id)
        if approval is None or approval.decision is not None:
            return False
        approval.decision = allow
        approval.event.set()
        return True

    def answer(self, conv: Conversation, question_id: str, text: str) -> bool:
        """Settle a pending question. The raw reply goes to the tool, which maps a
        bare option number to its label and caps the length."""
        pending = conv.questions.get(question_id)
        if pending is None or pending.settled or not str(text or "").strip():
            return False
        pending.answer = str(text)
        pending.settled = True
        pending.event.set()
        return True

    def decide(self, conv: Conversation, question_id: str, text: str, rule: dict[str, Any]) -> dict[str, Any] | None:
        """Answer a question and keep the judgement as a rule ({"text", "scope": "group"|"all"});
        the member is told the rule it now follows. A rule that cannot be saved raises RuleError and
        leaves the question open. None when there was nothing to answer."""
        pending = conv.questions.get(question_id)
        if pending is None or pending.settled or not str(text or "").strip():
            return None
        group = conv.chat.get("name") if conv.chat.get("kind") == "group" else None
        made = RuleStore().add(rule.get("text"), conv.user or "",
                               groups=[group] if group and rule.get("scope") != "all" else [],
                               source={"chat": conv.title or group or "", "session": conv.session_id,
                                       "about": pending.about, "question": pending.question, "answer": str(text)})
        conv.push({"type": "rule_added", "rule": made})
        self.answer(conv, question_id, f"{text}\n（使用者把這次判斷記成規則{made['id']}：{made['text']}。之後同樣情況照辦，不必再問。）")
        return made

    def rules(self, viewer: Any) -> dict[str, Any]:
        """Every rule, with whether this viewer may change it, and the group names they could apply to."""
        who, admin = principal_name(viewer) or "", is_admin(viewer)
        items = [{**r, "mine": r.get("author") == who, "can_edit": admin or r.get("author") == who}
                 for r in RuleStore().load()]
        groups = sorted({str(row["chat"].get("name")) for row in self.chat_list(viewer)["items"]
                         if row["chat"].get("kind") == "group" and row["chat"].get("name")})
        return {"items": items, "groups": groups, "admin": admin}

    def save_rule(self, viewer: Any, body: dict[str, Any]) -> dict[str, Any]:
        store, who, admin = RuleStore(), principal_name(viewer) or "", is_admin(viewer)
        action = str(body.get("action") or "add")
        if action == "add":
            return store.add(body.get("text"), who, groups=body.get("groups"))
        rule_id = str(body.get("id") or "")
        if action == "delete":
            if not store.remove(rule_id, who, admin):
                raise KeyError(rule_id)
            return {"id": rule_id, "deleted": True}
        if action == "update":
            return store.update(rule_id, {k: body[k] for k in ("text", "groups", "active") if k in body}, who, admin)
        raise RuleError("不認得這個動作")

    def desk(self, viewer: Any) -> dict[str, Any]:
        """The dispatch desk: every decision waiting for this person, and the work under way."""
        owner = principal_name(viewer)
        with self.lock:
            live = [c for c in self.conversations.values() if c.user == owner]
        waiting: list[dict[str, Any]] = []
        work: list[dict[str, Any]] = []
        for conv in live:
            info = conv.summary()
            where = {"conv": conv.id, "session": conv.session_id, "title": conv.title or conv.preview or "交談",
                     "chat": conv.chat}
            waiting += [{**where, "kind": "approval", **a} for a in info["pending_approvals"]]
            waiting += [{**where, "kind": "question", **q} for q in info["pending_questions"]]
            current = conv.current_work()
            if current or (conv.running and conv.chat.get("kind") == "group"):
                running = [w for w in current if w["state"] in ("running", "waiting")]
                asked = next((e for e in reversed(conv.events) if e.get("type") in ("user", "history")
                              and e.get("role", "user") == "user"), None)
                where["request"] = plain_line(str((asked or {}).get("text") or ""))[:120]
                work.append({**where, "state": info["state"], "running": conv.running, "counts": info["work_counts"],
                             "total": len(current), "last_activity": conv.last_activity,
                             "now": [{"who": w["who"], "task": w["task"][:120], "state": w["state"]} for w in running][:8],
                             "rules_applied": sum(conv.rules_applied.values())})
        waiting += self.plan_desk.waiting(owner)
        waiting.sort(key=lambda w: float(w.get("created") or 0))
        work.sort(key=lambda w: (not w["running"], -w["last_activity"]))
        return {"waiting": waiting, "work": work[:30]}

    def stop(self, conv: Conversation) -> bool:
        """Operator brake: stop before the next model call, deny pending approvals
        and leave pending questions unanswered."""
        if not conv.running:
            return False
        conv.agent.stop()
        live = conv.harness.ctx.optional("agents")
        if live is not None:
            live.stop_all()     # children, workflow steps and discussion participants stop with it
        for approval in conv.approvals.values():
            if approval.decision is None:
                approval.decision = False
                approval.event.set()
        for pending in conv.questions.values():
            if not pending.settled:
                pending.settled = True
                pending.event.set()
        conv.push({"type": "stop_requested"})
        return True

    def fleet(self, include_nodes: bool = True, viewer: Any = OPERATOR) -> dict[str, Any]:
        items = self.list(viewer)
        model = str(self.config.provider["model"])
        for item in items:
            item["model"] = model
        usage_total = sum((item["usage"] or {}).get("total_tokens", 0) for item in items)
        report: dict[str, Any] = {
            "node": self.node_name,
            "version": __version__,
            "model": model,
            "summary": {
                "conversations": len(items),
                "running": sum(1 for item in items if item["state"] == "running"),
                "waiting": sum(1 for item in items if item["state"] == "waiting"),
                # Every agent working, not only subagents: workflow steps and discussion participants too.
                "children": sum(max(len(item["children"]), sum(1 for a in item.get("agents") or [] if a["status"] == "running"))
                                for item in items),
                "total_tokens": usage_total,
            },
            "items": items,
        }
        if include_nodes and self.nodes:
            report["nodes"] = poll_all(list(self.nodes.values()))
        return report

    def forward_action(self, node: str, conv_id: str, action: str, body: dict[str, Any]) -> tuple[int, Any]:
        target = self.nodes.get(node)
        if target is None:
            return 404, {"error": "no such node"}
        return forward(target, conv_id, action, body)

    def tools(self, user: Any = None) -> dict[str, Any]:
        """Every tool an agent here would get, grouped by source; the probe harness is
        built once. A restricted tier is shown its own list, not everyone's."""
        with self.lock:
            convs = [c for c in self.conversations.values() if c.user == principal_name(user)]
        harness = convs[0].harness if convs else getattr(self, "_probe", None)
        if harness is None:
            harness = self.harness_factory(None)
            self._probe = harness
        registry = harness.ctx.get("tools")
        items = [
            {
                "name": tool.name,
                "description": tool.description,
                "mutating": bool(tool.mutating),
                "source": "mcp" if tool.name.startswith("mcp__") else "builtin",
                "server": tool.name.split("__")[1] if tool.name.startswith("mcp__") and tool.name.count("__") >= 2 else None,
            }
            for tool in registry.list()
            if tool.offered is None or tool.offered()
        ]
        servers = []
        for name in (row["name"] for row in self.mcp_store.list(principal_name(user)) if row["enabled"]):
            count = sum(1 for item in items if item["server"] == name)
            servers.append({"name": name, "tools": count, "ok": count > 0})
        denied = set(getattr(user, "denied_tools", ()) or ())
        if denied:
            items = [item for item in items if item["name"] not in denied]
        sandbox = harness.ctx.optional("sandbox")
        runner = harness.ctx.optional("hooks")
        hooks = [{"event": h.event, "matcher": h.matcher or "*",
                  "source": "設定檔" if h.source == "config" else os.path.basename(h.source)}
                 for h in (runner.hooks if runner else [])]
        lsp = harness.ctx.optional("lsp")
        return {"tools": items, "mcp_servers": servers, "sandbox": sandbox.name if sandbox else None,
                "denied": sorted(denied), "hooks": hooks,
                "notify": bool(runner and runner.notify_argv),
                "language_servers": [{"name": n, "extensions": e} for n, _c, e in (lsp.servers if lsp else [])]}

    def web_search(self, user: Any, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The browser search, for another platform that runs its own model (xStudio's
        playground): the same engines and redirect unwrapping as the `web_search` tool,
        returned as structured results instead of text for a model. No agent and no
        model run here; the caller authenticates like any other API call."""
        if not getattr(self.config, "browser", None):
            return 404, {"error": "web_search is not configured on this node ([tools] browser)"}
        if "web_search" in set(getattr(user, "denied_tools", ()) or ()):
            return 403, {"error": "web_search is denied for this account"}
        query = " ".join(str(body.get("query") or "").split())
        if not query:
            return 400, {"error": "query is required"}
        if len(query) > MAX_SEARCH_QUERY:
            return 400, {"error": f"query is longer than {MAX_SEARCH_QUERY} characters"}
        try:
            limit = max(1, min(int(body.get("max_results") or 5), SEARCH_MAX_RESULTS))
        except (TypeError, ValueError):
            return 400, {"error": "max_results must be an integer"}
        if not SEARCH_SLOTS.acquire(timeout=60):
            return 503, {"error": "the browser is busy, try again"}
        started = time.monotonic()
        try:
            found = Browser(self.config.browser).search(query, limit)
        except (urllib.error.URLError, OSError, RuntimeError, TimeoutError) as error:
            return 502, {"error": f"search failed: {error}"}
        finally:
            SEARCH_SLOTS.release()
        # ponytail: Browser.search returns a list here and (engine, items, problems) once the
        # Google/Bing fallback lands; accept both so that merge needs no change here.
        engine, items, problems = found if isinstance(found, tuple) else ("DuckDuckGo", found, [])
        return 200, {"query": query, "engine": engine, "results": items, "problems": problems,
                     "seconds": round(time.monotonic() - started, 2)}

    def memory_index(self, principal: Any = None) -> list[dict[str, Any]]:
        """Read-only view of what the caller's agent remembers, straight from disk.

        Administrators get their own store too: memory holds what people told their
        agent, so being an administrator is no reason to read it.
        """
        directory = memory_dir(self.config.memory, principal_name(principal))
        if not os.path.isdir(directory):
            return []
        store = MemoryStore(
            directory,
            stale_days=int(self.config.memory.get("stale_days", 90)),
            expire_days=int(self.config.memory.get("expire_days", 0)),
        )
        return [
            {
                "name": memory.name,
                "kind": memory.kind,
                "topic": memory.topic,
                "description": memory.description,
                "updated": memory.updated,
                "verified": memory.verified,
                "age_days": store.freshness(memory)[0],
                "stale": store.is_stale(memory),
            }
            for memory in store.list()
        ]

    def issue_ticket(self, owner: str | None = None) -> str:
        """Single-use, 60s credential for the SSE stream, which cannot set headers."""
        ticket = secrets.token_urlsafe(24)
        now = time.time()
        with self.lock:
            self.tickets = {key: value for key, value in self.tickets.items() if value[0] > now}
            self.tickets[ticket] = (now + TICKET_TTL_SECONDS, owner)
        return ticket

    def redeem_ticket(self, ticket: str) -> tuple[bool, str | None]:
        with self.lock:
            entry = self.tickets.pop(ticket, None)
        if entry is None or entry[0] <= time.time():
            return False, None
        return True, entry[1]

    def store_upload(self, user: Any, filename: str, data: bytes) -> dict[str, Any]:
        """Land one uploaded file in its owner's uploads directory and audit it."""
        name = principal_name(user)
        if not name:
            raise workspace.UploadRefused("這個伺服器沒有啟用帳號，無法接收上傳")
        workspace.ensure(name)
        record = workspace.store(name, filename, data, self.file_rules)
        self.users.audit("upload", name, True, f"{record['name']} ({record['bytes']} bytes)")
        return record

    def files(self, user: Any) -> dict[str, Any]:
        name = principal_name(user)
        items = workspace.listing(name) if name else []
        return {
            "files": items,
            "used_bytes": sum(item["bytes"] for item in items),
            "max_total_bytes": self.file_rules.max_total_bytes,
            "max_file_bytes": self.file_rules.max_file_bytes,
            "extensions": list(self.file_rules.extensions),
            "workspace": bool(name),
        }

    def delete_file(self, user: Any, filename: str) -> bool:
        name = principal_name(user)
        if not name:
            return False
        removed = workspace.remove(name, filename)
        if removed:
            self.users.audit("upload-delete", name, True, workspace.safe_name(filename))
        return removed

    def usage_report(self, since: str = "30d") -> dict[str, Any]:
        """The six-block service usage report; admin-only at the route level."""
        nodes = poll_all(list(self.nodes.values())) if self.nodes else []
        report = collect_report(self.config, since=since, users=self.users, nodes=nodes)
        if self.superagent is not None:
            from datetime import datetime, timezone
            start = datetime.fromisoformat(report["from"]).astimezone(timezone.utc)
            report["superagent"] = self.superagent.usage(start.strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        tls_info = report["tls"] = self.tls_overview()
        issue = _tls_issue(tls_info, self.bound_host)
        if issue:
            report["health"]["issues"].append(issue)
        return report

    def security_check(self) -> dict[str, Any]:
        return seccheck.run(
            self.config,
            bound_host=self.bound_host,
            has_token=self.has_token,
            users=self.users,
            superagent=self.superagent,
            certs=self.certs,
        )

    def tls_overview(self) -> dict[str, Any] | None:
        """What a page, the report and /healthz may show about the certificate: never key material."""
        cur = self.certs.current() if self.certs is not None else None
        if cur is None:
            return None
        return {key: cur[key] for key in ("daysLeft", "validToTaipei", "source", "selfSigned", "level", "issuer", "subject")}

    def start_tls_watch(self, interval: float = 3600.0) -> None:
        def loop() -> None:
            from .tls import expiry_text

            while not self._closing:
                try:
                    if self.certs is not None and self.certs.due_notices():
                        cur = self.certs.current()
                        if cur:
                            self.channels.dispatch("system", "HTTPS憑證到期提醒", expiry_text(cur))
                except Exception as error:  # noqa: BLE001 - the watcher must outlive one bad read
                    print(f"[xharness] tls watch: {scrub(error)}", file=sys.stderr)
                time.sleep(interval)

        threading.Thread(target=loop, name="xharness-tls-watch", daemon=True).start()

    def dispose(self) -> None:
        self._closing = True
        self.terminals.shutdown()
        if self.superagent is not None:
            self.superagent.stop()
        with self.lock:
            convs = list(self.conversations.values())
        for conv in convs:
            conv.harness.dispose()
        probe = getattr(self, "_probe", None)
        if probe is not None:
            probe.dispose()
        if self.telegram is not None:
            self.telegram.stop()


#: Up to four certificate files of 1 MB each, plus the multipart framing.
TLS_UPLOAD_BYTES = 4 * 1024 * 1024 + 64 * 1024

SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Permissions-Policy", "camera=(), microphone=(self), geolocation=(), payment=(), usb=()"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Embedder-Policy", "require-corp"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)
PAGE_CSP = (
    "default-src 'self'; img-src 'self' data: blob:; media-src blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
# JSON, errors and everything else that is not the page itself: nothing in them may load or run.
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def make_handler(app: WebApp, token: str | None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        # No version in the Server header: it only tells a scanner which advisories to try.
        server_version = "xharness"
        protocol_version = "HTTP/1.1"

        def version_string(self) -> str:
            return self.server_version

        def end_headers(self) -> None:
            # Every response, error pages from the standard library included, gets the same hardening.
            for name, value in SECURITY_HEADERS:
                self.send_header(name, value)
            # Popped so a kept-alive connection's next response falls back to the strict policy.
            self.send_header("Content-Security-Policy", self.__dict__.pop("_csp", API_CSP))
            if self._tls and app.certs.hsts_on():
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            super().end_headers()

        @property
        def _tls(self) -> bool:
            return app.certs is not None and isinstance(self.connection, ssl.SSLSocket)

        def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
            # Polling GETs from the UI would flood the terminal; log writes and problems only.
            if self.command == "GET" and str(code).startswith("2"):
                return
            super().log_request(code, size)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
            # A sign-in to an MCP server comes back with its one-time code in the address.
            line = re.sub(re.escape(MCP_CALLBACK) + r"\?\S*", MCP_CALLBACK, format % args)
            sys.stderr.write(f"[web] {self.address_string()} {line}\n")

        # --- helpers -------------------------------------------------------
        def _json(self, status: int, payload: Any, cookie: str | None = None) -> None:
            language = self._language()
            if language:
                payload = lang.reply(payload, language)
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def _language(self) -> str:
            return lang.chosen(self.headers.get("Cookie") or "")

        def _html(self, body: str) -> None:
            language = self._language()
            data = (lang.page(body, language) if language else body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            # Revalidate on every load: after an upgrade a cached page kept running the old interface.
            self.send_header("Cache-Control", "no-cache")
            self._csp = PAGE_CSP
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self) -> bool:
            raw = (self.headers.get("Host") or "").strip().lower()
            host = raw.split("]")[0] + "]" if raw.startswith("[") else raw.split(":")[0]
            return host in LOOPBACK_HOSTS

        def _bearer_ok(self) -> bool:
            header = self.headers.get("Authorization") or ""
            return header.startswith("Bearer ") and secrets.compare_digest(header[7:], token or "")

        def _presented(self) -> str:
            """The Authorization header when there is one, even a wrong one; the session cookie only without it."""
            header = self.headers.get("Authorization")
            if header is not None:
                return header[7:] if header.startswith("Bearer ") else ""
            return self._cookie_token()

        def _cookie_token(self) -> str:
            try:
                morsel = SimpleCookie(self.headers.get("Cookie") or "").get(SESSION_COOKIE)
            except CookieError:
                return ""
            return morsel.value if morsel else ""

        def _session_cookie(self, value: str) -> str:
            """No Max-Age: closing the browser ends it, as a tab-held token did; the server-side expiry still applies."""
            flags = "; Path=/; HttpOnly; SameSite=Strict"
            if self._tls or (self.headers.get("X-Forwarded-Proto") or "").strip().lower() == "https":
                flags += "; Secure"
            return f"{SESSION_COOKIE}={value}{flags}" + ("" if value else "; Max-Age=0")

        def _cross_site(self) -> bool:
            """A write carried by the cookie alone must come from this site's own page."""
            if self.command in ("GET", "HEAD") or self.headers.get("Authorization") is not None:
                return False
            origin = urlsplit(self.headers.get("Origin") or "").netloc.lower()
            return not origin or origin != (self.headers.get("Host") or "").strip().lower()

        def _guard(self, sse_ticket: str | None = None) -> bool:
            """Decide the caller and record it on self.principal, or answer 401/403."""
            self.principal: Any = None
            if app.users.enabled:
                presented = self._presented()
                user = app.users.resolve(presented) if presented else None
                if user is not None:
                    if self._cross_site():
                        self._json(403, {"error": "cross-site request"})
                        return False
                    self.principal = user
                    return True
                if token and presented and self._bearer_ok():
                    self.principal = NODE  # a hub forwarding an action, not a person
                    return True
                if sse_ticket:
                    ok, owner = app.redeem_ticket(sse_ticket)
                    if ok:
                        self.principal = app.users.profile(owner) if owner else NODE
                        if self.principal is not None:
                            return True
                self._json(401, {"error": "unauthorized", "auth": "users"})
                return False
            if token:
                if self._bearer_ok():
                    self.principal = OPERATOR
                    return True
                if sse_ticket and app.redeem_ticket(sse_ticket)[0]:
                    self.principal = OPERATOR
                    return True
                self._json(401, {"error": "unauthorized", "auth": "token"})
                return False
            if not self._host_ok():
                self._json(403, {"error": "forbidden host"})
                return False
            self.principal = OPERATOR
            return True

        def _hall(self, method: str, hall_id: str, action: str, body: dict[str, Any], query: dict[str, list[str]]) -> None:
            """Halls authenticate with their own capabilities, not with this server's accounts:
            the invite's hall secret to join, then the team's own token. Nothing else is reachable this way."""
            auth = self.headers.get("Authorization") or ""
            bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            status, payload = app.halls.handle(method, hall_id, action, bearer, body, query)
            self._json(status, payload)

        def _admin_only(self) -> bool:
            if is_admin(getattr(self, "principal", None)):
                return True
            self._json(403, {"error": "administrator only"})
            return False

        def _work(self) -> workroutes.Work | None:
            if self.principal == NODE:
                self._json(403, {"error": "只給登入的人使用"})
                return None
            return workroutes.Work(app, self, principal_name(self.principal), is_admin(self.principal))

        def _body(self, limit: int = MAX_BODY_BYTES) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > limit:
                self._json(413, {"error": "body too large"})
                return None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._json(400, {"error": "invalid JSON"})
                return None
            return data if isinstance(data, dict) else {}

        def _shared(self, mark: str) -> None:
            """A conversation for whoever holds its link; being signed in neither helps nor is asked for."""
            header = self.headers.get("Authorization") or ""
            try:
                row = app.shares.find(header[7:] if header.startswith("Bearer ") else "")
            except share.ShareError:
                row = None
            if row and row["user"] and app.users.profile(row["user"]) is None:
                row = None      # the account it belongs to was closed
            shown = share.view(row) if row else None
            if shown is None:
                self._json(404, {"error": "這條連結已經收回或過期了。"})
            elif shown["mark"] == mark:
                self._json(200, {"mark": mark})
            else:
                self._json(200, shown)

        def _github(self, trigger_id: str) -> None:
            """A webhook: GitHub has no account here, its signature over the bytes is what counts."""
            length = self.headers.get("Content-Length") or ""
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                self._json(415, {"error": "application/json only"})
            elif not length.isdigit():
                self._json(400, {"error": "Content-Length is required"})
            elif int(length) > triggers.MAX_BODY:
                self._json(413, {"error": "body too large"})
            else:
                self._json(*app.triggers.receive(trigger_id, self.headers, self.rfile.read(int(length))))

        # --- routes --------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            url = urlsplit(self.path)
            parts = [p for p in url.path.split("/") if p]
            query = parse_qs(url.query)
            if not parts:
                # The loopback-Host check defeats DNS rebinding for an install with
                # no credential at all. A token or a sign-in is a stronger answer to
                # the same attack -- the page itself holds nothing, and every /api
                # route still demands one -- so requiring both would only mean a
                # node with accounts could never serve its own UI.
                if not token and not app.users.enabled and not self._host_ok():
                    self._json(403, {"error": "forbidden host"})
                    return
                self._html(INDEX_HTML)
                return
            if url.path == MCP_CALLBACK:
                # The page signs in as usual and hands the code over itself: after the detour through the
                # other site the SameSite cookie is not on this request, so nobody is known here yet.
                self._html(INDEX_HTML)
                return
            if parts == ["share"]:
                self._html(SHARE_HTML)
                return
            if parts == ["api", "share"]:
                self._shared((query.get("mark") or [""])[0])
                return
            if parts[:3] == ["api", "hooks", "github"]:
                self._json(405, {"error": "POST only"})
                return
            if parts in (["favicon.svg"], ["favicon.ico"]):
                data = FAVICON_SVG.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
            if len(parts) == 2 and parts[0] == "ui" and parts[1] in workroutes.ASSETS:
                data = workroutes.asset(parts[1])
                self.send_response(200)
                self.send_header("Content-Type", workroutes.ASSETS[parts[1]])
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return
            if parts == ["healthz"]:
                # Liveness for a container healthcheck: answers only when the request loop is serving.
                overview = app.tls_overview()
                self._json(200, {"status": "ok", **({"tls": {"daysLeft": overview["daysLeft"],
                                                            "selfSigned": overview["selfSigned"]}} if overview else {})})
                return
            if parts[:1] != ["api"]:
                self._json(404, {"error": "not found"})
                return
            if len(parts) == 4 and parts[1] == "halls":
                self._hall("GET", parts[2], parts[3], {}, query)
                return
            ticket = (query.get("ticket") or [None])[0]
            if not self._guard(sse_ticket=ticket):
                return
            if len(parts) > 1 and parts[1] in workroutes.AREAS:
                work = self._work()
                if work:
                    work.get(parts[1], parts[2:], query)
                return
            if parts[1:] == ["meta"]:
                try:
                    resolved = resolve_sandbox(getattr(app.config, "sandbox", None))
                    sandbox = resolved.name if resolved else None
                except (RuntimeError, ValueError):
                    sandbox = None
                principal = getattr(self, "principal", None)
                self._json(200, {
                    "version": __version__,
                    "model": app.config.provider["model"],
                    "base_url": app.config.provider["base_url"],
                    "approval": app.approval_mode,
                    "access_modes": app.access_modes(),
                    "sandbox": sandbox,
                    "auth": bool(token),
                    "identity": app.users.enabled,
                    "user": principal.public() if isinstance(principal, User) else None,
                    "admin": is_admin(principal),
                    "node": app.node_name,
                    "tls": app.tls_overview() if is_admin(principal) else None,
                })
                return
            if parts[1:] == ["conversations"]:
                self._json(200, app.list(self.principal))
                return
            if parts[1:] == ["sessions"]:
                owner = principal_name(self.principal)
                needle = (query.get("q") or [""])[0].strip()
                if needle:
                    self._json(200, search_sessions(needle[:100], owner))
                    return
                self._json(200, [
                    {**entry, **session_summary(entry["id"], owner)}
                    for entry in SessionLog.list(owner)[:50]
                ])
                return
            if len(parts) == 4 and parts[1] == "sessions" and parts[3] == "export":
                text = export_markdown(parts[2], principal_name(self.principal))
                if text is None:
                    self._json(404, {"error": "session not found"})
                    return
                data = text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="xharness-{parts[2]}.md"')
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if parts[1:] == ["commands"]:
                self._json(200, command_listing("web"))
                return
            if parts[1:] == ["workspace", "files"]:
                root = workspace.ensure(principal_name(self.principal)) or os.getcwd()
                wanted = (query.get("folders") or [""])[0].split(",")
                roots = {f.name: f.path for f in app.folder_store.list(principal_name(self.principal))
                         if f.name in wanted and f.usable()}
                self._json(200, list_files(root, (query.get("q") or [""])[0][:100], folders=roots))
                return
            if parts[1:] == ["models"]:
                self._json(200, app.models(self.principal))
                return
            if parts[1:] == ["skills"]:
                self._json(200, app.skills(self.principal))
                return
            if parts[1:] == ["agents", "roles"]:
                self._json(200, app.roles(self.principal))
                return
            if parts[1:] == ["chats"]:
                self._json(200, app.chat_list(self.principal))
                return
            if parts[1:] == ["colleagues"]:
                self._json(200, app.colleagues(self.principal))
                return
            if parts[1:] == ["rules"]:
                self._json(200, app.rules(self.principal))
                return
            if parts[1:] == ["desk"]:
                self._json(200, app.desk(self.principal))
                return
            if parts[1:] == ["desk", "finished"]:
                self._json(200, finished(sessions_dir(principal_name(self.principal))))
                return
            if parts[1] == "plans":
                self._plans("GET", parts[2:], {}, query)
                return
            if parts[1:] == ["board"]:
                enabled = bool((getattr(app.config, "board", None) or {}).get("enabled"))
                root = workspace.ensure(principal_name(self.principal)) or os.getcwd()
                self._json(200, {"enabled": enabled, **(board_snapshot(root) if enabled else {})})
                return
            if parts[1:] == ["me"]:
                principal = self.principal
                payload: dict[str, Any] = {
                    "user": principal.public() if isinstance(principal, User) else None,
                    "admin": is_admin(principal),
                    "identity": app.users.enabled,
                }
                if isinstance(principal, User) and (principal.quota_tokens_per_day or principal.quota_tokens_per_month):
                    # No telemetry here: this is the on-disk figure between tasks.
                    payload["quota"] = QuotaGuard(
                        principal.name,
                        principal.quota_tokens_per_day,
                        principal.quota_tokens_per_month,
                    ).report()
                self._json(200, payload)
                return
            if parts[1:] == ["usage-report"]:
                if not self._admin_only():
                    return
                self._json(200, app.usage_report((query.get("since") or ["30d"])[0]))
                return
            if parts[1:] == ["security-check"]:
                if not self._admin_only():
                    return
                self._json(200, app.security_check())
                return
            if parts[1:] == ["tls"]:
                if not self._admin_only():
                    return
                if app.certs is None:
                    self._json(200, {"enabled": False})
                    return
                self._json(200, {"enabled": True, **app.certs.status()})
                return
            if parts[1:] == ["users"]:
                if not self._admin_only():
                    return
                self._json(200, {"users": app.users.accounts(), "backend": app.users.backend,
                                 "roles": app.users.roles(), "sessions": app.users.sessions()})
                return
            if parts[1:] == ["files"]:
                self._json(200, app.files(self.principal))
                return
            if parts[1:] == ["channels"]:
                if not self._admin_only():
                    return
                self._json(200, app.channel_overview())
                return
            if parts[1:] == ["folders"]:
                self._json(200, app.folders(self.principal))
                return
            if parts[1:] == ["machines"]:
                self._json(200, app.machines(self.principal))
                return
            if parts[1:] == ["plugins"]:
                if self._admin_only():
                    try:
                        self._json(200, app.plugin_overview())
                    except (PluginError, OutsideError) as error:
                        self._json(500, {"error": str(error)})
                return
            if parts[1:] == ["mcp"]:
                try:
                    self._json(200, app.mcp_overview(self.principal))
                except McpStoreError as error:
                    self._json(500, {"error": str(error)})
                return
            if parts[1:] == ["model-providers"]:
                if not self._admin_only():
                    return
                try:
                    self._json(200, app.model_overview())
                except ModelError as error:
                    self._json(500, {"error": str(error)})
                return
            if parts[1:2] == ["superagent"]:
                if not self._admin_only():
                    return
                if app.superagent is None:
                    self._json(404, {"error": "the resident agent is off ([superagent] enabled = false)"})
                    return
                from .superagent import api as superagent_api
                self._json(*superagent_api.get(app.superagent, parts[2:], query))
                return
            if parts[1:] == ["access-audit"]:
                if not self._admin_only():
                    return
                self._json(200, app.users.audit_tail(int((query.get("limit") or ["100"])[0] or 100)))
                return
            if parts[1:] == ["memory"]:
                self._json(200, app.memory_index(self.principal))
                return
            if parts[1:] == ["tools"]:
                self._json(200, app.tools(self.principal))
                return
            if parts[1:] == ["usage"]:
                since = (query.get("since") or ["7d"])[0]
                bucket = (query.get("bucket") or [None])[0]
                scope = None if is_admin(self.principal) else sessions_dir(principal_name(self.principal))
                self._json(200, history(directory=scope, since=since, bucket=bucket))
                return
            if parts[1:] == ["fleet", "usage"]:
                since = (query.get("since") or ["7d"])[0]
                bucket = (query.get("bucket") or [None])[0] or choose_bucket(parse_since(since))
                self._json(200, {
                    "node": app.node_name,
                    # Everyone's usage for an admin (and a hub); a signed-in person sees their own.
                    "history": history(directory=None if is_admin(self.principal) else sessions_dir(principal_name(self.principal)),
                                       since=since, bucket=bucket),
                    "nodes": poll_usage_all(list(app.nodes.values()), since, bucket) if app.nodes else [],
                })
                return
            if parts[1:] == ["fleet"]:
                # A hub asking us for our snapshot must not make us poll our own nodes
                # (X-XHarness-Client: hub), which would fan out recursively.
                self._json(200, app.fleet(
                    include_nodes=self.headers.get(CSRF_HEADER) != "hub",
                    viewer=self.principal,
                ))
                return
            if len(parts) == 4 and parts[1] == "conversations" and parts[3] == "timeline":
                conv = app.get(parts[2])
                if conv is None or not app.visible(conv, self.principal):
                    self._json(404, {"error": "no such conversation"})
                    return
                try:
                    self._json(200, turns.timeline(SessionLog.load(conv.session_id, conv.user)))
                except FileNotFoundError:
                    self._json(200, {"turns": [], "todos": []})
                return
            if len(parts) == 4 and parts[1] == "conversations" and parts[3] == "events":
                conv = app.get(parts[2])
                if conv is None or not app.visible(conv, self.principal):
                    self._json(404, {"error": "no such conversation"})
                    return
                after = int((query.get("after") or ["0"])[0] or 0)
                last = self.headers.get("Last-Event-ID")
                if last and last.isdigit():
                    after = max(after, int(last))
                self._stream(conv, after)
                return
            self._json(404, {"error": "not found"})

        def _stream(self, conv: Conversation, after: int) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            language = self._language()
            try:
                while True:
                    events = conv.wait(after, timeout=15)
                    if not events:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    for event in events:
                        after = event["seq"]
                        payload = json.dumps(lang.event(event, language) if language else event, ensure_ascii=False)
                        self.wfile.write(f"id: {after}\ndata: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

        def do_POST(self) -> None:  # noqa: N802 - stdlib naming
            parts = [p for p in urlsplit(self.path).path.split("/") if p]
            if parts[:1] != ["api"]:
                self._json(404, {"error": "not found"})
                return
            if len(parts) == 4 and parts[1:3] == ["hooks", "github"]:
                self._github(parts[3])
                return
            if not self.headers.get(CSRF_HEADER):
                self._json(403, {"error": f"missing {CSRF_HEADER} header"})
                return
            # Uploads are multipart, not JSON, so they are handled before the
            # JSON body reader (which would reject them) and read with their
            # own, larger size limit.
            if parts[1:] == ["files"] and (self.headers.get("Content-Type") or "").lower().startswith("multipart/"):
                if not self._guard():
                    return
                self._upload()
                return
            if parts[1:] == ["tls", "inspect"]:
                if self._guard() and self._admin_only():
                    self._tls_inspect()
                return
            if parts[1:] == ["speech", "listen"]:
                work = self._work() if self._guard() else None
                if work:
                    work.listen()
                return
            if parts[1] == "plans" and parts[-1] == "files" and len(parts) == 6:
                if self._guard():
                    self._plan_upload(parts[2], parts[4])
                return
            is_message = len(parts) == 4 and parts[1] == "conversations" and parts[3] == "messages"
            is_plugin = parts[1:] == ["plugins"]
            if (is_message or is_plugin) and not self._guard() or is_plugin and not self._admin_only():
                return
            body = self._body(MAX_MESSAGE_BYTES if is_message or is_plugin else MAX_BODY_BYTES)
            if body is None:
                return
            if parts[1:] == ["login"]:
                self._login(body)
                return
            if tuple(parts[1:]) in workroutes.OPEN:
                workroutes.phone(app, self, parts[2], body, token)
                return
            if len(parts) == 4 and parts[1] == "halls":
                self._hall("POST", parts[2], parts[3], body, {})
                return
            if not (is_message or is_plugin) and not self._guard():
                return
            if len(parts) > 2 and parts[1] in workroutes.AREAS:
                work = self._work()
                if work:
                    work.post(parts[1], parts[2:], body)
                return
            if parts[1:] == ["logout"]:
                app.users.revoke(self._presented())
                self._json(200, {"ok": True}, cookie=self._session_cookie(""))
                return
            if len(parts) == 3 and parts[1] == "tls":
                if self._admin_only():
                    self._tls_action(parts[2], body)
                return
            if parts[1:] == ["tickets"]:
                ticket = app.issue_ticket(principal_name(self.principal))
                self._json(200, {"ticket": ticket, "ttl": TICKET_TTL_SECONDS})
                return
            if parts[1:] == ["users"]:
                if not self._admin_only():
                    return
                self._manage_user(body)
                return
            if parts[1:] == ["channels"]:
                if not self._admin_only():
                    return
                self._manage_channel(body)
                return
            if parts[1:] == ["mcp"]:
                self._manage_mcp(body)
                return
            if parts[1:] == ["folders"]:
                self._manage_opened("folder", app.folder_store, body)
                return
            if parts[1:] == ["machines"]:
                self._manage_opened("machine", app.machine_store, body)
                return
            if is_plugin:
                self._manage_plugins(body)
                return
            if parts[1:] == ["model-providers"]:
                if not self._admin_only():
                    return
                self._manage_model(body)
                return
            if parts[1:] == ["superagent"]:
                if not self._admin_only():
                    return
                if app.superagent is None:
                    self._json(404, {"error": "the resident agent is off ([superagent] enabled = false)"})
                    return
                from .superagent import api as superagent_api
                who = principal_name(self.principal) or "operator"
                status, payload = superagent_api.post(app.superagent, body, who)
                app.users.audit(f"superagent-{str(body.get('action') or '')[:20]}", who, status == 200,
                                str(body.get("ticket") or body.get("trigger") or body.get("thread") or "")[:80])
                self._json(status, payload)
                return
            if parts[1:] == ["files"]:
                name = str(body.get("name") or "")
                if str(body.get("action") or "delete") != "delete" or not name:
                    self._json(400, {"error": "action must be delete, with a name"})
                    return
                ok = app.delete_file(self.principal, name)
                self._json(200 if ok else 404, {"ok": ok})
                return
            if parts[1:] == ["tools", "web_search"]:
                status, payload = app.web_search(self.principal, body)
                self._json(status, payload)
                return
            if parts[1:] == ["notify"]:
                if not self._admin_only():  # reaches every mounted channel: an operator's or another system's call
                    return
                text = str(body.get("text") or "").strip()
                if not text:
                    self._json(400, {"error": "text is required"})
                    return
                targets = body.get("chats")
                try:
                    reached = app.notify(text[:8000], [int(c) for c in targets] if isinstance(targets, list) else None)
                except Exception as error:  # noqa: BLE001 - channel failures are reported, not raised
                    self._json(502, {"error": f"{type(error).__name__}: {error}"})
                    return
                self._json(200 if reached else 503, {"reached": reached})
                return
            if parts[1:] == ["chats"]:
                try:
                    conv = app.open_chat(self.principal, body)
                except (chats.ChatError, ValueError) as error:
                    self._json(400, {"error": str(error)})
                    return
                app.users.audit("chat-open", principal_name(self.principal) or "operator", True,
                                f"{conv.chat['kind']}:{conv.chat.get('name', '')}"[:80])
                self._json(201, conv.summary())
                return
            if parts[1:] == ["chats", "delete"]:
                who = principal_name(self.principal) or "operator"
                try:
                    removed = app.delete_chats(self.principal, body.get("sessions"))
                except chats.ChatError as error:
                    app.users.audit("chat-delete", who, False, str(error)[:80])
                    self._json(400, {"error": str(error)})
                    return
                app.users.audit("chat-delete", who, True, f"{removed}段")
                self._json(200, {"deleted": removed})
                return
            if parts[1:] == ["chats", "seen"]:
                session_id = str(body.get("session") or "")
                seen = body.get("seen") is not False
                chats.SeenStore(principal_name(self.principal)).mark(session_id, time.time() if seen else None)
                self._json(200, {"ok": True})
                return
            if parts[1] == "plans":
                self._plans("POST", parts[2:], body, {})
                return
            if parts[1:] == ["rules"]:
                who = principal_name(self.principal) or "operator"
                action = f"rule-{str(body.get('action') or 'add')[:12]}"
                try:
                    result = app.save_rule(self.principal, body)
                except PermissionError as error:
                    app.users.audit(action, who, False, str(body.get("id") or "")[:16])
                    self._json(403, {"error": str(error)})
                    return
                except KeyError:
                    self._json(404, {"error": "找不到這條規則"})
                    return
                except RuleError as error:
                    self._json(400, {"error": str(error)})
                    return
                app.users.audit(action, who, True, str(result.get("id") or "")[:16])
                self._json(200, result)
                return
            if parts[1:] == ["colleagues"]:
                from .roles import RoleError

                who = principal_name(self.principal) or "operator"
                action = "colleague-delete" if body.get("action") == "delete" else "colleague-save"
                try:
                    result = app.save_colleague(self.principal, body)
                except (RoleError, OSError) as error:
                    app.users.audit(action, who, False, str(body.get("name") or "")[:64])
                    self._json(400, {"error": str(error)})
                    return
                app.users.audit(action, who, True, str(body.get("name") or "")[:64])
                self._json(200, result)
                return
            if parts[1:] == ["conversations"]:
                resume = body.get("resume")
                owner = self.principal if isinstance(self.principal, User) else None
                try:
                    conv = app.create(str(resume) if resume else None, user=owner,
                                      provider=str(body["provider"]) if body.get("provider") else None,
                                      access=str(body["access"]) if body.get("access") else None,
                                      **{kind: body[kind] if isinstance(body.get(kind), list) else None for kind in ("folders", "machines")})
                except Exception as error:  # noqa: BLE001 - reported to the caller
                    self._json(400, {"error": str(error)})
                    return
                self._json(201, conv.summary())
                return
            if len(parts) == 4 and parts[1] == "conversations":
                conv = app.get(parts[2])
                if conv is None or not app.visible(conv, self.principal):
                    self._json(404, {"error": "no such conversation"})
                    return
                if parts[3] == "messages":
                    host = self.headers.get("Host") or ""
                    if host:
                        scheme = "https" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else "http"
                        conv.origin = f"{scheme}://{host}"
                    text = str(body.get("text") or "").strip()
                    if not text:
                        self._json(400, {"error": "text is required"})
                        return
                    goal = body.get("goal") if isinstance(body.get("goal"), dict) else None
                    try:
                        images = app.save_images(conv, body.get("images") or [])
                    except ValueError as error:
                        self._json(400, {"error": str(error)})
                        return
                    if not app.send(conv, text, images=images, goal=goal, keep_work=bool(body.get("keep_work"))):
                        self._json(409, {"error": "conversation is busy"})
                        return
                    self._json(202, {"ok": True})
                    return
                if parts[3] in ("branch", "resume", "folders", "machines"):
                    self._continue(conv, parts[3], body)
                    return
                if parts[3] == "approvals":
                    ok = app.approve(conv, str(body.get("id") or ""), bool(body.get("allow")))
                    self._json(200 if ok else 404, {"ok": ok})
                    return
                if parts[3] == "answers":
                    question_id, reply, rule = str(body.get("id") or ""), str(body.get("answer") or ""), body.get("rule")
                    if not isinstance(rule, dict):
                        ok = app.answer(conv, question_id, reply)
                        self._json(200 if ok else 404, {"ok": ok})
                        return
                    try:
                        made = app.decide(conv, question_id, reply, rule)
                    except RuleError as error:
                        self._json(400, {"error": str(error)})
                        return
                    if made is None:
                        self._json(404, {"ok": False})
                        return
                    app.users.audit("rule-add", principal_name(self.principal) or "operator", True, made["id"])
                    self._json(200, {"ok": True, "rule": made})
                    return
                if parts[3] == "stop":
                    ok = app.stop(conv)
                    self._json(200 if ok else 409, {"ok": ok})
                    return
                if parts[3] == "commands":
                    result = app.command(conv, str(body.get("line") or ""), self.principal)
                    if result is None:
                        self._json(404, {"error": "unknown command"})
                        return
                    self._json(200, {"ok": result.ok, "text": result.text, "action": result.action, "data": result.data})
                    return
                if parts[3] == "access":
                    mode = str(body.get("mode") or "")
                    ok = app.set_access(conv, mode)
                    if ok:
                        app.users.audit("access-mode", principal_name(self.principal) or "operator", True, mode)
                    self._json(200 if ok else 400, {"ok": ok} if ok else {"error": "這台伺服器不開放這種存取方式。"})
                    return
                if parts[3] == "model":
                    result = app.command(conv, "/model " + str(body.get("provider") or ""), self.principal)
                    ok = bool(result and result.ok)
                    self._json(200 if ok else 400, {"ok": ok, "text": result.text if result else "", **(result.data if result else {})})
                    return
                if parts[3] == "reminders":
                    scheduler = conv.harness.ctx.optional("schedule")
                    done = scheduler.cancel(str(body.get("cancel") or "")) if scheduler else None
                    self._json(200 if done else 404, {"ok": bool(done)})
                    return
                if parts[3] == "jobs":
                    manager = conv.harness.ctx.optional("jobs")
                    job = manager.stop(str(body.get("stop") or "")) if manager else None
                    self._json(200 if job else 404, {"ok": bool(job), "job": job.public() if job else None})
                    return
                if parts[3] == "agents":
                    count = app.agents_action(conv, body if isinstance(body, dict) else {})
                    self._json(200 if count else 404, {"ok": bool(count), "stopped": count})
                    return
                if parts[3] == "feedback":
                    rating = body.get("rating")
                    try:
                        turn = int(body.get("turn") or 0) or None
                    except (TypeError, ValueError):
                        turn = None
                    rated = app.rate(conv, turn, rating if rating in ("up", "down") else None, str(body.get("note") or ""))
                    self._json(200 if rated else 400, {"ok": bool(rated), "turn": rated})
                    return
            if len(parts) == 6 and parts[1] == "nodes" and parts[3] == "conversations":
                if not self._admin_only():  # steering another machine is an operator action
                    return
                status, payload = app.forward_action(parts[2], parts[4], parts[5], body)
                self._json(status, payload if payload is not None else {})
                return
            self._json(404, {"error": "not found"})

        def _plans(self, method: str, rest: list[str], body: dict[str, Any], query: dict[str, list[str]]) -> None:
            if self.principal == NODE:
                self._json(403, {"error": "行動計畫只給登入的人使用"})
                return
            desk, user = app.plan_desk, principal_name(self.principal)
            try:
                if method == "GET":
                    if not rest:
                        result: Any = desk.listing(user)
                    elif rest == ["people"]:
                        result = {"people": desk.people(), "notify": app.channels.person_options(user)}
                    elif len(rest) == 1:
                        result = desk.detail(rest[0], user)
                    elif len(rest) == 2 and rest[1] == "export":
                        result = desk.export(rest[0], user, (query.get("format") or ["md"])[0])
                    elif len(rest) == 3 and rest[1] == "files":
                        result = desk.file(rest[0], rest[2], user)
                    else:
                        raise KeyError(rest)
                else:
                    action = "-".join(rest[1:2] if len(rest) == 2 else rest[:1] if len(rest) == 1 else ["step"])
                    if rest == ["meet"]:
                        result = desk.meet(self.principal, body)
                    elif rest == ["notify"]:
                        if user is None:
                            raise PlanError("沒有帳號時，通知照頻道的設定送出。")
                        app.channels.bind_person(user, str(body.get("channel") or ""), str(body.get("target") or "").strip()[:80])
                        result = app.channels.person_options(user)
                    elif len(rest) == 2 and rest[1] in ("edit", "issue", "close", "delete"):
                        result = getattr(desk, rest[1])(rest[0], user, body) if rest[1] == "edit" else \
                            getattr(desk, rest[1])(rest[0], user)
                    elif len(rest) == 2 and rest[1] in ("reopen", "delegate"):
                        result = getattr(desk, rest[1])(rest[0], self.principal, body)
                    elif len(rest) == 3 and rest[0] == "meetings" and rest[2] in ("retry", "dismiss"):
                        action = f"meeting-{rest[2]}"
                        result = desk.meeting_action(rest[1], self.principal, rest[2])
                    elif len(rest) == 3 and rest[1] == "steps":
                        result = desk.update_step(rest[0], rest[2], user, body)
                    else:
                        raise KeyError(rest)
                    app.users.audit(f"plan-{action}", user or "operator", True, (rest[0] if rest else "")[:16])
            except KeyError:
                self._json(404, {"error": "找不到這份計畫或步驟"})
                return
            except PermissionError as error:
                self._json(403, {"error": str(error)})
                return
            except (PlanError, ChannelError) as error:
                self._json(400, {"error": str(error)})
                return
            if isinstance(result, Download):
                self._download(result)
            else:
                self._json(200, result)

        def _download_head(self, name: str, kind: str, size: int) -> None:
            ascii_name = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "_" for ch in name)
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}")
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def _download(self, item: Download) -> None:
            self._download_head(item.name, item.kind, len(item.data))
            self.wfile.write(item.data)

        def _plan_upload(self, plan_id: str, step_id: str) -> None:
            if self.principal == NODE:
                self._json(403, {"error": "行動計畫只給登入的人使用"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > app.file_rules.max_file_bytes + 1_000_000:
                self._json(413, {"error": "上傳內容過大"})
                return
            try:
                parts = multipart.files(multipart.parse(self.rfile.read(length), self.headers.get("Content-Type") or ""))
            except multipart.MultipartError as error:
                self._json(400, {"error": f"上傳格式無法解析：{error}"})
                return
            if not parts or len(parts[0].data) > app.file_rules.max_file_bytes:
                self._json(400, {"error": "沒有收到檔案，或檔案太大"})
                return
            user = principal_name(self.principal)
            try:
                result = app.plan_desk.attach(plan_id, step_id, user, parts[0].filename or "file", parts[0].data)
            except KeyError:
                self._json(404, {"error": "找不到這份計畫或步驟"})
                return
            except PermissionError as error:
                self._json(403, {"error": str(error)})
                return
            except PlanError as error:
                self._json(400, {"error": str(error)})
                return
            app.users.audit("plan-attach", user or "operator", True, plan_id[:16])
            self._json(200, result)

        def _upload(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            # One request may carry several files; allow the per-file limit plus
            # room for the encoding overhead, and refuse anything larger outright.
            ceiling = app.file_rules.max_file_bytes * 4 + 1_000_000
            if length <= 0 or length > ceiling:
                self._json(413, {"error": "上傳內容過大"})
                return
            raw = self.rfile.read(length)
            try:
                parts = multipart.files(multipart.parse(raw, self.headers.get("Content-Type") or ""))
            except multipart.MultipartError as error:
                self._json(400, {"error": f"上傳格式無法解析：{error}"})
                return
            if not parts:
                self._json(400, {"error": "沒有收到檔案"})
                return
            stored, refused = [], []
            for part in parts:
                try:
                    stored.append(app.store_upload(self.principal, part.filename or "upload", part.data))
                except workspace.UploadRefused as error:
                    refused.append({"name": part.filename, "reason": str(error)})
                except OSError as error:
                    refused.append({"name": part.filename, "reason": f"寫入失敗：{error}"})
            self._json(200 if stored else 400, {"stored": stored, "refused": refused})

        # --- certificate routes ---------------------------------------
        def _tls_inspect(self) -> None:
            if app.certs is None:
                self._json(409, {"error": "這台伺服器沒有用https啟動，沒有憑證可以更換。"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > TLS_UPLOAD_BYTES:
                self._json(413, {"error": "上傳內容過大：憑證檔每個不超過1 MB，一次最多4個。"})
                return
            try:
                parsed = multipart.parse(self.rfile.read(length), self.headers.get("Content-Type") or "")
            except multipart.MultipartError as error:
                self._json(400, {"error": f"上傳格式無法解析：{error}"})
                return
            fields = {p.field: p.data.decode("utf-8", "replace") for p in parsed if not p.is_file}
            uploads = [(p.filename or "upload", p.data) for p in multipart.files(parsed)][:4]
            if not uploads:
                self._json(400, {"error": "沒有收到檔案"})
                return
            result = app.certs.inspect(uploads, fields.get("password") or None, fields.get("key_password") or None)
            who = getattr(self.principal, "name", "admin")
            info = result.get("summary") or {}
            app.users.audit("tls-inspect", who, bool(result["ok"]),
                            f"{info.get('subject', '')} {info.get('fingerprint256', '')[:23]}".strip())
            self._json(200, result)

        def _tls_action(self, action: str, body: dict[str, Any]) -> None:
            from .tls import TLSError

            certs = app.certs
            if certs is None:
                self._json(409, {"error": "這台伺服器沒有用https啟動，沒有憑證可以更換。"})
                return
            who = getattr(self.principal, "name", "admin")
            try:
                if action == "apply":
                    ok, message, info = certs.apply(str(body.get("token") or ""))
                    detail = f"{(info or {}).get('subject', '')} {(info or {}).get('fingerprint256', '')[:23]}".strip()
                elif action == "rollback":
                    ok, message = certs.rollback()
                    detail = ""
                elif action == "bootstrap":
                    if not body.get("confirm") and (certs.current() or {}).get("source") == "imported":
                        self._json(409, {"error": "目前用的是正式憑證，換成暫用自簽會讓使用者看到安全警告；確定要換請再按一次。",
                                         "confirm": True})
                        return
                    ok, message = certs.bootstrap()
                    detail = ""
                elif action == "hosts":
                    regenerated = certs.set_hosts(body.get("hosts") or [])
                    ok, detail = True, "、".join(certs.hosts())
                    message = "已儲存。" + ("暫用自簽已重產，涵蓋新的網址。" if regenerated else "")
                elif action == "hsts":
                    certs.set_hsts(bool(body.get("on")))
                    ok, detail = True, "on" if body.get("on") else "off"
                    message = "HSTS已開啟" if body.get("on") else "HSTS已關閉"
                elif action == "csr":
                    certs.generate_csr(str(body.get("common_name") or ""), body.get("hosts") or [],
                                       str(body.get("org") or ""), "ec256" if body.get("key_type") == "ec256" else "rsa2048")
                    ok, message, detail = True, "已產生CSR，私鑰加密保存在這台伺服器。", ""
                elif action == "csr-clear":
                    certs.clear_csr()
                    ok, message, detail = True, "已刪除待配對的CSR與私鑰。", ""
                else:
                    self._json(404, {"error": "not found"})
                    return
            except (TLSError, ChannelError) as error:
                app.users.audit(f"tls-{action}", who, False, str(error)[:200])
                self._json(400, {"error": str(error)})
                return
            app.users.audit(f"tls-{action}", who, ok, detail[:200])
            self._json(200 if ok else 400, {"ok": ok, "message": message, **({} if ok else {"error": message}),
                                            **certs.status()})

        # --- identity routes ------------------------------------------
        def _login(self, body: dict[str, Any]) -> None:
            if not app.users.enabled:
                self._json(400, {"error": "this server does not use accounts"})
                return
            user, detail = app.users.authenticate(str(body.get("user") or ""), str(body.get("password") or ""))
            if user is None:
                # One message for every refusal: a different wording for "no such
                # user" would tell an attacker which names exist.
                self._json(401, {"error": detail if "try again" in detail else "登入失敗，請確認帳號與密碼"})
                return
            issued = app.users.issue(user, device_name(self.headers.get("User-Agent") or ""))
            self._json(200, {"token": issued, "user": user.public()}, cookie=self._session_cookie(issued))

        def _manage_user(self, body: dict[str, Any]) -> None:
            action = str(body.get("action") or "add")
            name = str(body.get("user") or "")
            try:
                if action == "add":
                    created = app.users.add(
                        name,
                        str(body.get("password") or ""),
                        str(body.get("role") or "user"),
                        str(body.get("display") or ""),
                    )
                    self._json(201, created.public())
                    return
                if action == "password":
                    ok = app.users.set_password(name, str(body.get("password") or ""))
                    self._json(200 if ok else 404, {"ok": ok})
                    return
                if action == "disable":
                    ok = app.users.remove(name)
                    if ok:
                        app.mcp_store.forget_person(name)
                        app.shares.drop(name)
                        app.triggers.store.forget_person(name)
                        for session in app.terminals.mine(name):
                            app.terminals.close(session)
                    self._json(200 if ok else 404, {"ok": ok})
                    return
            except ValueError as error:
                self._json(400, {"error": str(error)})
                return
            self._json(400, {"error": "action must be add, password or disable"})

        def _manage_channel(self, body: dict[str, Any]) -> None:
            action = str(body.get("action") or "")
            channel_id = str(body.get("id") or "")
            who = principal_name(self.principal) or "operator"
            hub = app.channels
            try:
                if action == "save":
                    form = body.get("channel") if isinstance(body.get("channel"), dict) else {}
                    saved = hub.save({**form, "id": channel_id}, who)
                    app.users.audit("channel-save", who, True, f"{saved['type']} {saved['name']}")
                    self._json(200, saved)
                    return
                if action in ("enable", "disable"):
                    saved = hub.set_enabled(channel_id, action == "enable")
                    app.users.audit(f"channel-{action}", who, True, f"{saved['type']} {saved['name']}")
                    self._json(200, saved)
                    return
                if action == "delete":
                    gone = hub.get(channel_id)
                    ok = hub.delete(channel_id)
                    app.users.audit("channel-delete", who, ok, f"{gone['type']} {gone.get('name')}" if gone else channel_id)
                    self._json(200 if ok else 404, {"ok": ok})
                    return
                if action == "test":
                    ok, detail = hub.test(channel_id)
                    app.users.audit("channel-test", who, ok, detail)
                    self._json(200, {"ok": ok, "detail": detail})
                    return
                if action == "authorize":
                    saved = hub.add_target(channel_id, str(body.get("chat") or ""))
                    app.users.audit("channel-authorize", who, True, f"telegram chat {body.get('chat')}")
                    self._json(200, saved)
                    return
                if action == "import":
                    settings = telegram_settings(app.config)
                    if not settings or hub.telegram() is not None:
                        raise ChannelError("沒有可搬入的設定檔Telegram，或網頁上已經有一個。")
                    saved = hub.import_config(settings, load_token(settings), who)
                    app.users.audit("channel-import", who, True, "telegram from config file")
                    self._json(200, saved)
                    return
            except (ChannelError, RuntimeError, OSError) as error:
                app.users.audit(f"channel-{action or 'unknown'}", who, False, str(error))
                self._json(400, {"error": scrub(error)})
                return
            self._json(400, {"error": "action must be save, enable, disable, delete, test, authorize or import"})

        def _continue(self, conv: Conversation, action: str, body: dict[str, Any]) -> None:
            """Branch a conversation, ask beside it, take up cut-off work, or choose its folders and machines."""
            who = principal_name(self.principal)
            if conv.user != who:
                self._json(403, {"error": "只有這段交談的主人可以這樣做。"})
                return
            owner = self.principal if isinstance(self.principal, User) else None
            try:
                if action == "resume":
                    ok = app.resume_turn(conv)
                    self._json(202 if ok else 409, {"ok": ok} if ok else {"error": "沒有中斷的工作可以接著做。"})
                elif action in ("folders", "machines"):
                    names = app.use_opened(conv, action, body.get("names"))
                    app.users.audit(f"{action}-use", who or "operator", True, "、".join(names))
                    self._json(200, {"ok": True, "names": names})
                else:
                    side = str(body.get("text") or "").strip() if body.get("side") else ""
                    if body.get("side") and not side:
                        raise chats.ChatError("請寫要在側欄問什麼")
                    turn = body.get("turn")
                    made = app.branch(conv, owner, turn if type(turn) is int else None, side)
                    self._json(201, made.summary())
            except (FolderError, chats.ChatError) as error:
                self._json(400, {"error": str(error)})
            except (ValueError, OSError) as error:
                self._json(400, {"error": scrub(error)})

        def _manage_plugins(self, body: dict[str, Any]) -> None:
            action, who = str(body.get("action") or "")[:20], principal_name(self.principal) or "operator"
            try:
                result, detail = app.plugin_action(action, body, who)
            except (PluginError, OutsideError, ModelError, OSError) as error:
                app.users.audit(f"plugin-{action}", who, False, f"{str(body.get('id') or body.get('url') or '')[:80]} {scrub(error)}"[:200])
                self._json(400, {"error": scrub(error)})
                return
            if detail:
                app.users.audit(f"plugin-{action}", who, True, detail)
            self._json(200, result)

        def _manage_opened(self, kind: str, store: Any, body: dict[str, Any]) -> None:
            """Open, change or close a folder or a machine; for a machine also try it and confirm its host key."""
            if not self._admin_only():
                return
            action, who = str(body.get("action") or ""), principal_name(self.principal) or "operator"
            form = body.get(kind) if isinstance(body.get(kind), dict) else {}
            name, result = str(form.get("name") or body.get("name") or "")[:40], {"ok": True}
            try:
                if action == "save":
                    saved = store.save(form, str(body.get("replace") or ""))
                    what = f"{saved.path} {'可寫' if saved.write else '唯讀'}" if kind == "folder" else \
                        f"{saved.host}:{saved.dir} {'可執行' if saved.run else '只能看'}"
                    detail = f"{saved.name} {what} {'、'.join(saved.users) or '所有人'}"
                elif action == "delete":
                    store.delete(name)
                    detail = name
                elif kind == "machine" and action in ("test", "keys", "trust"):
                    machine = next((m for m in store.list() if m.name == name), None)
                    if machine is None:
                        raise FolderError("找不到這台機器，可能已經被移除。")
                    detail = f"{machine.name} {machine.host}"
                    if action == "test":
                        result["hostname"] = try_out(machine)
                    elif action == "keys":
                        keys = host_keys(machine)
                        result.update({key: keys[key] for key in ("fingerprints", "known", "changed")})
                    else:
                        prints = [str(p) for p in body.get("fingerprints") or []][:10]
                        trust_host(machine, prints)
                        detail += " " + " ".join(prints)
                else:
                    self._json(400, {"error": "unknown action"})
                    return
            except (FolderError, OSError) as error:
                app.users.audit(f"{kind}-{action}", who, False, f"{name} {scrub(error)}"[:200])
                self._json(400, {"error": scrub(error)})
                return
            app.users.audit(f"{kind}-{action}", who, True, detail[:200])
            self._json(200, result)

        def _manage_mcp(self, body: dict[str, Any]) -> None:
            """MCP servers: everybody signs in and out as themselves, administrators change the list."""
            action, name = str(body.get("action") or ""), str(body.get("name") or "")[:40]
            who, owner, store = principal_name(self.principal) or "operator", principal_name(self.principal), app.mcp_store
            if action not in ("signin", "finish", "signout") and not self._admin_only():
                return
            try:
                if action == "signin":
                    self._json(200, {"url": app.mcp_sign_in(name, owner, self._own_origin(body.get("origin")))})
                    return
                if action == "finish":
                    name = app.mcp_finish(owner, body)
                    result: dict[str, Any] = {"ok": True, "name": name}
                elif action == "signout":
                    store.sign_out(name, owner)
                    result = {"ok": True}
                elif action in ("create", "update"):
                    form = body.get("server") if isinstance(body.get("server"), dict) else {}
                    token = body.get("token")
                    store.save(name, form, who, create=action == "create", token=None if token is None else str(token),
                               headers=body.get("headers"))
                    result = {"ok": True}
                elif action == "connect":
                    picked = form_of(name)
                    if picked is None or picked["auth"] == "token":
                        raise McpStoreError("這個服務要先填金鑰，請用「新增伺服器」。")
                    store.save(name, picked, who, create=True)
                    result = {"ok": True}
                elif action in ("enable", "disable"):
                    store.set_enabled(name, action == "enable")
                    result = {"ok": True}
                elif action == "delete":
                    store.delete(name)
                    result = {"ok": True}
                elif action == "test":
                    tools = store.test(name, owner)
                    result = {"ok": True, "tools": [{"name": str(t["name"]), "description": str(t.get("description") or "")[:300],
                                                     "read_only": bool((t.get("annotations") or {}).get("readOnlyHint"))} for t in tools]}
                elif action == "check":
                    form = body.get("server") if isinstance(body.get("server"), dict) else {}
                    self._json(200, {"sign_in": needs_sign_in(clean_server_url(form.get("url")), str(form.get("ca_pem") or ""))})
                    return
                elif action == "import":
                    result = app.mcp_import(body, who)
                else:
                    self._json(400, {"error": "action must be signin, finish, signout, create, update, enable, disable, "
                                              "delete, test, check or import"})
                    return
                app.reset_tools()
                app.users.audit(f"mcp-{action}", who, True, name or ",".join(result.get("added") or []))
                self._json(200, result)
            except (McpStoreError, McpError, ChannelError, OSError, ValueError) as error:
                app.users.audit(f"mcp-{action}", who, False, f"{name} {scrub(error)}"[:200])
                self._json(400, {"error": scrub(error)})

        def _own_origin(self, value: Any) -> str:
            """The address this page is open at, as it says itself, accepted only when it is the one it reached us by."""
            parts = urlsplit(str(value or ""))
            if parts.scheme not in ("http", "https") or parts.netloc.lower() != (self.headers.get("Host") or "").strip().lower():
                raise McpStoreError("網址對不上這台伺服器，請重新整理頁面再試。")
            return f"{parts.scheme}://{parts.netloc}"

        def _manage_model(self, body: dict[str, Any]) -> None:
            action = str(body.get("action") or "")
            name = str(body.get("name") or "")[:40]
            who = principal_name(self.principal) or "operator"
            store = app.model_store
            form = body.get("model") if isinstance(body.get("model"), dict) else {}
            # The key is write-only: it is never echoed, logged or put into the audit trail.
            key = body.get("key")
            key = None if key is None else str(key)
            try:
                if action in ("create", "update"):
                    saved = store.save(name, form, who, create=action == "create", key=key)
                    app.reload_models()
                    detail = f"{saved['name']} {saved['model']} @ {saved['endpoint']}" + \
                        ("" if key is None else "（含金鑰）" if action == "create" else "（換金鑰）")
                    app.users.audit(f"model-{action}", who, True, detail)
                    self._json(200, saved)
                    return
                if action == "key":
                    saved = store.set_key(name, key or "")
                    app.reload_models()
                    app.users.audit("model-key", who, True, f"{name}末四碼{saved['key_last4'] or '-'}")
                    self._json(200, saved)
                    return
                if action == "restore_key":
                    saved = store.restore_key(name)
                    app.reload_models()
                    app.users.audit("model-key-restore", who, True, name)
                    self._json(200, saved)
                    return
                if action in ("enable", "disable"):
                    if action == "disable" and not app.models_would_remain(without=name):
                        raise ModelError("這是目前唯一能用的模型，停用後系統就沒有模型可以回答。請先加入另一個模型。")
                    saved = store.set_enabled(name, action == "enable")
                    app.reload_models()
                    app.users.audit(f"model-{action}", who, True, name)
                    self._json(200, saved)
                    return
                if action == "delete":
                    if not app.models_would_remain(without=name):
                        raise ModelError("這是目前唯一能用的模型，刪除後系統就沒有模型可以回答。請先加入另一個模型。")
                    store.delete(name)
                    app.reload_models()
                    app.users.audit("model-delete", who, True, name)
                    self._json(200, {"ok": True})
                    return
                if action == "settings":
                    cloud = body.get("cloud_enabled")
                    deny = body.get("deny_origins")
                    deny = [str(code) for code in deny] if isinstance(deny, list) else None
                    after = {**store.settings(), **({"cloud_enabled": bool(cloud)} if cloud is not None else {}),
                             **({"deny_origins": deny} if deny is not None else {})}
                    if not app.models_would_remain(after):
                        raise ModelError("這樣設定之後沒有任何模型可以用，請先加入一個地端模型。")
                    saved = store.set_settings(None if cloud is None else bool(cloud), deny)
                    app.reload_models()
                    app.users.audit("model-settings", who, True,
                                    f"雲端模型{'開放' if saved['cloud_enabled'] else '關閉'}；拒絕來源{','.join(saved['deny_origins']) or '無'}")
                    self._json(200, saved)
                    return
                if action == "auxiliary":
                    slot = str(body.get("slot") or "")
                    if slot not in SLOTS or (name and name not in app.config.providers):
                        raise ModelError("沒有這件雜務或這個模型。")
                    if slot in (getattr(app.config, "auxiliary", None) or {}):
                        raise ModelError("這件雜務的模型由設定檔[auxiliary]決定，網頁上不能改。")
                    store.set_auxiliary(slot, name)
                    app.users.audit("model-auxiliary", who, True, f"{slot} {name or '跟著交談'}")
                    self._json(200, {"ok": True})
                    return
                if action == "test":
                    ok, text, ms = chat_test(store.entry(name))
                    saved = store.record_test(name, ok, ms, scrub(text))
                    app.users.audit("model-test", who, ok, f"{name} {ms} ms")
                    self._json(200, {"ok": ok, "text": scrub(text), "ms": ms, "model": saved})
                    return
                if action == "probe":
                    entry = {"base_url": form.get("base_url") or (PRESETS.get(str(form.get("preset") or "")) or {}).get("base_url"),
                             "api": form.get("api") or (PRESETS.get(str(form.get("preset") or "")) or {}).get("api") or "openai"}
                    if key:
                        entry["api_key"] = key
                    elif name in store.names():
                        entry["api_key"] = store.entry(name).get("api_key")
                    entry["base_url"] = clean_url(entry["base_url"])
                    found = probe_provider(name or "new", entry, timeout=10)
                    app.users.audit("model-probe", who, found.ok, f"{endpoint_host(entry['base_url'])} {len(found.models)}個")
                    self._json(200, {"ok": found.ok, "models": found.models[:500], "detail": scrub(found.detail)})
                    return
            except (ModelError, ChannelError, RuntimeError, OSError) as error:
                app.users.audit(f"model-{action or 'unknown'}", who, False, f"{name} {scrub(error)}"[:200])
                self._json(400, {"error": scrub(error)})
                return
            self._json(400, {"error": "action must be create, update, key, restore_key, enable, disable, delete, settings, auxiliary, test or probe"})

    return Handler


def start_server(
    config: ResolvedConfig,
    host: str = "127.0.0.1",
    port: int = 3080,
    token: str | None = None,
    approval_mode: str = "prompt",
    harness_factory: Callable[..., Harness] | None = None,
    app: WebApp | None = None,
    tls: str = "auto",
) -> tuple[ThreadingHTTPServer, WebApp, str]:
    """Bind the server and mount channels without serving yet; `serve` and the desktop
    window share this. Pass `app` to put a second listener on an existing instance."""
    bare = host.split("%")[0]
    if bare == "::1":
        bare = "[::1]"
    # Accounts are an authentication mechanism in their own right: with [auth]
    # configured, every /api call still has to present a credential, so a node
    # that people sign in to does not additionally need a shared token.
    if bare not in LOOPBACK_HOSTS and not token and not (getattr(config, "auth", None) or {}):
        raise PermissionError(
            f"refusing to bind {host} without --token; a non-loopback address exposes the harness to the network "
            "(configure [auth] to require sign-in instead)"
        )
    if app is None:
        app = WebApp(config, approval_mode=approval_mode, harness_factory=harness_factory)
        app.bound_host = bare
        app.has_token = bool(token)
        app.start_channels()
        app.start_reminders()
        app.start_superagent()
        app.start_resuming()
    elif bare not in LOOPBACK_HOSTS:
        # A second listener on the same app (the desktop window also serving as a
        # fleet node): the security page must report the exposed binding, not the
        # loopback one the window uses.
        app.bound_host = bare
        app.has_token = bool(token)
    if _wants_tls(tls, bare):
        from .tls import CertManager, TLSServer

        if app.certs is None:
            app.certs = CertManager()
            app.certs.ensure()
            app.start_tls_watch()
        server: ThreadingHTTPServer = TLSServer((host, port), make_handler(app, token), app.certs)
        probe = "127.0.0.1" if _unspecified(bare) else bare.strip("[]")
        app.certs.probe = (probe, server.server_address[1])
        scheme = "https"
    else:
        server = ThreadingHTTPServer((host, port), make_handler(app, token))
        server.daemon_threads = True
        scheme = "http"
    url = f"{scheme}://{host}:{server.server_address[1]}/"
    return server, app, url


def _tls_issue(info: dict[str, Any] | None, bound_host: str | None) -> dict[str, str] | None:
    """The report's governance chapter names a temporary or expiring certificate as work still to do."""
    if info is None:
        if bound_host and bound_host not in LOOPBACK_HOSTS:
            return {"item": "網頁只有http，登入密碼以明文傳送", "action": "安裝xharness[secure]後以https啟動"}
        return None
    if info["daysLeft"] < 0:
        return {"item": f"HTTPS憑證已在{info['validToTaipei']}（台北時間）過期", "action": "續約後到「管理 → HTTPS與憑證」上傳"}
    if info["selfSigned"]:
        return {"item": "HTTPS仍使用暫用自簽憑證，使用者會看到安全警告", "action": "上傳正式憑證，或在「管理 → HTTPS與憑證」產生CSR申請"}
    if info["daysLeft"] <= 30:
        return {"item": f"HTTPS憑證剩{info['daysLeft']}天到期", "action": "向憑證廠商續約後上傳"}
    return None


def _unspecified(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.strip("[]")).is_unspecified
    except ValueError:
        return host == ""


def _wants_tls(mode: str, bare: str) -> bool:
    """auto: https on every network-facing bind, plain http only for loopback (the desktop window)."""
    if mode == "off":
        return False
    if mode == "on" or bare not in LOOPBACK_HOSTS:
        if not crypto_available():
            if mode == "on":
                raise RuntimeError("https needs the cryptography package: pip install 'xharness[secure]'")
            print("xharness: WARNING serving plain http on a network address; install 'xharness[secure]' for https",
                  file=sys.stderr)
            return False
        return True
    return False


def serve(
    config: ResolvedConfig,
    host: str = "127.0.0.1",
    port: int = 3080,
    token: str | None = None,
    approval_mode: str = "prompt",
    open_browser: bool = True,
    harness_factory: Callable[..., Harness] | None = None,
    tls: str = "auto",
) -> int:
    try:
        server, app, url = start_server(config, host, port, token, approval_mode, harness_factory, tls=tls)
    except Exception as error:  # noqa: BLE001 - bind refusals and channel misconfiguration are startup errors, shown plainly
        print(f"xharness: {error}", file=sys.stderr)
        return 2
    print(f"xHarness {__version__} web UI at {url}  (model: {config.provider['model']}, approval: {approval_mode})", file=sys.stderr)
    if token:
        print("bearer token required for /api; paste it into the UI when asked", file=sys.stderr)
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.dispose()
    return 0


INDEX_HTML = r"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>xHarness</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<script>
/* Theme before first paint, so a dark-mode user never sees a white flash. */
(function(){var t=null;try{t=localStorage.getItem('xh-theme')}catch(e){}
if(!t&&window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches)t='dark';
document.documentElement.dataset.theme=t||'light';})();
</script>
<style>
/* ---- tokens: every colour on the page comes from here -------------------- */
:root{color-scheme:light;
  --brand:#bf181f;--brand-hi:#e0484f;--brand-dk:#9c1218;
  --bg:#e6edf4;--surface:rgba(255,255,255,.62);--surface-2:rgba(22,32,42,.065);--surface-3:rgba(22,32,42,.12);--solid:#f9fbfd;
  --ink:#16202a;--ink-2:#2b3741;--ink-3:#2f3b45;
  --tint:rgba(191,24,31,.08);--tint-2:rgba(191,24,31,.16);--brand-fill:#bf181f;--step:#e8f1fb;
  --ok:#2e7d32;--ok-tint:rgba(46,125,50,.12);--warn:#a85f05;--warn-tint:rgba(217,119,6,.13);
  --add-bg:rgba(46,125,50,.11);--add-ink:#1f6a24;--del-bg:rgba(191,24,31,.08);--del-ink:#9c1218;
  --sep:rgba(22,32,42,.09);
  --shadow:0 12px 32px rgba(22,32,42,.11);--shadow-sm:0 6px 20px rgba(22,32,42,.07);--shadow-xs:0 1px 3px rgba(22,32,42,.08);
  --pane:rgba(255,255,255,.58);--lens:rgba(255,255,255,.88);--rim:rgba(255,255,255,.95);--glow:rgba(255,255,255,.75);
  --sky-1:#9cc9f7;--sky-2:#f7bcc0;--sky-3:#c5b6fa;--orb-1:linear-gradient(145deg,#8fd0ff,#3f86f0);--orb-2:linear-gradient(145deg,#ffc9a8,#ee6f86);--orb-3:linear-gradient(145deg,#cdbcff,#8467ee);--orb-4:linear-gradient(145deg,#a9f0e4,#35b3c6);
  --orbs:.62;--orbs-far:.26;--lift:1.02;--sheen:linear-gradient(140deg,rgba(255,255,255,.74),rgba(255,255,255,.44) 42%,rgba(255,255,255,.56));--deep:0 2px 4px rgba(22,32,42,.05),0 22px 44px -18px rgba(28,52,92,.38);
  --c-blue:#2563eb;--c-green:#047857;--c-violet:#7c3aed;--c-amber:#b45309;--c-cyan:#0e7490;--c-pink:#be185d;
  --hero:linear-gradient(158deg,#0d1922,#13242f 56%,#1a3040);
  --code-bg:#0d1922;--code-ink:#dbe4ea;
  --font:"Microsoft JhengHei","PingFang TC","Noto Sans TC",system-ui,sans-serif;
  --mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace;
  --top:76px;--col:920px;--gut:22px;--ease:cubic-bezier(.22,.8,.3,1);
  --spring:linear(0,.06 4%,.23 9%,.62 19%,.86 27%,1 36%,1.045 45%,1.04 55%,1.01 70%,1);
}
:root[data-theme="dark"]{color-scheme:dark;
  --brand:#e0484f;--brand-dk:#bf181f;
  --bg:#0b1119;--surface:rgba(32,45,62,.58);--surface-2:rgba(255,255,255,.075);--surface-3:rgba(255,255,255,.14);--solid:#172230;
  --ink:#f0f4f8;--ink-2:#c9d3dc;--ink-3:#c6d0da;
  --tint:rgba(224,72,79,.14);--tint-2:rgba(224,72,79,.24);--brand-fill:#bf181f;--step:rgba(57,135,229,.18);
  --ok:#7bc47f;--ok-tint:rgba(46,125,50,.24);--warn:#e0a052;--warn-tint:rgba(217,119,6,.2);
  --add-bg:rgba(46,125,50,.22);--add-ink:#9ad99d;--del-bg:rgba(224,72,79,.17);--del-ink:#ffa2a5;
  --sep:rgba(255,255,255,.07);
  --shadow:0 12px 32px rgba(0,0,0,.4);--shadow-sm:0 4px 14px rgba(0,0,0,.3);--shadow-xs:0 1px 3px rgba(0,0,0,.35);
  --pane:rgba(30,42,58,.52);--lens:rgba(255,255,255,.17);--rim:rgba(255,255,255,.18);--glow:rgba(150,190,255,.13);
  --sky-1:#11365e;--sky-2:#401d37;--sky-3:#26256a;--orb-1:linear-gradient(145deg,#2f8cf0,#123a86);--orb-2:linear-gradient(145deg,#d9596c,#5c1c40);--orb-3:linear-gradient(145deg,#8566f0,#33248a);--orb-4:linear-gradient(145deg,#27a9bd,#0d4a63);
  --orbs:.5;--orbs-far:.14;--lift:.5;--sheen:linear-gradient(140deg,rgba(96,122,158,.26),rgba(16,25,38,.5) 42%,rgba(28,40,58,.44));--deep:0 2px 4px rgba(0,0,0,.25),0 24px 48px -20px rgba(0,0,0,.85);
  --c-blue:#5b93fb;--c-green:#34d399;--c-violet:#a78bfa;--c-amber:#fbb040;--c-cyan:#38c5dd;--c-pink:#f472b6;
  --code-bg:#08121a;
}
*{box-sizing:border-box}
/* `hidden` must win over any display set below (1.5.1 lost a day to this). */
[hidden]{display:none!important}
html,body{height:100%;margin:0}
body{font-family:var(--font);background:var(--bg);color:var(--ink);line-height:1.6;overflow:hidden;-webkit-font-smoothing:antialiased}
button{font:inherit;color:inherit}
a{color:var(--brand)}
svg.i{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes drift{0%,100%{transform:translate3d(-4%,0,0) scale(1)}50%{transform:translate3d(6%,4%,0) scale(1.14)}}
@keyframes blink{50%{opacity:0}}

/* ---- top bar: nothing but capsules; pages scroll underneath ---------------- */
.top{position:fixed;inset:0 0 auto 0;height:var(--top);z-index:40;display:flex;align-items:center;gap:10px;padding:0 16px;pointer-events:none}
.top>*{pointer-events:auto}
.iconbtn{position:relative;width:38px;height:38px;border-radius:11px;border:0;background:transparent;color:var(--ink-2);
  display:grid;place-items:center;cursor:pointer;flex:none;transition:background .2s,color .2s}
.iconbtn:hover{background:var(--tint);color:var(--ink)}
.iconbtn.on{background:var(--tint);color:var(--brand)}
.badge{position:absolute;top:0;right:-2px;min-width:20px;height:20px;padding:0 5px;border-radius:99px;background:var(--brand);
  color:#fff;font-size:15px;font-weight:700;line-height:20px;text-align:center}
.badge[hidden]{display:none}
.logo{display:flex;align-items:center;gap:11px;font-weight:800;font-size:20px;letter-spacing:.2px;color:var(--ink);text-decoration:none;margin:0 22px 0 2px;flex:none}
.logo .mark{width:34px;height:34px;border-radius:10px;background:var(--brand);display:grid;place-items:center}
.logo .mark svg{width:17px;height:17px;stroke:#fff;stroke-width:3.4;stroke-linecap:round;fill:none}
.tabs{display:flex;gap:4px;min-width:0}
.tab{font-size:16px;font-weight:700;padding:9px 16px;border-radius:11px;border:0;cursor:pointer;background:transparent;color:var(--ink-2);white-space:nowrap;
  display:flex;align-items:center;gap:7px;transition:background .2s,color .2s}
.tab:hover{background:var(--tint);color:var(--ink)}
.tab.on{background:var(--tint);color:var(--brand)}
.tab .cnt{font-size:15px;font-weight:700;background:var(--brand);color:#fff;border-radius:99px;padding:0 7px;line-height:20px}
.tab .cnt[hidden]{display:none}
.grow{flex:1}
#model-name{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.modelchip{display:flex;align-items:center;gap:8px;font-size:15px;color:var(--ink-2);padding:6px 12px;border-radius:99px;background:var(--surface-2);
  max-width:280px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-right:4px}
.live{width:8px;height:8px;border-radius:50%;background:var(--ok);flex:none;box-shadow:0 0 0 3px var(--ok-tint)}
.who-wrap{position:relative;flex:none}
.whobtn{display:flex;align-items:center;gap:8px;font-size:15px;padding:4px 10px 4px 4px;border-radius:999px;border:0;cursor:pointer;background:transparent;white-space:nowrap}
.whobtn:hover{background:var(--tint)}
.avatar{width:34px;height:34px;border-radius:50%;background:var(--brand);color:#fff;display:grid;place-items:center;font-size:15px;font-weight:700;flex:none}
.menu{position:absolute;right:0;top:calc(100% + 10px);min-width:264px;background:var(--surface);border-radius:16px;box-shadow:var(--shadow);padding:8px;display:none;z-index:50}
.menu.open{display:block;animation:rise .2s var(--ease)}
.menu .mhead{padding:10px 12px 8px}
.menu .mname{font-weight:700}
.menu .mrole{font-size:15px;color:var(--ink-3)}
.menu .mrow{padding:7px 12px;font-size:15px;color:var(--ink-2);display:flex;justify-content:space-between;gap:14px}
.menu .mrow span:last-child{color:var(--ink);text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:150px}
.menu .mitem{width:100%;display:flex;align-items:center;gap:10px;text-align:left;font-size:15px;padding:9px 12px;border-radius:10px;border:0;cursor:pointer;background:transparent}
.menu .mitem:hover{background:var(--tint)}
.menu .mitem[hidden]{display:none}
.menu .msep{height:1px;background:var(--sep);margin:6px 8px}
.meter{height:5px;border-radius:99px;background:var(--surface-3);overflow:hidden;margin-top:6px}
.meter i{display:block;height:100%;background:var(--brand);border-radius:99px}

/* ---- the app frame: rail | work | panel -------------------------------- */
.app{position:fixed;inset:var(--top) 0 0 0;display:flex}
/* The right column sits beside the conversation and is gone until a tab is opened in it. */
.review{position:relative;flex:none;width:min(var(--panel-w,560px),calc(100% - 420px));background:var(--surface);border-left:1px solid var(--sep);
  display:none;flex-direction:column;min-height:0}
body.review-open .review{display:flex}
.work{flex:1;min-width:0;display:flex;min-height:0;position:relative}
/* ---- the work area's left side ------------------------------------------------- */
.newtask{display:none;align-items:center;justify-content:center;gap:8px;min-height:40px;margin:0 0 8px;padding:0 14px;border-radius:12px;border:0;cursor:pointer;
  background:var(--brand-fill);color:#fff;font:inherit;font-weight:700;font-size:16px;white-space:nowrap;transition:background .2s}
.newtask:hover{background:var(--brand-dk)}
.search{display:flex;align-items:center;gap:8px;margin:0 0 6px;padding:8px 12px;border-radius:11px;background:var(--surface-2);color:var(--ink-3)}
.search input{flex:1;min-width:0;border:0;outline:none;background:transparent;font:inherit;font-size:15px;color:var(--ink)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--ink-3);opacity:.5;flex:none;display:inline-block}
.dot.running{background:var(--brand);opacity:1;animation:blink 1.1s steps(2) infinite}
.dot.waiting{background:var(--warn);opacity:1}
.dot.idle{background:var(--ok);opacity:1}
.muted{color:var(--ink-3);font-size:15px;padding:10px}

/* ---- conversation column ---------------------------------------------------- */
.conv{position:relative;flex:1;min-width:0;display:flex;flex-direction:column;min-height:0}
.conv-head{container-type:inline-size;min-width:0;display:flex;align-items:center;gap:10px;padding:10px 24px;min-height:54px;width:100%;max-width:var(--col);margin:0 auto}
.conv-head .title{font-weight:700;font-size:16px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.conv-head .use{font-size:15px;color:var(--ink-3);white-space:nowrap}
.pill{display:inline-flex;align-items:center;gap:6px;font-size:15px;font-weight:700;padding:3px 10px;border-radius:99px;white-space:nowrap;background:var(--surface-2);color:var(--ink-2)}
.pill.running{background:var(--tint);color:var(--brand)}
.pill.waiting{background:var(--warn-tint);color:var(--warn)}
.pill.idle{background:var(--ok-tint);color:var(--ok)}
.pill.error{background:var(--tint);color:var(--brand)}
.pill.applied{background:var(--ok-tint);color:var(--ok)}
.pill.pending{background:var(--warn-tint);color:var(--warn)}
.pill.skipped,.pill.denied{background:var(--surface-3);color:var(--ink-3)}
.ghostbtn{display:inline-flex;align-items:center;gap:7px;font-size:15px;font-weight:600;padding:7px 12px;border-radius:10px;border:0;cursor:pointer;
  background:transparent;color:var(--ink-2);white-space:nowrap;position:relative;transition:background .2s,color .2s}
.ghostbtn:hover{background:var(--tint);color:var(--ink)}
.ghostbtn.on{background:var(--tint);color:var(--brand)}
.ghostbtn .cnt{font-size:15px;font-weight:700;background:var(--ink-2);color:var(--surface);border-radius:99px;padding:0 7px;line-height:20px}
.ghostbtn.on .cnt,.ghostbtn .cnt.hot{background:var(--brand);color:#fff}
.scroller{flex:1;overflow-y:auto;min-height:0}
.thread{max-width:var(--col);margin:0 auto;padding:6px 24px 28px}
body.landing .thread{display:none}
body:not(.landing) .landing{display:none}

/* messages */
.m-user{display:flex;justify-content:flex-end;margin:20px 0 14px;animation:rise .35s var(--ease)}
.m-user>div{max-width:82%;display:flex;flex-direction:column;align-items:flex-end}
.m-user .bubble{max-width:100%;background:var(--surface-3);border-radius:18px 18px 6px 18px;padding:10px 15px;white-space:pre-wrap;word-break:break-word;font-size:16px}
.m-ai{margin:14px 0;font-size:16px;line-height:1.75;word-break:break-word;animation:rise .35s var(--ease)}
.m-ai>:first-child{margin-top:0}.m-ai>:last-child{margin-bottom:0}
.m-ai p{margin:.5em 0}
.m-ai h3,.m-ai h4,.m-ai h5,.m-ai h6{margin:1em 0 .4em;line-height:1.35}
.m-ai h3{font-size:18px}.m-ai h4{font-size:16px}.m-ai h5,.m-ai h6{font-size:16px}
.m-ai ul,.m-ai ol{margin:.4em 0;padding-left:1.4em}
.m-ai li{margin:.2em 0}
.m-ai code{font-family:var(--mono);font-size:.88em;background:var(--surface-2);padding:1px 6px;border-radius:6px}
.m-ai pre{background:var(--code-bg);color:var(--code-ink);border-radius:12px;padding:12px 14px;overflow:auto;margin:.7em 0;font:14px/1.6 var(--mono)}
.m-ai pre code{background:transparent;padding:0;font-size:inherit;color:inherit}
.tablewrap{overflow-x:auto;margin:.7em 0}
blockquote{margin:.7em 0;padding:10px 14px;border-radius:12px;background:color-mix(in srgb,var(--ink) 6%,transparent)}
.m-ai table{border-collapse:collapse;font-size:15px;min-width:60%}
.m-ai th{text-align:left;font-weight:700;color:var(--ink-2);padding:7px 12px;background:var(--surface-2)}
.m-ai td{padding:7px 12px;border-bottom:1px solid var(--sep)}
.cursor{display:inline-block;width:8px;height:1.05em;vertical-align:-2px;background:var(--brand);animation:blink 1s steps(2) infinite;border-radius:2px;margin-left:2px}
.m-note{margin:12px 0;font-size:15px;color:var(--ink-3);display:flex;align-items:center;gap:8px;animation:rise .35s var(--ease)}
.m-error{margin:14px 0;padding:12px 15px;border-radius:14px;background:var(--tint);color:var(--brand);font-size:15px;white-space:pre-wrap;word-break:break-word}

/* steps: what the agent did, one line per tool call */
.steps{margin:12px 0;border-radius:15px;background:var(--surface);box-shadow:var(--shadow-xs);animation:rise .3s var(--ease)}
.steps-head{width:100%;display:flex;align-items:center;gap:10px;padding:10px 14px;border:0;background:transparent;font-size:15px;color:var(--ink-2);cursor:pointer;text-align:left}
.steps-head .chev{transition:transform .2s;color:var(--ink-3)}
.steps.closed .steps-head .chev{transform:rotate(-90deg)}
.steps-body{padding:0 6px 8px}
.steps.closed .steps-body{display:none}
.step-row{display:flex;align-items:center;gap:10px;padding:6px 8px;border-radius:10px;cursor:pointer;font-size:15px}
.step-row:hover{background:var(--surface-2)}
.ic{width:28px;height:28px;border-radius:9px;background:var(--surface-2);display:grid;place-items:center;color:var(--ink-2);flex:none}
.ic svg.i{width:15px;height:15px}
.step .lb{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink)}
.step .lb code{font-family:var(--mono);font-size:15px;color:var(--ink-2);margin-left:6px}
.step .tm{font-size:15px;color:var(--ink-3);white-space:nowrap}
.delta{font:15px var(--mono);white-space:nowrap}
.delta .a{color:var(--add-ink)}.delta .d{color:var(--del-ink);margin-left:6px}
.spin{width:14px;height:14px;border-radius:50%;border:2px solid var(--surface-3);border-top-color:var(--brand);animation:spin .8s linear infinite;flex:none}
.okmark{color:var(--ok)}.badmark{color:var(--brand)}
.step-detail{display:none;margin:2px 8px 10px 46px}
.step.open .step-detail{display:block}
.step-detail .cap{font-size:15px;color:var(--ink-3);margin:6px 0 4px}
.pre{background:var(--code-bg);color:var(--code-ink);border-radius:10px;padding:10px 12px;font:14px/1.55 var(--mono);white-space:pre-wrap;word-break:break-word;max-height:300px;overflow:auto;margin:0}

/* what each agent of a conversation is doing */
.mcard{margin:12px 0;border-radius:15px;background:var(--surface);box-shadow:var(--shadow-xs);animation:rise .3s var(--ease)}
.mc-head{width:100%;display:flex;align-items:center;gap:10px;padding:10px 14px;border:0;background:transparent;font:inherit;text-align:left;color:var(--ink);cursor:pointer}
.mc-who{flex:1;min-width:0}
.mc-who b{display:block;font-size:16px;line-height:1.3}
.mc-now{display:block;font-size:15px;color:var(--ink-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mc-tm{font-size:15px;color:var(--ink-2);white-space:nowrap;font-variant-numeric:tabular-nums}
.mc-body{padding:0 14px 12px;max-height:380px;overflow-y:auto;overscroll-behavior:contain}
.mcard.closed .mc-body{display:none}
.mc-task{font-size:15px;color:var(--ink-2);background:var(--surface-2);border-radius:11px;padding:8px 12px;white-space:pre-wrap;word-break:break-word;max-height:110px;overflow-y:auto}
.mc-say{font-size:16px;margin:8px 0}
.mc-result{background:var(--surface-2);border-radius:11px;padding:8px 14px;margin-top:10px}
.nowbar{display:flex;flex-wrap:wrap;gap:6px 18px;max-width:calc(var(--col) - 48px);margin:0 auto 8px;padding:8px 14px;border-radius:13px;background:var(--surface);box-shadow:var(--shadow-xs);font-size:15px;color:var(--ink-2)}
.nowbar>span{display:flex;align-items:center;gap:8px;min-width:0;max-width:100%}
.nowbar b{color:var(--ink);white-space:nowrap}
.nowbar .do{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.nowbar .t{white-space:nowrap;font-variant-numeric:tabular-nums}

/* diffs */
.diff{font:14px/1.6 var(--mono);border-radius:11px;background:var(--surface-2);overflow:auto;max-height:340px}
.diff div{padding:0 12px;white-space:pre;min-width:max-content}
.diff .a{background:var(--add-bg);color:var(--add-ink)}
.diff .d{background:var(--del-bg);color:var(--del-ink)}
.diff .h{color:var(--ink-3);background:var(--surface-3)}
.diff .more{color:var(--ink-3);font-family:var(--font);padding:6px 12px}

/* approvals and questions: a tinted block that asks for a decision */
.ask{margin:14px 0;border-radius:16px;background:var(--warn-tint);padding:14px 16px;animation:rise .3s var(--ease)}
.ask .ask-t{display:flex;align-items:center;gap:8px;font-weight:700;font-size:15.5px;color:var(--warn)}
.ask .ask-s{margin-top:6px;font:14px/1.55 var(--mono);white-space:pre-wrap;word-break:break-word;color:var(--ink)}
.ask .ask-q{margin-top:6px;font-size:16px;white-space:pre-wrap;word-break:break-word;color:var(--ink)}
.ask .diff{margin-top:10px;max-height:240px;background:var(--surface)}
.ask .acts{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;align-items:center}
.ask.done{background:var(--surface-2);padding:10px 14px}
.ask.done .ask-t{color:var(--ink-2);font-weight:600;font-size:15px}
.ask.done .diff,.ask.done .acts,.ask.done .qopts,.ask.done .qfree{display:none}
.ask.done.keep .qopts{display:grid}
.btn{display:inline-flex;align-items:center;gap:7px;font-size:15px;font-weight:600;padding:8px 15px;border-radius:11px;border:0;cursor:pointer;
  background:var(--surface);color:var(--ink);box-shadow:var(--shadow-xs);transition:background .2s,transform .15s}
.btn:hover{transform:translateY(-1px)}
.btn.primary{background:var(--brand);color:#fff}
.btn.primary:hover{background:var(--brand-dk)}
.btn.sm{padding:6px 11px;font-size:15px;border-radius:9px}
.btn.quiet{background:transparent;box-shadow:none;color:var(--ink-2)}
.btn.quiet:hover{background:var(--tint);color:var(--ink)}
.btn:disabled{opacity:.5;cursor:not-allowed;transform:none}
.linkbtn{border:0;background:transparent;color:var(--ink-2);font-size:15px;cursor:pointer;padding:4px 6px;border-radius:7px}
.linkbtn:hover{color:var(--brand);background:var(--tint)}
.qopts{display:grid;gap:8px;margin-top:12px}
.qopt{display:flex;flex-direction:column;gap:2px;text-align:left;padding:10px 14px;border-radius:12px;border:0;cursor:pointer;background:var(--surface);
  box-shadow:var(--shadow-xs);transition:transform .15s}
.qopt:hover:not(:disabled){transform:translateY(-1px)}
.qopt:disabled{cursor:default;color:var(--ink-3)}
.qopt.chosen{background:var(--brand);color:#fff}
.qopt.chosen .qd{color:rgba(255,255,255,.85)}
.qopt .ql{font-weight:700;font-size:16px}
.qopt .qd{font-size:15px;color:var(--ink-3)}
.qfree{display:flex;gap:8px;margin-top:10px}
.qfree input,.field{flex:1;min-width:0;font:inherit;font-size:15px;padding:9px 12px;border-radius:10px;background:var(--surface);color:var(--ink);border:1px solid var(--surface-3);outline:none}
.qfree input:focus,.field:focus{border-color:var(--brand)}
.qerr{font-size:15px;color:var(--brand);margin-top:6px}

/* ---- composer ---------------------------------------------------------------- */
.composer-wrap{padding:0 24px 14px}
.composer{max-width:calc(var(--col) - 48px);margin:0 auto;background:var(--surface);border-radius:20px;box-shadow:var(--shadow);padding:8px 8px 8px 16px;transition:box-shadow .2s}
.composer.focus{box-shadow:0 0 0 3px var(--tint-2),var(--shadow)}
.composer.over{box-shadow:0 0 0 3px var(--brand),var(--shadow)}
.composer textarea{display:block;width:100%;border:0;outline:none;background:transparent;resize:none;font:inherit;font-size:16px;line-height:1.55;color:var(--ink);
  min-height:30px;padding:8px 0 4px}
.composer textarea::placeholder{color:var(--ink-3)}
.cbar{display:flex;align-items:center;gap:6px;margin-top:2px}
.queued{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0}
.queued:empty{display:none}
.qfile{display:flex;align-items:center;gap:6px;font-size:15px;padding:3px 6px 3px 10px;border-radius:99px;background:var(--surface-2);color:var(--ink-2)}
.qfile button{border:0;background:transparent;color:var(--ink-3);cursor:pointer;width:20px;height:20px;border-radius:50%;display:grid;place-items:center}
.qfile button:hover{color:var(--brand);background:var(--tint)}
.sendbtn{width:38px;height:38px;border-radius:12px;border:0;cursor:pointer;background:var(--brand);color:#fff;display:grid;place-items:center;flex:none;transition:background .2s,transform .15s}
.sendbtn:hover{background:var(--brand-dk)}
.sendbtn:disabled{opacity:.4;cursor:not-allowed}
.sendbtn.stop{background:var(--surface-3);color:var(--ink)}
.sendbtn.stop:hover{background:var(--tint-2)}
.sendbtn svg.i{width:17px;height:17px;stroke-width:2.2}
.hint{max-width:calc(var(--col) - 48px);margin:6px auto 0;font-size:15px;color:var(--ink-3);text-align:center;min-height:18px}

/* slash commands: a list above the composer, and their results in the thread */
.composer{position:relative}
.cmdpop{position:absolute;left:0;right:0;bottom:calc(100% + 8px);background:var(--surface);border-radius:16px;box-shadow:var(--shadow);padding:6px;
  max-height:300px;overflow-y:auto;z-index:30;animation:rise .18s var(--ease)}
.cmdpop .ci{display:flex;align-items:baseline;gap:10px;padding:8px 10px;border-radius:10px;cursor:pointer;font-size:15px}
.cmdpop .ci.on{background:var(--tint)}
.cmdpop .cn{font-family:var(--mono);font-weight:700;color:var(--brand);white-space:nowrap}
.cmdpop .ca{font-family:var(--mono);font-size:15px;color:var(--ink-3);white-space:nowrap}
.cmdpop .ch{color:var(--ink-2);font-size:15px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.m-cmd{margin:14px 0;border-radius:14px;background:var(--surface-2);padding:10px 14px;animation:rise .3s var(--ease)}
.m-cmd .cl{font:15px var(--mono);color:var(--ink-3);margin-bottom:4px}
.m-cmd .ct{white-space:pre-wrap;word-break:break-word;font-size:15px}
.m-cmd.bad .ct{color:var(--brand)}
.summary-box{margin:8px 0 0;font-size:15px;color:var(--ink-2);background:var(--surface-2);border-radius:12px;padding:10px 14px}
/* under each reply: copy and rate */
.replybar{display:flex;align-items:center;gap:2px;margin:-4px 0 8px}
.replybar .spent{margin-left:6px;border:0;background:transparent;font:inherit;font-size:15px;color:var(--ink-3);cursor:pointer;padding:3px 8px;border-radius:9px;text-align:left}
.replybar .spent:hover{background:var(--surface-2);color:var(--ink)}
.m-note .btn{margin-left:8px}
.ask-sel{position:fixed;z-index:60;display:flex;gap:4px;padding:5px;border-radius:99px;background:var(--solid);box-shadow:var(--shadow)}
.quotes{display:grid;gap:6px;margin:4px 0}
.quotes:empty{display:none}
.qquote{display:flex;align-items:flex-start;gap:8px;padding:8px 8px 8px 14px;border-radius:14px;background:var(--surface-2);color:var(--ink-2);font-size:15px;line-height:22px}
.qquote span{flex:1;min-width:0;max-height:66px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.bubble blockquote{margin:0 0 8px;padding:8px 12px;border:0;border-radius:12px;background:rgba(127,140,155,.18);font-size:15px;white-space:pre-wrap;overflow-wrap:anywhere}
.growbtn{position:absolute;right:10px;top:8px;width:34px;height:34px;z-index:2}
.composer.long textarea{padding-right:44px}
.composer.long .quotes{margin-right:40px}
#rv-side{display:flex;flex-direction:column;gap:8px;overflow:hidden;padding-bottom:12px}
.side-tabs{display:flex;gap:6px;overflow-x:auto;flex:none;padding-bottom:2px}
.side-tabs button{flex:none;max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;border:0;border-radius:99px;padding:5px 12px;font:inherit;font-size:15px;cursor:pointer;background:var(--surface-2);color:var(--ink-2)}
.side-tabs button.on{background:var(--tint);color:var(--ink);font-weight:700}
.side-tabs .dot{display:inline-block;margin-left:6px}
.side-bar{display:flex;gap:10px;flex:none}
.side-thread{flex:1;min-height:0;overflow-y:auto;padding:0 4px}
.side-box{flex:none;display:flex;align-items:flex-end;gap:6px;background:var(--surface-2);border-radius:16px;padding:6px 6px 6px 14px}
.side-box:focus-within{box-shadow:0 0 0 3px var(--tint-2)}
.side-box textarea{flex:1;min-width:0;border:0;outline:none;background:transparent;resize:none;font:inherit;font-size:16px;line-height:1.5;color:var(--ink);padding:7px 0;max-height:160px}
.side-box textarea::placeholder{color:var(--ink-3)}
.tl-todo,.tl-turn{background:var(--surface-2);border-radius:14px;padding:12px 14px;margin-bottom:10px;font-size:15px}
.tl-bar{height:6px;border-radius:99px;background:var(--surface-3);overflow:hidden;margin:5px 0}
.tl-bar i{display:block;height:100%;border-radius:99px;background:#2563eb}
.tl-todo .tl-bar i{background:#059669}.tl-s.tool .tl-bar i{background:#7c3aed}.tl-s.compaction .tl-bar i{background:#d97706}.tl-s.bad .tl-bar i{background:#dc2626}
.tl-do{display:flex;gap:10px;padding:3px 0}.tl-do .st{flex:none;width:52px;color:var(--ink-3)}.tl-do.in_progress{font-weight:700}
.tl-turn summary{cursor:pointer;list-style:none}.tl-turn summary::-webkit-details-marker{display:none}
.tl-turn[open] summary{margin-bottom:8px}
.tl-h{display:flex;gap:8px;align-items:center}.tl-h b{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tl-m,.tl-t{color:var(--ink-3)}
.tl-s{padding:5px 0}.tl-l{display:flex;gap:10px}.tl-l .nm{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.tl-l .tm{white-space:nowrap;color:var(--ink-3)}
.folderpop{right:auto;width:min(360px,100%);padding:10px 12px}
.fp-h{font-size:15px;color:var(--ink-3);margin-bottom:4px}
.fp-i{display:flex;align-items:center;gap:10px;padding:7px 2px;cursor:pointer;font-size:15px}.fp-i input{width:18px;height:18px;accent-color:var(--brand)}.fp-i .m{color:var(--ink-3)}
.rb{width:30px;height:30px;border-radius:9px;border:0;background:transparent;color:var(--ink-3);display:grid;place-items:center;cursor:pointer}
.rb:hover{background:var(--surface-2);color:var(--ink)}
.rb.on{color:var(--brand);background:var(--tint)}
.rb svg.i{width:15px;height:15px}
.rnote{display:flex;gap:6px;flex:1;max-width:420px;margin-left:6px}
.rnote input{flex:1;min-width:0;font:inherit;font-size:15px;padding:5px 10px;border-radius:9px;background:var(--surface);color:var(--ink);border:1px solid var(--surface-3);outline:none}
.rnote input:focus{border-color:var(--brand)}
.rmsg{font-size:15px;color:var(--ink-3);margin-left:6px}
.modelsel{font:inherit;font-size:15px;color:var(--ink-2);background:var(--surface-2);border:0;border-radius:99px;padding:4px 26px 4px 10px;max-width:230px;cursor:pointer;
  appearance:none;-webkit-appearance:none;background-image:linear-gradient(45deg,transparent 50%,currentColor 50%),linear-gradient(135deg,currentColor 50%,transparent 50%);
  background-position:calc(100% - 13px) 52%,calc(100% - 9px) 52%;background-size:4px 4px;background-repeat:no-repeat}
.accesssel.auto{background-color:var(--warn-tint);color:var(--warn)}
.substeps{margin-left:32px}
.step .rv{font-size:15px;color:var(--ink-3);white-space:nowrap}.step .rv.refuse{color:var(--brand)}.step .rv.ask{color:var(--warn)}
body.plan-on .composer{box-shadow:0 0 0 3px var(--warn-tint),var(--shadow)}
.goalwrap{position:sticky;top:0;z-index:5;max-width:var(--col);margin:0 auto;padding:0 24px}
.goalwrap:has(.goalbar[hidden]){display:none}
.goalbar{margin:8px 0;padding:10px 14px;border-radius:14px;background:var(--tint);display:flex;align-items:center;gap:10px;font-size:15px;backdrop-filter:blur(8px)}
.goalbar .gt{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.goalbar .gr{font-size:15px;color:var(--brand);font-weight:700;white-space:nowrap}
.goalbar.done{background:var(--ok-tint)}.goalbar.done .gr{color:var(--ok)}
.goalbar.blocked,.goalbar.incomplete,.goalbar.stopped,.goalbar.failed{background:var(--warn-tint)}
.goalbar.blocked .gr,.goalbar.incomplete .gr,.goalbar.stopped .gr,.goalbar.failed .gr{color:var(--warn)}
.approve-plan{margin:2px 0 14px}
.imgchip{position:relative;width:52px;height:52px;border-radius:10px;overflow:hidden;background:var(--surface-2);flex:none}
.imgchip img{width:100%;height:100%;object-fit:cover;display:block}
.imgchip button{position:absolute;top:2px;right:2px;width:20px;height:20px;border-radius:50%;border:0;background:rgba(0,0,0,.55);color:#fff;display:grid;place-items:center;cursor:pointer}
.imgchip button svg.i{width:12px;height:12px}
.m-user .att{font-size:15px;color:var(--ink-3);text-align:right;margin-top:4px}
.job{background:var(--surface-2);border-radius:14px;padding:10px 12px;margin:10px 2px}
:root{--sp-1:#2563eb;--sp-2:#059669;--sp-3:#7c3aed;--sp-4:#ea580c;--sp-5:#0891b2;--sp-6:#db2777}
:root[data-theme="dark"]{--sp-1:#6b9cf5;--sp-2:#34c49a;--sp-3:#a78bfa;--sp-4:#f59a5c;--sp-5:#3fbfd9;--sp-6:#f06aa8}
.disc{background:var(--surface);border-radius:16px;box-shadow:var(--shadow-sm);margin:14px 0;overflow:hidden;animation:rise .35s var(--ease)}
.disc-h{display:flex;align-items:center;gap:10px;padding:12px 14px;background:var(--surface-2)}
.disc-h .ic{flex:none;width:30px;height:30px;border-radius:10px;display:grid;place-items:center;background:var(--tint);color:var(--brand)}
.disc-h .tt{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px}
.disc-h .tt b{font-size:15.5px;line-height:1.4}
.disc-h .m,.dn .m{font-size:15px;color:var(--ink-3)}
.disc-body{padding:4px 14px 8px;max-height:560px;overflow:auto}
.dturn{display:flex;gap:10px;padding:10px 0}
.dturn+.dturn{border-top:1px solid var(--sep)}
.dturn.caucus{padding-left:14px}
.dturn .av{flex:none;width:30px;height:30px;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:15px;
  color:var(--c);background:color-mix(in srgb,var(--c) 15%,transparent)}
.dturn .av.face{background:transparent;box-shadow:none}
.dturn .db{flex:1;min-width:0}
.dn{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:15px}
.dn .tag{font-size:15px;font-weight:700;padding:1px 8px;border-radius:99px;background:var(--surface-2);color:var(--ink-2)}
.dn .tag.warn{background:var(--warn-tint);color:var(--warn)}
.dt.m-ai{margin:2px 0 0;font-size:15.5px;animation:none}
.disc-end{padding:12px 14px 14px;background:var(--surface-2)}
.disc-invite{padding:12px 14px;background:var(--warn-tint)}
.disc-invite .cl{font-size:15px;font-weight:700;color:var(--warn);margin-bottom:4px}
.disc-invite .m{font-size:15px;color:var(--ink-2);line-height:1.6}
.disc-invite .row{display:flex;align-items:center;gap:10px;margin:8px 0}
.disc-invite code{flex:1;min-width:0;font:15px var(--mono);background:var(--surface);border-radius:8px;padding:6px 8px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.disc-end .cl{font-size:15px;font-weight:700;color:var(--ink-3);letter-spacing:.04em;margin-bottom:2px}
.job-h{display:flex;align-items:center;gap:8px}
.job-h .c{flex:1;min-width:0;font:15px var(--mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.job .m{font-size:15px;color:var(--ink-3);margin-top:4px}
.pill.done{background:var(--ok-tint);color:var(--ok)}.pill.failed,.pill.timeout{background:var(--tint);color:var(--brand)}.pill.stopped{background:var(--surface-3);color:var(--ink-3)}

/* ---- landing: a question and the composer, nothing else ------------------------- */
div.landing{max-width:var(--col);margin:0 auto;padding:0 24px 18px;text-align:center}
div.landing h1{margin:0;font-size:26px;line-height:1.4}
div.landing p{margin:6px 0 0;color:var(--warn);font-weight:700}
body.landing .conv{justify-content:center;padding-bottom:10vh}
body.landing .scroller{flex:none}
.starts{display:none;flex-wrap:wrap;justify-content:center;gap:8px;max-width:var(--col);margin:10px auto 0}
body.landing .starts{display:flex}
.starts button{display:inline-flex;align-items:center;gap:8px;min-height:40px;padding:0 14px;border:0;border-radius:99px;background:var(--surface);box-shadow:var(--shadow-xs);
  color:var(--ink);font:inherit;font-size:16px;cursor:pointer}
.starts button:hover{background:var(--surface-2)}

/* ---- review pane --------------------------------------------------------------- */
.seg{display:flex;gap:2px;background:var(--surface-2);border-radius:11px;padding:3px;margin:0 14px 8px}
.seg button{flex:1;border:0;background:transparent;padding:6px 8px;border-radius:9px;font-size:15px;font-weight:600;color:var(--ink-2);cursor:pointer;white-space:nowrap}
.seg button.on{background:var(--surface);color:var(--ink);box-shadow:var(--shadow-xs)}
.empty{color:var(--ink-3);font-size:15px;line-height:1.7;padding:26px 14px;text-align:center}
.empty b{display:block;color:var(--ink-2);font-size:16px;margin-bottom:4px}
.row{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:11px}
.row:hover{background:var(--surface-2)}
.row .rn{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:15px}
.row .rm{font-size:15px;color:var(--ink-3);white-space:nowrap}
.tool{padding:9px 10px;border-radius:11px}
.tool .tn{font:15px var(--mono);display:flex;gap:8px;align-items:center}
.tool .td{font-size:15px;color:var(--ink-3);margin-top:2px;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.tag{font-family:var(--font);font-size:15px;font-weight:700;padding:1px 8px;border-radius:99px;background:var(--warn-tint);color:var(--warn)}
.tag.ro{background:var(--surface-3);color:var(--ink-3)}
.sub{font-size:15px;font-weight:700;letter-spacing:.06em;color:var(--ink-3);padding:14px 10px 4px}
.stale{color:var(--warn)}

/* ---- full pages: fleet and admin -------------------------------------------- */
.page{flex:1;overflow-y:auto;min-height:0}
.page-in{padding:0 var(--gut) 48px}
.page-head{display:flex;align-items:center;gap:12px 20px;flex-wrap:wrap}
.page-head .grow{min-width:20px}
body:not(.view-chat) .conv,body:not(.view-chat) .review{display:none}
body:not(.view-forge) #forge{display:none}
body:not(.view-events) #events{display:none}
body:not(.view-fleet) #fleet{display:none}
body:not(.view-admin) #admin{display:none}
body:not(.view-agent) #agent{display:none}
body:not(.view-team) #team{display:none}
body:not(.view-group) #groupnew{display:none}
.clist{padding:0 0 10px}
.csec{margin-bottom:6px}
.csec-h{display:flex;align-items:center;gap:4px;min-height:32px}
.csec-t{display:flex;align-items:center;gap:7px;flex:1;min-width:0;border:0;background:transparent;cursor:pointer;font:inherit;
  font-size:14px;font-weight:700;color:var(--ink-2);padding:4px 8px 4px 12px;border-radius:8px;text-align:left}
.csec-t:hover{color:var(--ink);background:var(--surface-2)}
.csec-t span:first-of-type{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.csec-t svg{width:16px;height:16px;flex:none}
.csec-t .chev{width:14px;height:14px;transition:transform .2s var(--ease)}
.csec.shut .csec-t .chev{transform:rotate(-90deg)}
.csec.shut .crows{display:none}
.csec-t .n{font-weight:500}
.csec-t .n:empty{display:none}
.csec-hit{font-size:14px;font-weight:700;color:var(--ink-2);padding:0 12px}
.csec-m{position:relative;flex:none}
.csec-m .iconbtn{width:32px;height:32px}
.csec-m .iconbtn svg{fill:currentColor;stroke:none}
.csec-m .menu{min-width:max-content}
.csec-m .mitem{font-size:16px;white-space:nowrap}
.crow{display:flex;gap:8px;align-items:center;width:100%;min-height:38px;text-align:left;border:0;background:transparent;cursor:pointer;
  padding:4px 10px 4px 12px;border-radius:10px;color:inherit;font:inherit;font-size:16px;transition:background .15s}
.crow:hover{background:var(--surface-2)}
.crow.on{background:var(--tint)}
.crow.on .cn{color:var(--brand-dk);font-weight:600}
[data-theme=dark] .crow.on .cn{color:#ff8f94}
.crow>svg.i{width:17px;height:17px;color:var(--ink-3)}
.crow .cb{flex:1;min-width:0}
.crow .cn,.crow .cx{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.crow .cx{font-size:14px;color:var(--ink-3)}
.crow .cd{flex:none;font-size:14px;color:var(--ink-3);white-space:nowrap}
.crow .pill{font-size:14px;padding:1px 8px}
.crow .dot.new{background:var(--brand);opacity:1}
.cav{display:inline-grid;place-items:center;flex:none}
.cav svg{width:100%;height:100%;display:block}
.cstack{position:relative;width:34px;height:34px;flex:none}
.cstack .cav{position:absolute}
.cstack .cav:nth-child(1){left:0;top:0}.cstack .cav:nth-child(2){right:0;top:2px}.cstack .cav:nth-child(3){left:6px;bottom:0}
.cstack .more{position:absolute;right:-2px;bottom:-2px;min-width:20px;height:20px;border-radius:13px;background:var(--surface-3);
  color:var(--ink);font-size:14px;font-weight:700;display:grid;place-items:center;padding:0 3px;box-shadow:0 0 0 2px var(--surface)}
.cmore{display:block;margin:2px 12px 4px;border:0;background:transparent;color:var(--brand);font:inherit;font-size:14px;font-weight:700;cursor:pointer;padding:6px 0}
.cempty{padding:6px 12px;color:var(--ink-2);font-size:14px;line-height:1.6}
.cpick{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:4px 0;padding:8px 10px;border-radius:12px;background:var(--tint)}
.cpick .n{font-size:14px;font-weight:700;flex-basis:100%}
.crow .ck{flex:none;width:22px;height:22px;border-radius:7px;background:var(--surface-3);display:grid;place-items:center;color:transparent}
.crow .ck svg{width:15px;height:15px}
.crow.picked .ck{background:var(--brand);color:#fff}
.crow.nopick{cursor:default}
.chead{display:inline-flex;align-items:center;flex:none}
.chead:empty{display:none}
body.landing .conv-head{display:none}
.mates{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.mate{background:var(--surface);border-radius:18px;box-shadow:var(--shadow-sm);padding:16px;display:flex;flex-direction:column;gap:10px}
.mate .mh{display:flex;gap:12px;align-items:center}
.mate .mh b{font-size:18px;display:block}
.mate .mh span{font-size:16px;color:var(--ink-2)}
.mate .mm{font-size:15px;color:var(--ink-2);display:flex;gap:6px;flex-wrap:wrap}
.mate .mm .pill{font-size:15px}
.mate .ma{display:flex;gap:8px;flex-wrap:wrap;margin-top:auto}
.avpick{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.avpick button{border:0;background:var(--surface-2);border-radius:14px;padding:6px;cursor:pointer;display:grid;place-items:center}
.avpick button.on{background:var(--tint-2)}
.avpick .sw{width:30px;height:30px;border-radius:50%;padding:0}
.avpick .sw.on{box-shadow:0 0 0 3px var(--surface),0 0 0 5px var(--ink)}
.mpick{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:8px}
.mpick label{display:flex;gap:10px;align-items:center;background:var(--surface-2);border-radius:14px;padding:8px 10px;cursor:pointer;font-size:16px}
.mpick label.on{background:var(--tint)}
.mpick input{width:18px;height:18px;accent-color:var(--brand)}
.mpick small{display:block;font-size:15px;color:var(--ink-2)}
.toolpick{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:4px 12px;margin-top:8px}
.toolpick label{display:flex;gap:8px;align-items:center;font-size:16px}
.note{background:var(--warn-tint);color:var(--ink);border-radius:14px;padding:12px 14px;font-size:16px;margin:8px 0}
.track{background:var(--surface);border-radius:18px;padding:14px 16px;box-shadow:var(--shadow-sm);margin:4px 0 16px}
.track .th{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:10px}
.track .th b{font-size:16px}.track .th span{font-size:15px;color:var(--ink-3)}
.track .steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}
.track .step{border-radius:13px;padding:10px 12px;background:var(--surface-2);display:flex;flex-direction:column;gap:4px;cursor:pointer;border:0;text-align:left;font:inherit;color:inherit}
.track .step .sn{font-size:15px;font-weight:700;color:var(--ink-3)}
.track .step .st{font-size:15px;font-weight:700;padding:0;border-radius:0;white-space:normal}
.track .step .sw{font-size:15px;color:var(--ink-3);line-height:1.5}
.track .step .ss{font-size:15px;font-weight:700}
.track .step.done .ss{color:var(--ok,#2e7d32)}.track .step.now{background:var(--tint)}.track .step.now .ss{color:var(--brand)}
.track .step.blocked .ss,.track .step.skip .ss{color:var(--ink-3)}
.agcard{background:var(--surface);border-radius:16px;padding:14px 16px;box-shadow:var(--shadow-sm);display:flex;flex-direction:column;gap:6px}
.agcard .hd{display:flex;align-items:center;gap:8px}.agcard h3{margin:0;font-size:16.5px;flex:1;min-width:0}
.agcard .ln{font-size:15px;color:var(--ink-2);word-break:break-word;line-height:1.6}
.agcard .q{background:var(--tint);border-radius:10px;padding:8px 10px;font-size:15px}
.agcard .acts{display:flex;gap:6px;flex-wrap:wrap}
.agrow{display:flex;gap:10px;align-items:flex-start;padding:9px 10px;border-radius:11px}
.agrow:hover{background:var(--surface-2)}
.agrow .tx{flex:1;min-width:0;font-size:15px;line-height:1.55;word-break:break-word}
.agrow .tm{font-size:15px;color:var(--ink-3);white-space:nowrap}
.where{font-size:15px;font-weight:700;border-radius:99px;padding:1px 8px;white-space:nowrap;background:var(--surface-2);color:var(--ink-2)}
.where.ticket{background:var(--tint);color:var(--brand)}
.agbox{max-height:62vh;overflow-y:auto;background:var(--surface);border-radius:16px;box-shadow:var(--shadow-sm);padding:6px}
.agthread{padding:6px 4px 10px}.agthread h4{margin:6px 8px;font-size:15px;color:var(--ink-2)}
.rules{display:flex;flex-direction:column;gap:10px}
.rulebox{background:var(--surface-2);border-radius:12px;padding:10px 12px;display:flex;flex-direction:column;gap:6px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:6px 0 18px}
.kpi{background:var(--surface);border-radius:16px;padding:14px 16px;box-shadow:var(--shadow-sm)}
.kpi.enter,.fc.enter{animation:rise .4s var(--ease) both}
.kpi .n{font-size:26px;font-weight:800;line-height:1.15}
.kpi .l{font-size:15px;color:var(--ink-3);margin-top:2px}
.kpi.hot .n{color:var(--warn)}
.sect{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin:22px 0 10px}
.sect h2{margin:0;font-size:18px}
.sect .m{font-size:15px;color:var(--ink-3)}
.sect .down{color:var(--brand);font-size:15px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.fc{background:var(--surface);border-radius:18px;padding:16px 18px;box-shadow:var(--shadow-sm);display:flex;flex-direction:column;gap:8px}
.fc.current{background:var(--tint)}
.fc .head{display:flex;align-items:center;gap:8px}
.fc .prev{font-size:16px;line-height:1.45;max-height:4.3em;overflow:hidden}
.fc .meta{font-size:15px;color:var(--ink-3);display:flex;flex-wrap:wrap;gap:4px 12px}
.fc .kids{font-size:15px;color:var(--ink-2)}
.fc .kids span{display:inline-block;background:var(--surface-2);border-radius:999px;padding:2px 8px;margin:2px 4px 0 0}
.fc .appr{font-size:15px;background:var(--warn-tint);border-radius:11px;padding:8px 10px;display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.fc .appr .s{flex:1 1 100%;font-family:var(--mono);word-break:break-word}
.fc .qbox{font-size:15px;background:var(--warn-tint);border-radius:11px;padding:8px 10px}
.fc .qbox .qq{font-weight:700;margin-bottom:6px}
.fc .qbox .qrow{display:flex;gap:6px;flex-wrap:wrap}
.fc .qbox input{font:inherit;font-size:15px;padding:5px 8px;border-radius:8px;flex:1;min-width:120px;background:var(--surface);color:var(--ink);border:1px solid var(--surface-3)}
.fc .acts{display:flex;gap:8px;margin-top:auto;flex-wrap:wrap}
.viz-root{--surface-1:#ffffff;--text-primary:#16202a;--text-secondary:#44525e;--grid:rgba(22,32,42,.08);
  --series-1:#2a78d6;--series-2:#eb6834;--series-3:#1baf7a;--series-4:#eda100;--series-5:#e87ba4;--series-6:#008300;--series-7:#4a3aa7;--series-8:#e34948;
  background:var(--surface-1);border-radius:18px;padding:14px 16px 10px;box-shadow:var(--shadow-sm)}
:root[data-theme="dark"] .viz-root{--surface-1:#15242e;--text-primary:#e8eef3;--text-secondary:#b8c2ce;--grid:rgba(255,255,255,.08);
  --series-1:#3987e5;--series-2:#d95926;--series-3:#199e70;--series-4:#c98500;--series-5:#d55181;--series-6:#008300;--series-7:#9085e9;--series-8:#e66767}
.viz-filters{display:flex;gap:8px;align-items:center;margin-bottom:8px}
.viz-chart{position:relative;width:100%;height:240px}
.viz-chart svg{width:100%;height:100%;display:block;font-family:var(--font)}
.viz-chart .grid line{stroke:var(--grid);stroke-width:1}
.viz-chart .axis text{fill:var(--text-secondary);font-size:15px}
.viz-chart .series path{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.viz-chart .series circle{stroke:var(--surface-1);stroke-width:2}
.viz-chart .crosshair{stroke:var(--text-secondary);stroke-width:1;stroke-dasharray:3 3;opacity:0}
.viz-tip{position:absolute;pointer-events:none;background:var(--surface);color:var(--ink);font-size:15px;line-height:1.5;padding:8px 10px;border-radius:10px;box-shadow:var(--shadow);opacity:0;transition:opacity .12s;min-width:140px}
.viz-tip .t{color:var(--text-secondary);margin-bottom:2px}
.viz-tip .r{display:flex;align-items:center;gap:6px}
.viz-tip .sw,.viz-legend .sw{width:10px;height:10px;border-radius:3px;display:inline-block}
.viz-legend{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:6px;font-size:15px;color:var(--text-secondary)}
.viz-legend .sw{margin-right:6px;vertical-align:-1px}
.viz-table table{width:100%;border-collapse:collapse;font-size:15px;margin-top:8px}
.viz-table th,.viz-table td{text-align:right;padding:6px 8px;border-bottom:1px solid var(--grid);color:var(--text-primary)}
.viz-table th:first-child,.viz-table td:first-child{text-align:left;color:var(--text-secondary)}
.chk{display:flex;gap:14px;align-items:flex-start;padding:14px 16px;border-radius:14px;background:var(--surface);box-shadow:var(--shadow-xs);margin-bottom:8px}
.chk .bd{flex:1;min-width:0}
.chk .ti{font-weight:700;font-size:16px}
.chk .de{font-size:15px;color:var(--ink-2);margin-top:2px}
.chk .fx{font-size:15px;color:var(--ink-3);margin-top:6px;font-family:var(--mono);overflow-wrap:anywhere}
.st{font-size:15px;padding:3px 11px;border-radius:999px;white-space:nowrap;font-weight:700}
.st.pass{background:var(--ok-tint);color:var(--ok)}
.st.warn{background:var(--warn-tint);color:var(--warn)}
.st.fail{background:var(--tint);color:var(--brand)}
.rep{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(240px,1fr))}
.rep .b{background:var(--surface);border-radius:16px;padding:16px 18px;box-shadow:var(--shadow-sm)}
.rep .b h3{margin:0 0 8px;font-size:15px;color:var(--ink-3);font-weight:700}
.rep .b .n{font-size:24px;font-weight:800;color:var(--brand);line-height:1.2}
.rep .b .m{font-size:15px;color:var(--ink-2);margin-top:6px}
.tbl{width:100%;border-collapse:separate;border-spacing:0 6px;font-size:15px}
.tbl th{text-align:left;font-size:15px;color:var(--ink-3);padding:4px 12px;font-weight:700}
.tbl td{padding:10px 12px;background:var(--surface)}
.tbl tr td:first-child{border-radius:11px 0 0 11px}
.tbl tr td:last-child{border-radius:0 11px 11px 0;text-align:right}
.uform{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:6px}
.uform .field{flex:1 1 150px}
.uform select.field{flex:0 0 140px}
.err{font-size:15px;color:var(--brand);min-height:20px;margin:4px 0}
.admseg{display:inline-flex;margin:0;max-width:100%;overflow-x:auto;scrollbar-width:none}
.chgrid{display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(min(300px,100%),1fr))}
.chgrid .empty{grid-column:1/-1}
.chcard{background:var(--surface);border-radius:16px;padding:16px 18px;box-shadow:var(--shadow-sm);display:flex;flex-direction:column;gap:7px}
.chcard.off{background:var(--surface-2)}
.chcard .hd{display:flex;align-items:center;gap:8px}
.chcard h3{margin:0;font-size:16px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chcard .ln{font-size:15px;color:var(--ink-2);word-break:break-word}
.chcard .ln.bad{color:var(--brand)}
.chcard .acts,.chform .acts{display:flex;gap:6px;flex-wrap:wrap;margin-top:4px}
.chform .acts{justify-content:flex-end;margin-top:10px}
.chpair{background:var(--surface-2);border-radius:12px;padding:10px 12px;font-size:15px;color:var(--ink-2);display:flex;flex-direction:column;gap:6px;align-items:flex-start}
.chpair .chprow{display:flex;align-items:center;gap:8px;width:100%}
.chcheck .bd .btn{margin-top:10px}
.shelf{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(300px,1fr))}
.shelf .sv{display:flex;align-items:center;gap:12px;background:var(--surface);border-radius:14px;padding:12px 16px;box-shadow:var(--shadow-sm)}
.shelf .sv>div{flex:1;min-width:0}.shelf .sv b{display:block;font-size:16px}.shelf .sv span{font-size:15px;color:var(--ink-2)}
.plgrid{max-height:min(62vh,640px);overflow:auto;margin:0 -14px;padding:2px 14px 24px}
.chform+.chgrid,.chform+#plg-bar{margin-top:16px}
.srcs{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;margin-bottom:12px;font-size:15px;color:var(--ink-2)}.srcs .field{max-width:260px}
.keys{font:15px/1.6 var(--mono);word-break:break-all;background:var(--surface-2);border-radius:10px;padding:10px 12px;margin:10px 0}
.chform{background:var(--surface);border-radius:18px;padding:18px 20px;box-shadow:var(--shadow-sm);margin-top:14px}
.chform h3{margin:0 0 4px;font-size:17px}
.chtypes{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));margin:10px 0 14px}
.chtype{text-align:left;border:0;cursor:pointer;background:var(--surface-2);border-radius:14px;padding:12px 14px;font:inherit;color:var(--ink);transition:background .2s,transform .15s}
.chtype:hover:not(:disabled){transform:translateY(-1px)}
.chtype:disabled{cursor:not-allowed;opacity:.6}
.chtype b{display:block;font-size:16px;margin-bottom:2px}.chtype span{font-size:15px;color:var(--ink-2)}
.chtype.on{background:var(--tint-2);box-shadow:var(--shadow-xs)}
.chhow{margin:0 0 16px;padding:12px 16px 12px 34px;background:var(--surface-2);border-radius:12px;font-size:15px;color:var(--ink-2);line-height:1.75}
.chrow{display:grid;grid-template-columns:150px 1fr;gap:6px 14px;align-items:start;margin-bottom:12px}
.chrow>label{font-size:15px;font-weight:700;color:var(--ink-2);padding-top:9px}
.chrow .field{width:100%;box-sizing:border-box}
.chrow .chhint{font-size:15px;color:var(--ink-2);margin-top:4px;line-height:1.6}
.admseg button.todo::after{content:'';display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--brand);margin-left:6px;vertical-align:middle}
.tlsbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:0 0 12px;padding:10px 16px;border-radius:14px;background:var(--warn-tint);color:var(--ink);font-size:16px}
.tlsbar.bad{background:var(--tint)}
.tlsbar b{color:var(--warn)}.tlsbar.bad b{color:var(--brand)}
.tlscard{background:var(--surface);border-radius:18px;padding:16px 20px;box-shadow:var(--shadow-sm);margin-bottom:14px;display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px 20px}
.tlscard.warn{background:linear-gradient(var(--warn-tint),var(--warn-tint)),var(--surface)}
.tlscard.bad{background:linear-gradient(var(--tint),var(--tint)),var(--surface)}
.tlscard .k{font-size:15px;color:var(--ink-3)}.tlscard .v{font-size:16px;font-weight:700;overflow-wrap:anywhere;white-space:pre-line}
.tlscard .v.mono{font-family:var(--mono);font-size:15px;font-weight:600}
.tlsdrop{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;min-height:130px;border-radius:16px;background:var(--surface-2);text-align:center;padding:16px;cursor:pointer;font-size:16px;color:var(--ink-2)}
.tlsdrop.over{background:var(--tint)}
.tlsdrop b{color:var(--ink);font-size:16px}
.tlsfiles{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}
.tlsres{display:grid;gap:10px;margin-top:12px}
.tlsres h4{margin:4px 0 2px;font-size:16px}
.tlsres ul{margin:0;padding-left:20px;font-size:16px;line-height:1.7;color:var(--ink-2)}
.tlscsr{width:100%;box-sizing:border-box;min-height:140px;font-family:var(--mono);font-size:15px;padding:10px 12px;border-radius:10px;border:1px solid var(--surface-3);background:var(--surface-2);color:var(--ink);resize:vertical}
.tlshist{font-size:16px;color:var(--ink-2);line-height:1.8}
.mdpol{background:var(--surface);border-radius:16px;padding:14px 18px;box-shadow:var(--shadow-sm);margin-bottom:14px;display:flex;flex-direction:column;gap:10px}
.chform>.prow{display:flex;align-items:center;gap:10px;margin:8px 0 14px}
.mdpol .prow{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:16px}
.mdpol .prow b{min-width:7em}
.mdpol .ph{font-size:15px;color:var(--ink-2);line-height:1.6}
.mdpol .deny{display:flex;gap:6px 14px;flex-wrap:wrap;font-size:16px}
.mdgroup{font-size:15px;font-weight:700;color:var(--ink-2);margin:12px 0 2px}
.mdpick{display:flex;gap:8px;align-items:center}
.mdpick .field{flex:1;min-width:0}
.mdfound{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.mdfound button{border:0;background:var(--surface-2);border-radius:999px;padding:4px 10px;font:inherit;font-size:15px;color:var(--ink);cursor:pointer}
.mdfound button:hover{background:var(--tint-2)}
#md-file h3{font-size:16px;margin:22px 0 8px}
.chevents{display:flex;gap:6px 16px;flex-wrap:wrap;padding-top:8px;font-size:15px}
.chevents label,.chinc{display:flex;align-items:center;gap:6px;font-size:15px;padding-top:8px}
.chevents label{padding-top:0}
textarea.field{min-height:64px;resize:vertical;font-family:var(--mono);font-size:15px}

/* ---- sign-in gate: a dark full page, there is nothing behind it ------------- */
.gate{position:fixed;inset:0;z-index:90;display:none;place-items:center;background:var(--hero);padding:16px;isolation:isolate;overflow:hidden}
.gate.on{display:grid}
.gate .glow{position:absolute;width:640px;height:640px;border-radius:50%;inset:-20% auto auto -10%;z-index:-1;background:radial-gradient(closest-side,rgba(224,72,79,.24),transparent 70%);animation:drift 26s ease-in-out infinite}
.gate .card{width:min(420px,100%);background:var(--surface);border-radius:22px;padding:32px 34px;box-shadow:0 24px 60px rgba(0,0,0,.35);animation:rise .5s var(--ease)}
.gate .logo{margin:0 0 14px}
.gate p{margin:0 0 18px;color:var(--ink-3);font-size:15px}
.gate label{display:block;font-size:15px;color:var(--ink-2);margin:12px 0 6px}
.gate input{width:100%;font:inherit;padding:10px 12px;border-radius:11px;background:var(--surface);color:var(--ink);border:1px solid var(--surface-3);outline:none}
.gate input:focus{border-color:var(--brand)}
.gate .err{margin-top:10px}
.gate .btn{width:100%;justify-content:center;margin-top:12px;padding:11px}

/* ---- toasts and the confirm dialog -------------------------------------------- */
.toasts{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:95;display:flex;flex-direction:column;gap:8px;align-items:center;pointer-events:none}
.toast{background:var(--ink);color:var(--bg);font-size:15px;padding:10px 16px;border-radius:12px;box-shadow:var(--shadow);animation:rise .25s var(--ease);max-width:min(560px,92vw)}
.toast.bad{background:var(--brand);color:#fff}
.toast.update{pointer-events:auto;display:flex;align-items:center;gap:12px;position:fixed;top:calc(var(--top) + 10px);left:50%;transform:translateX(-50%);z-index:95}
.toast.update button{font:inherit;font-weight:700;border:0;border-radius:9px;padding:5px 12px;background:var(--brand);color:#fff;cursor:pointer}
.dlg-back{position:fixed;inset:0;z-index:92;background:rgba(8,16,22,.45);display:none;place-items:center;padding:16px}
.dlg-back.on{display:grid}
.dlg{width:min(420px,100%);background:var(--surface);border-radius:18px;box-shadow:var(--shadow);padding:22px 22px 18px;animation:rise .25s var(--ease)}
.dlg h3{margin:0 0 6px;font-size:17px}
.dlg p{margin:0;color:var(--ink-2);font-size:15px}
.dlg .acts{display:flex;justify-content:flex-end;gap:8px;margin-top:18px}
.btn.danger{background:var(--brand);color:#fff}

/* ---- dispatch desk, a group's work, rules ----------------------------------------- */
body:not(.view-desk) #desk{display:none}
body:not(.view-board) #board{display:none}
body:not(.view-rules) #rules{display:none}
body:not(.view-plans) #plans{display:none}
body:not(.view-mcp) #mcp{display:none}
#mcp-list{margin-top:14px}
.mcptools{display:flex;flex-direction:column;gap:6px;max-height:260px;overflow:auto;background:var(--surface-2);border-radius:12px;padding:10px 12px}
.mcptools .t{font-size:15px;color:var(--ink-2)}.mcptools .t b{font-family:var(--mono);color:var(--ink)}
.auxrow{display:grid;grid-template-columns:minmax(140px,200px) minmax(200px,360px) 1fr;gap:8px 14px;align-items:center;margin:8px 0}
.auxrow .m{font-size:15px;color:var(--ink-2)}
.plangrid{display:grid;grid-template-columns:340px minmax(0,1fr);gap:20px;align-items:start;margin-top:14px}
.plan-side{position:sticky;top:0}
.plan-side .rbar{margin-bottom:10px}
.plan-list{display:flex;flex-direction:column;gap:8px;max-height:calc(100vh - 300px);overflow:auto;padding:2px}
.pitem{display:block;width:100%;text-align:left;background:var(--surface);border:0;border-radius:14px;box-shadow:var(--shadow-sm);padding:12px 14px;cursor:pointer;color:var(--ink);font:inherit}
.pitem.on{background:var(--tint)}
#plans .pcard>.sect{margin-top:0}
.pitem .pi-row{display:flex;gap:8px;align-items:center}
.pitem .pt{flex:1;min-width:0;font-weight:700;font-size:16px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pm{font-size:15px;color:var(--ink-2);margin-top:4px}
.pbar{height:6px;border-radius:99px;background:var(--surface-2);overflow:hidden;margin-top:8px}
.pbar i{display:block;height:100%;background:var(--ok);border-radius:99px;transition:width .4s var(--ease)}
.plan-detail{display:flex;flex-direction:column;gap:14px;min-width:0}
.pcard{background:var(--surface);border-radius:18px;box-shadow:var(--shadow-sm);padding:18px 20px}
.pcard h2{margin:4px 0 6px;font-size:22px}
.pcard .sect{margin-top:0}
.pcard .sect h2{margin:0;font-size:19px}
.pcard .eyebrow{font-size:15px;font-weight:700;color:var(--brand)}
.pgoal{margin:0 0 6px;font-size:16px}
.pmeta{display:flex;gap:16px;flex-wrap:wrap;font-size:16px;color:var(--ink-2)}
.pcard>.acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
.pprob{background:var(--warn-tint);border-radius:16px;padding:14px 18px;font-size:16px}
.pprob h3{margin:0 0 6px;font-size:16px;color:var(--warn)}
.pprob ul,.pmore ul{margin:0;padding-left:20px}
.plist-steps{list-style:none;margin:6px 0 12px;padding:0;max-height:62vh;overflow:auto}
.pstep+.pstep{border-top:1px solid var(--sep)}
.pstep-h{display:flex;gap:12px;align-items:flex-start;width:100%;background:none;border:0;padding:12px 4px;text-align:left;font:inherit;color:var(--ink);cursor:pointer}
.pnum{flex:none;width:32px;height:32px;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:16px;background:var(--surface-2);color:var(--ink-2)}
.pstep.now .pnum{background:var(--brand);color:#fff}
.pstep.done .pnum{background:var(--ok-tint);color:var(--ok)}
.pstep.stuck .pnum{background:var(--warn-tint);color:var(--warn)}
.pmain{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px}
.pmain .pa{font-weight:700;font-size:16px;word-break:break-word}
.pmain .ps{font-size:15px;color:var(--ink-2)}
.pstep.done .pa{color:var(--ink-2)}
.ptags{display:flex;gap:6px;flex-wrap:wrap;margin-top:2px}
.ptag{font-size:15px;background:var(--surface-2);border-radius:99px;padding:0 9px;color:var(--ink-2)}
.ptag.hot{background:var(--tint-2);color:var(--brand-dk)}
.pbody{padding:2px 4px 14px 48px;font-size:16px}
.pbody textarea.field{width:100%;box-sizing:border-box}
.pbody h4{margin:12px 0 4px;font-size:16px;color:var(--ink-2)}
.pbody p{margin:0}
.pres{white-space:pre-wrap;word-break:break-word;background:var(--surface-2);border-radius:10px;padding:8px 12px;max-height:240px;overflow:auto}
.pres.pback{white-space:normal;max-height:340px;padding:12px 16px;margin:0 0 6px;font-size:16px;animation:none}
.pres.pback>:first-child{margin-top:0}
.pstuck{color:var(--warn)}
.pcrit{display:flex;flex-direction:column;gap:4px}
.pcrit label{display:flex;gap:8px;align-items:flex-start}
.pfiles{display:flex;gap:10px;flex-wrap:wrap}
.pbody .acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
.pform{background:var(--surface-2);border-radius:14px;padding:12px 14px;margin:10px 0}
.pform .acts{display:flex;gap:8px;justify-content:flex-end;margin-top:8px}
.pmore{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px 24px;font-size:16px}
.pmore h3{margin:0 0 4px;font-size:16px}
.pextra>summary{cursor:pointer;font-weight:600;font-size:16px}
.pextra[open]>summary{margin-bottom:12px}
#plan-notify .pcard{margin-top:14px}
.proster{display:flex;flex-direction:column;gap:6px}
.proster .pr-row{display:grid;grid-template-columns:auto 160px minmax(0,1fr);gap:8px;align-items:center;font-size:16px}
.proster .pr-row .pn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pnote p{margin:0 0 8px}
.pnote b{display:block;margin-bottom:4px;font-size:16px}
#plan-meetings{max-height:none;overflow:visible;margin-bottom:8px}
#plan-meetings:empty{display:none}
#plan-meetings .pcard{margin:0}
.pnote .acts,#plans .own{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
#plans .own .field{flex:1;min-width:140px}
#plans .gpick{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:16px}
#plans .gpick label{display:flex;gap:6px;align-items:center}
.pnotify .field{max-width:280px}
@media (max-width:1023px){
  .plangrid{grid-template-columns:minmax(0,1fr)}
  .plan-side{display:contents}
  #plan-notify{order:2}
  #plan-notify .pcard{margin-top:0}
  .plan-list{max-height:300px}
  .pbody{padding-left:4px}
  .proster .pr-row{grid-template-columns:auto minmax(0,1fr)}
  .proster .pr-row .field{grid-column:1/-1}
}
.dq{background:var(--surface);border-radius:18px;box-shadow:var(--shadow);padding:16px 18px}
.dq .sect{margin:0 0 8px}
.sect .m{font-size:15px;color:var(--ink-3)}
.dq-empty{font-size:16px;color:var(--ink-2);padding:6px 0 2px}
.dcard{padding:12px 0;font-size:16px}
.dcard+.dcard{border-top:1px solid var(--sep)}
.dcard .from{font-size:15px;color:var(--ink-3);display:flex;gap:6px;flex-wrap:wrap}
.dcard .from b{color:var(--ink-2)}
.dcard .q{margin:3px 0 8px;white-space:pre-wrap;word-break:break-word;color:var(--ink)}
.dcard .q.code{font:14px/1.5 var(--mono);max-height:220px;overflow:auto;background:var(--surface-2);border-radius:10px;padding:10px 12px}
.dcard .opts{display:flex;gap:8px;flex-wrap:wrap}
.dcard .opt{font:inherit;font-size:16px;font-weight:600;padding:7px 14px;border-radius:10px;border:0;cursor:pointer;background:var(--surface-2);color:var(--ink)}
.dcard .opt:hover:not(:disabled){background:var(--tint);color:var(--brand)}
.dcard .opt.pick{background:var(--brand);color:#fff}
.dcard .opt:disabled{cursor:default;opacity:.6}
.dcard .own{display:flex;gap:8px;margin-top:8px}
.dcard .own input{flex:1;min-width:0}
.dcard .keep{display:flex;align-items:center;gap:8px;margin:0 0 8px;font-size:15px;color:var(--ink-2);cursor:pointer}
.dcard .keep input{width:17px;height:17px;accent-color:var(--brand);margin:0}
.dcard .rulebox{margin-top:8px;background:var(--surface-2);border-radius:12px;padding:10px 12px}
.dcard .rulebox .field{width:100%;background:var(--surface);resize:vertical;font:inherit;line-height:1.5}
.dcard .rulebox .scope{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap;align-items:center;font-size:15px;color:var(--ink-2)}
.dcard .rulebox .hintline{font-size:15px;color:var(--ink-3);margin-top:6px}
.dcard .err{color:var(--brand);font-size:15px;margin-top:6px}
.chipsel{display:inline-flex;gap:2px;background:var(--surface);border-radius:10px;padding:3px}
.chipsel button{border:0;background:transparent;font:inherit;font-size:15px;font-weight:600;padding:4px 10px;border-radius:8px;cursor:pointer;color:var(--ink-2)}
.chipsel button.on{background:var(--tint);color:var(--brand)}
.wbar{display:flex;height:8px;border-radius:99px;background:var(--surface-3);overflow:hidden;margin-top:10px}
.wbar i{display:block;height:100%;transition:width .4s var(--ease)}
.wbar .d,.wsq.done{background:var(--ok)}
.wbar .r,.wsq.running{background:#2563eb}
.wbar .w,.wsq.waiting{background:var(--brand)}
.wbar .f,.wsq.failed{background:#d97706}
.sp{font-size:15px;font-weight:700;padding:1px 10px;border-radius:99px;white-space:nowrap;background:var(--surface-2);color:var(--ink-2)}
.sp.running{background:rgba(37,99,235,.11);color:#1d4ed8}
.sp.waiting{background:var(--tint-2);color:var(--brand-dk)}
.sp.done{background:var(--ok-tint);color:var(--ok)}
.sp.failed{background:var(--warn-tint);color:var(--warn)}
:root[data-theme="dark"] .sp.running{color:#93b4f5}
.dempty{background:var(--surface);border-radius:18px;box-shadow:var(--shadow-sm);padding:26px 24px;font-size:16px;color:var(--ink-2)}
.dempty h3{margin:0 0 6px;font-size:19px;color:var(--ink)}
.dempty ol{margin:8px 0 14px;padding-left:22px}
.dempty .acts{display:flex;gap:8px;flex-wrap:wrap}
/* a group's own work, in place of the thread */
.convseg{display:inline-flex;flex:none;gap:2px;background:var(--surface-2);border-radius:11px;padding:3px}
.convseg button{border:0;background:transparent;font:inherit;font-size:15px;font-weight:600;white-space:nowrap;padding:5px 12px;border-radius:9px;cursor:pointer;color:var(--ink-2)}
.convseg button.on{background:var(--surface);color:var(--ink);box-shadow:var(--shadow-xs)}
body.work-on .thread,body.work-on .goalwrap{display:none}
body:not(.work-on) .workview,body.landing .workview{display:none}
.workview{padding:6px var(--gut) 24px;container-type:inline-size}
@container (max-width:900px){.workview .wv-grid{grid-template-columns:minmax(0,1fr)}}
.wv-head{background:var(--hero);color:#e8eef3;border-radius:18px;padding:18px 22px;position:relative;overflow:hidden}
.wv-head::before{content:"";position:absolute;width:460px;height:460px;right:-120px;top:-240px;border-radius:50%;pointer-events:none;
  background:radial-gradient(rgba(191,24,31,.26),transparent 65%);animation:drift 26s ease-in-out infinite}
.wv-head .row{position:relative;display:flex;gap:18px;align-items:flex-end;flex-wrap:wrap}
.wv-head .eyebrow{color:#ffb3b6;font-size:15px;font-weight:700}
.wv-head h2{margin:2px 0 0;font-size:22px;line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
body.work-on .conv-head,.conv-head:has(#conv-seg:not([hidden])){max-width:none}
.wv-head .lead{font-size:16px;color:#c3ccd5;margin-top:2px}
.wv-kpi{display:flex;gap:8px;flex-wrap:wrap}
.wv-kpi div{background:rgba(255,255,255,.08);border-radius:12px;padding:6px 14px;min-width:88px}
.wv-kpi b{display:block;font-size:22px;line-height:1.25}
.wv-kpi span{font-size:15px;color:#c3ccd5}
.wv-kpi .you{background:var(--brand)}
.wv-kpi .you span{color:#ffe3e4}
.wv-head .wbar{position:relative;background:rgba(255,255,255,.12);margin-top:14px}
.wv-grid{display:grid;grid-template-columns:minmax(0,1fr) 400px;gap:18px;margin-top:16px;align-items:start}
.wv-box{background:var(--surface);border-radius:16px;box-shadow:var(--shadow-sm);padding:16px 18px}
.wv-box+.wv-box{margin-top:14px}
.wv-box .sect{margin:0 0 10px}
.wv-answer{font-size:16px;max-height:320px;overflow-y:auto}
.wv-mates{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.wv-mate{background:var(--surface-2);border-radius:12px;padding:10px 12px;min-width:0}
.wv-mate .hd{display:flex;align-items:center;gap:10px}
.wv-mate .nm{font-weight:700;font-size:16px;line-height:1.3}
.wv-mate .ds{font-size:15px;color:var(--ink-3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wv-mate .now{font-size:15px;color:var(--ink-2);margin-top:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wv-items{display:flex;flex-wrap:wrap;gap:5px}
.wsq{width:18px;height:18px;border-radius:4px;border:0;padding:0;cursor:pointer}
.wsq.sel{transform:scale(1.25);box-shadow:0 0 0 3px var(--surface),0 0 0 5px var(--ink-3)}
.wv-legend{display:flex;gap:14px;flex-wrap:wrap;font-size:15px;color:var(--ink-2);margin-top:10px}
.wv-legend span{display:inline-flex;align-items:center;gap:6px}
.wv-legend i{width:12px;height:12px;border-radius:3px;display:inline-block}
.wv-detail{margin-top:10px;font-size:16px;color:var(--ink-2);background:var(--surface-2);border-radius:12px;padding:10px 12px;word-break:break-word}
.wd-task{white-space:pre-wrap}
.wd-result{margin-top:10px;padding-top:10px;border-top:1px solid var(--sep);font-size:16px;color:var(--ink);max-height:420px;overflow-y:auto}
.wd-h{font-size:15px;font-weight:600;color:var(--ink-2);margin-bottom:6px}
.wv-redo{background:var(--warn-tint)}.wv-redo .btn{margin-top:4px}
.wv-rule{display:flex;gap:10px;align-items:flex-start;font-size:16px;padding:7px 0}
.wv-rule+.wv-rule{border-top:1px solid var(--sep)}
.wv-rule .x{margin-left:auto;white-space:nowrap;font-size:15px;font-weight:700;color:var(--ok)}
/* rules page */
.rbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.rbar .chipsel{background:var(--surface-2)}
.rbar select{font:inherit;font-size:15px;padding:6px 10px;border-radius:10px;border:1px solid var(--surface-3);background:var(--surface);color:var(--ink)}
.rlist{background:var(--surface);border-radius:16px;box-shadow:var(--shadow-sm);overflow:hidden}
.rrow{display:grid;grid-template-columns:64px minmax(0,1fr) 220px 130px auto;gap:14px;padding:14px 18px;align-items:start;font-size:16px}
.rrow+.rrow{border-top:1px solid var(--sep)}
.rrow.off{color:var(--ink-2)}
.rrow .rid{font-weight:800;color:var(--brand)}
.rrow.off .rid{color:var(--ink-2)}
.rrow .rt{word-break:break-word}
.rrow .src,.rrow .meta{font-size:15px;color:var(--ink-3)}
.rrow .gchips{display:flex;gap:4px;flex-wrap:wrap;margin-top:4px}
.rrow .gchips span{font-size:15px;background:var(--surface-2);border-radius:99px;padding:0 9px;color:var(--ink-2)}
.rrow .acts{display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end}
.rrow .acts .linkbtn{font-size:15px}
.rhead{font-size:15px;font-weight:700;color:var(--ink-3);padding:10px 18px;background:var(--surface-2)}
.rform{background:var(--surface);border-radius:16px;box-shadow:var(--shadow);padding:16px 18px;margin-bottom:14px}
.rform .field{width:100%;font-size:16px}
.rform .gpick{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;font-size:15px;color:var(--ink-2)}
.rform .gpick label{display:inline-flex;align-items:center;gap:6px;background:var(--surface-2);border-radius:99px;padding:3px 12px;cursor:pointer}
.rform .gpick input{accent-color:var(--brand)}
.rform .acts{display:flex;gap:8px;margin-top:12px;justify-content:flex-end}
.rform .err{color:var(--brand);font-size:15px;margin-top:6px}
@media (max-width:1100px){
  .wv-grid{grid-template-columns:minmax(0,1fr)}
  .rrow{grid-template-columns:56px minmax(0,1fr)}
  .rrow>:nth-child(n+3){grid-column:2}
  .rrow .acts{justify-content:flex-start}
}


/* ---- areas and the numbered step rail ------------------------------------------ */
body{--rail-w:280px}
.rail{flex:none;width:var(--rail-w);display:flex;flex-direction:column;gap:2px;padding:24px 14px 14px;overflow-y:auto;overflow-x:hidden;
  background:var(--surface);border-right:1px solid var(--sep);transition:width .3s var(--ease)}
.rail-head{display:flex;align-items:baseline;justify-content:space-between;gap:8px;padding:0 12px 14px;white-space:nowrap}
.rail-head b{font-size:20px}.rail-head span{font-size:15px;color:var(--ink-3);font-weight:700}
.rail-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:4px}
.rsep{font-size:15px;font-weight:700;color:var(--ink-3);letter-spacing:.06em;padding:14px 12px 4px}
.rl-b{width:100%;display:flex;gap:13px;align-items:flex-start;padding:12px;border-radius:14px;border:0;background:transparent;
  text-align:left;cursor:pointer;color:var(--ink);font:inherit;transition:background .2s,box-shadow .2s}
.rl-b:hover{background:var(--surface-2)}
.ri.on .rl-b{background:var(--tint)}
.ri.on .rl-t b{color:var(--brand-dk)}
[data-theme=dark] .ri.on .rl-t b{color:#ff8f94}
.rl-n{flex:none;width:32px;height:32px;border-radius:50%;display:grid;place-items:center;background:var(--surface-3);color:var(--ink-2);font-size:15px;font-weight:800}
.rl-n .ck{display:none;width:17px;height:17px;stroke:currentColor;stroke-width:2.6;fill:none;stroke-linecap:round;stroke-linejoin:round}
.rl-d:empty::before{content:'';display:block;width:8px;height:8px;border-radius:50%;background:currentColor}
.ri.done .rl-n{background:var(--ok-tint);color:var(--ok)}.ri.done .rl-d{display:none}.ri.done .ck{display:block}
.ri.now .rl-n{background:var(--brand);color:#fff}
.ri.hot .rl-n{background:var(--tint);color:var(--brand)}
.rl-t{display:flex;flex-direction:column;min-width:0;padding-top:2px}
.rl-t b{font-size:17px;line-height:1.4}
.rl-s{font-size:15px;line-height:1.45;color:var(--ink-3)}
.ri.done .rl-s{color:var(--ok)}.ri.now .rl-s,.ri.hot .rl-s{color:var(--brand);font-weight:700}
.ri.blocked .rl-t b{color:var(--ink-3)}
.rail-fold{margin-top:auto;display:flex;align-items:center;gap:8px;border:0;background:transparent;color:var(--ink-3);font:inherit;font-size:15px;
  padding:9px 12px;border-radius:10px;cursor:pointer;white-space:nowrap}
.rail-fold:hover{background:var(--surface-2);color:var(--ink)}
.rail-fold svg{transition:transform .3s var(--ease)}
.rail-areas,.rail-back{display:none}
#btn-rail{display:none}
@media (min-width:1024px){
  body.rail-fold{--rail-w:72px}
  body.rail-fold .rail-head,body.rail-fold .rl-t,body.rail-fold .rsep,body.rail-fold .rail-fold span{display:none}
  body.rail-fold .rl-b{justify-content:center;padding:10px 0}
  body.rail-fold .rail-fold{justify-content:center}
  body.rail-fold .rail-fold svg{transform:rotate(180deg)}
}
@media (max-width:1023px){
  body{--rail-w:0px}
  #btn-rail{display:grid}
  .top .tabs{display:none}
  .rail{position:fixed;top:var(--top);bottom:0;left:0;width:min(310px,86vw);z-index:46;background:var(--surface);box-shadow:var(--shadow);
    transform:translateX(-105%);visibility:hidden;transition:transform .3s var(--ease),visibility .3s}
  body.rail-open .rail{transform:none;visibility:visible}
  .rail-back{display:block;position:fixed;inset:var(--top) 0 0 0;z-index:45;background:rgba(13,25,34,.4);opacity:0;pointer-events:none;transition:opacity .3s}
  body.rail-open .rail-back{opacity:1;pointer-events:auto}
  .rail-areas{display:flex;flex-wrap:wrap;gap:6px;padding:0 4px 14px}
  .ra{font:inherit;font-size:16px;font-weight:700;padding:8px 14px;border-radius:10px;border:0;background:var(--surface-2);color:var(--ink-2);cursor:pointer}
  .ra.on{background:var(--tint);color:var(--brand)}
  .rail-fold{display:none}
}

/* ---- page heads are the dark band: depth rhythm against the light content ----- */
.page-head{position:relative;overflow:hidden;overflow:clip;isolation:isolate;background:var(--hero);color:#e8eef3;
  margin:0 calc(-1*var(--gut)) 26px;padding:30px var(--gut) 28px}
.page-head::before,.page-head::after{content:'';position:absolute;border-radius:50%;z-index:-1;pointer-events:none;animation:drift 26s ease-in-out infinite}
.page-head::before{width:720px;height:720px;top:-120%;right:-4%;background:radial-gradient(closest-side,rgba(224,72,79,.24),transparent 70%)}
.page-head::after{width:560px;height:560px;bottom:-150%;left:8%;background:radial-gradient(closest-side,rgba(57,135,229,.16),transparent 70%);animation-duration:32s;animation-direction:reverse}
.page-head h1{color:#fff}
.page-head p{color:#c3ccd7}
.page-head .eyebrow{font-size:15px;letter-spacing:.08em;color:#ff9da1;font-weight:700;margin-bottom:2px}
.page-head .btn:not(.primary){background:rgba(255,255,255,.1);color:#fff;box-shadow:none}
.page-head .btn:not(.primary):hover{background:rgba(255,255,255,.18)}
.page-head select,.page-head input{background:rgba(255,255,255,.1);color:#fff;border-color:transparent}
.page.enter .page-in>*{animation:rise .55s var(--ease) both}
.page.enter .page-in>*:nth-child(2){animation-delay:.07s}.page.enter .page-in>*:nth-child(3){animation-delay:.14s}
.page.enter .page-in>*:nth-child(n+4){animation-delay:.21s}
.nextline{flex-basis:100%;display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:6px;font-size:16px;color:#dbe4ea}
.nextline .nl-dot{width:8px;height:8px;border-radius:50%;background:#ff9da1;box-shadow:0 0 0 4px rgba(255,157,161,.18)}
.nextline #nl-text{font-weight:700}

/*workbench.css*/
/* ---- narrow screens -------------------------------------------------------------- */
@media (max-width:899px){
  .modelchip{display:none}
  .top>.grow{display:none}
}
@media (max-width:640px){
  .top{padding:0 8px;gap:2px}
  .logo{margin:0 4px}
  .logo .word{display:none}
  .tab{padding:8px 10px}
  #who-name{display:none}
  .whobtn{padding:4px}
  .conv-head{padding:8px 12px}
  .conv-head .use{display:none}
  .replybar{flex-wrap:wrap}
  .cbar .modelsel{min-width:0;flex:0 1 auto}
  .convseg button{padding:5px 9px}
  .conv-head .pill,#btn-share,#btn-export,#btn-del{display:none}
  .wv-head{padding:16px}
  .wv-kpi{flex-wrap:nowrap;width:100%;gap:6px}
  .wv-kpi div{flex:1;min-width:0;padding:6px 4px;text-align:center}
  .wv-kpi span{white-space:nowrap}
  .wv-kpi b{font-size:20px}
  .thread{padding-left:14px;padding-right:14px}
  div.landing h1{font-size:22px}
  .composer-wrap{padding:0 10px 10px}
  :root{--gut:14px}
  .page-in{padding-bottom:32px}
  .page-head{padding-top:20px;padding-bottom:18px;margin-bottom:16px}
  .chrow{grid-template-columns:1fr}.chrow>label{padding-top:0}
  .m-user>div{max-width:92%}
  .auxrow{grid-template-columns:1fr}
  .tbl{display:block;overflow-x:auto;white-space:nowrap}
  .chk{flex-direction:column;gap:8px}
}
/* ---- stat tiles in the dark band ------------------------------------------------- */
.page-head>div:first-child{flex:1 1 320px;min-width:0}
.page-head>.grow{display:none}
@media (max-width:1023px){.who-wrap{margin-left:auto}}
.htiles{flex-basis:100%;display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-top:18px}
.htiles:empty{display:none}
.htile{display:flex;align-items:center;gap:14px;min-width:0;text-align:left;border:0;font:inherit;color:#fff;padding:16px 18px;border-radius:16px;
  background:rgba(255,255,255,.09);box-shadow:0 10px 30px rgba(0,0,0,.22);-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);
  transition:background .2s,transform .2s var(--ease)}
button.htile{cursor:pointer}
button.htile:hover{background:rgba(255,255,255,.13);transform:translateY(-2px)}
.htile .hl{display:block;font-size:15px;color:#c3ccd7;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.htile.hot .hn{color:#ffb1b4}

/* ---- two kinds of page head ------------------------------------------------------
   The desk and each area's first page keep the dark band, two rows at most: title, one line of
   explanation and the actions, then the numbers. Every other page has a plain light title row. */
.page-head{--side:calc(var(--gut) + max(0px,(100% - 1440px)/2));gap:10px 14px;padding:16px var(--side) 18px;margin-bottom:20px}
.page-in>*:not(.page-head){width:100%;max-width:1440px;margin-left:auto;margin-right:auto;box-sizing:border-box}
.page-head h1{margin:0;font-size:20px;line-height:1.4;font-weight:700;letter-spacing:0;white-space:nowrap}
.page-head p{font-size:16px;margin:0;font-weight:400}
.page-head>div:first-child{display:flex;align-items:baseline;flex-wrap:wrap;align-content:center;gap:2px 14px}
.page-head .btn{order:2}
.nextline{flex:0 1 auto;order:1;margin:0;font-size:15px}
.htiles{order:3;gap:10px;margin-top:2px;grid-template-columns:repeat(4,minmax(0,1fr))}
.htile{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:8px;padding:9px 14px;border-radius:12px;box-shadow:none}
.htile .hi{display:grid;place-items:center;color:var(--c)}
.htile .hi svg{width:18px;height:18px}
.htile .hx{display:contents}
.htile .hl{order:1;margin:0}
.htile .hn{order:2;font-size:20px;font-weight:700;line-height:1.1;font-variant-numeric:tabular-nums;white-space:nowrap}
@media (max-width:1023px){.htiles{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:640px){.page-head>div:first-child{flex-basis:100%}.page-head:not(.plain) p{display:none}}
.page-head.plain{background:none;color:var(--ink);overflow:visible;padding-bottom:0;margin-bottom:16px}
.page-head.plain::before,.page-head.plain::after{content:none}
.page-head.plain h1{color:var(--ink)}
.page-head.plain p{color:var(--ink-2);flex-basis:100%}
.page-head.plain :is(.btn:not(.primary),select,input){background:var(--surface);color:var(--ink);box-shadow:var(--shadow-xs)}
.page-head.plain .nextline{color:var(--ink-2)}
.page-head.plain .nextline .nl-dot{background:var(--brand);box-shadow:none}
.page-head.plain .htile{background:var(--surface);color:var(--ink);box-shadow:var(--shadow-xs)}
.page-head.plain .htile .hl{color:var(--ink-2)}
.page-head.plain .htile.hot .hn{color:var(--brand)}
#adm-eb{display:none}
.page-in.narrow>*:not(.page-head){width:min(820px,100%);margin-left:max(0px,calc((100% - 1440px)/2))}

/* ---- the four steps a new desk starts with ------------------------------------------ */
.dempty p{margin:0 0 14px}
.dsteps{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-bottom:18px}
@media (min-width:1600px){.dsteps{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media (max-width:640px){.dsteps{grid-template-columns:minmax(0,1fr)}}
.dstep{display:flex;flex-direction:column;gap:6px;padding:16px;border-radius:14px;background:var(--surface-2)}
.dstep .dn{width:32px;height:32px;border-radius:50%;display:grid;place-items:center;font-size:15px;font-weight:800;color:var(--c);background:color-mix(in srgb,var(--c) 16%,transparent)}
.dstep b{font-size:17px;color:var(--ink)}
.dstep span:last-child{font-size:15px;line-height:1.6}

/* ---- an open conversation reads on a white sheet -------------------------------- */
body.view-chat:not(.landing) .conv{background:var(--surface)}

/* ---- long lists stay inside their own block --------------------------------------- */
#fleet-grid,#nodes .grid{max-height:max(330px,56vh);overflow-y:auto;overscroll-behavior:contain;padding:4px 4px 14px;margin:-4px -4px 0}
.grid>.empty{grid-column:1/-1;background:var(--surface);border-radius:16px;box-shadow:var(--shadow-xs);text-align:left;padding:18px 20px}
#sec-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr));gap:10px}
#sec-list .chk{margin:0}
.chk .de{overflow-wrap:anywhere}
.rep .b:nth-child(6n+1) .n{color:var(--sp-1)}.rep .b:nth-child(6n+2) .n{color:var(--sp-2)}.rep .b:nth-child(6n+3) .n{color:var(--sp-3)}
.rep .b:nth-child(6n+4) .n{color:var(--sp-4)}.rep .b:nth-child(6n+5) .n{color:var(--sp-5)}.rep .b:nth-child(6n) .n{color:var(--sp-6)}

@media (max-width:640px){
  .chk{align-items:stretch}
}
/*glass.css*/
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none!important;transition:none!important}
}
</style>
</head>
<body class="view-chat landing">
<div class="gate" id="gate"><span class="glow"></span><div class="card">
  <div class="logo"><span class="mark"><svg viewBox="0 0 16 16"><path d="M3 3 13 13M13 3 3 13"/></svg></span><span class="word">xHarness</span></div>
  <p id="gate-sub">請以你的帳號登入。</p>
  <form id="gate-form" method="post" autocomplete="on">
    <div id="gate-users">
      <label for="gate-user">帳號</label>
      <input id="gate-user" name="username" autocomplete="username" autocapitalize="off" spellcheck="false" required>
      <label for="gate-pass">密碼</label>
      <input id="gate-pass" name="password" type="password" autocomplete="current-password" required>
    </div>
    <div id="gate-token-box" hidden>
      <label for="gate-token">存取權杖</label>
      <input id="gate-token" name="token" type="password" autocomplete="off" autocapitalize="off" spellcheck="false" required disabled>
    </div>
    <div class="err" id="gate-err"></div>
    <button class="btn primary" id="gate-go" type="submit">登入</button>
    <button class="linkbtn" data-other-lang type="button"></button>
  </form>
</div></div>

<div class="sky" aria-hidden="true"><i></i><i></i><i></i><u></u><u></u><u></u><u></u></div>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs id="lq-defs"></defs></svg>
<header class="top" id="top">
  <button class="iconbtn" id="btn-rail" title="選單" aria-label="選單" aria-controls="rail" aria-expanded="false">
    <svg class="i" viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
    <span class="badge" id="rail-badge" hidden></span>
  </button>
  <a class="logo" href="#" id="logo"><span class="mark"><svg viewBox="0 0 16 16"><path d="M3 3 13 13M13 3 3 13"/></svg></span><span class="word">xHarness</span></a>
  <nav class="tabs glass" id="areas" data-lq aria-label="主要">
    <button class="tab on" id="nav-work" data-area="work">工作<span class="cnt" id="desk-cnt" hidden></span></button>
    <button class="tab" id="nav-team" data-area="team">團隊</button>
    <button class="tab" id="nav-fleet" data-area="fleet">機器<span class="cnt" id="fleet-cnt" hidden></span></button>
    <button class="tab" id="nav-admin" data-area="admin" hidden>管理</button>
  </nav>
  <span class="grow"></span>
  <div class="isle off" id="isle" role="status"></div>
  <div class="tools glass" data-lq>
  <span class="modelchip" id="modelchip" title="目前使用的模型"><span class="live"></span><span id="model-name">連線中…</span></span>
  <button class="find" id="btn-palette" type="button" title="搜尋頁面、交談或動作" aria-label="搜尋頁面、交談或動作"><svg class="i" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><span>搜尋</span><kbd>⌘K</kbd></button>
  <button class="iconbtn" id="btn-theme" type="button"><svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M19 5l-1.5 1.5M6.5 17.5 5 19"/></svg></button>
  <div class="who-wrap">
    <button class="iconbtn" id="btn-bell" type="button" title="通知" aria-label="通知" aria-haspopup="true" aria-expanded="false"><svg class="i" viewBox="0 0 24 24"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.9 1.9 0 0 0 3.4 0"/></svg><i class="udot" id="bell-dot" hidden></i></button>
    <div class="menu" id="bell-menu" role="menu"></div>
  </div>
  <div class="who-wrap">
    <button class="whobtn" id="btn-who" aria-haspopup="true" aria-expanded="false">
      <span class="avatar" id="who-initial">X</span>
      <span id="who-name">本機操作者</span>
    </button>
    <div class="menu" id="who-menu" role="menu">
      <div class="mhead">
        <div class="mname" id="menu-name">本機操作者</div>
        <div class="mrole" id="menu-role">未啟用帳號</div>
      </div>
      <div class="msep"></div>
      <div class="mrow"><span>模型</span><span id="menu-model">-</span></div>
      <div class="mrow"><span>沙箱</span><span id="menu-sandbox">-</span></div>
      <div class="mrow"><span>審批</span><span id="menu-approval">-</span></div>
      <div class="mrow"><span>節點</span><span id="menu-node">-</span></div>
      <div class="mrow" id="menu-quota-row" hidden>
        <span style="flex:1">今日配額<div class="meter"><i id="menu-quota-bar" style="width:0%"></i></div>
        </span>
        <span id="menu-quota-text"></span>
      </div>
      <div class="msep"></div>
      <button class="mitem" id="btn-pair"><svg class="i" viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18h2"/></svg>在手機上開啟</button>
      <button class="mitem" id="btn-devices" hidden><svg class="i" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>已登入的裝置</button>
      <button class="mitem" id="btn-keys"><svg class="i" viewBox="0 0 24 24"><rect x="2.5" y="6" width="19" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/></svg>快捷鍵</button>
      <button class="mitem" id="btn-lang"><svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/></svg><span data-other-lang></span></button>
      <button class="mitem" id="btn-logout" hidden><svg class="i" viewBox="0 0 24 24"><path d="M15 17l5-5-5-5M20 12H9M12 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7"/></svg>登出</button>
    </div>
  </div>
  </div>
</header>

<div class="app">
  <div class="rail-back" id="rail-back"></div>
  <aside class="rail" id="rail" data-lq aria-label="這一區的頁面">
    <nav class="rail-areas" id="rail-areas" aria-label="主要"></nav>
    <button class="newtask" id="btn-newchat" type="button"><svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg><span>新交談</span></button>
    <div class="rail-head"><b id="rail-title">工作</b><span id="rail-sum"></span></div>
    <ol class="rail-list" id="rail-list"></ol>
    <div class="wchats" id="wchats">
      <div class="whead"><b>交談</b><button class="iconbtn" id="btn-find" type="button" title="搜尋交談" aria-label="搜尋交談" aria-controls="wfind" aria-expanded="false"><svg class="i" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg></button></div>
      <label class="search" id="wfind" hidden><input id="task-filter" placeholder="搜尋交談、同事或內容" aria-label="搜尋交談" autocomplete="off"></label>
      <div class="clist" id="task-list"></div>
    </div>
    <button class="rail-fold" id="rail-fold" title="收合左側" aria-label="收合左側">
      <svg class="i" viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg><span>收合</span></button>
  </aside>
  <main class="work">
    <div class="tlsbar" id="tlsbar" hidden></div>
    <div class="nextline" id="nextline" hidden><span class="nl-dot"></span><span id="nl-text"></span>
      <button class="btn sm primary" id="nl-go">去做這步</button><button class="btn sm" id="nl-more" aria-expanded="false">看每一步</button></div>
    <div class="track" id="steps" hidden></div>
    <section class="conv" id="conv">
      <div class="conv-head">
        <span class="chead" id="conv-who"></span>
        <span class="title" id="conv-title">新交談</span>
        <span class="convseg" id="conv-seg" role="tablist" aria-label="群組畫面" hidden>
          <button class="on" data-cv="log" role="tab">交談</button><button data-cv="work" role="tab">分工總覽</button></span>
        <span class="pill" id="conv-state" hidden></span>
        <span class="use" id="conv-use"></span>
        <span class="grow"></span>
        <button class="ghostbtn" id="btn-share" title="產生連結，讓別人看這段交談" hidden>
          <svg class="i" viewBox="0 0 24 24"><path d="M12 15V3M8 7l4-4 4 4M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/></svg>分享</button>
        <button class="ghostbtn" id="btn-export" title="把這段對話匯出成Markdown" hidden>
          <svg class="i" viewBox="0 0 24 24"><path d="M12 4v12M7 11l5 5 5-5M4 20h16"/></svg>匯出</button>
        <button class="ghostbtn" id="btn-del" title="刪除這段交談" hidden>
          <svg class="i" viewBox="0 0 24 24"><path d="M4 7h16M9 7V4.5h6V7M6.5 7l1 13h9l1-13"/></svg>刪除</button>
        <button class="ghostbtn" id="btn-review" aria-controls="review" aria-expanded="false" title="打開右側欄：檔案、變更、終端機與其他">
          <svg class="i" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M14 4v16"/></svg>檢視<span class="cnt" id="review-cnt" hidden></span></button>
      </div>
      <div class="scroller" id="scroller">
        <div class="landing" id="landing">
          <h1 id="hero-title">要交代什麼事？</h1>
          <p id="hero-sub" hidden></p>
        </div>
        <div class="goalwrap"><div class="goalbar" id="goalbar" hidden></div></div>
        <div class="thread" id="transcript"></div>
        <div class="workview" id="workview" aria-label="群組的工作"></div>
      </div>
      <div class="composer-wrap">
        <div class="nowbar" id="nowbar" role="status" aria-label="現在誰在做什麼" hidden></div>
        <div class="composer" id="composer">
          <div class="cmdpop" id="cmdpop" role="listbox" aria-label="指令" hidden></div>
          <div class="cmdpop folderpop" id="folderpop" role="group" aria-label="這段交談還能用的資料夾與機器" hidden></div>
          <div class="ctx" id="ctx"></div>
          <div class="queued" id="queued"></div>
          <div class="quotes" id="quotes"></div>
          <button class="iconbtn growbtn" id="btn-grow" type="button" title="展開輸入框" aria-label="展開輸入框" aria-pressed="false" hidden><svg class="i" viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7"/></svg></button>
          <textarea id="input" rows="1" placeholder="直接交代助理一件事（Enter送出）" aria-label="交代一件事，或輸入/看指令"></textarea>
          <div class="cbar">
            <div class="pluswrap">
              <button class="iconbtn" id="btn-plus" type="button" title="附加檔案、計畫模式與其他" aria-label="附加檔案、計畫模式與其他" aria-haspopup="true" aria-expanded="false">
                <svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg></button>
              <div class="menu up" id="plus-menu" role="menu">
                <button class="mitem" id="btn-attach" type="button" role="menuitem"><svg class="i" viewBox="0 0 24 24"><path d="M21 11.5 12.5 20a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8"/></svg>附加圖片或檔案</button>
                <button class="mitem" id="btn-plan" type="button" role="menuitemcheckbox" aria-checked="false" title="模型只查看、提出計畫，你核准後才動手"><svg class="i" viewBox="0 0 24 24"><path d="m3 17 2 2 4-4M3 7l2 2 4-4M13 6h8M13 12h8M13 18h8"/></svg>計畫模式<span class="ms"></span></button>
                <button class="mitem" id="btn-folders" type="button" role="menuitem" title="讓這段交談也能用其他資料夾裡的檔案" hidden><svg class="i" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg>資料夾<span class="ms"></span></button>
                <button class="mitem" id="btn-machines" type="button" role="menuitem" title="讓這段交談連到其他機器工作" hidden><svg class="i" viewBox="0 0 24 24"><path d="M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01"/></svg>機器<span class="ms"></span></button>
                <button class="mitem" id="btn-cmds" type="button" role="menuitem"><svg class="i" viewBox="0 0 24 24"><path d="M15 5 9 19"/></svg>其他指令</button>
              </div>
            </div>
            <input type="file" id="file-input" multiple hidden>
            <select class="modelsel accesssel" id="access-select" aria-label="這段交談不問你就能做到哪裡"></select>
            <span class="grow"></span>
            <select class="modelsel" id="model-select" aria-label="這段對話使用的模型" title="這段對話使用的模型" hidden></select>
            <button class="iconbtn" id="btn-mic" type="button" title="用說的" aria-label="用說的" hidden>
              <svg class="i" viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg></button>
            <button class="sendbtn" id="btn-send" title="送出" aria-label="送出">
              <svg class="i" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button>
          </div>
        </div>
        <div class="hint" id="hint"></div>
        <div class="starts" id="starts"></div>
      </div>
    </section>

    <div class="ask-sel" id="ask-sel" role="group" aria-label="選取的這段" hidden>
      <button class="btn sm primary" id="sel-quote" type="button">引用來追問</button>
      <button class="btn sm" id="sel-side" type="button">在側欄問這段</button>
    </div>
    <aside class="review" id="review" aria-label="右側欄">
      <div class="pgrip" id="pgrip" aria-hidden="true"></div>
      <div class="ptop">
        <div class="ptabs" id="ptabs" role="tablist" aria-label="右側欄的分頁"></div>
        <button class="iconbtn" id="p-add" type="button" title="開新分頁" aria-label="開新分頁"><svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg></button>
        <span class="grow"></span>
        <button class="iconbtn" id="p-max" type="button" title="放大" aria-label="放大" aria-pressed="false"><svg class="i" viewBox="0 0 24 24"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/></svg></button>
        <button class="iconbtn" id="review-close" type="button" title="收起" aria-label="收起右側欄"><svg class="i" viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg></button>
      </div>
      <div class="ppane" id="pbody">
        <div class="pv" id="rv-start"></div>
        <div class="pv" id="rv-side" hidden>
          <div class="side-tabs" id="side-tabs" hidden></div>
          <div class="side-bar" id="side-bar" hidden><button class="linkbtn" id="side-open" type="button">轉成一段交談</button><button class="linkbtn" id="side-del" type="button">刪除</button></div>
          <div class="side-thread" id="side-thread"></div>
          <div class="side-box"><textarea id="side-input" rows="1" placeholder="在旁邊問一句（Enter送出）" aria-label="在側欄問一句"></textarea>
            <button class="sendbtn" id="side-send" type="button" title="送出" aria-label="送出"><svg class="i" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button></div>
        </div>
        <div class="pv" id="rv-time" hidden></div>
        <div class="pv" id="rv-changes" hidden></div>
        <div class="pv" id="rv-files" hidden></div>
        <div class="pv" id="rv-jobs" hidden></div>
        <div class="pv" id="rv-agents" hidden></div>
        <div class="pv" id="rv-tools" hidden></div>
        <div class="pv" id="rv-memory" hidden></div>
        <div class="pv" id="rv-web" hidden></div>
      </div>
    </aside>

    <section class="page" id="forge">
      <div class="page-in">
        <div class="page-head plain"><div><h1>程式審閱</h1><p>等你審的變更在這裡看差異、留言、核准與合併。</p></div>
          <button class="btn" id="fg-hosts" type="button">主機與登入</button></div>
        <div id="fg-form" hidden></div>
        <div class="fgrid"><div class="fglist" id="fg-side"></div><div class="fgmain" id="fg-main"></div></div>
      </div>
    </section>

    <section class="page" id="desk">
      <div class="page-in">
        <div class="page-head plain"><div><h1 id="desk-hi">調度台</h1><p id="desk-sub"></p></div>
          <button class="btn" id="desk-group">開群組</button>
          <button class="btn primary" id="desk-new">交代一件事</button>
          <div class="htiles" id="desk-tiles"></div></div>
        <div id="desk-start"></div>
        <div class="dgrid">
          <section data-lq class="gcard s4" style="--n:3"><div class="ghead"><div><h2>今天</h2><p>把圈補滿，今天就告一段落</p></div></div>
            <div class="rings"><svg viewBox="0 0 168 168" id="desk-rings" aria-hidden="true"></svg><ul id="desk-legend"></ul></div></section>
          <section data-lq class="gcard s4 first" style="--n:4"><div class="ghead"><div><h2>等你判斷</h2><p>按下去，等著的組員就繼續做</p></div><span class="gcnt" id="desk-waitn">0</span></div>
            <div id="desk-wait"></div><ul class="gqueue" id="desk-queue"></ul></section>
          <section data-lq class="gcard s4" style="--n:5"><div class="ghead"><div><h2>正在執行</h2><p>上方膠囊會跟著計時</p></div><div class="gseg" id="run-mode" role="group" aria-label="這件工作不問你就能做到哪裡"></div></div>
            <div id="desk-run"></div><ul class="glog" id="desk-log"></ul></section>
          <section data-lq class="gcard s5" style="--n:6"><div class="ghead"><div><h2>等你驗收</h2><p>做完的工作，看過沒問題就勾起來</p></div><button class="linkbtn" data-goto="board">看全部</button></div>
            <ul class="gtodo" id="desk-todo"></ul></section>
          <section data-lq class="gcard s7" style="--n:7"><div class="ghead"><div><h2>最近7天</h2><p>每天做完的工作</p></div><div class="gseg" id="week-unit" role="group" aria-label="看件數或用量"></div></div>
            <div class="gbig"><b id="week-sum">0</b><span id="week-note"></span></div><div class="gbars" id="week-bars"></div></section>
          <section data-lq class="gcard s7" style="--n:8"><div class="ghead"><div><h2>每組做到哪裡</h2></div><button class="linkbtn" data-goto="board">看板</button></div>
            <div class="gteam" id="desk-teams"></div></section>
          <section data-lq class="gcard s5" style="--n:9"><div class="ghead"><div><h2>現在</h2></div><div class="gseg" id="now-seg" role="group" aria-label="看組員或動態"></div></div>
            <ul class="gwho" id="desk-now"></ul></section>
        </div>
      </div>
    </section>
    <section class="page" id="board">
      <div class="page-in">
        <div class="page-head plain"><div><h1>工作看板</h1><p>做完的工作拖到「已完成」就是驗收通過；點開看細節。</p></div>
          <div class="gseg" id="board-scope" role="group" aria-label="看哪些工作"></div></div>
        <div class="board" id="board-cols"></div>
      </div>
    </section>
    <section class="page" id="plans">
      <div class="page-in">
        <div class="page-head plain"><div><h1>行動計畫</h1><p>會議討論完，主持人把結論寫成有先後、有負責人、有完成標準的步驟；召集人確認後發出，每個人照順序做完。</p></div>
          <span class="grow"></span>
          <button class="btn primary" id="plan-meet">開會訂計畫</button>
          <div class="htiles" id="plan-tiles"></div></div>
        <div id="plan-form"></div>
        <div class="plangrid">
          <aside class="plan-side">
            <div class="rbar"><span class="chipsel" id="plan-seg"><button class="on" data-pf="open">進行中</button><button data-pf="mine">我負責</button><button data-pf="closed">已結案</button></span></div>
            <div class="plan-list" id="plan-meetings"></div>
            <div class="plan-list" id="plan-list"></div>
            <div id="plan-notify"></div>
          </aside>
          <div class="plan-detail" id="plan-detail"></div>
        </div>
      </div>
    </section>
    <section class="page" id="events">
      <div class="page-in">
        <div class="page-head plain"><div><h1>事件觸發</h1><p>GitHub上發生指定的事，助理就自動開始工作；結果會出現在調度台。</p></div>
          <span class="grow"></span>
          <button class="btn primary" id="trig-add" type="button">新增規則</button></div>
        <div id="trig-form"></div>
        <div class="chgrid" id="trig-list"></div>
      </div>
    </section>
    <section class="page" id="rules">
      <div class="page-in">
        <div class="page-head plain"><div><h1>規則與經驗</h1><p>同仁每一次判斷例外，都可以記成一條規則；之後群組的組長與組員做事前先查這裡，照規則辦的不再來問。人請假，判斷還在。</p></div>
          <span class="grow"></span>
          <button class="btn primary" id="rule-add">新增規則</button></div>
        <div id="rule-form"></div>
        <div class="rbar">
          <span class="chipsel" id="rule-seg"><button class="on" data-rf="all">全部</button><button data-rf="mine">我定的</button><button data-rf="off">已停用</button></span>
          <select id="rule-group" aria-label="依群組篩選"><option value="">所有群組</option></select>
          <span class="grow"></span><span class="m" id="rule-count"></span>
        </div>
        <div class="rlist" id="rule-list"></div>
      </div>
    </section>
    <section class="page" id="mcp">
      <div class="page-in">
        <div class="page-head plain"><div><h1>外部工具</h1><p>接上GitHub、Notion這類系統的MCP伺服器，助理與同事就能直接在裡面做事。新開的交談才會用到。</p></div>
          <span class="grow"></span>
          <button class="btn" id="mcp-import" hidden>匯入設定</button>
          <button class="btn primary" id="mcp-add" hidden>新增伺服器</button></div>
        <div id="mcp-alerts"></div>
        <div class="chform" id="mcp-form" hidden></div>
        <div class="chgrid" id="mcp-list"></div>
        <div id="mcp-shelf" hidden><div class="sect"><h2>常用服務</h2><span class="m">網址已經填好，加入後每個人用自己的帳號登入。</span></div><div class="shelf" id="mcp-offers"></div></div>
      </div>
    </section>
    <section class="page" id="team">
      <div class="page-in">
        <div class="page-head"><div><h1>同事</h1><p>每位同事負責一件事，有自己的模型與工具。</p></div>
          <span class="grow"></span>
          <button class="btn" id="btn-team-group">開群組</button>
          <button class="btn primary" id="btn-addmate">新增同事</button></div>
        <div class="chform" id="mate-form" hidden></div>
        <div class="mates" id="mate-list"></div>
      </div>
    </section>
    <section class="page" id="groupnew">
      <div class="page-in narrow">
        <div class="page-head plain"><div><h1>開群組</h1><p>挑一位組長和幾位組員。你在群組裡交代的事，由組長拆開分給組員去做，再整合成果回覆你。</p></div></div>
        <div class="chform" id="group-form"></div>
      </div>
    </section>
    <section class="page" id="fleet">
      <div class="page-in">
        <div class="page-head"><div><h1>機器</h1><p>誰在跑、誰在等你，直接在這裡核准或停止。</p></div>
          <div class="htiles" id="kpis"></div></div>
        <div class="sect" id="local-head"></div>
        <div class="grid" id="fleet-grid"></div>
        <div id="nodes"></div>
        <div class="sect"><h2>用量趨勢</h2><span class="m">每個節點的token用量；資料來自各節點磁碟上的session記錄</span></div>
        <div class="viz-root" id="usage">
          <div class="viz-filters">
            <div class="seg admseg">
              <button data-since="24h">24小時</button>
              <button class="on" data-since="7d">7天</button>
              <button data-since="30d">30天</button>
            </div>
            <span class="grow"></span>
            <button class="btn sm quiet" id="usage-table-toggle">表格</button>
          </div>
          <div id="usage-chart" class="viz-chart"></div>
          <div id="usage-legend" class="viz-legend"></div>
          <div id="usage-table" class="viz-table" hidden></div>
        </div>
      </div>
    </section>

    <section class="page" id="agent">
      <div class="page-in">
        <div class="page-head plain"><div><h1>常駐代理</h1><p>代理自己聽GitHub與群組的事件，接下的工作交給各自隔離的工作代理去做；只有要你決定、要你驗收時才叫你。</p></div>
          <span class="grow"></span>
          <span class="pill" id="ag-mode"></span>
          <button class="btn sm" id="ag-pause">暫停</button></div>
        <div class="track" id="ag-track"></div>
        <div class="seg admseg" id="ag-seg">
          <button class="on" data-ag="inbox">待處理<span class="cnt" id="ag-inbox-cnt"></span></button>
          <button data-ag="tickets">工單</button>
          <button data-ag="events">事件</button>
          <button data-ag="settings">設定</button>
        </div>
        <div id="ag-inbox"><div class="kpis" id="ag-kpis"></div><div id="ag-person"></div><div id="ag-problems"></div></div>
        <div id="ag-tickets" hidden>
          <div class="sect"><h2>工單</h2><span class="m">每張工單是一件被授權的工作；接下時的授權寫死在工單上，訊息內容改不了。</span><span class="grow"></span>
            <div class="seg admseg" id="ag-tk-seg"><button class="on" data-tk="open">進行中</button><button data-tk="ended">已結束</button></div></div>
          <div class="agbox" id="ag-tk-list"></div>
        </div>
        <div id="ag-events" hidden>
          <div class="sect"><h2>事件</h2><span class="m">每則訊息去了哪裡：被篩掉、評估後忽略、接成工單，或直接送到已訂閱的工單。</span></div>
          <div class="agbox" id="ag-ev-list"></div>
        </div>
        <div id="ag-settings" hidden><div class="chform" id="ag-form"></div></div>
      </div>
    </section>

    <section class="page" id="admin">
      <div class="page-in">
        <div class="page-head plain"><div><div class="eyebrow" id="adm-eb">管理</div><h1 id="adm-h1">加入模型</h1><p id="adm-p"></p></div>
</div>

        <div id="adm-mdl">
          <div class="sect"><h2>模型</h2><span class="m">地端與雲端模型都在這裡加入。金鑰加密保存，存好之後本頁只顯示末四碼。</span>
            <span class="grow"></span><button class="btn sm primary" id="md-add">加入模型</button></div>
          <div id="md-alerts"></div>
          <div class="mdpol" id="md-policy"></div>
          <div class="chform" id="md-form" hidden></div>
          <div class="chgrid" id="md-list"></div>
          <div id="md-file"></div>
          <div class="chform" id="md-aux"></div>
        </div>

        <div id="adm-sec" hidden>
          <div class="sect"><h2 id="sec-verdict">檢查中…</h2><span class="m">檢查機密放在哪裡、誰讀得到。本頁永遠不顯示機密內容。</span>
            <span class="grow"></span><button class="btn sm" id="sec-rerun">重新檢查</button></div>
          <div id="sec-list"></div>
        </div>

        <div id="adm-tls" hidden>
          <div class="sect"><h2>HTTPS與憑證</h2><span class="m">換憑證不必重新啟動：先檢查、再套用，失敗自動換回原本那張。私鑰與密碼不會顯示在任何地方。</span></div>
          <div class="track" id="tls-track"></div>
          <div class="tlscard" id="tls-card"></div>
          <div class="seg admseg" id="tls-seg">
            <button class="on" data-tls="hosts">1 網址</button>
            <button data-tls="get">2 取得憑證</button>
            <button data-tls="up">3 上傳並套用</button>
            <button data-tls="more">4 HSTS與還原</button>
          </div>
          <div class="chform" id="tls-hosts"></div>
          <div class="chform" id="tls-get" hidden></div>
          <div class="chform" id="tls-up" hidden></div>
          <div class="chform" id="tls-more" hidden></div>
        </div>

        <div id="adm-rep" hidden>
          <div class="sect"><h2>服務使用報告</h2><span class="m" id="rep-range">近30天</span><span class="grow"></span>
            <div class="seg admseg">
              <button data-since="7d">7天</button>
              <button class="on" data-since="30d">30天</button>
              <button data-since="90d">90天</button>
            </div>
            <button class="btn sm" id="rep-json">下載JSON</button></div>
          <div class="rep" id="rep-cards"></div>
          <div id="rep-detail"></div>
        </div>

        <div id="adm-usr" hidden>
          <div class="sect"><h2>帳號</h2><span class="m">停用不刪除，歷史用量才歸得了戶。</span></div>
          <form class="uform" id="usr-form" method="post">
            <input class="field" id="usr-name" placeholder="帳號" autocapitalize="off" spellcheck="false" required>
            <input class="field" id="usr-display" placeholder="顯示名稱">
            <input class="field" id="usr-pass" type="password" placeholder="密碼（至少8字）" autocomplete="new-password" required>
            <select class="field" id="usr-role"><option value="user">一般使用者</option><option value="admin">管理者</option></select>
            <button class="btn primary" type="submit">新增帳號</button>
          </form>
          <div class="err" id="usr-err"></div>
          <div id="usr-list"></div>
        </div>

        <div id="adm-dir" hidden>
          <div class="sect"><h2>開放的資料夾</h2><span class="m">只有列在這裡的資料夾，同仁才能加進交談；每次變更都會記錄。</span><span class="grow"></span>
            <button class="btn primary" id="dir-add" type="button">開放資料夾</button></div>
          <div class="chform" id="dir-form" hidden></div>
          <div class="chgrid" id="dir-list"></div>
        </div>

        <div id="adm-ssh" hidden>
          <div class="sect"><h2>開放的機器</h2><span class="m">用SSH連線，以執行xHarness的帳號的金鑰登入；這裡不保存密碼。</span><span class="grow"></span>
            <button class="btn primary" id="ssh-add" type="button">加入機器</button></div>
          <div class="chform" id="ssh-form" hidden></div>
          <div class="chgrid" id="ssh-list"></div>
        </div>

        <div id="adm-spk" hidden>
          <div class="sect"><h2>語音</h2><span class="m">接上轉文字與朗讀的服務，同仁就能用說的交代事情、聽助理唸回覆。</span></div>
          <div id="spk-list"></div>
        </div>

        <div id="adm-plg" hidden>
          <div class="sect"><span class="chipsel" id="plg-seg"><button class="on" data-pg="mine" type="button">已安裝</button><button data-pg="market" type="button">市集</button><button data-pg="agent" type="button">外部代理</button></span>
            <span class="m" id="plg-note"></span><span class="grow"></span>
            <button class="btn primary" id="plg-up" type="button">上傳外掛</button><input type="file" id="plg-file" accept=".zip" hidden>
            <button class="btn primary" id="plg-src" type="button" hidden>加入來源</button></div>
          <div class="chform" id="plg-form" hidden></div>
          <div id="plg-bar"></div>
          <div class="chgrid plgrid" id="plg-list"></div>
        </div>

        <div id="adm-ch" hidden>
          <div class="sect"><h2>通知頻道</h2><span class="m">任務完成、失敗或等你核准時，傳訊息到手機或群組。金鑰加密保存，存好之後本頁不再顯示。</span>
            <span class="grow"></span><button class="btn sm primary" id="ch-add">新增頻道</button></div>
          <div id="ch-alerts"></div>
          <div class="chgrid" id="ch-list"></div>
          <div class="chform" id="ch-form" hidden></div>
        </div>
      </div>
    </section>
  </main>
</div>

<div class="dlg-back" id="dlg"><div class="dlg" role="alertdialog" aria-modal="true" aria-labelledby="dlg-t">
  <h3 id="dlg-t"></h3><p id="dlg-p"></p>
  <div class="acts"><button class="btn quiet" id="dlg-no">取消</button><button class="btn danger" id="dlg-yes">確定</button></div>
</div></div>
<div class="toasts" id="toasts" aria-live="polite"></div>
<script>
(function(){
  const $=s=>document.querySelector(s);
  const transcript=$('#transcript'),input=$('#input'),hint=$('#hint'),scroller=$('#scroller');
  let conv=null,es=null,token=null,me=null,admin=false,gateOn=false,meta=null;
  let view='chat',convPreview='',convTitle='',convSession='',convState='idle',running=false;
  let commands=[],models={providers:[],switchable:false},pendingProvider='',searchHits=null,lastAiEl=null,knownRatings={};
  let planOn=false,turnWasPlan=false,jobs={},pendingImages=[],reminders=[],agents=[],roles=null,discs={},lastRoute='';
  let assistantEl=null,assistantText='',stepsBox=null,composing=false;
  const rows={};          // call id -> step row
  let changes=[];         // change previews for the open conversation
  let liveConvs=[],savedSessions=[];

  // ---- small helpers -------------------------------------------------------
  const fill=(text,value)=>text.replace('%s',()=>value);   // a whole sentence per literal, so a translation can move the number
  const ICONS={
    board:'<path d="M4 4h5v16H4zM15 4h5v10h-5z"/>',
    play:'<path d="M8 5l11 7-11 7Z"/>',
    back:'<path d="m15 6-6 6 6 6"/>',
    ahead:'<path d="m9 6 6 6-6 6"/>',
    plus:'<path d="M12 5v14M5 12h14"/>',
    undo:'<path d="M9 14 4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3"/>',
    refresh:'<path d="M20 11a8 8 0 1 0-2.3 6.6M20 4v7h-7"/>',
    share:'<path d="M12 15V3M8 7l4-4 4 4M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/>',
    eye:'<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
    pen:'<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    folder:'<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
    search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    term:'<path d="m4 17 6-5-6-5M12 19h8"/>',
    globe:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
    list:'<path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/>',
    shield:'<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6Z"/>',
    help:'<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17h.01"/>',
    users:'<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6.5 6.5 0 0 0-4-6"/>',
    bookmark:'<path d="M6 3h12v18l-6-4-6 4Z"/>',
    plug:'<path d="M9 2v6M15 2v6M6 8h12v3a6 6 0 0 1-12 0ZM12 17v5"/>',
    tool:'<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4Z"/>',
    check:'<path d="M5 12.5 10 17 19 7"/>',
    x:'<path d="M6 6l12 12M18 6 6 18"/>',
    chev:'<path d="m6 9 6 6 6-6"/>',
    warn:'<path d="M12 3 2 20h20Z"/><path d="M12 10v4M12 17h.01"/>',
    send:'<path d="M12 19V5M6 11l6-6 6 6"/>',
    stop:'<rect x="7" y="7" width="10" height="10" rx="2"/>',
    file:'<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z"/><path d="M14 3v5h5"/>',
    upload:'<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>',
    up:'<path d="M7 10v11"/><path d="M15 5.9 14 10h5.8a2 2 0 0 1 1.9 2.6l-2.3 7.9A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.8a2 2 0 0 0 1.8-1.1L12 2a3.1 3.1 0 0 1 3 3.9Z"/>',
    down:'<path d="M17 14V3"/><path d="M9 18.1 10 14H4.2a2 2 0 0 1-1.9-2.6l2.3-7.9A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.8a2 2 0 0 0-1.8 1.1L12 22a3.1 3.1 0 0 1-3-3.9Z"/>',
    copy:'<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    note:'<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    branch:'<circle cx="6" cy="5" r="2.5"/><circle cx="6" cy="19" r="2.5"/><circle cx="18" cy="8" r="2.5"/><path d="M6 7.5v9M18 10.5c0 4-5 4-11.5 6"/>',
    aside:'<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M14 4v16M17 9h1M17 13h1"/>',
    clip:'<path d="M21 11.5 12.5 20a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8"/>',
    save:'<path d="M12 4v12M7 11l5 5 5-5M4 20h16"/>',
    speak:'<path d="M4 9v6h4l5 4V5L8 9Z"/><path d="M16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12"/>',
    layers:'<path d="m12 2 10 5-10 5L2 7Z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>'
  };
  function icon(name){const s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.setAttribute('class','i');s.setAttribute('viewBox','0 0 24 24');
    s.innerHTML=ICONS[name]||ICONS.tool;return s;}   // fixed strings from this file only
  function toast(text,bad){const t=h('div','toast'+(bad?' bad':''),text);$('#toasts').appendChild(t);setTimeout(()=>t.remove(),bad?6000:3200);}
  // http:// pages have no navigator.clipboard; fall back to a hidden textarea.
  async function copyText(text){
    try{if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(text);return true;}}catch(e){}
    const t=document.createElement('textarea');t.value=text;t.setAttribute('readonly','');t.style.position='fixed';t.style.opacity='0';
    document.body.appendChild(t);t.select();let ok=false;try{ok=document.execCommand('copy');}catch(e){}t.remove();return ok;
  }
  const composer=$('#composer');
  function askConfirm(title,body,yes){
    return new Promise(resolve=>{
      $('#dlg-t').textContent=title;$('#dlg-p').textContent=body;$('#dlg-yes').textContent=yes||'確定';$('#dlg').classList.add('on');
      const done=v=>{$('#dlg').classList.remove('on');$('#dlg-yes').onclick=$('#dlg-no').onclick=null;resolve(v);};
      $('#dlg-yes').onclick=()=>done(true);$('#dlg-no').onclick=()=>done(false);
      $('#dlg-yes').focus();
    });
  }
  const KB=1024,MB=KB*1024;
  function humanSize(n){return n>=MB?(n/MB).toFixed(1)+' MB':n>=KB?Math.round(n/KB)+' KB':n+' B';}
  function fmtNum(n){return (n||0).toLocaleString('zh-TW');}
  function ago(ts){if(!ts)return '';const s=Math.max(0,Date.now()/1000-ts);
    if(s<60)return '剛剛';if(s<3600)return Math.floor(s/60)+'分鐘前';if(s<86400)return Math.floor(s/3600)+'小時前';
    const d=new Date(ts*1000);return (d.getMonth()+1)+'/'+d.getDate();}
  // Only scrolling up stops the thread from following: something tall just added must not count as that.
  let following=true,lastTop=0;
  scroller.addEventListener('scroll',()=>{const top=scroller.scrollTop,near=scroller.scrollHeight-top-scroller.clientHeight<160;
    if(near)following=true;else if(top<lastTop-4)following=false;lastTop=top;},{passive:true});
  function toBottom(force){if(force)following=true;if(force||(following&&!document.body.classList.contains('work-on')))scroller.scrollTop=scroller.scrollHeight;}

  const calm=matchMedia('(prefers-reduced-motion:reduce)');
  // ---- theme -------------------------------------------
  const root=document.documentElement;
  function themeLabel(){const b=$('#btn-theme');b.title=root.dataset.theme==='dark'?'開燈（切換成淺色）':'關燈（切換成深色）';b.setAttribute('aria-label',b.title);}
  themeLabel();
  function switchTheme(){
    const next=root.dataset.theme==='dark'?'light':'dark',flip=()=>{root.dataset.theme=next;themeLabel();};
    try{localStorage.setItem('xh-theme',next)}catch(e){}
    if(!document.startViewTransition||calm.matches){flip();return;}
    const b=$('#btn-theme').getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2,r=Math.hypot(Math.max(x,innerWidth-x),Math.max(y,innerHeight-y));
    document.startViewTransition(flip).ready.then(()=>root.animate({clipPath:['circle(0 at '+x+'px '+y+'px)','circle('+r+'px at '+x+'px '+y+'px)']},
      {duration:620,easing:'cubic-bezier(.4,0,.2,1)',pseudoElement:'::view-transition-new(root)'})).catch(()=>{});
  }
  $('#btn-theme').onclick=switchTheme;

  // ---- api --------------------------------------------------------------------
  async function api(path,opts){
    opts=opts||{};const headers=Object.assign({'Content-Type':'application/json','X-XHarness-Client':'1'},opts.headers||{});
    if(token)headers['Authorization']='Bearer '+token;
    const r=await fetch(path,{method:opts.method||'GET',headers,body:opts.body?JSON.stringify(opts.body):undefined});
    if(r.status===401){
      // Every credential request is the gate, shown once; a native box per
      // failing request used to stack two on page load.
      let d={};try{d=await r.json()}catch(e){}
      token=null;saveToken();   // whatever was sent is missing or no longer valid
      showGate(true,d.auth==='users'?'users':'token');
      throw new Error(d.auth==='users'?'請先登入':'需要存取權杖');
    }
    if(!r.ok){let d={};try{d=await r.json()}catch(e){}throw Object.assign(new Error(d.error||('HTTP '+r.status)),{confirm:d.confirm,status:r.status});}
    return r.status===204?null:r.json();
  }

/*shared.js*/
  function parseArgs(raw){
    try{const o=JSON.parse(raw||'{}');return o&&typeof o==='object'?o:{};}
    catch(e){const o={};String(raw||'').replace(/"(path|pattern|command|url|query|name|task)"\s*:\s*"((?:[^"\\]|\\.)*)/g,(_,k,v)=>{o[k]=v.replace(/\\n/g,' ').replace(/\\"/g,'"');});return o;}
  }
  function toolLabel(name,raw){
    const a=parseArgs(raw);let k=KIND[name];
    if(!k){if(name.indexOf('memory')===0)k=['bookmark','記憶'];
      else if(name.indexOf('mcp__')===0){const p=name.split('__');k=['plug','MCP '+(p[1]||'')+'・'+p.slice(2).join('__')];}
      else k=['tool',name];}
    let target=a.path||a.pattern||a.command||a.url||a.query||a.name||a.id||a.message||(a.task?String(a.task):'')||(a.summary?String(a.summary):'')||
      (Array.isArray(a.steps)?a.steps.length+'個步驟':'')||'';
    if(name==='apply_patch')target=(String(a.input||'').match(/^\*\*\* (?:Add|Update|Delete) File: .+$/gm)||[]).map(x=>x.replace(/^.*File: /,'')).join('、');
    if(name==='lsp'&&a.action)target=a.action+' '+(a.path||'')+(a.symbol?' '+a.symbol:'');
    if(inGroup()&&name==='subagent'){k=['users','交給組員'+(a.agent?'「'+a.agent+'」':'')];target=a.task?String(a.task):'';}
    if(inGroup()&&name==='subagent_batch')k=['users','同時交給'+(Array.isArray(a.tasks)?a.tasks.length+'位':'')+'組員'];
    target=String(target).replace(/\s+/g,' ');if(target.length>90)target=target.slice(0,90)+'…';
    return {icon:k[0],verb:k[1],target};
  }

  // ---- the conversation thread --------------------------------------------------
  function showLanding(on){document.body.classList.toggle('landing',on);if(on){renderLanding();if(!conv&&meta)setAccess(pendingAccess||meta.approval);}showTitle();}
  function showTitle(){const t=convTitle||convPreview;$('#conv-title').textContent=t?(t.length>60?t.slice(0,60)+'…':t):'新交談';
    $('#btn-share').hidden=$('#btn-export').hidden=$('#btn-del').hidden=!convSession||document.body.classList.contains('landing');}
  function setTitle(text){convPreview=text||'';showTitle();}
  const STATE_TEXT={running:'執行中',waiting:'等你回應',idle:'已完成',error:'出錯了'};
  function setState(state){
    convState=state;running=(state==='running'||state==='waiting');
    const pill=$('#conv-state');pill.hidden=!conv||document.body.classList.contains('landing');
    pill.className='pill '+state;pill.textContent='';const d=h('span','dot '+(state==='error'?'':state));pill.append(d,document.createTextNode(STATE_TEXT[state]||state));
    const b=$('#btn-send');b.classList.toggle('stop',running);b.textContent='';b.appendChild(icon(running?'stop':'send'));
    b.title=running?'停止這個任務':'送出';b.setAttribute('aria-label',b.title);
  }
  function setUsage(u){if(!u)return;$('#conv-use').textContent=fmtNum(u.total_tokens)+' tokens・'+(u.tool_calls||0)+'個步驟';}
  function addUser(text,images,reminder){const w=h('div','m-user');const col=h('div');
    if(reminder)col.appendChild(h('div','att','提醒時間到，自動送出'));
    const b=h('div','bubble');let rest=text,q;
    while((q=rest.match(/^((?:>[^\n]*(?:\n|$))+)\n*/))){b.appendChild(h('blockquote',null,q[1].trimEnd().split('\n').map(l=>l.replace(/^> ?/,'')).join('\n')));rest=rest.slice(q[0].length);}
    b.appendChild(document.createTextNode(rest));col.appendChild(b);
    if(images)col.appendChild(h('div','att','附上'+images+'張圖片'));w.appendChild(col);transcript.appendChild(w);toBottom(true);}
  function addNote(text,ic){const n=h('div','m-note');if(ic)n.appendChild(icon(ic));n.appendChild(document.createTextNode(text));transcript.appendChild(n);toBottom();}
  function addError(text){transcript.appendChild(h('div','m-error',text));toBottom(true);}
  function finishAssistant(){if(assistantEl){const c=assistantEl.querySelector('.cursor');if(c)c.remove();}assistantEl=null;assistantText='';}
  function renderAssistant(final){
    assistantEl.textContent='';assistantEl.appendChild(md(assistantText));
    if(!final){const c=h('span','cursor');(assistantEl.lastElementChild||assistantEl).appendChild(c);}
  }

  // Under each reply: copy it, and rate it. A rating is a record for people;
  // it never goes back to the model.
  function replyBar(el,turn,text,spent){
    if(!el||!turn||el.nextElementSibling&&el.nextElementSibling.classList.contains('replybar'))return;
    linkFiles(el);
    const bar=h('div','replybar');bar.dataset.turn=turn;
    const btn=(ic,title)=>{const b=h('button','rb');b.type='button';b.title=title;b.setAttribute('aria-label',title);b.appendChild(icon(ic));return b;};
    const cp=btn('copy','複製這則回覆'),up=btn('up','這則回覆有幫助'),dn=btn('down','這則回覆沒幫助'),nt=btn('note','寫一句備註');
    const msg=h('span','rmsg');
    let rating=null;
    const send=async(r,note)=>{
      try{await api('/api/conversations/'+conv+'/feedback',{method:'POST',body:{turn,rating:r,note:note||''}});
        rating=r;up.classList.toggle('on',r==='up');dn.classList.toggle('on',r==='down');bar.classList.toggle('rated',!!r);
        msg.textContent=note?'已記下備註':(r?'謝謝回饋':'');}
      catch(e){toast('送出失敗：'+e.message,true);}
    };
    cp.onclick=async()=>{toast(await copyText(text||el.textContent)?'已複製':'複製失敗，請手動選取',false);};
    up.onclick=()=>send(rating==='up'?null:'up');
    dn.onclick=()=>{send(rating==='down'?null:'down');if(rating!=='down')openNote();};
    function openNote(){
      if(bar.querySelector('.rnote'))return;
      const box=h('div','rnote'),f=h('input');f.placeholder='哪裡不好？（選填，Enter送出）';f.setAttribute('aria-label','評價備註');
      imeSafeEnter(f,()=>{send(rating||'down',f.value.trim());box.remove();});box.appendChild(f);bar.insertBefore(box,msg);f.focus();
    }
    nt.onclick=openNote;
    const br=btn('branch','從這裡分支：到這則為止的內容帶到新的交談'),sd=btn('aside','在側欄問，不打斷這段交談');
    br.onclick=()=>branchFrom(turn);sd.onclick=()=>newSide('');
    bar.append(cp,up,dn,nt,br,sd);
    if(voice.speak){const say=btn('speak','唸給我聽');say.onclick=()=>readAloud(el,say);bar.appendChild(say);}
    if(fgOfChat()){const back=h('button','btn sm','把意見帶回程式審閱');back.type='button';back.onclick=()=>fgBring(text||el.textContent);bar.appendChild(back);}
    bar.appendChild(msg);el.after(bar);
    if(spent){const s=h('button','spent',spentText(spent));s.type='button';s.title='在時間線看每一步';s.onclick=()=>{timeOpen.set(turn,true);timeSig='';openReview('time');};bar.appendChild(s);}
    const known=knownRatings[String(turn)];if(known){rating=known;(known==='up'?up:dn).classList.add('on');bar.classList.add('rated');}
  }
  function cmdNote(line,text,ok){const b=h('div','m-cmd'+(ok===false?' bad':''));b.append(h('div','cl',line),h('div','ct',text));transcript.appendChild(b);toBottom(true);}
  function compactedNote(ev){
    const n=h('div','m-note');n.appendChild(icon('layers'));
    n.appendChild(document.createTextNode(ev.reason==='history'?'這段對話較早的部分已整理成摘要。':
      '已把較早的'+ev.replaced+'則訊息整理成摘要'+(ev.reason==='auto'||ev.reason==='overflow'?'（對話接近模型上限，自動整理）':'')+'。'));
    const more=h('button','linkbtn','看摘要');const box=h('div','summary-box');box.hidden=true;box.appendChild(md(ev.summary||''));
    more.onclick=()=>{box.hidden=!box.hidden;more.textContent=box.hidden?'看摘要':'收起';};
    n.appendChild(more);transcript.append(n,box);toBottom();
  }

  function setPlan(on){planOn=!!on;document.body.classList.toggle('plan-on',planOn);paintCtx();
    if(planOn)input.placeholder='計畫模式：說要做什麼，模型會先提計畫給你核准';else setChatHead(currentChat);}
  async function planCommand(on){
    if(!conv)await newConversation();
    try{const r=await api('/api/conversations/'+conv+'/commands',{method:'POST',body:{line:'/plan '+(on?'on':'off')}});setPlan(r.data&&r.data.plan_mode);toast(r.text);}
    catch(e){toast('切換失敗：'+e.message,true);}
  }
  function togglePlan(){if(running){toast('任務進行中，等它結束再切換計畫模式。');return;}planCommand(!planOn);}
  const GOAL_WORDS={started:'開始',round:'進行中',done:'完成',blocked:'卡住了',incomplete:'輪數用完，尚未完成',stopped:'已停止',failed:'出錯了'};
  function goalEvent(ev){
    const bar=$('#goalbar');bar.hidden=false;bar.className='goalbar '+(ev.state==='round'||ev.state==='started'?'':ev.state);bar.textContent='';
    bar.append(icon('layers'),h('span','gt','目標：'+ev.objective),h('span','gr',fill('第%s/',ev.round)+ev.max_rounds+'輪・'+(GOAL_WORDS[ev.state]||ev.state)));
    if(ev.state==='round'&&ev.round>1)addNote(fill('目標模式：第%s輪，目標還沒完成，繼續做。',ev.round),'layers');
    if(['done','blocked','incomplete','stopped','failed'].includes(ev.state)){
      const n=h('div','m-cmd'+(ev.state==='done'?'':' bad'));n.append(h('div','cl','目標'+(GOAL_WORDS[ev.state]||ev.state)),h('div','ct',ev.summary||'（模型沒有回報摘要）'));transcript.appendChild(n);toBottom();}
  }
  const JOB_WORDS={running:'執行中',done:'完成',failed:'失敗',stopped:'已停止',timeout:'逾時被停止'};
  function jobEvent(ev){
    const before=jobs[ev.id];jobs[ev.id]=ev;renderJobs();
    if(before&&before.state==='running'&&ev.state!=='running')toast('背景工作'+ev.id+' '+(JOB_WORDS[ev.state]||ev.state),ev.state!=='done');
  }
  function renderJobs(){
    const box=$('#rv-jobs');box.textContent='';const list=Object.values(jobs);
    paneCount('jobs',list.filter(j=>j.state==='running').length+reminders.length);
    if(reminders.length){box.appendChild(h('div','sub','提醒（'+reminders.length+'）'));
      reminders.forEach(r=>{const c=h('div','job'),hd=h('div','job-h');hd.append(h('span','pill pending',r.due_local),h('span','c',r.message));
        const x=h('button','linkbtn','取消');x.onclick=async()=>{try{await api('/api/conversations/'+conv+'/reminders',{method:'POST',body:{cancel:r.id}});}catch(e){toast(e.message,true);}};hd.appendChild(x);
        c.append(hd,h('div','m',r.id+(r.every_minutes?'・每'+r.every_minutes+fill('分鐘，還剩%s次',r.remaining):'')));box.appendChild(c);});
      if(list.length)box.appendChild(h('div','sub','背景工作'));}
    if(!list.length&&reminders.length)return;
    if(!list.length){const e=h('div','empty');e.append(h('b',null,'沒有背景工作'),document.createTextNode('模型遇到建置、測試、下載這類長指令時，會用job_start丟到背景執行，這裡可以看進度和停止。'));box.appendChild(e);return;}
    list.slice().reverse().forEach(j=>{const c=h('div','job'),hd=h('div','job-h');hd.append(h('span','pill '+j.state,JOB_WORDS[j.state]||j.state),h('span','c',j.command));
      if(j.state==='running'){const st=h('button','linkbtn','停止');st.onclick=async()=>{try{await api('/api/conversations/'+conv+'/jobs',{method:'POST',body:{stop:j.id}});}catch(e){toast(e.message,true);}};hd.appendChild(st);}
      c.append(hd,h('div','m',j.id+'・'+j.runtime+'秒'+(j.exit_code!=null?'・結束碼'+j.exit_code:'')+'・記錄'+j.log));box.appendChild(c);});
  }

  const AGENT_WORDS={running:'進行中',done:'完成',failed:'失敗',stopped:'已停止'};
  const AGENT_PILL={running:'running',done:'idle',failed:'error',stopped:'skipped'};
  const AGENT_KIND={subagent:'子代理',workflow:'工作流程步驟',discussion:'討論參與者'};
  async function agentAction(body){
    try{await api('/api/conversations/'+conv+'/agents',{method:'POST',body});}catch(e){toast(e.message,true);}}
  async function loadRoles(){try{roles=await api('/api/agents/roles');}catch(e){roles=[];}if(rvTab==='agents')renderAgents();}
  let board=null;
  async function loadBoard(){try{board=await api('/api/board');}catch(e){board={enabled:false};}if(rvTab==='agents')renderAgents();}
  const BOARD_WORDS={open:'待認領',claimed:'進行中',done:'完成','given-up':'放棄'},BOARD_PILL={open:'',claimed:'running',done:'idle','given-up':'error'};
  function renderBoard(box){
    if(board===null){loadBoard();return;}
    if(!board.enabled)return;
    const tasks=board.tasks||[],notes=board.notes||[];
    box.appendChild(h('div','sub','任務板（'+tasks.length+'項）'));
    if(!tasks.length)box.appendChild(h('div','m','還沒有任務。代理用board_add貼上任務、board_claim認領。'));
    tasks.slice(0,40).forEach(t=>{const c=h('div','job'),hd=h('div','job-h');
      hd.append(h('span','pill '+(BOARD_PILL[t.state]||''),BOARD_WORDS[t.state]||t.state),h('span','c','#'+t.id+' '+t.title));
      const m=[];if(t.state==='claimed')m.push(t.claimed_by+fill('・剩%s分',t.minutes_left));if(t.attempts>1)m.push(fill('第%s次嘗試',t.attempts));
      if(t.result)m.push(t.result);c.append(hd);if(m.length)c.appendChild(h('div','m',m.join('・')));box.appendChild(c);});
    if(notes.length){box.appendChild(h('div','sub','發現與驗證（最近'+notes.length+'筆）'));
      notes.forEach(n=>{const c=h('div','job'),hd=h('div','job-h');
        const sys=n.verified==='system',pass=sys&&n.exit===0;
        hd.append(h('span','pill '+(sys?(pass?'idle':'error'):''),sys?('系統驗證'+(pass?'通過':'未過')):'代理自述'),h('span','c',n.text));
        c.append(hd,h('div','m',[n.kind==='failure'?'失敗':n.kind==='success'?'成功':'發現',n.author,n.task_id?'任務 #'+n.task_id:'',
          sys?'指令'+n.command+'・結束碼'+n.exit:'沒有執行任何檢查',n.version?'版本'+n.version:''].filter(Boolean).join('・')));box.appendChild(c);});}
  }
  function renderAgents(){
    const run=agents.filter(a=>a.status==='running');paneCount('agents',run.length);
    if(rvTab!=='agents')return;
    const box=$('#rv-agents');box.textContent='';
    if(agents.length){
      const sub=h('div','sub','這段對話的代理（'+agents.length+'）');box.appendChild(sub);
      if(run.length>1){const all=h('button','linkbtn','全部停止');all.style.marginLeft='8px';all.onclick=()=>agentAction({all:true});sub.appendChild(all);}
      agents.slice().reverse().forEach(a=>{const c=h('div','job'),hd=h('div','job-h');
        hd.append(h('span','pill '+(AGENT_PILL[a.status]||''),AGENT_WORDS[a.status]||a.status),h('span','c',a.name+(a.role?'・'+a.role:'')));
        if(a.status==='running'){const st=h('button','linkbtn','停止');st.onclick=()=>agentAction({stop:a.id});hd.appendChild(st);}
        c.append(hd,h('div','m',(AGENT_KIND[a.kind]||a.kind)+(a.room?'・討論'+a.room:'')+'・'+(a.tokens||0).toLocaleString()+' token・'
          +a.calls+'次呼叫・'+a.seconds+'秒'+(a.model?'・'+a.model:'')+(a.status==='running'&&a.activity?'・正在'+a.activity:'')));
        if(a.task)c.appendChild(h('div','m',a.task));box.appendChild(c);});
    }
    renderBoard(box);
    box.appendChild(h('div','sub','代理角色'));
    if(roles===null){box.appendChild(h('div','m','讀取中…'));loadRoles();return;}
    if(!roles.length){const e=h('div','empty');e.append(h('b',null,'還沒有代理角色'),document.createTextNode(
      '在工作目錄的 .xharness/agents/ 放一個「名稱.md」：開頭寫name、description，可加tools（限用的工具）、model（設定檔裡的模型名稱）、max_turns、max_tokens，下面寫這個代理的工作說明。Claude Code的 .claude/agents/ 也讀得到。'));
      box.appendChild(e);return;}
    roles.forEach(r=>{const c=h('div','job'),hd=h('div','job-h');hd.append(h('span','pill',r.source),h('span','c',r.name));
      const lim=[r.tools?'工具：'+r.tools.join('、'):'工具：同呼叫者',r.model?'模型：'+r.model:'模型：同呼叫者'];
      if(r.max_turns)lim.push('最多'+r.max_turns+'輪');if(r.max_tokens)lim.push('上限'+r.max_tokens.toLocaleString()+' token');
      c.append(hd,h('div','m',r.description||'（沒有說明）'),h('div','m',lim.join('・')));box.appendChild(c);});
  }
  const DISC_MODE={roundtable:'圓桌討論',debate:'辯論',review:'審查',free:'自由討論',teams:'組對組'};
  const DISC_END={rounds:'輪數用完',converged:'整輪都沒有新意見',approved:'審查者全數通過',moderator:'主持人判斷已有結論',budget:'token額度用完',stopped:'被停止',
    host:'討論廳結束','host-lost':'連不上討論廳','no-hall':'這裡不能開討論廳','not-enough':'加入的組別不足兩組'};
  function discussionEvent(ev){
    if(ev.state==='start'){
      finishAssistant();closeSteps();
      const box=h('div','disc'),hd=h('div','disc-h'),ic=h('span','ic'),tt=h('div','tt');ic.appendChild(icon('users'));
      const teams=ev.teams||[],lineup=teams.length?teams.map(t=>t.name+'（'+t.members.join('、')+'）').join(' 對 '):(ev.participants||[]).join('、');
      tt.append(h('b',null,(ev.hall?'加入討論廳（'+ev.hall+'）':(DISC_MODE[ev.mode]||ev.mode))+'：'+ev.topic),h('span','m',lineup));
      const st=h('button','linkbtn','停止討論');st.onclick=()=>agentAction({room:ev.room});
      hd.append(ic,tt,st);const body=h('div','disc-body');box.append(hd,body);transcript.appendChild(box);
      discs[ev.room]={box,body,stop:st,names:ev.participants||[],teams:teams.map(t=>t.name)};toBottom();return;}
    const d=discs[ev.room];if(!d)return;
    if(ev.state==='invite'){
      // The invite is a credential: shown here to copy, never written to the record.
      const card=h('div','disc-invite'),row=h('div','row'),code=h('code',null,ev.invite),cp=h('button','linkbtn','複製邀請碼');
      cp.onclick=async()=>{await copyText(ev.invite);toast('已複製邀請碼');};row.append(code,cp);
      card.append(h('div','cl','等其他對話加入'),h('div','m','把邀請碼貼到另一個對話（這台或別台機器的xHarness都可以），說「加入討論廳，我們是 '
        +(ev.open||[])[0]+'：成員…」。加入的組用它自己的成員、資料與模型；只有代表的公開發言會傳過來。'),row,h('div','m wait','還在等：'+(ev.open||[]).join('、')));
      d.box.insertBefore(card,d.body);d.invite=card;toBottom();return;}
    if(ev.state==='joined'){if(!d.invite)return;
      const joined=(ev.teams||[]).map(t=>t.name+(t.node?'（'+t.node+'）':'')).join('、');
      d.invite.querySelector('.wait').textContent=(joined?'已加入：'+joined:'')+((ev.open||[]).length?(joined?'；':'')+'還在等：'+ev.open.join('、'):'');
      if(ev.started){const r=d.invite.querySelector('.row');if(r)r.remove();const how=d.invite.querySelector('.m:not(.wait)');if(how)how.remove();
        d.invite.querySelector('.cl').textContent='討論廳已開始，邀請碼已失效';}
      return;}
    if(ev.state==='turn'){
      d.tok=(d.tok||0)+(ev.tokens||0);d.turns=(d.turns||0)+1;
      $('#conv-use').textContent=fmtNum(d.tok)+' tokens・'+d.turns+'次發言';
      // Teams mode: one colour per team, so who argues for whom is visible at a glance.
      const idx=Math.max(0,ev.team?d.teams.indexOf(ev.team):d.names.indexOf(ev.speaker)),row=h('div','dturn'+(ev.scope==='caucus'?' caucus':'')),av=h('span','av',String(ev.speaker||'?').slice(0,1));
      av.style.setProperty('--c','var(--sp-'+(idx%6+1)+')');
      const mate=!ev.team&&mateData&&mateData.items.find(m=>m.name===ev.speaker);
      if(mate){av.textContent='';av.classList.add('face');av.appendChild(avatar(mate.avatar,30));}
      const b=h('div','db'),nm=h('div','dn');nm.appendChild(h('b',null,ev.speaker));
      if(ev.team)nm.appendChild(h('span','tag',ev.team+(ev.scope==='caucus'?'・組內（其他組看不到）':'・代表發言')+(ev.remote?'（來自'+ev.remote+'，數字由對方查核）':'')));
      else if(ev.stance||ev.role)nm.appendChild(h('span','tag',ev.stance||ev.role));
      if(ev.unverified&&ev.unverified.length){const w=h('span','tag warn','未查證：'+ev.unverified.join('、'));
        w.title='這些數字在查到的資料裡找不到原文，可能是推算或捏造';nm.appendChild(w);}
      if(ev.uncited&&ev.uncited.length){const w=h('span','tag warn','未查證出處：'+ev.uncited.join('、'));
        w.title='引用的來源不是讀過的檔案、工具結果或提供的背景';nm.appendChild(w);}
      nm.appendChild(h('span','m',fill('第%s輪',ev.round)+(ev.tools&&ev.tools.length?'・查了'+ev.tools.join('、'):'・沒有查資料')
        +(ev.rechecked?'・被要求先查證':'')));
      const tx=h('div','dt m-ai');tx.appendChild(md(ev.text||''));b.append(nm,tx);row.append(av,b);d.body.appendChild(row);
      d.body.scrollTop=d.body.scrollHeight;toBottom();return;}
    if(ev.state==='end'){
      d.stop.remove();const e=h('div','disc-end');
      e.appendChild(h('div','cl','結論・'+(DISC_END[ev.reason]||ev.reason)+'・'+ev.turns+'次發言・'+(ev.tokens||0).toLocaleString()+' token'));
      const s=h('div','dt m-ai');s.appendChild(md(ev.summary||''));e.appendChild(s);d.box.appendChild(e);toBottom();}
  }

  function stepsHead(box){
    const own='.steps-body>.step>.step-row',all=box.querySelectorAll(own),busy=box.querySelectorAll(own+' .spin').length,bad=box.querySelectorAll(own+' .badmark').length;
    const t=box.querySelector('.steps-head .tx');
    t.textContent=all.length+'個步驟'+(busy?'・進行中':'')+(bad?'・'+bad+'個沒成功':'');
  }
  function ensureSteps(){
    if(stepsBox&&transcript.lastElementChild===stepsBox)return stepsBox;
    const box=h('div','steps'),head=h('button','steps-head');head.type='button';
    head.append(icon('chev'),h('span','tx',''));head.firstChild.classList.add('chev');
    head.onclick=()=>box.classList.toggle('closed');
    box.append(head,h('div','steps-body'));transcript.appendChild(box);stepsBox=box;return box;
  }
  function settleSpinners(){transcript.querySelectorAll('.step .spin').forEach(sp=>{const m=h('span','badmark');m.appendChild(icon('x'));m.title='沒有完成';sp.replaceWith(m);});
    transcript.querySelectorAll('.steps').forEach(stepsHead);}
  function closeSteps(){if(stepsBox&&!stepsBox.querySelector('.spin')&&!stepsBox.querySelector('.badmark'))stepsBox.classList.add('closed');stepsBox=null;}
  function toolStart(ev){
    finishAssistant();
    const outer=ev.parent!=null?rows[ev.parent]:null,box=outer?outer.closest('.steps'):ensureSteps(),step=callRow(ev);
    let home=box.querySelector('.steps-body');
    if(outer){home=outer.querySelector('.substeps');if(!home){home=h('div','substeps');outer.appendChild(home);}}
    home.appendChild(step);
    rows[ev.call||('n'+Object.keys(rows).length)]=step;stepsHead(box);toBottom();
  }
  function callRow(ev){
    const lab=toolLabel(ev.name,ev.args),step=h('div','step'),row=h('div','step-row'),ic=h('span','ic');ic.appendChild(icon(lab.icon));
    const lb=h('span','lb',lab.verb);if(lab.target){lb.appendChild(h('code',null,lab.target));}
    const st=h('span','spin');
    row.append(ic,lb,h('span','delta'),h('span','tm'),st);
    const det=h('div','step-detail');det.appendChild(h('div','cap','參數'));det.appendChild(h('pre','pre',ev.args||'(無)'));
    row.onclick=()=>step.classList.toggle('open');
    step.append(row,det);
    step._t0=Date.now();step._label=lab.verb+(lab.target?' '+lab.target:'');return step;
  }
  function settleStep(step,ev){
    const sp=step.querySelector('.spin');if(sp){const m=h('span',ev.ok?'okmark':'badmark');m.appendChild(icon(ev.ok?'check':'x'));sp.replaceWith(m);}
    const secs=ev.replay?ev.seconds||0:(Date.now()-(step._t0||Date.now()))/1000;step.querySelector('.tm').textContent=secs>=0.1?secs.toFixed(1)+'秒':'';
    const det=step.querySelector('.step-detail');det.appendChild(h('div','cap',ev.ok?'結果':'錯誤'));det.appendChild(h('pre','pre',ev.output||'(沒有輸出)'));
  }
  function toolEnd(ev){
    let step=ev.call!=null?rows[ev.call]:null;
    if(!step){const all=[...transcript.querySelectorAll('.step')].reverse();step=all.find(s=>s.querySelector('.spin'));}
    if(!step)return;
    settleStep(step,ev);
    const mine=changes.filter(c=>c.call===ev.call);
    if(mine.length){const st=ev.ok?'applied':(/denied/.test(ev.output||'')?'denied':'skipped');mine.forEach(c=>{c.status=st;});renderChanges();}
    stepsHead(step.closest('.steps'));
  }
  // ---- each agent at work: a card in the thread, and one line above the message box ----------
  const MC_PILL={running:['running','處理中'],done:['idle','完成'],failed:['error','沒有完成']};
  let cards={},leadNow=null;
  const mmss=s=>{s=Math.max(0,Math.floor(s));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0');};
  const since=at=>Date.now()/1000-at;
  function cardState(c,state){c.state=state;const [cls,text]=MC_PILL[state];c.pill.className='pill '+cls;c.pill.textContent=text;}
  function cardDoing(c,text){c.doing=text;c.doingAt=Date.now()/1000;setText(c.now,text);}
  function memberStart(ev){
    finishAssistant();closeSteps();
    const el=h('div','mcard'),head=h('button','mc-head'),who=h('span','mc-who'),name=ev.role||ev.name,c={el,name,at:ev.at||Date.now()/1000,steps:0,rows:{},say:null,text:'',replay:!!ev.replay};
    head.type='button';c.now=h('span','mc-now');c.tm=h('span','mc-tm');c.pill=h('span','pill');c.body=h('div','mc-body');
    who.append(h('b',null,name),c.now);head.append(avatar(mateOf(name).avatar,34),who,c.tm,c.pill);
    head.onclick=()=>el.classList.toggle('closed');el.append(head,c.body);
    if(ev.task)c.body.appendChild(h('div','mc-task','交辦：'+ev.task));
    cards[ev.name]=c;cardState(c,'running');cardDoing(c,'正在想怎麼做');transcript.appendChild(el);toBottom();
  }
  function memberStep(ev){
    const c=cards[ev.name];if(!c)return;
    const stick=c.body.scrollHeight-c.body.scrollTop-c.body.clientHeight<40;
    if(ev.step==='say'){
      if(!c.say){c.say=h('div','mc-say');c.text='';c.body.appendChild(c.say);}
      c.text+=ev.text;c.say.textContent='';c.say.appendChild(md(c.text));if(c.doing!=='正在寫')cardDoing(c,'正在寫');
    }else if(ev.step==='tool_start'){
      c.say=null;c.steps++;const row=callRow({name:ev.tool,args:ev.args});c.rows[ev.call]=row;c.body.appendChild(row);cardDoing(c,row._label);
    }else{const row=c.rows[ev.call];if(row)settleStep(row,ev);cardDoing(c,'正在想下一步');}
    if(stick)c.body.scrollTop=c.body.scrollHeight;
    if(!c.replay)toBottom();
  }
  function memberEnd(ev){
    const c=cards[ev.name];if(!c)return;
    cardState(c,ev.ok?'done':'failed');
    c.el.querySelectorAll('.spin').forEach(s=>s.remove());
    setText(c.now,(ev.ok?'交回成果':'沒有做完')+'・'+c.steps+'個步驟');setText(c.tm,fmtSecs(ev.replay?ev.seconds:(ev.at||Date.now()/1000)-c.at));
    if(ev.answer&&ev.answer.trim()!==c.text.trim()){const r=h('div','mc-result');r.appendChild(md(ev.answer));linkFiles(r);c.body.appendChild(r);}
    c.el.classList.add('closed');
  }
  function leadDoing(text,at){if(!leadNow||leadNow.text!==text)leadNow={text,at:at||Date.now()/1000};}
  function leadEvent(ev){
    const t=ev.type;if(ev.replay)return;
    if(t==='user'||t==='resumed')leadDoing('正在想怎麼做',ev.at);
    else if(t==='delta')leadDoing('正在寫回答',ev.at);
    else if(t==='tool_start')leadDoing(toolLabel(ev.name,ev.args).verb,ev.at);
    else if(t==='tool_end')leadDoing('正在想下一步',ev.at);
    else if(t==='done'||t==='error')leadNow=null;
    else if(t!=='subagent_start'&&t!=='subagent_end'&&t!=='approval_request'&&t!=='question'&&t!=='approval_resolved'&&t!=='question_resolved')return;
    paintNow();
  }
  // Changed in place once a second: only the words and the seconds move.
  function paintNow(){
    const bar=$('#nowbar'),busy=Object.values(cards).filter(c=>c.state==='running'&&!c.replay),list=[];
    if(running&&leadNow){const who=currentChat&&(currentChat.lead||currentChat.colleague)||'助理';
      list.push({who,text:convState==='waiting'?'等你回應':busy.length?'等組員交回成果':leadNow.text,at:leadNow.at});}
    if(running)busy.forEach(c=>{list.push({who:c.name,text:c.doing,at:c.doingAt});setText(c.tm,mmss(since(c.at)));});
    while(bar.children.length>list.length)bar.lastChild.remove();
    list.forEach((x,i)=>{let n=bar.children[i];if(!n){n=h('span');n.append(h('span','spin'),h('b'),h('span','do'),h('span','t'));bar.appendChild(n);}
      setText(n.children[1],x.who);setText(n.children[2],x.text);setText(n.children[3],mmss(since(x.at)));});
    if(bar.hidden!==!list.length){bar.hidden=!list.length;toBottom();}
  }
  setInterval(paintNow,1000);
  function onChange(ev){
    const ch=Object.assign({status:'pending'},ev);changes.push(ch);
    const step=rows[ev.call];
    if(step){const d=step.querySelector('.delta'),all=changes.filter(c=>c.call===ev.call),sum=k=>all.reduce((n,c)=>n+c[k],0);
      d.textContent='';d.append(h('span','a','+'+sum('added')),h('span','d','−'+sum('removed')));
      step.querySelector('.step-detail').append(h('div','cap',(ev.deleted?'刪除 ':ev.created?'新增 ':'變更 ')+ev.path),diffView(ch,160));}
    renderChanges();
  }
  // What the automatic review decided, on the step it judged; the reason sits in the step's details.
  const REVIEW_TEXT={allow:'已審查',refuse:'審查擋下',ask:'審查請你決定'},RISK_TEXT={none:'沒有風險',low:'低風險',medium:'中風險',high:'高風險'};
  function onReview(ev){
    const step=ev.call!=null?rows[ev.call]:null,label=REVIEW_TEXT[ev.outcome]||ev.outcome;
    if(!step){addNote(label+'：'+(ev.reason||''),'shield');return;}
    let tag=step.querySelector('.rv');if(!tag){tag=h('span','rv');step.querySelector('.tm').before(tag);}
    tag.className='rv '+ev.outcome;tag.textContent=label;tag.title=ev.reason||'';
    step.querySelector('.step-detail').append(h('div','cap','自動審查'),h('div','rvwhy',[RISK_TEXT[ev.risk],ev.reason].filter(Boolean).join('：')));
  }
  function diffView(ch,limit){
    const box=h('div','diff');
    if(ch.note){box.appendChild(h('div','more',ch.note));return box;}
    const lines=ch.diff||[];
    if(!lines.length){box.appendChild(h('div','more',ch.created?'新檔案（空的）':'內容沒有改變'));return box;}
    lines.slice(0,limit||lines.length).forEach(l=>{const c=l[0]==='+'?'a':l[0]==='-'?'d':l[0]==='@'?'h':'';box.appendChild(h('div',c,l||' '));});
    if((limit&&lines.length>limit)||ch.truncated)box.appendChild(h('div','more','還有更多行，完整差異在右側欄的「變更」'));
    return box;
  }

  function approvalCard(ev){
    finishAssistant();
    // A child's request ("[阿哲] python_run: …") is not the parent's step: name who asks, then its own words.
    const summary=String(ev.summary||''),child=/^\[([^\]\n]+)\]\s*/.exec(summary);
    const who=child?(inGroup()?'組員':'')+'「'+child[1]+'」':'',body=child?summary.slice(child[0].length):summary;
    const card=h('div','ask'),t=h('div','ask-t');t.append(icon('warn'),h('span',null,who+'需要你的許可'));
    card.append(t,h('div','ask-s',body));card.dataset.aid=ev.id;
    const files=changes.filter(c=>c.call===ev.call),step=rows[ev.call];
    // The settled line uses the step's own words ("修改 通知.md"), not the raw summary with its full path.
    card.dataset.label=child?who+body.split('\n')[0]:step&&step._label?step._label:summary;
    files.forEach(c=>{if(files.length>1)card.appendChild(h('div','cap',(c.deleted?'刪除 ':c.created?'新增 ':'修改 ')+c.path));card.appendChild(diffView(c,files.length>1?15:40));});
    const acts=h('div','acts'),ok=h('button','btn primary','允許'),no=h('button','btn','拒絕');
    acts.append(ok,no);
    if(files.length){const more=h('button','linkbtn','在右側看完整變更');more.onclick=()=>openChange(files[0].path);acts.appendChild(more);}
    const decide=async allow=>{ok.disabled=no.disabled=true;
      try{await api('/api/conversations/'+conv+'/approvals',{method:'POST',body:{id:ev.id,allow}});}
      catch(e){ok.disabled=no.disabled=false;toast('送出失敗：'+e.message,true);}};
    ok.onclick=()=>decide(true);no.onclick=()=>decide(false);
    card.appendChild(acts);transcript.appendChild(card);stepsBox=null;toBottom(true);
  }
  function settleApproval(id,allowed){
    const card=transcript.querySelector('.ask[data-aid="'+id+'"]');if(!card)return;
    card.classList.add('done');const t=card.querySelector('.ask-t');t.textContent='';
    t.append(icon(allowed?'check':'x'),h('span',null,(allowed?'已允許：':'已拒絕：')+(card.dataset.label||'').slice(0,80)));
    card.querySelector('.ask-s').hidden=true;
  }

  // --- questions from the ask_user tool ------------------------------------
  // A tinted card in the thread, answered by a click or in the person's own
  // words. Everything the model wrote is set with textContent, never as HTML.
  function imeSafeEnter(input,onEnter){
    let composing=false;
    input.addEventListener('compositionstart',()=>{composing=true;});
    input.addEventListener('compositionend',()=>{composing=false;});
    input.addEventListener('keydown',e=>{
      if(e.key!=='Enter')return;
      if(composing||e.isComposing||e.keyCode===229)return;   // the IME is confirming a candidate
      e.preventDefault();onEnter();
    });
  }
  function renderQuestion(ev){
    finishAssistant();
    const card=h('div','ask question'),t=h('div','ask-t');t.append(icon('help'),h('span','who',ev.who?'組員「'+ev.who+'」需要你判斷'+(ev.about?'：'+ev.about:''):'需要你的回答'));
    card.append(t,h('div','ask-q',ev.question));card.dataset.qid=ev.id;
    const opts=h('div','qopts'),free=h('div','qfree');
    const field=h('input');field.placeholder='或用自己的話回答…';field.setAttribute('aria-label','自己輸入回答');
    const go=h('button','btn sm','送出'),err=h('div','qerr');
    const controls=()=>[...card.querySelectorAll('button,input')];
    const send=async answer=>{
      answer=(answer||'').trim();if(!answer)return;
      controls().forEach(x=>x.disabled=true);err.textContent='';
      try{await api('/api/conversations/'+conv+'/answers',{method:'POST',body:{id:ev.id,answer}});}
      catch(e){controls().forEach(x=>x.disabled=false);err.textContent='送出失敗：'+e.message;}
    };
    (ev.options||[]).forEach(o=>{
      const b=h('button','qopt');b.dataset.label=o.label;b.appendChild(h('span','ql',o.label));
      if(o.description)b.appendChild(h('span','qd',o.description));
      b.onclick=()=>send(o.label);opts.appendChild(b);
    });
    go.onclick=()=>send(field.value);
    imeSafeEnter(field,()=>send(field.value));
    free.append(field,go);card.append(opts,free,err);transcript.appendChild(card);stepsBox=null;toBottom(true);
  }
  function settleQuestion(id,answer){
    const card=transcript.querySelector('.ask.question[data-qid="'+id+'"]');
    if(!card)return;
    card.querySelectorAll('button,input').forEach(x=>x.disabled=true);
    card.classList.add('done');if(answer)card.classList.add('keep');
    card.querySelector('.who').textContent=answer?'你的回答：'+answer:'未回答（逾時或任務已停止）';
    card.querySelectorAll('.qopt').forEach(b=>b.classList.toggle('chosen',b.dataset.label===answer));
  }

  function handle(ev){
    const t=ev.type;
    if(t==='user'){const b=$('#btn-resume');if(b)b.remove();showLanding(false);closeSteps();turnFrom=changes.length;addUser(ev.text,ev.images,ev.reminder);setState('running');turnWasPlan=planOn;if(!convPreview)setTitle(ev.text);}
    else if(t==='history'){showLanding(false);if(ev.role==='user'){closeSteps();addUser(ev.text);if(!convPreview)setTitle(ev.text);}
      else if(ev.role==='error'){closeSteps();addError(ev.text);}
      else{closeSteps();const a=h('div','m-ai');a.appendChild(md(ev.text));transcript.appendChild(a);replyBar(a,ev.turn,ev.text,ev.spent);}}
    else if(t==='interrupted'){settleSpinners();closeSteps();cutNote(ev);}
    else if(t==='resumed'){const b=$('#btn-resume');if(b)b.remove();addNote('服務重新啟動後，接著做上面的工作。','layers');setState('running');}
    else if(t==='branched')branchedNote(ev);
    else if(t==='folders'||t==='machines')setOpened(t,ev.names);
    else if(t==='compacted')compactedNote(ev);
    else if(t==='plan')setPlan(ev.on);
    else if(t==='goal')goalEvent(ev);
    else if(t==='job')jobEvent(ev);
    else if(t==='attached')addNote('已附加：'+ev.files.join('、'),'file');
    else if(t==='action_plan'){loadPlans();addNote((ev.revised?'修訂後的':'')+'行動計畫草稿已產出（'+ev.steps+'步'+(ev.problems?'，程式核對出'+ev.problems+'個問題要先修正':'，程式核對通過')+'），到「工作」的「行動計畫」確認後發出。','file');}
    else if(t==='reminders'){reminders=ev.items||[];renderJobs();}
    else if(t==='agents'){agents=ev.items||[];renderAgents();}
    else if(t==='route'){
      // The router picks per request: keep the chip honest, and say so when personal data or local files kept the request off the bought-in models.
      setModelShown(null,ev.model);
      const kept=(ev.excluded||[]).some(x=>x.why==='sensitive'||x.why==='files'),key=ev.provider+'|'+kept;
      const where=({local:'本機',private:'私有雲',public:'外部'}[ev.where]||ev.where);
      if(key!==lastRoute){lastRoute=key;addNote(ev.fallback?ev.reason+'（'+where+'）':'這一步選用'+ev.provider+'（'+where+'）：'+ev.reason.replace(/；選 [^；]*$/,''),'shield');}}
    else if(t==='discussion')discussionEvent(ev);
    else if(t==='workflow'){if(ev.state==='start')addNote('工作流程開始：'+ev.steps.length+'個步驟（'+ev.steps.join('、')+'），沒有相依的步驟會同時進行。','users');
      else addNote('工作流程結束：'+(ev.ok?'全部完成':'有步驟沒有完成，請看結果'),ev.ok?'check':'warn');}
    else if(t==='title'){convTitle=ev.title||'';showTitle();refreshTasks();}
    else if(t==='model'){setModelShown(ev.provider,ev.model);if(ev.note)addNote(ev.note,'shield');}   // the command block or a toast already says so
    else if(t==='delta'){
      if(!assistantEl){closeSteps();assistantEl=h('div','m-ai');transcript.appendChild(assistantEl);lastAiEl=assistantEl;}
      assistantText+=ev.text;renderAssistant(false);toBottom();
    }
    else if(t==='tool_start'){toolStart(ev);setUsage(ev.usage);}
    else if(t==='change')onChange(ev);
    else if(t==='turn_changes')changeCard();
    else if(t==='pictures'){if(ev.replay)pictureCard(ev);else foundPics.push(ev);}
    else if(t==='files'){madeFiles=ev.items||[];if(ev.replay)fileCard(madeFiles);}
    else if(t==='tool_end'){toolEnd(ev);if(!ev.replay)timeSoon();}
    else if(t==='review')onReview(ev);
    else if(t==='access')setAccess(ev.mode);
    else if(t==='approval_request'){approvalCard(ev);setState('waiting');}
    else if(t==='approval_resolved'){settleApproval(ev.id,ev.allowed);if(running)setState('running');}
    else if(t==='question'){renderQuestion(ev);setState('waiting');}
    else if(t==='question_resolved'){settleQuestion(ev.id,ev.answer);if(running)setState('running');}
    else if(t==='subagent_start')memberStart(ev);
    else if(t==='subagent_step')memberStep(ev);
    else if(t==='subagent_end')memberEnd(ev);
    else if(t==='stop_requested'){addNote('已要求停止：下一次呼叫模型前會停下，等待中的許可一律拒絕。','stop');}
    else if(t==='done'){
      if(assistantEl)renderAssistant(true);
      const replyText=assistantText||ev.answer||'';
      if(!ev.answer&&!assistantText&&!assistantEl)addNote('（模型沒有回覆文字）');
      else if(lastAiEl&&transcript.lastElementChild===lastAiEl)replyBar(lastAiEl,ev.turn,replyText,ev.spent);
      if(turnWasPlan&&planOn&&replyText){const b=h('button','btn primary approve-plan');b.append(icon('check'),document.createTextNode('核准計畫並執行'));
        b.onclick=async()=>{b.disabled=true;await planCommand(false);input.value='計畫核准，請照計畫執行，完成後說明你檢查了什麼。';send();b.remove();};transcript.appendChild(b);toBottom();}
      finishAssistant();settleSpinners();closeSteps();if(!ev.replay)foundPics.splice(0).forEach(pictureCard);if(madeFiles.length&&!ev.replay)fileCard(madeFiles);changeCard();
      transcript.querySelectorAll('.steps').forEach(b=>{if(!b.querySelector('.badmark'))b.classList.add('closed');});
      setState('idle');setUsage(ev.usage);refreshTasks();timeSoon();if(!ev.replay)filesMoved();
    }
    else if(t==='error'){finishAssistant();settleSpinners();closeSteps();changeCard();addError(ev.message);setState('error');setUsage(ev.usage);refreshTasks();}
    leadEvent(ev);deskEvent(ev);
  }

  async function connect(id,after){
    if(es)es.close();
    let url='/api/conversations/'+id+'/events?after='+(after||0);
    if(token){const t=await api('/api/tickets',{method:'POST'});url+='&ticket='+encodeURIComponent(t.ticket);}
    const source=new EventSource(url);let seen=after||0;es=source;
    source.onmessage=e=>{seen=+e.lastEventId||seen;try{handle(JSON.parse(e.data))}catch(err){console.error(err)}};
    source.onerror=()=>{if(source.readyState===EventSource.CLOSED)setTimeout(()=>reattach(source,id,seen),2000);};
  }
  // The browser retries a dropped stream by itself, until the server refuses it: the ticket is used up,
  // or a restart gave this conversation a new id. Then find the same conversation again.
  async function reattach(source,id,seen){
    if(es!==source||conv!==id)return;
    if(view==='chat'&&!gateOn)try{
      liveConvs=await api('/api/conversations');
      if(es!==source)return;
      if(liveConvs.some(c=>c.id===id)){await connect(id,seen);return;}
      const same=convSession&&liveConvs.find(c=>c.session===convSession);
      if(same){await openConversation(same);return;}
      if(convSession){await newConversation(convSession);return;}
    }catch(e){}
    setTimeout(()=>reattach(source,id,seen),4000);
  }
  function resetThread(){
    cards={};leadNow=null;paintNow();transcript.textContent='';assistantEl=null;assistantText='';stepsBox=null;changes=[];turnFrom=0;changeAt='';lastAiEl=null;convTitle='';knownRatings={};
    jobs={};reminders=[];renderJobs();agents=[];discs={};lastRoute='';renderAgents();$('#goalbar').hidden=true;setPlan(false);
    Object.keys(rows).forEach(k=>delete rows[k]);renderChanges();$('#conv-use').textContent='';clearWork();
    sides=[];sideClear();sideHint();sideTabs();timeSig='';timeOpen.clear();$('#rv-time').textContent='';$('#ask-sel').hidden=true;quotes=[];drawQuotes();webClear();
  }
  async function openConversation(c){
    if(c.side_of){await openById(null,c.side_of);await openSide(c.session);return;}
    conv=c.id;resetThread();seedContinuing(c);convSession=c.session||'';convTitle=c.title||'';knownRatings=c.ratings||{};setTitle(c.preview||'');showLanding(false);setState(c.state||'idle');setUsage(c.usage);
    setModelShown(c.provider,c.model);setAccess(c.access);setPlan(c.plan_mode);(c.jobs||[]).forEach(j=>{jobs[j.id]=j;});reminders=c.reminders||[];renderJobs();agents=c.agents||[];renderAgents();
    hint.textContent='';showView('chat');seedWork(c);setChatHead(c.chat);await connect(conv,0);railSheet(false);renderChats();
  }
  function seedContinuing(c){
    canResume=c.interrupted?c.requests:0;setOpened('folders',c.folders);setOpened('machines',c.machines);
    const row=chatData&&chatData.items.find(it=>it.session===c.session);syncSides(row?row.sides:[]);
    if(rvTab==='time')loadTimeline();
  }
  async function newConversation(resume){
    const body=resume?{resume}:{};const choice=pendingProvider||($('#model-select').value||'');
    if(choice&&choice!==models.default)body.provider=choice;
    if(!resume&&pendingAccess)body.access=pendingAccess;
    if(!resume)for(const k in opened)if(opened[k].on.length)body[k]=opened[k].on;
    const c=await api('/api/conversations',{method:'POST',body});
    if(c.side_of){await openConversation(c);return c;}
    conv=c.id;resetThread();seedContinuing(c);convSession=c.session||'';convTitle=c.title||'';setTitle('');showLanding(false);setState('idle');setModelShown(c.provider,c.model);setAccess(c.access);seedWork(c);setChatHead(c.chat);
    hint.textContent='';showView('chat');
    await connect(conv,0);refreshTasks();input.focus();return c;
  }
  function commandOf(text){
    if(!text.startsWith('/'))return null;
    const name=text.slice(1).split(/\s+/)[0].toLowerCase();
    return commands.find(c=>c.name===name)||null;
  }
  async function runCommand(text){
    const cmd=commandOf(text);closePop();input.value='';autosize();
    if(cmd.name==='new'){await newConversation();return;}
    if(cmd.name==='plan'){const w=text.split(/\s+/)[1];if(running){toast('任務進行中，等它結束再切換計畫模式。');return;}await planCommand(w==='off'?false:w==='on'?true:!planOn);input.value='';autosize();return;}
    if(cmd.name==='stop'){if(running)await stopTask();else toast('沒有進行中的任務');return;}
    if(cmd.name==='export'){await exportConv();return;}
    if(cmd.name==='side'){const q=text.replace(/^\/side\s*/i,'');newSide(q);if(q&&!$('#rv-side').hidden)sideSend();return;}
    if(cmd.name==='branch'){if(!conv){toast('還沒有內容可以分支');return;}await branchFrom(null);return;}
    if(cmd.name==='goal'&&text.trim()!=='/goal'){
      if(running){toast('任務還在進行，等它結束再設目標。');return;}
      if(!conv)await newConversation();
      try{const r=await api('/api/conversations/'+conv+'/commands',{method:'POST',body:{line:text}});
        if(!r.ok||r.action!=='goal'){cmdNote(text,r.text,r.ok);return;}
        await api('/api/conversations/'+conv+'/messages',{method:'POST',body:{text:r.data.objective,goal:{rounds:r.data.rounds}}});
      }catch(e){cmdNote(text,e.message,false);}
      return;}
    if(!conv)await newConversation();
    try{
      const r=await api('/api/conversations/'+conv+'/commands',{method:'POST',body:{line:text}});
      showLanding(false);
      if(!(cmd.name==='compact'&&r.ok&&r.data&&r.data.summary))cmdNote(text,r.text,r.ok);   // the compaction note already shows it
      if(r.data&&r.data.title){convTitle=r.data.title;showTitle();refreshTasks();}
    }catch(e){cmdNote(text,e.message,false);}
  }
  async function send(){
    $('#folderpop').hidden=true;
    const typed0=input.value.trim();
    if(commandOf(typed0)){await runCommand(typed0);return;}
    // A bare /word that is not a command never reaches the model, which would
    // treat it as a request and may invent work it never did.
    if(/^\/[A-Za-z][\w-]*$/.test(typed0)){toast('沒有'+typed0+'這個指令，輸入/看全部',true);return;}
    if(running){toast('這個任務還在進行；要換方向先按停止。');return;}
    const typed=input.value.trim();
    // Attached files are named in the message itself, so the agent knows they
    // exist and where they are without any special protocol.
    const text=quotes.map(q=>quoted(q)+'\n\n').join('')+(typed||(quotes.length?'請進一步說明這段。':pendingImages.length?'請看這張圖片。':queued.length?'請讀完我上傳的檔案，直接告訴我重點和需要注意的地方。':''))+takeQueued();
    if(!text.trim())return;
    if(!conv)await newConversation();
    const images=pendingImages.map(i=>({name:i.name,type:i.type,data:i.data}));
    try{await api('/api/conversations/'+conv+'/messages',{method:'POST',body:images.length?{text,images}:{text}});input.value='';quotes=[];drawQuotes();setTall(false);hint.textContent='';
      pendingImages.forEach(i=>URL.revokeObjectURL(i.url));pendingImages=[];renderQueued();}
    catch(e){addError(e.message);}
  }
  async function exportConv(){
    if(!convSession){toast('還沒有可以匯出的對話');return;}
    try{
      const headers={'X-XHarness-Client':'1'};if(token)headers['Authorization']='Bearer '+token;
      const r=await fetch('/api/sessions/'+encodeURIComponent(convSession)+'/export',{headers});
      if(!r.ok)throw new Error('HTTP '+r.status);
      const url=URL.createObjectURL(await r.blob());const a=document.createElement('a');a.href=url;
      a.download=((convTitle||convPreview||'xharness').replace(/[\\/:*?"<>|\s]+/g,'_').slice(0,40)||'xharness')+'.md';a.click();URL.revokeObjectURL(url);
      toast('已匯出');
    }catch(e){toast('匯出失敗：'+e.message,true);}
  }
  $('#btn-export').onclick=exportConv;
  async function deleteChats(sessions,what){
    if(!await askConfirm('刪除'+what+'？','對話紀錄、側欄對話、提醒、分享連結會一起刪掉，還在跑的背景工作、終端機與網頁也會關掉，不能復原。工作區裡做好的檔案會留著。','刪除'))return false;
    try{const r=await api('/api/chats/delete',{method:'POST',body:{sessions}});toast('已刪除'+r.deleted+'段交談');return true;}
    catch(e){toast(e.message,true);return false;}
  }
  $('#btn-del').onclick=async()=>{
    if(!convSession||running){toast(running?'交談還在進行，先按停止再刪除':'這段交談還沒有紀錄',true);return;}
    if(await deleteChats([convSession],'這段交談'))backToList();
  };
  // ---- models ----
  function setModelShown(provider,model){
    const sel=$('#model-select');if(provider&&[...sel.options].some(o=>o.value===provider)){sel.value=provider;shownProvider=provider;}
    if(model)$('#model-name').textContent=model;
  }
  async function loadModels(){
    try{models=await api('/api/models');}catch(e){return;}
    const sel=$('#model-select');sel.textContent='';
    models.providers.forEach(p=>{const o=document.createElement('option');o.value=p.name;o.textContent=p.name+'・'+p.model+(p.hosting==='self-hosted'?'':'（外部）');sel.appendChild(o);});
    sel.value=models.default;shownProvider=models.default;sel.hidden=!models.switchable||models.providers.length<2;
  }
  // ---- how far a conversation may go without asking --------------------------------------
  const ACCESS_TEXT={prompt:['手動','每個會改東西或跑程式的動作都先問你'],review:['自動','直接做到有答案，不一直問你；只有刪資料、對外傳送這類收不回來的事才停下來'],auto:['自動','直接做到有答案，所有動作都不問你']};
  let accessMode='',pendingAccess='';   // pending: for the next new conversation; the last choice is remembered
  const accessLabel=m=>m==='auto'&&meta.access_modes.includes('review')?'全部放行':(ACCESS_TEXT[m]||[m])[0];
  function setAccess(mode){
    if(!mode)return;
    accessMode=mode;const sel=$('#access-select');
    if(![...sel.options].some(o=>o.value===mode)){const o=h('option',null,accessLabel(mode));o.value=mode;sel.appendChild(o);}
    sel.value=mode;sel.title=(ACCESS_TEXT[mode]||['',''])[1];sel.classList.toggle('auto',mode==='auto');
  }
  function fillAccess(){
    const sel=$('#access-select');sel.textContent='';
    (meta.access_modes||[meta.approval]).forEach(m=>{const o=h('option',null,accessLabel(m));o.value=m;sel.appendChild(o);});
    const last=readLS('xh-access');pendingAccess=(meta.access_modes||[]).includes(last)?last:'';
    sel.disabled=sel.options.length<2;setAccess(pendingAccess||meta.approval);
  }
  $('#access-select').onchange=async e=>{
    const mode=e.target.value,before=accessMode;
    if(accessLabel(mode)==='全部放行'&&!await askConfirm('這段交談全部放行？','之後改檔案、跑指令、對外傳送都不再問你，做錯了不一定能還原。隨時可以改回來，改了馬上生效。','全部放行')){setAccess(before);return;}
    if(conv){try{await api('/api/conversations/'+conv+'/access',{method:'POST',body:{mode}});}
      catch(err){toast('沒有改成功：'+err.message,true);setAccess(before);return;}}
    pendingAccess=mode;writeLS('xh-access',mode);
    setAccess(mode);toast(ACCESS_TEXT[mode][1]);
  };
  let shownProvider='';
  $('#model-select').onchange=async e=>{
    const name=e.target.value,p=models.providers.find(x=>x.name===name);
    if(!conv){pendingProvider=name;if(p)$('#model-name').textContent=p.model;return;}   // used when the task is created
    if(running){toast('任務還在進行，等它結束再換模型。');e.target.value=shownProvider;return;}
    try{const r=await api('/api/conversations/'+conv+'/model',{method:'POST',body:{provider:name}});toast(r.text);}
    catch(err){toast('換模型失敗：'+err.message,true);e.target.value=shownProvider;}
  };
  async function stopTask(){
    if(!conv)return;
    try{await api('/api/conversations/'+conv+'/stop',{method:'POST',body:{}});toast('已要求停止');}catch(e){toast('停止失敗：'+e.message,true);}
  }

  // composer: IME-safe Enter (compositionstart/end flag + isComposing + keyCode 229)
  input.addEventListener('compositionstart',()=>composing=true);
  input.addEventListener('compositionend',()=>{composing=false});
  input.addEventListener('keydown',e=>{
    if(composing||e.isComposing||e.keyCode===229)return;
    if(!$('#cmdpop').hidden){
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();movePop(e.key==='ArrowDown'?1:-1);return;}
      if(e.key==='Escape'){e.preventDefault();closePop();return;}
      if(e.key==='Tab'||(e.key==='Enter'&&!e.shiftKey&&(popMode==='file'||!exactCommand()))){e.preventDefault();pickPop();return;}
    }
    if(e.key!=='Enter'||e.shiftKey)return;
    e.preventDefault();send();
  });
  // A long draft can take most of the screen; what is left above the phone keyboard counts, not the whole window.
  let tall=false;
  function autosize(){
    const wrap=$('.composer-wrap'),seen=window.visualViewport?visualViewport.height:innerHeight;
    input.getAnimations().forEach(x=>x.cancel());   // a running one would be measured instead of the text
    input.style.height='auto';const full=input.scrollHeight,top=tall?Math.max(160,seen-(wrap.offsetHeight-input.offsetHeight)-150):220;
    input.style.height=(tall?top:Math.min(top,full))+'px';input.style.overflowY=full>top?'auto':'hidden';
    const long=tall||full>90;$('#btn-grow').hidden=!long;composer.classList.toggle('long',long);
  }
  function setTall(on){
    const from=input.offsetHeight,b=$('#btn-grow'),changed=tall!==on;tall=on;autosize();
    b.title=on?'收起輸入框':'展開輸入框';b.setAttribute('aria-label',b.title);b.setAttribute('aria-pressed',String(on));
    if(changed&&!matchMedia('(prefers-reduced-motion:reduce)').matches)input.animate([{height:from+'px'},{height:input.offsetHeight+'px'}],{duration:240,easing:'cubic-bezier(.22,.8,.3,1)'});
  }
  $('#btn-grow').onclick=()=>{setTall(!tall);input.focus({preventScroll:true});};
  if(window.visualViewport)visualViewport.addEventListener('resize',()=>{if(tall)autosize();});
  // Passages picked from the conversation, sent above what is typed.
  let quotes=[];
  const quoted=text=>text.split('\n').map(l=>'> '+l).join('\n');
  function drawQuotes(){
    const box=$('#quotes');box.textContent='';
    quotes.forEach((q,i)=>{const d=h('div','qquote');d.append(h('span',null,q),toolBtn('x','不要引用這段',()=>{quotes.splice(i,1);drawQuotes();input.focus();}));box.appendChild(d);});
  }
  input.addEventListener('input',()=>{autosize();updatePop();});
  // ---- slash-command popup ----
  let popIndex=0,popItems=[];
  function exactCommand(){const t=input.value.trim();const c=commandOf(t);return !!c&&(t.length>c.name.length+1||!c.args);}
  function closePop(){$('#cmdpop').hidden=true;popItems=[];popMode='cmd';popIndex=0;}   // reopened menus start at the top
  let popMode='cmd',mentionAt=-1,mentionTimer=null;
  function mentionQuery(){
    const pos=input.selectionStart,before=input.value.slice(0,pos);const m=before.match(/(^|\s)@([^\s@]*)$/);
    if(!m)return null;mentionAt=pos-m[2].length-1;return m[2];
  }
  function showMentions(items){
    const pop=$('#cmdpop');popItems=items;popMode='file';popIndex=Math.min(popIndex,Math.max(0,items.length-1));pop.textContent='';
    if(!items.length){closePop();return;}
    items.forEach((f,i)=>{const it=h('div','ci'+(i===popIndex?' on':''));it.setAttribute('role','option');
      it.append(h('span','cn','@'),h('span','ch',f.path),h('span','ca',humanSize(f.bytes)));
      it.onmousedown=ev=>{ev.preventDefault();popIndex=i;pickPop();};it.onmousemove=()=>{if(popIndex!==i){popIndex=i;markPop();}};pop.appendChild(it);});
    pop.hidden=false;markPop();
  }
  function updatePop(){
    const t=input.value;const pop=$('#cmdpop');
    const q=mentionQuery();
    if(q!==null){clearTimeout(mentionTimer);mentionTimer=setTimeout(async()=>{try{showMentions(await api('/api/workspace/files?q='+encodeURIComponent(q)+(opened.folders.on.length?'&folders='+encodeURIComponent(opened.folders.on.join(',')):'')));}catch(e){closePop();}},150);return;}
    popMode='cmd';
    if(!t.startsWith('/')||/\s/.test(t.trim())||t.indexOf('\n')>=0){closePop();return;}
    const prefix=t.slice(1).toLowerCase();popItems=commands.filter(c=>c.name.indexOf(prefix)===0);
    if(!popItems.length){closePop();return;}
    popIndex=Math.min(popIndex,popItems.length-1);pop.textContent='';
    popItems.forEach((c,i)=>{const it=h('div','ci'+(i===popIndex?' on':''));it.setAttribute('role','option');
      it.append(h('span','cn','/'+c.name),h('span','ca',c.args||''),h('span','ch',c.help));
      it.onmousedown=ev=>{ev.preventDefault();popIndex=i;pickPop();};it.onmousemove=()=>{if(popIndex!==i){popIndex=i;markPop();}};pop.appendChild(it);});
    pop.hidden=false;markPop();
  }
  // Arrow keys move the highlight only. Rebuilding the list on every key reset its scroll
  // to the top, so past the eighth item the highlight sank out of sight.
  function markPop(){
    const pop=$('#cmdpop');[...pop.children].forEach((el,i)=>{el.classList.toggle('on',i===popIndex);el.setAttribute('aria-selected',String(i===popIndex));});
    const cur=pop.children[popIndex];if(!cur)return;
    const pr=pop.getBoundingClientRect(),cr=cur.getBoundingClientRect();   // scroll the list only, never the page
    if(cr.top<pr.top)pop.scrollTop-=pr.top-cr.top+4;else if(cr.bottom>pr.bottom)pop.scrollTop+=cr.bottom-pr.bottom+4;
  }
  function movePop(d){if(!popItems.length)return;popIndex=(popIndex+d+popItems.length)%popItems.length;markPop();}
  function pickPop(){const c=popItems[popIndex];if(!c)return;
    if(popMode==='file'){const pos=input.selectionStart;const v=input.value;const insert='@'+c.path+' ';
      input.value=v.slice(0,mentionAt)+insert+v.slice(pos);const caret=mentionAt+insert.length;closePop();autosize();input.focus();input.setSelectionRange(caret,caret);return;}
    input.value='/'+c.name+(c.args?' ':'');closePop();autosize();input.focus();
    if(!c.args)send();}
  input.addEventListener('blur',()=>setTimeout(closePop,150));
  input.addEventListener('focus',()=>$('#composer').classList.add('focus'));
  input.addEventListener('blur',()=>$('#composer').classList.remove('focus'));
  $('#btn-send').onclick=()=>running?stopTask():send();

  function renderLanding(){
    const box=$('#starts'),mates=mateData.items.slice(0,5),sig=mates.map(m=>m.name+JSON.stringify(m.avatar)).join('|');
    if(box.dataset.sig===sig)return;box.dataset.sig=sig;box.textContent='';
    const add=(face,text,go)=>{const b=h('button');b.type='button';b.append(face,document.createTextNode(text));b.onclick=go;box.appendChild(b);};
    mates.forEach(m=>add(avatar(m.avatar,24),'找'+m.name,()=>openChat(chatData.items.find(it=>it.chat.kind==='colleague'&&it.chat.colleague===m.name)||{chat:{kind:'colleague',colleague:m.name}})));
    if(mates.length)add(icon('users'),'開群組',()=>openGroupForm());
    else add(icon('users'),'新增第一位同事',()=>{showView('team');openMateForm(null);});
  }

  // ---- chats: listed on the left of the work area ------------------------------------
  let chatData={sections:[],items:[],limits:{members:[1,5]}},mateData={items:[],models:[],shapes:[],colors:[],eyes:[],tools:[],can_share:false};
  let chatQuery='',chatAll='',mateEditing=null,groupDraft=null,picking=null;
  let chatSig='';
  let collapsed=[];try{collapsed=JSON.parse(localStorage.getItem('xh-collapsed')||'[]');}catch(e){}
  const SECTION_ROWS=6;
  const ASSISTANT_FACE={shape:'square',color:'#8fa3b8',eyes:'oval'};
  const FACES={circle:'<circle cx="24" cy="24" r="20"/>',square:'<rect x="5" y="5" width="38" height="38" rx="12"/>',
    cloud:'<path d="M14 41a9.5 9.5 0 0 1-2.6-18.6A12.5 12.5 0 0 1 35.6 18 10 10 0 0 1 36 41Z"/>',
    triangle:'<path d="M24 5c2.2 0 3.6 1.2 4.8 3.3l14.4 25.4c2.3 4.1.2 7.3-4.4 7.3H9.2c-4.6 0-6.7-3.2-4.4-7.3L19.2 8.3C20.4 6.2 21.8 5 24 5Z"/>'};
  // Plush look: a fuzzy edge and soft speckles from noise, a light from the upper left, then the eyes on top.
  const FUR_DEFS='<filter id="xh-fur" x="-12%" y="-12%" width="124%" height="124%" color-interpolation-filters="sRGB">'+
    '<feTurbulence type="fractalNoise" baseFrequency="1.05" numOctaves="2" seed="4" result="n"/>'+
    '<feDisplacementMap in="SourceGraphic" in2="n" scale="2.4" xChannelSelector="R" yChannelSelector="G" result="d"/>'+
    '<feTurbulence type="fractalNoise" baseFrequency="2.9" numOctaves="1" seed="9" result="g"/>'+
    '<feColorMatrix in="g" type="matrix" values="0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 .8 -.4" result="w"/>'+
    '<feComposite in="w" in2="d" operator="in" result="ws"/>'+
    '<feMerge><feMergeNode in="d"/><feMergeNode in="ws"/></feMerge></filter>'+
    '<filter id="xh-soft" x="-30%" y="-200%" width="160%" height="500%"><feGaussianBlur stdDeviation="1.6"/></filter>'+
    '<radialGradient id="xh-sheen" cx="34%" cy="26%" r="80%"><stop offset="0" stop-color="#fff" stop-opacity=".5"/>'+
    '<stop offset=".45" stop-color="#fff" stop-opacity=".1"/><stop offset="1" stop-color="#1b2530" stop-opacity=".36"/></radialGradient>';
  const EYE_Y={circle:24,square:24,cloud:29,triangle:30};
  const EYES={
    dot:y=>'<circle cx="18.5" cy="'+y+'" r="3.3"/><circle cx="29.5" cy="'+y+'" r="3.3"/>',
    oval:y=>'<rect x="16.3" y="'+(y-3.8)+'" width="4.6" height="7.6" rx="2.3"/><rect x="27.1" y="'+(y-3.8)+'" width="4.6" height="7.6" rx="2.3"/>',
    sleepy:y=>'<path d="M15.5 '+(y+.8)+'l5.2-1.6M27.3 '+(y-.8)+'l5.2 1.6" stroke="#fff" stroke-width="2.6" stroke-linecap="round" fill="none"/>',
    bean:y=>'<ellipse cx="18.3" cy="'+y+'" rx="4" ry="4.6"/><ellipse cx="29.7" cy="'+y+'" rx="4" ry="4.6"/>'};
  // The stored colour names the choice; this is how it is painted, so a face reads as a colour at list size.
  const FACE_PAINT={'#8fa3b8':'#6f9be8','#9cb7a7':'#4fb58c','#c9b89c':'#e3a94b','#a896aa':'#a380e0','#c7a08e':'#ec8a68','#8db3c7':'#42b4d6','#a5abb1':'#8695a6'};
  function avatar(face,size){
    const a=face&&FACES[face.shape]?face:ASSISTANT_FACE,w=h('span','cav'),ns='http://www.w3.org/2000/svg';
    w.style.width=w.style.height=size+'px';
    if(!document.getElementById('xh-fur')){const d=document.createElementNS(ns,'svg');d.setAttribute('aria-hidden','true');
      d.setAttribute('style','position:absolute;width:0;height:0');d.innerHTML='<defs>'+FUR_DEFS+'</defs>';document.body.appendChild(d);}
    const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','-2 -2 52 52');svg.setAttribute('aria-hidden','true');
    const color=FACE_PAINT[a.color]||FACE_PAINT['#a5abb1'],eye=EYES[a.eyes]||EYES.oval;
    svg.innerHTML='<ellipse cx="24" cy="44.5" rx="15" ry="2.6" fill="#0b1218" opacity=".22" filter="url(#xh-soft)"/>'+
      '<g filter="url(#xh-fur)"><g fill="'+color+'">'+FACES[a.shape]+'</g><g fill="url(#xh-sheen)">'+FACES[a.shape]+'</g></g>'+
      '<g fill="#fff" stroke="rgba(27,37,48,.16)" stroke-width=".6">'+eye(EYE_Y[a.shape]||24)+'</g>';
    w.appendChild(svg);return w;
  }
  function groupAvatar(members){
    const w=h('span','cstack');
    members.slice(0,3).forEach(m=>w.appendChild(avatar(m.avatar,members.length>1?20:34)));
    if(members.length>3)w.appendChild(h('span','more','+'+(members.length-3)));
    return w;
  }
  function chatFace(it){
    const k=it.chat.kind;
    return k==='colleague'?avatar(it.colleague&&it.colleague.avatar,22):icon({group:'users',channel:'globe'}[k]||'note');
  }
  function chatName(it){
    const c=it.chat;
    if(c.kind==='colleague'||c.kind==='group')return c.name;
    if(c.kind==='channel')return c.name||'外部頻道';
    return it.title||it.last||'助理';
  }
  function chatDate(ts){
    if(!ts)return '';const m=Math.floor((Date.now()/1000-ts)/60);
    return m<1?'剛剛':m<60?m+'分':m<1440?Math.floor(m/60)+'小時':m<43200?Math.floor(m/1440)+'天':Math.floor(m/43200)+'個月';
  }
  function chatRow(it,pick){
    const k=it.chat.kind,r=h('button','crow'+(it.conv&&it.conv===conv&&!pick?' on':''));r.type='button';
    if(pick){
      const can=!!it.session&&it.state==='idle',on=can&&picking.picked.has(it.session);
      r.classList.toggle('picked',on);r.classList.toggle('nopick',!can);r.setAttribute('aria-pressed',String(on));
      const ck=h('span','ck');ck.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="m5 12 5 5 9-10"/></svg>';
      if(can)r.appendChild(ck);
    }
    const b=h('span','cb');b.appendChild(h('span','cn',chatName(it)));if(it.snippet)b.appendChild(h('span','cx',it.snippet));
    r.append(chatFace(it),b);r.title=it.last||chatName(it);
    if(it.pending)r.appendChild(h('span','pill waiting','等你'));
    else if(it.state==='running')r.appendChild(h('span','spin'));
    else if(it.unread)r.appendChild(h('span','dot new'));
    if(!it.pending)r.appendChild(h('span','cd',chatDate(it.time)));
    r.setAttribute('aria-label',chatName(it)+(it.unread?'，有新訊息':'')+(it.pending?'，待核准':''));
    r.onclick=pick?()=>{if(!it.session||it.state!=='idle')return;
      picking.picked.has(it.session)?picking.picked.delete(it.session):picking.picked.add(it.session);renderChats();}:()=>openChat(it);
    return r;
  }
  function chatMatches(it){
    if(!chatQuery)return true;
    const hay=[chatName(it),it.last,it.title,it.colleague&&it.colleague.description,(it.members||[]).map(m=>m.name).join(' ')].join(' ').toLowerCase();
    return hay.indexOf(chatQuery)>=0;
  }
  const FIXED_SECTIONS=['助手','群組','外部頻道'];
  function toggleSection(name){collapsed=collapsed.includes(name)?collapsed.filter(x=>x!==name):collapsed.concat(name);
    localStorage.setItem('xh-collapsed',JSON.stringify(collapsed));renderChats();}
  function sectionActions(name,rows){
    const acts=[[collapsed.includes(name)?'展開這一區':'收合這一區',()=>toggleSection(name)]];
    if(rows.length>SECTION_ROWS&&!chatAll)acts.push(['只看這一區',()=>{chatAll=name;renderChats();}]);
    if(rows.some(it=>it.session))acts.push(['選取要刪除的交談',()=>{picking={section:name,picked:new Set()};chatAll=name;renderChats();}]);
    if(name==='助手')acts.push(['開新交談',()=>newChat()],['新增同事',()=>{showView('team');openMateForm(null);}]);
    else if(name==='群組')acts.push(['開群組',()=>openGroupForm()]);
    else if(opened.folders.list.some(f=>f.name===name))acts.push(['在這個資料夾開新交談',()=>newChat(name)]);
    else if(!FIXED_SECTIONS.includes(name)){
      const mates=rows.filter(it=>it.chat.kind==='colleague').map(it=>it.chat.colleague);
      acts.push(['新增同事到「'+name+'」',()=>{showView('team');openMateForm(null,{section:name});}]);
      if(mates.length>=2)acts.push(['用這一區的同事開群組',()=>openGroupForm({name,members:mates})]);
    }
    return acts;
  }
  function sectionHead(name,rows,shut){
    const head=h('div','csec-h'),t=h('button','csec-t');t.type='button';t.setAttribute('aria-expanded',shut?'false':'true');
    if(!FIXED_SECTIONS.includes(name))t.insertAdjacentHTML('beforeend','<svg class="fold" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"><path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2Z"/></svg>');
    t.append(h('span',null,name),h('span','n',rows.length?String(rows.length):''));
    t.insertAdjacentHTML('beforeend','<svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="m6 9 6 6 6-6"/></svg>');
    t.onclick=()=>toggleSection(name);head.appendChild(t);
    const wrap=h('div','csec-m'),more=h('button','iconbtn');more.type='button';
    more.setAttribute('aria-label','「'+name+'」的動作');more.setAttribute('aria-haspopup','true');more.setAttribute('aria-expanded','false');
    more.innerHTML='<svg class="i" viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg>';
    const menu=h('div','menu');menu.setAttribute('role','menu');
    sectionActions(name,rows).forEach(([label,act])=>{const b=h('button','mitem',label);b.type='button';b.setAttribute('role','menuitem');
      b.onclick=e=>{e.stopPropagation();menu.classList.remove('open');more.setAttribute('aria-expanded','false');act();};menu.appendChild(b);});
    more.onclick=e=>{e.stopPropagation();const open=!menu.classList.contains('open');
      document.querySelectorAll('.csec-m .menu.open').forEach(x=>x.classList.remove('open'));
      menu.classList.toggle('open',open);more.setAttribute('aria-expanded',String(open));};
    wrap.append(more,menu);head.appendChild(wrap);return head;
  }
  document.addEventListener('click',e=>{if(!e.target.closest('.csec-m'))document.querySelectorAll('.csec-m .menu.open').forEach(x=>x.classList.remove('open'));});
  function renderChats(){
    const box=$('#task-list'),sig=JSON.stringify([chatData,chatQuery,chatAll,collapsed,conv,searchHits,opened.folders.list,Math.floor(Date.now()/60000),picking&&[picking.section,[...picking.picked]]]);
    if(chatSig===sig)return;chatSig=sig;
    if(box.querySelector('.menu.open'))return;
    const top=box.scrollTop;box.textContent='';
    const items=chatData.items.filter(it=>(it.session||chatQuery)&&chatMatches(it)),sections=chatAll?[chatAll]:chatData.sections;
    if(chatAll){const back=h('button','cmore','回到全部交談');back.type='button';back.onclick=()=>{chatAll='';picking=null;renderChats();};box.appendChild(back);}
    let shown=0;
    sections.forEach(name=>{
      const rows=items.filter(it=>it.section===name);
      if(!rows.length&&(chatQuery||name!=='助手'))return;
      const sec=h('div','csec'+(collapsed.includes(name)&&!chatQuery&&!chatAll?' shut':'')),head=sectionHead(name,rows,sec.classList.contains('shut'));
      const list=h('div','crows'),limit=chatAll?rows.length:SECTION_ROWS,pick=picking&&picking.section===name;
      if(pick)list.appendChild(pickBar(rows));
      rows.slice(0,limit).forEach(it=>{shown++;list.appendChild(chatRow(it,pick));});
      if(!rows.length)list.appendChild(h('div','cempty','還沒有交談。在右邊交代一件事就會出現在這裡。'));
      if(rows.length>limit){const more=h('button','cmore','看這一區全部（'+rows.length+'）');more.type='button';
        more.onclick=()=>{chatAll=name;renderChats();};list.appendChild(more);}
      sec.append(head,list);box.appendChild(sec);
    });
    if(searchHits){
      const listed=new Set(items.map(it=>it.session).filter(Boolean)),hits=searchHits.filter(s=>!listed.has(s.id)).slice(0,SECTION_ROWS);
      if(hits.length){const sec=h('div','csec');sec.appendChild(h('div','csec-h csec-hit','內容裡提到「'+chatQuery+'」的交談'));
        hits.forEach(s=>{shown++;sec.appendChild(chatRow(Object.assign({chat:{kind:'assistant'},session:s.id,title:(s.side_of?'側欄・':'')+(s.title||s.preview),time:s.mtime,state:'idle'},
          chatData.items.find(it=>it.session===s.id),{snippet:(s.kind==='tool'?'工具：':'')+s.snippet})));});
        box.appendChild(sec);}
    }
    if(!shown&&chatQuery)box.appendChild(h('div','cempty','沒有符合「'+chatQuery+'」的交談或同事。'));
    box.scrollTop=top;
  }
  function pickBar(rows){
    const bar=h('div','cpick'),n=picking.picked.size,can=rows.filter(it=>it.session&&it.state==='idle').map(it=>it.session);
    bar.appendChild(h('span','n',n?'已選'+n+'段交談':'點交談來選取'));
    const all=h('button','btn sm quiet',n===can.length&&n?'全部取消':'全選');all.type='button';
    all.onclick=()=>{picking.picked=n===can.length?new Set():new Set(can);renderChats();};
    const del=h('button','btn sm danger','刪除');del.type='button';del.disabled=!n;
    del.onclick=async()=>{const ids=[...picking.picked];
      if(!await deleteChats(ids,'這'+ids.length+'段交談'))return;
      if(ids.includes(convSession))backToList();picking=null;chatAll='';refreshTasks();};
    const quit=h('button','btn sm quiet','完成');quit.type='button';quit.onclick=()=>{picking=null;chatAll='';renderChats();};
    bar.append(all,del,quit);return bar;
  }
  async function refreshTasks(){
    try{const [l,c]=await Promise.all([api('/api/conversations'),api('/api/chats')]);liveConvs=l;chatData=c;liveAt=Date.now();}catch(e){return;}
    planWaitN=chatData.plan_waiting||0;setDeskBadge(chatData.items.reduce((n,it)=>n+(it.pending||0),0)+planWaitN);
    setFacts({groups:chatData.items.filter(it=>it.section==='群組').length});
    const open=convSession&&chatData.items.find(it=>it.session===convSession);
    if(open)syncSides(open.sides);
    if(open&&open.unread&&view==='chat'&&!document.hidden&&!document.body.classList.contains('landing')){open.unread=false;markSeen(convSession);}
    renderChats();workMoved();
  }
  function markSeen(session){if(session)api('/api/chats/seen',{method:'POST',body:{session}}).catch(()=>{});}
  async function openChat(it){
    try{
      if(it.conv){
        let c=liveConvs.find(x=>x.id===it.conv);
        if(!c){liveConvs=await api('/api/conversations');c=liveConvs.find(x=>x.id===it.conv);}
        if(c){await openConversation(c);markSeen(it.session);refreshTasks();return;}
      }
      if(it.session){await newConversation(it.session);markSeen(it.session);return;}
      const c=await api('/api/chats',{method:'POST',body:{kind:it.chat.kind,colleague:it.chat.colleague,access:pendingAccess}});
      await openConversation(c);refreshTasks();input.focus();
    }catch(e){toast(e.message,true);}
  }
  var currentChat=null;
  function inGroup(){return !!(currentChat&&currentChat.kind==='group');}
  function setChatHead(chat){
    currentChat=chat||null;const who=$('#conv-who');who.textContent='';chat=chat||{kind:'assistant'};
    const mate=n=>mateData.items.find(m=>m.name===n);
    if(chat.kind==='group'){who.appendChild(groupAvatar([chat.lead].concat(chat.members||[]).filter((n,i,a)=>n&&a.indexOf(n)===i).map(n=>mate(n)||{name:n})));
      input.placeholder='交代「'+chat.name+'」一件事，組長'+(chat.lead?'「'+chat.lead+'」':'')+'會分給組員去做（Enter送出）';}
    else if(chat.kind==='colleague'){const m=mate(chat.colleague);who.appendChild(avatar(m&&m.avatar,30));
      input.placeholder='跟'+chat.name+'說…（Enter送出，Shift+Enter換行）';}
    else{who.appendChild(avatar(null,30));input.placeholder=document.body.classList.contains('landing')?'直接交代助理一件事（Enter送出）':'交代一件事，或輸入/看指令（Enter送出，Shift+Enter換行）';}
    if(chat.kind==='group')input.placeholder='補充交代給組長「'+(chat.lead||'')+'」，或交代「'+chat.name+'」下一件事（Enter送出）';
    groupMode();
  }
  function backToList(){
    if(es){es.close();es=null;}conv=null;convSession='';convTitle='';resetThread();setTitle('');setState('idle');showLanding(true);setChatHead(null);refreshTasks();
  }
  // A fresh start: the question, the composer, and only the folder it was opened in.
  function newChat(folder){
    backToList();setOpened('folders',folder?[folder]:[]);setOpened('machines',[]);showView('chat');railSheet(false);input.focus();
  }
  $('#btn-newchat').onclick=()=>newChat();
  $('#btn-find').onclick=()=>{const box=$('#wfind'),on=box.hidden,field=$('#task-filter');box.hidden=!on;$('#btn-find').setAttribute('aria-expanded',String(on));
    if(on)field.focus();else if(field.value){field.value='';onSearch();}};
  let searchTimer=null;
  function onSearch(){
    chatQuery=$('#task-filter').value.trim().toLowerCase();chatAll='';
    clearTimeout(searchTimer);
    if(chatQuery.length<2){searchHits=null;renderChats();return;}
    renderChats();
    searchTimer=setTimeout(async()=>{try{searchHits=await api('/api/sessions?q='+encodeURIComponent(chatQuery));}catch(e){searchHits=[];}renderChats();},300);
  }
  $('#task-filter').addEventListener('input',onSearch);

  // ---- colleagues -----------------------------------------------------------------
  async function loadMates(){try{mateData=await api('/api/colleagues');}catch(e){return;}setFacts({mates:mateData.items.length});if(view==='team')renderMates();renderChats();}
  const SOURCE_TEXT={'工作目錄':'我建立的','本機':'全站共用','站台':'站台提供','設定':'設定檔提供','內建':'內建'};
  function modelLabel(name){if(!name)return '跟著系統預設';const m=mateData.models.find(x=>x.name===name);
    return m?name+(m.hosting==='self-hosted'?'（地端）':'（雲端）'):name+'（這裡沒有這個模型）';}
  function renderMates(){
    const box=$('#mate-list');box.textContent='';
    if(!mateData.items.length){box.appendChild(h('div','cempty','還沒有同事。按「新增同事」，寫下他負責的事，就能跟他講話或拉進群組。'));}
    mateData.items.forEach(m=>{
      const c=h('div','mate'),hd=h('div','mh'),t=h('div');
      t.append(h('b',null,m.name),h('span',null,m.description||'（沒有簽名）'));hd.append(avatar(m.avatar,52),t);
      const mm=h('div','mm');
      if(m.section)mm.appendChild(h('span','pill',m.section));
      mm.append(h('span','pill',modelLabel(m.model)),h('span','pill',SOURCE_TEXT[m.source]||m.source));
      if(m.tools)mm.appendChild(h('span','pill','工具'+m.tools.length+'項'));
      const ma=h('div','ma'),talk=h('button','btn sm primary','跟他講話');talk.type='button';
      talk.onclick=async()=>{const it=chatData.items.find(x=>x.chat.kind==='colleague'&&x.chat.colleague===m.name&&x.session)||
        {chat:{kind:'colleague',name:m.name,colleague:m.name}};showView('chat');await openChat(it);};
      ma.appendChild(talk);
      if(m.editable){
        const ed=h('button','btn sm','編輯');ed.type='button';ed.onclick=()=>openMateForm(m);
        const del=h('button','btn sm quiet','刪除');del.type='button';
        del.onclick=async()=>{if(!await askConfirm('刪除同事「'+m.name+'」？','已經跟他講過的交談紀錄會留著，但不能再接著講。有他的群組要另外換人。','刪除'))return;
          try{await api('/api/colleagues',{method:'POST',body:{action:'delete',name:m.name,shared:m.shared}});toast('已刪除「'+m.name+'」');await loadMates();refreshTasks();}
          catch(e){toast(e.message,true);}};
        ma.append(ed,del);
      }
      c.append(hd,mm,ma);box.appendChild(c);
    });
  }
  $('#btn-addmate').onclick=()=>openMateForm(null);
  $('#btn-team-group').onclick=()=>openGroupForm();
  function openMateForm(m,preset){
    const seed=m?null:mateData.items.length;
    mateEditing={m,shape:m?m.avatar.shape:mateData.shapes[(seed||0)%mateData.shapes.length],color:m?m.avatar.color:mateData.colors[(seed||0)%mateData.colors.length],
      eyes:m?m.avatar.eyes:mateData.eyes[(seed||0)%mateData.eyes.length],section:(preset&&preset.section)||''};
    renderMateForm();$('#mate-form').hidden=false;$('#mate-form').scrollIntoView({behavior:'smooth',block:'start'});
  }
  function closeMateForm(){mateEditing=null;$('#mate-form').hidden=true;$('#mate-form').textContent='';}
  function formRow(form,label,input,hint){
    const r=h('div','chrow'),l=h('label',null,label),w=h('div');
    if(input.id)l.htmlFor=input.id;
    w.appendChild(input);if(hint)w.appendChild(typeof hint==='string'?h('div','chhint',hint):hint);r.append(l,w);form.appendChild(r);return input;
  }
  function renderMateForm(){
    const f=$('#mate-form'),m=mateEditing.m;f.textContent='';
    f.appendChild(h('h3',null,m?'編輯「'+m.name+'」':'新增同事'));
    const form=document.createElement('form');form.autocomplete='off';
    const field=(tag,props)=>Object.assign(h(tag,'field'),props);
    const name=formRow(form,'名字',field('input',{id:'mf-name',value:m?m.name:'',maxLength:64,placeholder:'例如 資深開發者'}),'不能有空格；在群組裡用這個名字稱呼他。');
    const motto=formRow(form,'簽名',field('input',{id:'mf-motto',value:m?m.description||'':'',maxLength:240,placeholder:'一句話說他做什麼，例如 把需求寫成能跑的程式'}));
    const SHAPE_NAMES={circle:'圓形',square:'方形',cloud:'雲朵',triangle:'三角形'};
    const EYE_NAMES={dot:'圓點',oval:'長圓',sleepy:'瞇眼',bean:'大眼'};
    const pick=h('div','avpick'),preview=h('div','avpick'),eyes=h('div','avpick');
    function drawPick(){
      pick.textContent='';preview.textContent='';eyes.textContent='';
      mateData.shapes.forEach(s=>{const b=h('button',s===mateEditing.shape?'on':'');b.type='button';b.setAttribute('aria-label','形狀：'+(SHAPE_NAMES[s]||s));b.setAttribute('aria-pressed',String(s===mateEditing.shape));
        b.appendChild(avatar({shape:s,color:mateEditing.color,eyes:mateEditing.eyes},40));b.onclick=()=>{mateEditing.shape=s;drawPick();};pick.appendChild(b);});
      mateData.eyes.forEach(e=>{const b=h('button',e===mateEditing.eyes?'on':'');b.type='button';b.setAttribute('aria-label','眼睛：'+(EYE_NAMES[e]||e));b.setAttribute('aria-pressed',String(e===mateEditing.eyes));
        b.appendChild(avatar({shape:mateEditing.shape,color:mateEditing.color,eyes:e},40));b.onclick=()=>{mateEditing.eyes=e;drawPick();};eyes.appendChild(b);});
      mateData.colors.forEach(c=>{const b=h('button','sw'+(c===mateEditing.color?' on':''));b.type='button';b.style.background=FACE_PAINT[c]||c;b.setAttribute('aria-label','顏色'+(mateData.colors.indexOf(c)+1));b.setAttribute('aria-pressed',String(c===mateEditing.color));
        b.onclick=()=>{mateEditing.color=c;drawPick();};preview.appendChild(b);});
    }
    drawPick();
    const avBox=h('div');avBox.append(pick,eyes,preview);
    formRow(form,'頭像',avBox,'挑形狀、眼睛和顏色，清單裡就靠它認人。');
    const sections=[...new Set(mateData.items.map(x=>x.section).filter(Boolean))];
    const dl=h('datalist');dl.id='mf-sections';sections.forEach(x=>{const o=h('option');o.value=x;dl.appendChild(o);});form.appendChild(dl);
    const section=formRow(form,'分區',field('input',{id:'mf-section',value:m?m.section||'':mateEditing.section,maxLength:20,placeholder:'例如 軟體開發組；空白就放在「助手」'}),'交談清單會照分區排；同一組的同事寫同一個分區。');
    section.setAttribute('list','mf-sections');
    const prompt=formRow(form,'負責的事',field('textarea',{id:'mf-prompt',value:m?m.prompt||'':'',rows:8,
      placeholder:'寫給這位同事看的工作說明，例如：\n你是資深開發者，負責把需求寫成能跑的程式。動手前先讀相關檔案；改完要跑測試，並說明改了什麼。'}),'越具體越好：他負責什麼、怎麼做、做完要交代什麼。');
    const model=field('select',{id:'mf-model'});
    [['','跟著系統預設']].concat(mateData.models.map(x=>[x.name,modelLabel(x.name)])).forEach(([v,t])=>{const o=h('option',null,t);o.value=v;model.appendChild(o);});
    model.value=m&&m.model?m.model:'';
    formRow(form,'模型',model,'只列出你可以用的模型。雲端模型的同事還不能加進群組。');
    const tools=h('details'),sum=h('summary',null,'可用工具');tools.appendChild(sum);
    const grid=h('div','toolpick'),chosen=new Set(m&&m.tools?m.tools:mateData.tools);
    mateData.tools.forEach(t=>{const l=h('label'),c=document.createElement('input');c.type='checkbox';c.value=t;c.checked=chosen.has(t);l.append(c,document.createTextNode(t));grid.appendChild(l);});
    tools.appendChild(grid);
    const sumText=()=>{const n=grid.querySelectorAll('input:checked').length;sum.textContent=n===mateData.tools.length?'全部可用（'+n+'項）':'可用'+n+'項，共'+mateData.tools.length+'項';};
    grid.addEventListener('change',sumText);sumText();
    formRow(form,'工具',tools,'有副作用的工具一樣會先問你。');
    const turns=formRow(form,'輪數上限',field('input',{id:'mf-turns',type:'number',min:1,max:200,value:m&&m.max_turns?m.max_turns:'',placeholder:'空白＝系統預設'}));
    let share=null;
    if(mateData.can_share&&!m){const l=h('label','chk');share=document.createElement('input');share.type='checkbox';l.append(share,document.createTextNode('給所有人用（放在全站共用區）'));formRow(form,'共用',l);}
    const err=h('div','err');form.appendChild(err);
    const acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary',m?'儲存':'新增');cancel.type='button';save.type='submit';
    cancel.onclick=closeMateForm;acts.append(cancel,save);form.appendChild(acts);
    imeGuard([name,motto,section,turns]);
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';save.disabled=true;
      const picked=[...grid.querySelectorAll('input:checked')].map(c=>c.value);
      const body={name:name.value.trim(),description:motto.value.trim(),shape:mateEditing.shape,color:mateEditing.color,eyes:mateEditing.eyes,section:section.value.trim(),
        prompt:prompt.value,model:model.value,tools:picked.length===mateData.tools.length?null:picked,max_turns:turns.value,
        replace:m?m.name:null,shared:m?m.shared:!!(share&&share.checked)};
      try{await api('/api/colleagues',{method:'POST',body});toast(m?'已儲存「'+body.name+'」':'已新增「'+body.name+'」');closeMateForm();await loadMates();refreshTasks();}
      catch(x){err.textContent=x.message;}finally{save.disabled=false;}};
    f.appendChild(form);name.focus();
  }

  // ---- open a group ---------------------------------------------------------------
  async function openGroupForm(preset){await loadMates();
    const usable=new Set(mateData.models.filter(x=>x.hosting==='self-hosted').map(x=>x.name));
    const names=((preset&&preset.members)||[]).filter(n=>{const m=mateData.items.find(x=>x.name===n);return m&&(!m.model||usable.has(m.model));});
    groupDraft={name:(preset&&preset.name)||'',lead:names[0]||'',members:names.slice(1,1+chatData.limits.members[1])};showView('group');}
  function renderGroupForm(){
    const f=$('#group-form');f.textContent='';
    if(!groupDraft)groupDraft={name:'',lead:'',members:[]};
    const lim=chatData.limits||{members:[1,5]},usable=new Set(mateData.models.filter(x=>x.hosting==='self-hosted').map(x=>x.name));
    const ok=m=>!m.model||usable.has(m.model),need=lim.members[0]+1;
    if(mateData.items.filter(ok).length<need){
      f.appendChild(h('div','note','群組要一位組長加至少'+lim.members[0]+'位組員，共'+need+'位用地端模型的同事，你現在有'+mateData.items.filter(ok).length+'位。先到同事頁新增，再回來開群組。'));
      const a=h('div','acts'),x=h('button','btn quiet','取消'),go=h('button','btn primary','到同事頁新增');x.type=go.type='button';
      x.onclick=()=>showView('chat');go.onclick=()=>{showView('team');openMateForm(null);};a.append(x,go);f.appendChild(a);return;
    }
    const form=document.createElement('form');form.autocomplete='off';
    form.appendChild(h('div','chhint','組長收到你交代的事，會拆成幾塊分給組員；組員用自己的說明、工具與模型做完，組長檢查後整合回覆你。'));
    const name=formRow(form,'群組名稱',Object.assign(h('input','field'),{id:'gf-name',value:groupDraft.name,maxLength:40,placeholder:'例如 軟體開發組'}));
    name.oninput=()=>{groupDraft.name=name.value;};
    const lead=Object.assign(h('select','field'),{id:'gf-lead'});
    const none=h('option',null,'請選一位組長');none.value='';lead.appendChild(none);
    mateData.items.filter(ok).forEach(m=>{const o=h('option',null,m.name+(m.description?'・'+m.description:''));o.value=m.name;lead.appendChild(o);});
    lead.value=groupDraft.lead;
    formRow(form,'組長',lead,'負責分派工作與整合結果，適合挑說明裡寫著統籌、規劃的同事。');
    const pick=h('div','mpick'),hint=h('div','chhint');
    const count=()=>{hint.textContent='已選'+groupDraft.members.length+'位組員，要'+lim.members[0]+'到'+lim.members[1]+'位。';};
    const drawMembers=()=>{pick.textContent='';
      mateData.items.filter(m=>m.name!==groupDraft.lead).forEach(m=>{
        const on=groupDraft.members.includes(m.name),l=h('label',on?'on':''),c=document.createElement('input');
        c.type='checkbox';c.checked=on;c.disabled=!ok(m);c.setAttribute('aria-label',m.name);
        const t=h('span');t.append(document.createTextNode(m.name),h('small',null,ok(m)?(m.description||''):'用雲端模型，還不能加進群組'));
        l.append(c,avatar(m.avatar,34),t);
        c.onchange=()=>{groupDraft.members=c.checked?groupDraft.members.concat(m.name):groupDraft.members.filter(x=>x!==m.name);l.classList.toggle('on',c.checked);count();};
        pick.appendChild(l);
      });count();};
    lead.onchange=()=>{groupDraft.lead=lead.value;groupDraft.members=groupDraft.members.filter(x=>x!==lead.value);drawMembers();};
    drawMembers();
    const mw=h('div');mw.append(pick,hint);formRow(form,'組員',mw);
    const err=h('div','err');form.appendChild(err);
    const acts=h('div','acts'),cancel=h('button','btn quiet','取消'),go=h('button','btn primary','建立群組');cancel.type='button';go.type='submit';
    cancel.onclick=()=>{groupDraft=null;showView('chat');};acts.append(cancel,go);form.appendChild(acts);
    imeGuard([name]);
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';go.disabled=true;
      try{const c=await api('/api/chats',{method:'POST',body:{kind:'group',name:name.value.trim(),lead:groupDraft.lead,members:groupDraft.members,access:pendingAccess}});
        groupDraft=null;showView('chat');await openConversation(c);refreshTasks();input.focus();}
      catch(x){err.textContent=x.message;}finally{go.disabled=false;}};
    f.appendChild(form);name.focus();
  }

  // ---- side conversations: ask beside the main one without adding to it ------------------
  // They know everything said so far, live in the panel, and are made when the first question is sent.
  let sides=[],sideAt=null,sideEs=null,sideConv='',sideBusy=false,sideTyping=null,sideText='',sideTool=null,canResume=false;
  function syncSides(list){
    const fresh=new Map((list||[]).map(s=>[s.session,s])),kept=sides.filter(s=>fresh.has(s.session)||s.session===sideAt);
    const next=kept.map(s=>Object.assign({},s,fresh.get(s.session))).concat([...fresh.values()].filter(s=>!kept.some(k=>k.session===s.session)));
    if(JSON.stringify(next)===JSON.stringify(sides))return;
    sides=next;sideTabs();
  }
  function sideTabs(){
    const box=$('#side-tabs'),wait=sides.reduce((n,s)=>n+(s.pending||0),0);box.textContent='';paneCount('side',sides.length,wait>0);
    const tab=(text,on,hot,go)=>{const b=h('button',on?'on':'',text);b.type='button';b.title=text;if(hot)b.append(h('span','dot waiting'));b.onclick=go;box.appendChild(b);};
    sides.forEach(s=>tab(s.title||s.last||'側欄對話',s.session===sideAt,s.pending,()=>openSide(s.session)));
    tab('新的問題',!sideAt,false,()=>newSide(''));
    $('#side-bar').hidden=!sideAt;box.hidden=!sides.length;
  }
  function sideState(on){sideBusy=on;const b=$('#side-send');b.classList.toggle('stop',on);b.textContent='';b.appendChild(icon(on?'stop':'send'));
    b.title=on?'停止回答':'送出';b.setAttribute('aria-label',b.title);}
  function sideClear(){if(sideEs)sideEs.close();sideEs=null;sideConv='';sideAt=null;sideTyping=sideTool=null;sideText='';$('#side-thread').textContent='';sideState(false);}
  function sideHint(){
    const e=h('div','empty');e.append(h('b',null,'在旁邊問一句，不打斷主對話'),document.createTextNode('側欄知道主對話到目前為止說過的事；在這裡問的不會進到主對話，要用的再引用過去。'));
    $('#side-thread').appendChild(e);}
  function newSide(text){
    if(!conv||document.body.classList.contains('landing')){toast('先在主對話交代一件事，才有內容可以在側欄問。');return;}
    sideClear();sideHint();sideTabs();openReview('side');
    const f=$('#side-input');if(text)f.value=text;f.focus();sideSize();
  }
  async function openSide(session){
    sideClear();sideAt=session;sideTabs();openReview('side');
    try{
      const c=await api('/api/conversations',{method:'POST',body:{resume:session}});
      if(sideAt===session)await sideConnect(c.id,c.running);
    }catch(e){if(sideAt===session)$('#side-thread').appendChild(h('div','m-error','打不開：'+e.message));}
  }
  async function sideConnect(id,busy){
    sideConv=id;sideState(!!busy);
    let url='/api/conversations/'+id+'/events?after=0';
    if(token){const t=await api('/api/tickets',{method:'POST'});url+='&ticket='+encodeURIComponent(t.ticket);}
    if(sideConv!==id)return;
    const source=new EventSource(url);sideEs=source;
    source.onmessage=e=>{if(sideEs===source)try{sideEvent(JSON.parse(e.data));}catch(err){console.error(err);}};
    source.onerror=()=>{if(source.readyState===EventSource.CLOSED)setTimeout(()=>{
      if(sideEs===source&&sideAt){if(rvTab==='side'&&document.body.classList.contains('review-open'))openSide(sideAt);else{sideClear();sideHint();sideTabs();}}},3000);};
  }
  function sideReply(text){
    const a=h('div','m-ai');a.appendChild(md(text));$('#side-thread').appendChild(a);return a;}
  function sideUse(el,text){
    const bar=h('div','replybar'),q=h('button','linkbtn','引用到主對話'),cp=h('button','linkbtn','複製');
    q.type=cp.type='button';
    q.onclick=()=>{input.value=(input.value.trim()?input.value.trimEnd()+'\n\n':'')+quoted(text.trim())+'\n\n';
      autosize();input.focus();if(innerWidth<1280)closeReview();toast('已放進主對話的輸入框，補上你要交代的事再送出');};
    cp.onclick=async()=>toast(await copyText(text)?'已複製':'複製失敗，請手動選取');
    bar.append(q,cp);el.after(bar);
  }
  function sideEvent(ev){
    const t=ev.type,box=$('#side-thread'),low=box.scrollHeight-box.scrollTop-box.clientHeight<80;
    const settle=()=>{if(sideTool){sideTool.remove();sideTool=null;}};
    if(t==='user'||(t==='history'&&ev.role==='user')){const e=box.querySelector('.empty');if(e)e.remove();const w=h('div','m-user');w.appendChild(h('div','bubble',ev.text));box.appendChild(w);if(t==='user')sideState(true);}
    else if(t==='history'&&ev.role==='assistant')sideUse(sideReply(ev.text),ev.text);
    else if(t==='delta'){settle();if(!sideTyping){sideTyping=sideReply('');sideText='';}sideText+=ev.text;sideTyping.textContent='';sideTyping.appendChild(md(sideText));}
    else if(t==='tool_start'&&!ev.replay){sideTyping=null;if(!sideTool){sideTool=h('div','m-note');box.appendChild(sideTool);}
      const lab=toolLabel(ev.name,ev.args);sideTool.textContent='';sideTool.append(icon(lab.icon),document.createTextNode(lab.verb+(lab.target?' '+lab.target:'')));}
    else if(t==='approval_request'||t==='question'){settle();
      const card=decideCard(Object.assign({},ev,{kind:t==='question'?'question':'approval'}),sideConv);card.dataset.did=ev.id;box.appendChild(card);}
    else if(t==='approval_resolved'||t==='question_resolved'){const c=box.querySelector('[data-did="'+ev.id+'"]');if(c)c.remove();}
    else if(t==='resumed')sideState(true);
    else if(t==='interrupted'){const n=h('div','m-note');n.append(icon('warn'),document.createTextNode('服務在這時重新啟動，這一題沒有答完。再問一次就好。'));box.appendChild(n);}
    else if(t==='done'){settle();const text=sideText||ev.answer||'';if(text)sideUse(sideTyping||sideReply(text),text);sideTyping=null;sideText='';sideState(false);refreshTasks();}
    else if(t==='error'||(t==='history'&&ev.role==='error')){settle();sideTyping=null;sideText='';box.appendChild(h('div','m-error',ev.message||ev.text));sideState(false);}
    else return;
    if(low||t==='user')box.scrollTop=box.scrollHeight;
  }
  const sideInput=$('#side-input');
  function sideSize(){sideInput.style.height='auto';sideInput.style.height=Math.min(160,sideInput.scrollHeight)+'px';}
  async function sideSend(){
    if(sideBusy){toast('側欄還在回答；要換問題先按停止。');return;}
    const text=sideInput.value.trim();if(!text)return;
    const from=conv;sideState(true);
    try{
      if(sideConv)await api('/api/conversations/'+sideConv+'/messages',{method:'POST',body:{text}});
      else if(sideAt)throw new Error('這段側欄對話沒有打開，請再點一次上面的分頁');
      else{
        const c=await api('/api/conversations/'+from+'/branch',{method:'POST',body:{side:true,text}});
        if(conv!==from)return;
        sideAt=c.session;sides=sides.filter(s=>s.session!==c.session).concat([{session:c.session,conv:c.id,title:c.title,state:c.state,pending:0}]);
        $('#side-thread').textContent='';sideTabs();await sideConnect(c.id,true);
      }
      sideInput.value='';sideSize();
    }catch(e){sideState(false);toast('沒有送出：'+e.message,true);}
  }
  sideInput.addEventListener('input',sideSize);imeSafeEnter(sideInput,sideSend);
  $('#side-send').onclick=()=>{if(!sideBusy){sideSend();return;}
    if(sideConv)api('/api/conversations/'+sideConv+'/stop',{method:'POST',body:{}}).catch(e=>toast('停止失敗：'+e.message,true));};
  $('#side-del').onclick=async()=>{const s=sideAt;if(!s)return;
    if(sideBusy){toast('側欄還在回答，先按停止再刪除',true);return;}
    if(await deleteChats([s],'這段側欄對話')){sides=sides.filter(x=>x.session!==s);sideClear();sideHint();sideTabs();refreshTasks();}};
  $('#side-open').onclick=async()=>{   // the side question turned into work of its own
    if(!sideConv)return;
    if(sideBusy){toast('側欄還在回答，等它答完再轉成交談。');return;}
    await branchFrom(null,sideConv);};
  // Selected text in the conversation: one button to ask about it on the side.
  const askSel=$('#ask-sel');
  document.addEventListener('selectionchange',()=>{const s=getSelection();if(!s||s.isCollapsed)askSel.hidden=true;});
  transcript.addEventListener('pointerup',()=>setTimeout(()=>{
    const s=getSelection(),text=s?s.toString().trim():'';
    if(!text||!transcript.contains(s.anchorNode)||!transcript.contains(s.focusNode)){askSel.hidden=true;return;}
    const r=s.getRangeAt(0).getBoundingClientRect();askSel.hidden=false;
    askSel.style.left=Math.max(8,Math.min(innerWidth-askSel.offsetWidth-8,r.left+r.width/2-askSel.offsetWidth/2))+'px';
    askSel.style.top=Math.max(64,Math.min(innerHeight-52,r.top-46))+'px';
  },0));
  askSel.onmousedown=e=>e.preventDefault();   // keep the selection until it is read
  const takeSel=()=>{const text=getSelection().toString().trim().slice(0,2000);askSel.hidden=true;return text;};
  $('#sel-side').onclick=()=>newSide(quoted(takeSel())+'\n\n');
  $('#sel-quote').onclick=()=>{const text=takeSel();if(quotes.length>=5){toast('一則訊息最多引用5段',true);return;}
    if(!quotes.includes(text))quotes.push(text);drawQuotes();getSelection().removeAllRanges();input.focus();};

  // ---- a branch: another conversation from this point on ---------------------------------
  async function branchFrom(turn,from){
    try{const c=await api('/api/conversations/'+(from||conv)+'/branch',{method:'POST',body:turn?{turn}:{}});
      await openConversation(c);refreshTasks();toast('已分支出新的交談，原本的不受影響');input.focus();}
    catch(e){toast('沒有分支成功：'+e.message,true);}
  }
  function branchedNote(ev){
    const n=h('div','m-note'),b=h('button','linkbtn','回原本的交談');n.append(icon('branch'),document.createTextNode('以上帶自「'+(ev.title||'原本的交談')+'」，從這裡開始分開。'));
    b.onclick=()=>openById(null,ev.of);n.appendChild(b);transcript.appendChild(n);}
  function cutNote(ev){
    const n=h('div','m-note');n.append(icon('warn'),document.createTextNode('服務在這時重新啟動，這件工作沒有做完。'));
    if(canResume&&ev.turn===canResume){const b=h('button','btn sm primary','接著做');b.id='btn-resume';
      b.onclick=async()=>{b.disabled=true;try{await api('/api/conversations/'+conv+'/resume',{method:'POST',body:{}});}catch(e){b.disabled=false;toast(e.message,true);}};n.appendChild(b);}
    transcript.appendChild(n);toBottom();}

  // ---- the timeline: what each request did, how long it took, what it used --------------
  let timeSig='',timeTimer=null;const timeOpen=new Map();
  const fmtSecs=s=>s==null?'':s<60?(s<10?s.toFixed(1):Math.round(s))+'秒':Math.floor(s/60)+'分'+Math.round(s%60)+'秒';
  const spentText=s=>[s.calls+'次模型呼叫',s.tools?s.tools+'個工具':'',s.tokens?fmtNum(s.tokens)+' tokens':'',fmtSecs(s.seconds)].filter(Boolean).join('・');
  const clock=t=>t?new Date(t*1000).toLocaleTimeString('zh-TW',{timeZone:'Asia/Taipei',hour12:false,hour:'2-digit',minute:'2-digit'}):'';
  const shortPath=t=>/^(\/|[A-Za-z]:\\)\S*$/.test(t)?t.split(/[\\/]/).filter(Boolean).slice(-2).join('/'):t;
  const TODO_TEXT={pending:'還沒做',in_progress:'正在做',completed:'做完了'};
  function timeSoon(){if(rvTab==='time'&&document.body.classList.contains('review-open')&&!timeTimer)timeTimer=setTimeout(()=>{timeTimer=null;loadTimeline();},1500);}
  async function loadTimeline(){
    const box=$('#rv-time'),id=conv;let d={turns:[],todos:[]};
    if(id)try{d=await api('/api/conversations/'+id+'/timeline');}catch(e){if(!timeSig)box.textContent='讀取失敗：'+e.message;return;}
    if(id!==conv)return;
    const sig=id+JSON.stringify(d);if(sig===timeSig)return;timeSig=sig;
    const top=box.scrollTop;box.textContent='';
    if(!d.turns.length){const e=h('div','empty');e.append(h('b',null,'還沒有做過的事'),document.createTextNode('交代一件事之後，這裡會照順序列出每一步花的時間和用量。'));box.appendChild(e);return;}
    if(d.todos.length){
      const done=d.todos.filter(t=>t.status==='completed').length,card=h('div','tl-todo'),bar=h('div','tl-bar'),fill=h('i');
      fill.style.width=done/d.todos.length*100+'%';bar.appendChild(fill);card.append(h('b',null,'待辦清單 '+done+'/'+d.todos.length),bar);
      d.todos.forEach(t=>{const r=h('div','tl-do '+t.status);r.append(h('span','st',TODO_TEXT[t.status]||t.status),h('span',null,t.content));card.appendChild(r);});
      box.appendChild(card);}
    d.turns.slice().reverse().forEach((t,i)=>{
      const live=i===0&&running,card=document.createElement('details'),head=document.createElement('summary');card.className='tl-turn';
      card.open=timeOpen.has(t.turn)?timeOpen.get(t.turn):i===0;card.addEventListener('toggle',()=>timeOpen.set(t.turn,card.open));
      const state=live?'執行中':{done:'',error:'出錯',stopped:'已停止'}[t.state]??'中斷';
      const line=h('div','tl-h');line.append(h('b',null,t.turn+'. '+(t.text||'（沒有文字）')));if(state)line.append(h('span','pill '+(live?'running':'waiting'),state));
      head.append(line,h('div','tl-m',[clock(t.start),spentText({calls:t.calls,tools:t.tools,seconds:t.seconds,tokens:t.metered?t.prompt_tokens+t.completion_tokens:null})].filter(Boolean).join('　')));
      card.appendChild(head);
      const longest=Math.max(1,...t.steps.map(s=>s.seconds));
      t.steps.forEach(s=>{
        const r=h('div','tl-s '+s.kind+(s.ok===false?' bad':'')),lab=s.kind==='tool'?toolLabel(s.name,'{}'):null,bar=h('div','tl-bar'),fill=h('i');
        fill.style.width=Math.max(1,s.seconds/longest*100)+'%';bar.appendChild(fill);
        const name=s.kind==='model'?'模型'+(s.tools?'，決定用'+s.tools+'個工具':'，寫回覆'):s.kind==='compaction'?'整理較早的內容':lab.verb+(s.about?' '+shortPath(s.about):'');
        const l=h('div','tl-l');l.append(h('span','nm',(s.agent?'「'+s.agent+'」':'')+name+(s.ok===false?'（沒有成功）':'')),h('span','tm',fmtSecs(s.seconds)));l.firstChild.title=s.about||name;
        r.append(l,bar);
        if(s.prompt_tokens||s.completion_tokens)r.append(h('div','tl-t','讀'+fmtNum(s.prompt_tokens)+'・寫'+fmtNum(s.completion_tokens)+' tokens'));
        card.appendChild(r);});
      if(t.more)card.appendChild(h('div','tl-m',fill('還有%s步沒有列出',t.more)));
      box.appendChild(card);});
    box.scrollTop=top;
  }

  // ---- folders and machines this conversation may use besides its own working directory ----
  const opened={folders:{list:[],on:[],word:'資料夾',ask:'這段交談還能用哪些資料夾',may:'可以改'},
    machines:{list:[],on:[],word:'機器',ask:'這段交談還能連到哪些機器',may:'可以執行指令'}};
  let popKind='';
  async function loadOpened(kind){const o=opened[kind];try{o.list=(await api('/api/'+kind)).usable;}catch(e){o.list=[];}openedButton(kind);}
  function openedButton(kind){const o=opened[kind];$('#btn-'+kind).hidden=!o.list.length&&!o.on.length;paintCtx();}
  function setOpened(kind,names){opened[kind].on=(names||[]).slice();openedButton(kind);if(!$('#folderpop').hidden&&popKind===kind)showOpened(kind);}
  function showOpened(kind){
    const pop=$('#folderpop'),o=opened[kind];popKind=kind;pop.textContent='';pop.hidden=false;
    pop.appendChild(h('div','fp-h',o.ask));
    o.list.forEach(f=>{const l=h('label','fp-i'),c=h('input');c.type='checkbox';c.checked=o.on.includes(f.name);
      c.onchange=async()=>{const names=o.list.map(x=>x.name).filter(n=>n===f.name?c.checked:o.on.includes(n));
        if(conv){try{setOpened(kind,(await api('/api/conversations/'+conv+'/'+kind,{method:'POST',body:{names}})).names);}catch(e){toast(e.message,true);c.checked=!c.checked;}}
        else setOpened(kind,names);};
      l.append(c,h('span','grow',f.name),h('span','m',f.write?o.may:'只能看'));pop.appendChild(l);});
  }
  async function chooseOpened(kind){await loadOpened(kind);showOpened(kind);}
  document.addEventListener('click',e=>{if(!$('#folderpop').contains(e.target))$('#folderpop').hidden=true;});

  let dirData=null;
  const dirPost=body=>api('/api/folders',{method:'POST',body});
  async function loadDirs(){
    const box=$('#dir-list');
    try{dirData=await api('/api/folders');}catch(e){box.textContent='讀取失敗：'+e.message;return;}
    setFacts({dirs:dirData.all.length});box.textContent='';
    if(!dirData.all.length){const e=h('div','empty');e.append(h('b',null,'還沒有開放其他資料夾'),document.createTextNode('按「開放資料夾」填上這台伺服器看得到的路徑，例如掛載的共用磁碟。開放後，同仁在輸入框的加號選單按「資料夾」勾選就能用。'));box.appendChild(e);return;}
    dirData.all.forEach(f=>{
      const card=h('div','chcard'+(f.ok?'':' off')),hd=h('div','hd');hd.append(h('h3',null,f.name),h('span','pill '+(f.ok?'idle':'waiting'),f.ok?(f.write?'可以改':'只能看'):'找不到'));
      card.append(hd,h('div','ln',f.path),h('div','ln','誰可以用：'+(f.users.length?f.users.join('、'):'所有人')));
      if(!f.ok)card.appendChild(h('div','ln bad','這台伺服器現在看不到這個資料夾，可能是磁碟沒有掛上。'));
      const acts=h('div','acts');
      if(f.source==='page'){
        const ed=h('button','btn sm quiet','編輯'),del=h('button','btn sm quiet','停止開放');ed.onclick=()=>openDirForm(f);
        del.onclick=async()=>{if(!await askConfirm('停止開放「'+f.name+'」？','資料夾和裡面的檔案不會動，只是交談不能再用它，正在用的也馬上停止。','停止開放'))return;
          try{await dirPost({action:'delete',name:f.name});toast('已停止開放'+f.name);}catch(e){toast(e.message,true);}loadDirs();loadOpened('folders');};
        acts.append(ed,del);
      }else acts.appendChild(h('span','m','由xharness.toml設定，網頁上只能看'));
      card.appendChild(acts);box.appendChild(card);});
  }
  function closeDirForm(){const f=$('#dir-form');f.hidden=true;f.textContent='';}
  function openDirForm(x){
    const f=$('#dir-form');f.textContent='';f.hidden=false;f.appendChild(h('h3',null,x?'編輯「'+x.name+'」':'開放資料夾'));
    const form=document.createElement('form'),row=mcpFormRow(form);form.autocomplete='off';
    const field=(tag,props)=>Object.assign(h(tag,'field'),props);
    const path=row('路徑',field('input',{id:'dir-path',value:x?x.path:'',placeholder:'/srv/share/案件資料',spellcheck:false}),'這台伺服器上的完整路徑。裡面所有子資料夾都會一起開放。');
    const name=row('名稱',field('input',{id:'dir-name',value:x?x.name:'',maxLength:32,placeholder:'案件資料',spellcheck:false}),'同仁看到的名稱，不能有空格。輸入@名稱/ 可以直接挑裡面的檔案。');
    const write=row('可以做什麼',field('select',{id:'dir-write'}),'「可以改」代表助理能新增、修改、刪除裡面的檔案。');
    [['','只能看'],['1','可以改']].forEach(([v,t])=>{const o=h('option',null,t);o.value=v;write.appendChild(o);});write.value=x&&x.write?'1':'';
    const users=row('誰可以用',field('input',{id:'dir-users',value:x?x.users.join('、'):'',placeholder:'留空就是所有人',spellcheck:false}),'填帳號，用頓號或逗號分開。');
    const err=h('div','err'),acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary',x?'儲存':'開放');
    cancel.type='button';save.type='submit';cancel.onclick=closeDirForm;acts.append(cancel,save);form.append(err,acts);
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';save.disabled=true;
      try{await dirPost({action:'save',replace:x?x.name:'',folder:{name:name.value.trim(),path:path.value.trim(),write:write.value==='1',users:users.value.split(/[、,，\s]+/).filter(Boolean)}});
        closeDirForm();toast(x?'已儲存':'已開放，同仁在輸入框的加號選單就能選');loadDirs();loadOpened('folders');}
      catch(e2){err.textContent=e2.message;save.disabled=false;}};
    f.appendChild(form);path.focus();
  }
  $('#dir-add').onclick=()=>openDirForm(null);

  // ---- machines reached over SSH (admin) ---------------------------------------------
  const sshPost=body=>api('/api/machines',{method:'POST',body}),sshSaw={};
  const userNames=text=>text.split(/[、,，\s]+/).filter(Boolean);
  async function loadMachines(){
    const box=$('#ssh-list');let d;
    try{d=await api('/api/machines');}catch(e){box.textContent='讀取失敗：'+e.message;return;}
    setFacts({machines:d.all.length});box.textContent='';loadOpened('machines');
    if(!d.all.length){const e=h('div','empty');e.append(h('b',null,'還沒有開放其他機器'),document.createTextNode('先把執行xHarness的帳號的SSH公鑰加進那台機器，再按「加入機器」。加好後，同仁在輸入框的加號選單按「機器」勾選就能用。'));box.appendChild(e);return;}
    d.all.forEach(m=>box.appendChild(sshCard(m)));
  }
  function sshCard(m){
    const card=h('div','chcard'),hd=h('div','hd'),seen=sshSaw[m.name],acts=h('div','acts');
    hd.append(h('h3',null,m.name),h('span','pill '+(m.run?'waiting':'idle'),m.run?'可以執行指令':'只能看'));
    card.append(hd,h('div','ln',m.host+(m.port?'，埠'+m.port:'')),h('div','ln',m.dir),h('div','ln','誰可以用：'+(m.users.length?m.users.join('、'):'所有人')));
    if(seen)card.appendChild(h('div','ln'+(seen.ok?'':' bad'),seen.text));
    const btn=(text,fn)=>{const b=h('button','btn sm quiet',text);b.onclick=()=>fn(b);acts.appendChild(b);};
    const attempt=async(b,wait,work)=>{const was=b.textContent;b.disabled=true;b.textContent=wait;
      try{await work();}catch(e){sshSaw[m.name]={ok:false,text:e.message};card.replaceWith(sshCard(m));}b.disabled=false;b.textContent=was;};
    btn('試連',b=>attempt(b,'連線中…',async()=>{const r=await sshPost({action:'test',name:m.name});sshSaw[m.name]={ok:true,text:'連線正常，對方是'+r.hostname};card.replaceWith(sshCard(m));}));
    btn('確認主機金鑰',b=>attempt(b,'讀取中…',async()=>sshKeys(m,await sshPost({action:'keys',name:m.name}))));
    if(m.source==='page'){
      btn('編輯',()=>openSshForm(m));
      btn('停止開放',async()=>{if(!await askConfirm('停止開放「'+m.name+'」？','那台機器不會有任何改變，只是交談不能再連過去，正在用的也馬上停止。','停止開放'))return;
        try{await sshPost({action:'delete',name:m.name});delete sshSaw[m.name];toast('已停止開放'+m.name);}catch(e){toast(e.message,true);}loadMachines();});
    }else acts.appendChild(h('span','m','由xharness.toml設定，網頁上只能看'));
    card.appendChild(acts);return card;
  }
  function sshForm(title){const f=$('#ssh-form');f.textContent='';f.hidden=!title;if(title)f.appendChild(h('h3',null,title));return f;}
  function sshKeys(m,k){
    const f=sshForm('確認「'+m.name+'」的主機金鑰'),box=h('div','keys'),acts=h('div','acts'),cancel=h('button','btn quiet',k.known?'關閉':'取消');
    f.appendChild(h('div',k.changed?'err':'chhint',k.changed?'跟上次確認的不一樣。機器重灌過才會這樣；沒有重灌就不要繼續，可能有人冒充這台機器。'
      :k.known?'這台機器的金鑰已經確認過，跟現在讀到的一樣。':'到那台機器上執行ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub，跟下面的指紋比對，一樣才按確認。'));
    k.fingerprints.forEach(x=>box.appendChild(h('div',null,x.kind+'　'+x.print)));f.append(box,acts);
    cancel.onclick=()=>sshForm();acts.appendChild(cancel);
    if(!k.known){const ok=h('button','btn primary',k.changed?'已查證，換成新的金鑰':'指紋一樣，確認');acts.appendChild(ok);
      ok.onclick=async()=>{ok.disabled=true;try{await sshPost({action:'trust',name:m.name,fingerprints:k.fingerprints.map(x=>x.print)});sshForm();
        sshSaw[m.name]={ok:true,text:'主機金鑰已確認，按「試連」看看'};toast('已確認'+m.name+'的主機金鑰');loadMachines();}catch(e){toast(e.message,true);ok.disabled=false;}};}
    f.scrollIntoView({behavior:'smooth',block:'nearest'});
  }
  function openSshForm(x){
    const f=sshForm(x?'編輯「'+x.name+'」':'加入機器'),form=document.createElement('form'),row=mcpFormRow(form);form.autocomplete='off';
    const field=(tag,props)=>Object.assign(h(tag,'field'),props);
    const host=row('主機',field('input',{id:'ssh-host',value:x?x.host:'',placeholder:'deploy@build-server',spellcheck:false}),'帳號@位址，或伺服器上~/.ssh/config裡的名稱。對方帳號的權限就是助理能做到的範圍，請用權限最小的。');
    const port=row('連接埠',field('input',{id:'ssh-port',type:'number',min:1,max:65535,value:x&&x.port?x.port:'',placeholder:'22'}));
    const dir=row('資料夾',field('input',{id:'ssh-dir',value:x?x.dir:'',placeholder:'/srv/app',spellcheck:false}),'那台機器上的完整路徑。讀寫檔案只限這裡面，指令也從這裡開始。');
    const name=row('名稱',field('input',{id:'ssh-name',value:x?x.name:'',maxLength:32,placeholder:'測試主機',spellcheck:false}),'同仁看到的名稱，不能有空格。');
    const run=row('可以做什麼',field('select',{id:'ssh-run'}),'「可以執行指令」不受資料夾限制，每一次照交談的核准方式詢問。');
    [['','只能看資料夾裡的檔案'],['1','可以改檔案、執行指令']].forEach(([v,t])=>{const o=h('option',null,t);o.value=v;run.appendChild(o);});run.value=x&&x.run?'1':'';
    const users=row('誰可以用',field('input',{id:'ssh-users',value:x?x.users.join('、'):'',placeholder:'留空就是所有人',spellcheck:false}),'填帳號，用頓號或逗號分開。');
    const err=h('div','err'),acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary',x?'儲存':'加入');
    cancel.type='button';save.type='submit';cancel.onclick=()=>sshForm();acts.append(cancel,save);form.append(err,acts);
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';save.disabled=true;
      try{await sshPost({action:'save',replace:x?x.name:'',machine:{name:name.value.trim(),host:host.value.trim(),port:port.value,dir:dir.value.trim(),run:run.value==='1',users:userNames(users.value)}});
        sshForm();toast(x?'已儲存':'已加入，接著按「確認主機金鑰」');loadMachines();}
      catch(e2){err.textContent=e2.message;save.disabled=false;}};
    imeGuard([host,port,dir,name,users]);f.appendChild(form);host.focus();
  }
  $('#ssh-add').onclick=()=>openSshForm(null);

  // ---- plugins, their market, and agents of other companies (admin) -------------------
  const plgPost=(action,body)=>api('/api/plugins',{method:'POST',body:Object.assign({action},body)});
  const plgOn=d=>d.plugins.filter(x=>x.enabled&&!x.problem).length+d.agents.filter(a=>a.enabled&&a.found).length+d.configured.filter(x=>x.on).length;
  let plgTab='mine',plgData=null,plgSeq=0;
  const PLG_NOTE={mine:'啟用或停用後，交談從下一個請求開始套用。',market:'只有按下「市集」才會連到來源。',agent:'用它們自己的模型與帳號工作，內容會送到該公司。'};
  function plgShow(tab){
    plgTab=tab;plgForm();$('#plg-list').textContent='';$('#plg-bar').textContent='';$('#plg-note').textContent=PLG_NOTE[tab];
    document.querySelectorAll('[data-pg]').forEach(b=>b.classList.toggle('on',b.dataset.pg===tab));
    $('#plg-up').hidden=tab!=='mine';$('#plg-src').hidden=tab!=='market';loadPlugins();
  }
  function plgForm(title){const f=$('#plg-form');f.textContent='';f.hidden=!title;if(title)f.appendChild(h('h3',null,title));return f;}
  async function loadPlugins(){
    const seq=++plgSeq,box=$('#plg-list');
    try{plgData=await api('/api/plugins');}catch(e){box.textContent='讀取失敗：'+e.message;return;}
    if(seq!==plgSeq)return;
    setFacts({plugins:plgOn(plgData)});
    if(plgTab==='market'){loadMarket(seq);return;}
    box.textContent='';
    if(plgTab==='agent'){plgData.agents.forEach(a=>box.appendChild(agentCard(a)));return;}
    if(!plgData.plugins.length&&!plgData.configured.length){const e=h('div','empty');e.append(h('b',null,'還沒有外掛'),document.createTextNode('按「上傳外掛」選一個zip檔，或到「市集」加入來源。Claude Code的外掛也可以用，會取用裡面的技能與同事。'));box.appendChild(e);}
    plgData.plugins.forEach(x=>box.appendChild(plgCard(x)));
    plgData.configured.forEach(x=>{const c=h('div','chcard'+(x.on?'':' off')),hd=h('div','hd');hd.append(h('h3',null,x.id),h('span','pill '+(x.on?'idle':'skipped'),x.on?'啟用中':'已停用'));
      c.append(hd,h('div','ln','由xharness.toml設定，網頁上只能看'));box.appendChild(c);});
  }
  const plgHolds=x=>[x.skills.length?'技能：'+x.skills.join('、'):'',x.agents.length?'同事：'+x.agents.join('、'):''].filter(Boolean);
  async function plgDo(action,body,done){try{await plgPost(action,body);toast(done);}catch(e){toast(e.message,true);}loadPlugins();}
  function plgCard(x){
    const card=h('div','chcard'+(x.enabled?'':' off')),hd=h('div','hd'),acts=h('div','acts');
    hd.append(h('h3',null,x.label),h('span','pill '+(x.problem?'waiting':x.enabled?'idle':'skipped'),x.problem?'有問題':x.enabled?'啟用中':'沒有啟用'));card.appendChild(hd);
    if(x.description)card.appendChild(h('div','ln',x.description));
    plgHolds(x).forEach(t=>card.appendChild(h('div','ln',t)));
    if(x.entry)card.appendChild(h('div','ln','含有會在這台伺服器上執行的程式，權限跟xHarness一樣大。'));
    if(x.unused.length)card.appendChild(h('div','ln','不會用到裡面的'+x.unused.join('、')+'。'));
    if(x.problem)card.appendChild(h('div','ln bad',x.problem));
    card.appendChild(h('div','ln','版本'+x.version+(x.author?'，'+x.author:'')+'，'+fmtTaipei(x.installed_at)+'由'+x.installed_by+'安裝'));
    const btn=(text,fn)=>{const b=h('button','btn sm quiet',text);b.onclick=fn;acts.appendChild(b);return b;};
    if(x.enabled)btn('停用',()=>plgDo('disable',{id:x.id},'已停用'+x.label));
    else if(x.web_may_enable)btn('啟用',()=>plgDo('enable',{id:x.id},'已啟用'+x.label)).className='btn sm primary';
    else card.appendChild(h('div','ln','要啟用，請在伺服器上執行xharness plugin enable '+x.id));
    btn('移除',async()=>{if(await askConfirm('移除「'+x.label+'」？','裡面的技能、同事與工具會從所有交談消失，檔案也會刪掉。','移除'))plgDo('remove',{id:x.id},'已移除'+x.label);});
    card.appendChild(acts);return card;
  }
  async function loadMarket(seq){
    const box=$('#plg-list'),bar=$('#plg-bar');
    if(!plgData.sources.length){bar.textContent='';box.textContent='';const e=h('div','empty');e.append(h('b',null,'還沒有來源'),document.createTextNode('按「加入來源」填上外掛清單的網址。公司可以用xharness plugin pack把自己的外掛做成清單，放在內部網站上。'));box.appendChild(e);return;}
    if(!box.children.length)box.textContent='讀取清單中…';
    let d;try{d=await plgPost('market',{});}catch(e){if(seq===plgSeq)box.textContent='讀取失敗：'+e.message;return;}
    if(seq!==plgSeq)return;
    bar.textContent='';const srcs=h('div','srcs'),find=Object.assign(h('input','field'),{type:'search',placeholder:'找外掛'});find.setAttribute('aria-label','找外掛');srcs.appendChild(find);
    plgData.sources.forEach(x=>{const bad=d.problems.find(p=>p.url===x.url),n=h('span',bad?'bad':null,x.name+(bad?'：'+bad.error:'')+' '),rm=h('button','btn sm quiet','移除來源');n.title=x.url;
      rm.onclick=async()=>{if(await askConfirm('移除來源「'+x.name+'」？','已經安裝的外掛不受影響。','移除'))plgDo('source-remove',{url:x.url},'已移除'+x.name);};n.appendChild(rm);srcs.appendChild(n);});
    bar.appendChild(srcs);
    const paint=()=>{const q=find.value.trim().toLowerCase(),rows=d.offers.filter(o=>(o.label+o.id+o.description).toLowerCase().includes(q));box.textContent='';
      if(!rows.length)box.appendChild(h('div','empty',q?'沒有符合的外掛。':'來源裡沒有外掛。'));rows.forEach(o=>box.appendChild(offerCard(o)));};
    find.oninput=paint;paint();
  }
  function offerCard(o){
    const card=h('div','chcard'),hd=h('div','hd'),acts=h('div','acts');
    hd.append(h('h3',null,o.label),h('span','pill '+(o.state==='update'?'waiting':o.state==='installed'?'idle':'skipped'),{new:'還沒安裝',update:'有新版本',installed:'已安裝'}[o.state]));card.appendChild(hd);
    if(o.description)card.appendChild(h('div','ln',o.description));
    if(o.code)card.appendChild(h('div','ln','含有會在伺服器上執行的程式。'));
    card.appendChild(h('div','ln','版本'+o.version+(o.state==='update'?'，現在裝的是'+o.installed_version:'')+(o.author?'，'+o.author:'')+'，來自'+o.source_name));
    if(o.state!=='installed'){const b=h('button','btn sm primary',o.state==='update'?'更新':'安裝');acts.appendChild(b);card.appendChild(acts);
      b.onclick=async()=>{b.disabled=true;b.textContent='下載中…';
        try{const r=await plgPost('install',{source:o.source,id:o.id,version:o.version});toast(r.plugin.enabled?'已更新'+o.label:'已安裝'+o.label+'，到「已安裝」看過內容再啟用');}catch(e){toast(e.message,true);}loadPlugins();};}
    return card;
  }
  function agentCard(a){
    const card=h('div','chcard'+(a.enabled?'':' off')),hd=h('div','hd'),acts=h('div','acts'),on=a.enabled&&a.found;
    hd.append(h('h3',null,a.label),h('span','pill '+(on?'idle':a.found?'skipped':'waiting'),on?(a.write?'可以改檔案':'只能看'):a.found?'沒有啟用':'沒有安裝'));
    card.append(hd,h('div','ln','在交談裡說「請'+a.label+'做…」，助理就把那件事交給它，做完帶回答案。'),
      h('div','ln',a.found?'用這台伺服器上登入的'+a.company+'帳號，費用算在那個帳號，所有同仁共用。':'這台伺服器上找不到'+a.id+'指令。請用執行xHarness的帳號安裝並登入，再回來啟用。'));
    if(on)card.appendChild(h('div','ln','模型：'+(a.model||'照它自己的設定')+'，每次最長'+a.minutes+'分鐘'));
    const set=h('button','btn sm '+(a.enabled?'quiet':'primary'),a.enabled?'設定':'啟用');set.disabled=!a.found;set.onclick=()=>openAgentForm(a);acts.appendChild(set);
    if(a.enabled){const off=h('button','btn sm quiet','停用');off.onclick=()=>plgDo('agent',{id:a.id,form:{enabled:false,write:a.write,model:a.model,minutes:a.minutes}},'已停用'+a.label);acts.appendChild(off);}
    card.appendChild(acts);return card;
  }
  function openAgentForm(a){
    const f=plgForm((a.enabled?'設定':'啟用')+a.label),form=document.createElement('form'),row=mcpFormRow(form);form.autocomplete='off';
    f.appendChild(h('div','chhint','它讀到的檔案與你們交代的內容會送到'+a.company+'的雲端服務。確認公司規定允許再啟用。'));
    const write=row('可以做什麼',Object.assign(h('select','field'),{id:'oa-write'}),a.id==='codex'?'改檔案與執行指令都限在交談的工作目錄裡。':'只能讀寫交談工作目錄裡的檔案，不能執行指令。');
    [['','只能看檔案、回答問題'],['1','可以改工作目錄裡的檔案']].forEach(([v,t])=>{const o=h('option',null,t);o.value=v;write.appendChild(o);});write.value=a.write?'1':'';
    const model=row('模型',Object.assign(h('input','field'),{id:'oa-model',value:a.model,placeholder:'留空就照它自己的設定',spellcheck:false}));
    const minutes=row('最長幾分鐘',Object.assign(h('input','field'),{id:'oa-min',type:'number',min:1,max:120,value:a.minutes}));
    const err=h('div','err'),acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary',a.enabled?'儲存':'啟用');
    cancel.type='button';save.type='submit';cancel.onclick=()=>plgForm();acts.append(cancel,save);form.append(err,acts);
    form.onsubmit=async e=>{e.preventDefault();save.disabled=true;
      try{await plgPost('agent',{id:a.id,form:{enabled:true,write:write.value==='1',model:model.value.trim(),minutes:minutes.value}});plgForm();toast('已啟用'+a.label);loadPlugins();}
      catch(e2){err.textContent=e2.message;save.disabled=false;}};
    imeGuard([model,minutes]);f.appendChild(form);f.scrollIntoView({behavior:'smooth',block:'nearest'});
  }
  function openSourceForm(){
    const f=plgForm('加入來源'),form=document.createElement('form'),row=mcpFormRow(form);form.autocomplete='off';
    const url=row('清單網址',Object.assign(h('input','field'),{id:'ps-url',placeholder:'https://plugins.example.com/index.json',inputMode:'url',spellcheck:false}),'清單由對方維護。只加入你信任的來源，外掛的內容會影響所有同仁的助理。');
    const ca=row('對方的CA憑證',Object.assign(h('textarea','field'),{id:'ps-ca',rows:3,spellcheck:false,placeholder:'-----BEGIN CERTIFICATE-----'}),'只有對方用自建CA才要填。');
    const err=h('div','err'),acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary','加入');
    cancel.type='button';save.type='submit';cancel.onclick=()=>plgForm();acts.append(cancel,save);form.append(err,acts);
    form.onsubmit=async e=>{e.preventDefault();save.disabled=true;err.textContent='';
      try{const r=await plgPost('source-add',{url:url.value.trim(),ca_pem:ca.value});plgForm();toast('已加入'+r.name);loadPlugins();}catch(e2){err.textContent=e2.message;save.disabled=false;}};
    imeGuard([url]);f.appendChild(form);url.focus();
  }
  document.querySelectorAll('[data-pg]').forEach(b=>b.onclick=()=>plgShow(b.dataset.pg));
  $('#plg-src').onclick=openSourceForm;
  $('#plg-up').onclick=()=>$('#plg-file').click();
  $('#plg-file').onchange=async()=>{
    const input=$('#plg-file'),file=input.files[0];if(!file)return;
    if(file.size>20e6){toast('外掛壓縮檔最大20MB。',true);input.value='';return;}
    try{const data=await new Promise((ok,no)=>{const r=new FileReader();r.onload=()=>ok(r.result.split(',')[1]||'');r.onerror=()=>no(new Error('讀不到這個檔案'));r.readAsDataURL(file);});
      const r=await plgPost('upload',{name:file.name,data});toast(r.plugin.enabled?'已更新'+r.plugin.label:'已安裝'+r.plugin.label+'，看過內容再按「啟用」');}
    catch(e){toast(e.message,true);}
    input.value='';loadPlugins();
  };

  async function loadTools(){
    const box=$('#rv-tools');box.textContent='';
    try{
      const tl=await api('/api/tools');
      box.appendChild(h('div','muted',tl.tools.length+'個工具・沙箱'+(tl.sandbox||'未啟用')+(tl.mcp_servers.length?'・MCP：'+tl.mcp_servers.map(sv=>sv.name+'（'+sv.tools+(sv.ok?'':'，未啟動')+'）').join('、'):'')));
      try{const sk=await api('/api/skills');
        box.appendChild(h('div','sub','技能（'+sk.length+'）'));
        if(!sk.length)box.appendChild(h('div','muted','還沒有技能。把含SKILL.md的資料夾放進 .xharness/skills/，模型就會在任務符合時自己載入。'));
        sk.forEach(k=>{const d=h('div','tool'),n=h('div','tn',k.name);n.appendChild(h('span','tag ro',k.source));d.append(n,h('div','td',k.description));box.appendChild(d);});
      }catch(e){}
      if((tl.hooks||[]).length||tl.notify){box.appendChild(h('div','sub','Hooks（'+tl.hooks.length+'）'));
        tl.hooks.forEach(k=>{const d=h('div','tool'),n=h('div','tn',k.event);n.appendChild(h('span','tag ro',k.matcher));d.append(n,h('div','td','來源：'+k.source));box.appendChild(d);});
        if(tl.notify)box.appendChild(h('div','muted','每個任務結束後會通知外部程式（notify）。'));}
      if((tl.language_servers||[]).length){box.appendChild(h('div','sub','語言伺服器'));
        tl.language_servers.forEach(l=>{const d=h('div','tool');d.append(h('div','tn',l.name),h('div','td',l.extensions.join('、')));box.appendChild(d);});}
      [['會改東西（走審批）',t=>t.mutating],['唯讀',t=>!t.mutating]].forEach(([label,test])=>{
        const list=tl.tools.filter(test);if(!list.length)return;box.appendChild(h('div','sub',label));
        list.forEach(t=>{const d=h('div','tool'),n=h('div','tn',t.name);n.appendChild(h('span','tag'+(t.mutating?'':' ro'),t.source==='mcp'?'MCP・'+t.server:'內建'));
          d.append(n,h('div','td',t.description));d.title=t.description;box.appendChild(d);});
      });
    }catch(e){box.appendChild(h('div','muted','讀取失敗：'+e.message));}
  }
  async function loadMemory(){
    const box=$('#rv-memory');box.textContent='';
    try{
      const mem=await api('/api/memory');
      if(!mem.length){const e=h('div','empty');e.append(h('b',null,'還沒有記憶'),document.createTextNode('agent用記憶工具記下的事會出現在這裡，標示多久沒確認過。'));box.appendChild(e);return;}
      let last=null;
      mem.forEach(m=>{if(m.topic!==last){last=m.topic;box.appendChild(h('div','sub','主題：'+m.topic));}
        const d=h('div','tool');d.appendChild(h('div','tn',m.name));
        const meta=m.kind+(m.updated?'・'+m.updated.slice(0,10):'')+(m.stale?'・'+m.age_days+'天沒確認':'');
        const td=h('div','td',m.description+'（'+meta+'）');if(m.stale)td.classList.add('stale');d.appendChild(td);box.appendChild(d);});
    }catch(e){box.appendChild(h('div','muted','讀取失敗：'+e.message));}
  }

  // ---- uploads ----------------------------------------------------------------------
  let uploadsOn=false;
  const queued=[];
  async function uploadFiles(fileList){
    const list=[...fileList];
    if(!list.length)return;
    if(!uploadsOn){toast('這台伺服器沒有啟用帳號，只能附加圖片；文件請放進工作目錄後用@檔名引用。',true);return;}
    const form=new FormData();
    list.forEach(f=>form.append('file',f,f.name));
    hint.textContent='上傳中：'+list.map(f=>f.name).join('、');
    try{
      const headers={'X-XHarness-Client':'1'};      // no Content-Type: the browser adds the boundary
      if(token)headers['Authorization']='Bearer '+token;
      const r=await fetch('/api/files',{method:'POST',headers,body:form});
      const d=await r.json().catch(()=>({}));
      if(r.status===401){token=null;saveToken();showGate(true,d.auth==='users'?'users':'token');return;}
      (d.refused||[]).forEach(item=>toast('沒有上傳'+item.name+'：'+item.reason,true));
      const stored=d.stored||[];
      if(stored.length){stored.forEach(f=>queued.push(f));renderQueued();loadFiles();
        hint.textContent='已上傳'+stored.length+'個檔案，送出時會一併告訴agent。';}
      else{hint.textContent='';if(!d.refused||!d.refused.length)toast('上傳失敗：'+(d.error||('HTTP '+r.status)),true);}
    }catch(err){hint.textContent='';toast('上傳失敗：'+err.message,true);}
  }
  function renderQueued(){
    const box=$('#queued');box.textContent='';
    pendingImages.forEach((img,index)=>{const c=h('span','imgchip');const im=document.createElement('img');im.src=img.url;im.alt=img.name;
      const x=h('button');x.appendChild(icon('x'));x.title='不要附這張圖';x.setAttribute('aria-label','移除'+img.name);
      x.onclick=()=>{URL.revokeObjectURL(img.url);pendingImages.splice(index,1);renderQueued();};c.append(im,x);box.appendChild(c);});
    queued.forEach((f,index)=>{
      const chip=h('span','qfile');chip.appendChild(h('span',null,f.name+'（'+humanSize(f.bytes)+'）'));
      const drop=h('button');drop.appendChild(icon('x'));drop.title='不要附這個檔案';drop.setAttribute('aria-label','移除'+f.name);
      drop.onclick=()=>{queued.splice(index,1);renderQueued();};chip.appendChild(drop);box.appendChild(chip);
    });
  }
  function takeQueued(){
    if(!queued.length)return '';
    const lines=queued.map(f=>'- '+f.path).join('\n');
    queued.length=0;renderQueued();
    return '\n\n上傳的檔案（用read讀取）：\n'+lines;
  }
  const IMAGE_TYPES=['image/png','image/jpeg','image/webp','image/gif'];
  function canSee(){const p=models.providers.find(x=>x.name===(shownProvider||models.default));return (p&&p.vision)||!!models.describer;}
  async function addImages(files){
    for(const f of files){
      if(pendingImages.length>=4){toast('一則訊息最多4張圖片',true);break;}
      if(f.size>5*1024*1024){toast(f.name+'超過5 MB',true);continue;}
      const data=await new Promise((ok,bad)=>{const r=new FileReader();r.onload=()=>ok(String(r.result).split(',')[1]);r.onerror=bad;r.readAsDataURL(f);});
      pendingImages.push({name:f.name||'image.png',type:f.type,data,url:URL.createObjectURL(f)});
    }
    renderQueued();
    if(pendingImages.length&&!canSee())toast('目前的模型看不懂圖片，也沒有設定描述圖片的模型；送出後模型會告訴你它看不到。',true);
  }
  async function takeFiles(list){
    const files=[...list],images=files.filter(f=>IMAGE_TYPES.includes(f.type)),others=files.filter(f=>!IMAGE_TYPES.includes(f.type));
    if(images.length)await addImages(images);
    if(others.length)uploadFiles(others);
  }
  $('#file-input').onchange=e=>{takeFiles(e.target.files);e.target.value='';};
  input.addEventListener('paste',e=>{const items=[...(e.clipboardData&&e.clipboardData.files||[])].filter(f=>IMAGE_TYPES.includes(f.type));
    if(items.length){e.preventDefault();addImages(items);}});
  ['dragenter','dragover'].forEach(type=>composer.addEventListener(type,e=>{e.preventDefault();composer.classList.add('over');}));
  ['dragleave','drop'].forEach(type=>composer.addEventListener(type,e=>{
    e.preventDefault();if(type==='drop'||!composer.contains(e.relatedTarget))composer.classList.remove('over');}));
  composer.addEventListener('drop',e=>{if(e.dataTransfer&&e.dataTransfer.files)takeFiles(e.dataTransfer.files);});
  // ---- dispatch desk, a group's work, rules --------------------------------------------
  // The person directs: work goes to a group's members, and only what no rule settles comes
  // back as a decision. Polled parts are updated in place, keyed, so nothing typed is lost.
  const MSTATE={running:'處理中',waiting:'等你判斷',idle:'空閒'};
  let leadFailed=false,workItems=[],pendQ={},pendA={},rulesApplied={},ruleCache=null,lastAnswer='',lastRequest='',madeFiles=[],convView='log',selItem=null,deskTimer=null,workRaf=0;
  const HOME=()=>window.innerWidth>=900?'desk':'chat';
  async function loadRules(){try{ruleCache=await api('/api/rules');}catch(e){ruleCache=ruleCache||{items:[],groups:[],admin:false};}return ruleCache;}
  function ruleText(id){const r=ruleCache&&ruleCache.items.find(x=>x.id===id);return r?r.text:'';}
  function setDeskBadge(n){const b=$('#desk-cnt');b.hidden=!n;b.textContent=n||'';const r=$('#rail-badge');r.hidden=!n;r.textContent=n||'';setFacts({waiting:n});}
  function syncKeyed(box,items,keyOf,make,empty){
    const want=new Set(items.map(keyOf));
    [...box.children].forEach(c=>{if(c.dataset.key==='_empty'?items.length:!want.has(c.dataset.key))c.remove();});
    const have=new Set([...box.children].map(c=>c.dataset.key));
    items.forEach(it=>{const k=keyOf(it);if(!have.has(k)){const n=make(it);n.dataset.key=k;box.appendChild(n);}});
    if(!items.length&&empty&&!box.querySelector('[data-key="_empty"]')){const e=empty();e.dataset.key='_empty';box.appendChild(e);}
  }
  function syncSig(box,items,keyOf,sigOf,make){
    const nodes=new Map([...box.children].map(c=>[c.dataset.key,c]));
    items.forEach((it,i)=>{const k=keyOf(it),sig=sigOf(it);let n=nodes.get(k);
      if(!n||n.dataset.sig!==sig){const m=make(it);m.dataset.key=k;m.dataset.sig=sig;if(n)n.replaceWith(m);n=m;}
      nodes.delete(k);if(box.children[i]!==n)box.insertBefore(n,box.children[i]||null);});
    nodes.forEach(n=>n.remove());
  }
  function countsBar(c,total){
    const bar=h('div','wbar');total=total||0;
    [['d','done'],['r','running'],['w','waiting'],['f','failed']].forEach(([cls,k])=>{const i=h('i',cls);i.style.width=(total?(c[k]||0)/total*100:0)+'%';bar.appendChild(i);});
    return bar;
  }
  function mateOf(n){return mateData.items.find(m=>m.name===n)||{name:n};}
  function peopleOf(chat){return chat&&chat.kind==='group'?[chat.lead].concat(chat.members||[]).filter((n,i,a)=>n&&a.indexOf(n)===i):[];}

  // One decision: a member's question or a request for permission. Picking an option answers at once,
  // unless "keep it as a rule" is ticked: then the pick fills the rule and the person sends it.
  function decideCard(d,convId,onSent){
    const card=h('div','dcard'),from=h('div','from'),err=h('div','err');
    let who=d.who?'組員「'+d.who+'」':'',body=d.question||'',tool='';
    if(d.kind==='approval'){
      const m=/^\[([^\]\n]+)\]\s*/.exec(d.summary||'');who=m?'組員「'+m[1]+'」':'';body=m?d.summary.slice(m[0].length):(d.summary||'');
      const t=/^([A-Za-z_][\w.-]*):\s*/.exec(body);if(t){tool=t[1];body=body.slice(t[0].length);}
    }
    if(view==='desk'&&d.title)from.appendChild(h('b',null,d.title));
    [who,d.about,d.kind==='approval'?(tool?'要用'+tool+'，需要你許可':'需要你許可'):''].filter(Boolean).forEach(x=>from.appendChild(h('span',null,x)));
    card.append(from,h(d.kind==='approval'?'pre':'div',d.kind==='approval'?'q code':'q',body));
    if(d.kind==='approval'){
      const o=h('div','opts'),y=h('button','opt pick','允許'),n=h('button','opt','拒絕');
      const go=async allow=>{y.disabled=n.disabled=true;err.textContent='';
        try{await api('/api/conversations/'+convId+'/approvals',{method:'POST',body:{id:d.id,allow}});if(onSent)onSent();}
        catch(e){y.disabled=n.disabled=false;err.textContent='送出失敗：'+e.message;}};
      y.onclick=()=>go(true);n.onclick=()=>go(false);o.append(y,n);card.append(o,err);return card;
    }
    const opts=h('div','opts'),own=h('div','own'),field=h('input','field'),go=h('button','btn sm','送出');
    field.placeholder='或用自己的話回答';field.setAttribute('aria-label','自己輸入回答');field.maxLength=4000;own.append(field,go);
    const keepL=h('label','keep'),keep=h('input');keep.type='checkbox';keepL.append(keep,document.createTextNode('這次的決定要記成規則（先勾，再選做法）'));
    const box=h('div','rulebox'),rt=h('textarea','field'),scope=h('div','scope'),save=h('button','btn sm primary','送出並記成規則');
    box.hidden=true;rt.maxLength=300;rt.rows=2;rt.setAttribute('aria-label','規則內容');
    let sc='group',picked='';
    if(d.chat&&d.chat.kind==='group'){
      const sel=h('span','chipsel'),a=h('button','on','只用在「'+d.chat.name+'」'),b=h('button',null,'所有群組');
      a.onclick=()=>{sc='group';a.classList.add('on');b.classList.remove('on');};
      b.onclick=()=>{sc='all';b.classList.add('on');a.classList.remove('on');};
      sel.append(a,b);scope.append(document.createTextNode('適用：'),sel);
    }
    scope.append(h('span','grow'),save);
    box.append(rt,scope,h('div','hintline','規則會接上你選的做法；送出前可以改寫。'));
    const stem='遇到「'+String(body).replace(/[？?]\s*$/,'').slice(0,200)+'」時：';
    keep.onchange=()=>{box.hidden=!keep.checked;if(keep.checked){if(!rt.value)rt.value=stem+picked;rt.focus();}};
    const controls=()=>[...card.querySelectorAll('button,input')];
    const send=async answer=>{
      answer=(answer||'').trim();if(!answer){err.textContent=keep.checked?'先選一個做法，或在上面寫你的回答':'';return;}
      const rule=keep.checked?{text:rt.value.trim(),scope:sc}:null;
      if(rule&&!rule.text){err.textContent='請寫下規則的內容';return;}
      controls().forEach(x=>x.disabled=true);err.textContent='';
      try{const r=await api('/api/conversations/'+convId+'/answers',{method:'POST',body:rule?{id:d.id,answer,rule}:{id:d.id,answer}});
        if(r.rule){toast('已記成規則'+r.rule.id+'，之後組員照辦');ruleCache=null;}if(onSent)onSent();}
      catch(e){controls().forEach(x=>x.disabled=false);err.textContent='送出失敗：'+e.message;}
    };
    (d.options||[]).forEach(o=>{const b=h('button','opt',o.label);if(o.description)b.title=o.description;
      b.onclick=()=>{if(!keep.checked){send(o.label);return;}
        picked=o.label;opts.querySelectorAll('.opt').forEach(x=>x.classList.toggle('pick',x===b));
        if(!rt.value||rt.value.startsWith(stem))rt.value=stem+o.label;};
      opts.appendChild(b);});
    go.onclick=()=>send(field.value);imeSafeEnter(field,()=>send(field.value));
    save.onclick=()=>send(picked||field.value);imeSafeEnter(rt,()=>save.click());
    card.append(keepL,opts,own,box,err);return card;
  }

/*desk.js*/
  async function openById(convId,session){
    try{let c=liveConvs.find(x=>x.id===convId);
      if(!c){liveConvs=await api('/api/conversations');c=liveConvs.find(x=>x.id===convId);}
      if(c){await openConversation(c);markSeen(session);return;}
      if(session)await newConversation(session);
    }catch(e){toast(e.message,true);}
  }
  $('#desk-group').onclick=()=>openGroupForm();
  $('#desk-new').onclick=()=>newConversation();

  // ---- a group's work, in the conversation
  function seedWork(c){workItems=(c.work||[]).map(w=>Object.assign({},w));rulesApplied=Object.assign({},c.rules_applied||{});
    if(Object.keys(rulesApplied).length&&!ruleCache)loadRules().then(workChanged);}
  function clearWork(){leadFailed=false;workItems=[];pendQ={};pendA={};rulesApplied={};lastAnswer='';lastRequest='';madeFiles=[];selItem=null;$('#workview').textContent='';}
  function setConvView(v){convView=v;document.body.classList.toggle('work-on',inGroup()&&v==='work');
    $('#conv-seg').querySelectorAll('button').forEach(b=>b.classList.toggle('on',b.dataset.cv===v));if(v==='work')workChanged();else toBottom(true);}
  $('#conv-seg').querySelectorAll('button').forEach(b=>b.onclick=()=>setConvView(b.dataset.cv));
  function groupMode(){const g=inGroup();$('#conv-seg').hidden=!g;if(g)setConvView('log');else document.body.classList.remove('work-on');}
  function workChanged(){if(!inGroup()||workRaf)return;workRaf=requestAnimationFrame(()=>{workRaf=0;renderWork();});}
  function deskEvent(ev){
    const t=ev.type;
    if(t==='work'){const i=workItems.findIndex(w=>w.id===ev.id);const w=Object.assign({},ev);delete w.type;delete w.seq;if(i<0)workItems.push(w);else workItems[i]=w;}
    else if(t==='question')pendQ[ev.id]=ev;
    else if(t==='question_resolved')delete pendQ[ev.id];
    else if(t==='approval_request')pendA[ev.id]=ev;
    else if(t==='approval_resolved')delete pendA[ev.id];
    else if(t==='rules_applied'){rulesApplied=ev.counts||{};if(Object.keys(rulesApplied).some(id=>!ruleText(id)))loadRules().then(workChanged);}
    else if(t==='rule_added'){if(ruleCache&&ev.rule)ruleCache.items.push(ev.rule);}
    else if(t==='user'){leadFailed=false;lastAnswer='';madeFiles=[];if(!ev.keep_work){lastRequest=ev.text||'';workItems=[];}}
    else if(t==='error')leadFailed=true;
    else if(t==='history'){if(ev.role==='user')lastRequest=ev.text||'';else if(ev.role==='assistant')lastAnswer=ev.text||'';}
    else if(t==='done'){if(ev.answer||assistantText)lastAnswer=ev.answer||assistantText;}
    else if(!['delta','tool_start','tool_end','error','subagent_step'].includes(t))return;
    if(t==='delta'||t==='tool_start')return;
    workChanged();
  }
  function wvPart(id,cls,parent){let n=document.getElementById(id);if(!n){n=h('div',cls);n.id=id;parent.appendChild(n);}return n;}
  function setText(el,text){if(el.textContent!==text)el.textContent=text;}
  function renderWork(){
    const box=$('#workview'),chat=currentChat;if(!chat||chat.kind!=='group')return;
    if(!box.firstChild){
      const head=h('div','wv-head'),row=h('div','row'),tx=h('div');
      tx.style.minWidth='0';tx.style.flex='1';
      tx.append(h('div','eyebrow'),h('h2'),h('div','lead'));
      const k=h('div','wv-kpi');[['done','已完成'],['running','處理中'],['waiting','等你判斷'],['failed','沒做完']].forEach(([key,l])=>{const d=h('div');d.dataset.k=key;d.append(h('b',null,'0'),h('span',null,l));k.appendChild(d);});
      row.append(tx,k);head.append(row,countsBar({},0));
      const grid=h('div','wv-grid'),main=h('div'),side=h('div');
      const ans=h('div','wv-box');ans.id='wv-answer-box';ans.append(h('div','sect'),h('div','wv-answer'));ans.firstChild.append(h('h2',null,'組長的答覆'),h('span','m','整合組員交回的成果'));
      const mates=h('div','wv-box');mates.append(h('div','sect'),h('div','wv-mates'));mates.firstChild.append(h('h2',null,'誰在做什麼'),h('span','m','組長拆工作、派給組員；組員各做一件，同時進行'));
      const items=h('div','wv-box');items.id='wv-items-box';items.append(h('div','sect'),h('div','wv-items'),h('div','wv-legend'),h('div','wv-detail'));
      items.firstChild.append(h('h2',null,'每一件工作'),h('span','m','一格一件，點格子看交辦內容'));
      [['done','完成'],['running','處理中'],['waiting','等你判斷'],['failed','沒做完']].forEach(([k,l])=>{const s=h('span');const i=h('i','wsq '+k);i.style.cursor='default';s.append(i,document.createTextNode(l));items.children[2].appendChild(s);});
      items.lastChild.hidden=true;
      const redo=h('div','wv-box wv-redo');redo.id='wv-redo';redo.hidden=true;
      const rb=h('button','btn primary','用組員的成果重新整合');rb.onclick=reintegrate;
      redo.append(h('div','sect'),rb);redo.firstChild.append(h('h2',null,'組長沒有完成整合'),h('span','m'));
      main.append(redo,ans,mates,items);
      const wait=h('div','dq'),rules=h('div','wv-box');
      wait.append(h('div','sect'),h('div'));wait.firstChild.append(h('h2',null,'等你判斷'),h('span','m','只有規則沒寫到的才來這裡'));wait.lastChild.id='wv-wait';
      rules.id='wv-rules-box';rules.append(h('div','sect'),h('div'));rules.firstChild.append(h('h2',null,'照規則辦的'),h('span','m','過去的判斷，組員直接照辦'));
      side.append(wait,rules);grid.append(main,side);box.append(head,grid);
    }
    const c={done:0,running:0,waiting:0,failed:0};workItems.forEach(w=>{c[w.state in c?w.state:'failed']++;});
    const pend=Object.keys(pendQ).length+Object.keys(pendA).length,total=workItems.length;
    const head=box.querySelector('.wv-head'),tx=head.querySelector('.row>div');
    setText(tx.children[0],'「'+chat.name+'」・組長'+(chat.lead||''));
    setText(tx.children[1],lastRequest?plainText(lastRequest).slice(0,140):'還沒有交代工作');
    let lead;
    if(running)lead=c.running+c.waiting?'組長已派出'+total+'件，交回'+(c.done+c.failed)+'件'+(pend?'；'+pend+'件等你判斷':''):total?'組長正在檢查、整合組員交回的成果':'組長正在拆工作、分派給組員';
    else lead=total?'做完了：'+total+'件工作，'+c.done+'件完成'+(c.failed?'、'+c.failed+'件沒做完':''):'在下方輸入框交代一件事，組長會拆開分給組員。';
    setText(tx.children[2],lead);
    head.querySelectorAll('.wv-kpi>div').forEach(d=>{const v=String(d.dataset.k==='waiting'?Math.max(pend,c.waiting):c[d.dataset.k]);setText(d.firstChild,v);d.classList.toggle('you',d.dataset.k==='waiting'&&v!=='0');});
    head.querySelectorAll('.wbar i').forEach((i,n)=>{const k=['done','running','waiting','failed'][n];i.style.width=(total?c[k]/total*100:0)+'%';});
    const saved=workItems.filter(w=>w.file),broken=!running&&total>0&&(!lastAnswer||lastAnswer.startsWith('[stopped')||leadFailed);
    const redo=$('#wv-redo');redo.hidden=!(broken&&saved.length);
    if(!redo.hidden)setText(redo.querySelector('.m'),'組員交回的'+saved.length+'件成果都已存檔，不必重做；按下面的按鈕，組長只讀這些成果重新整合。');
    const ans=$('#wv-answer-box');ans.hidden=running||!lastAnswer||broken;
    if(!ans.hidden&&ans.dataset.sig!==lastAnswer){ans.dataset.sig=lastAnswer;const a=ans.lastChild;a.textContent='';if(madeFiles.length)a.appendChild(fileRows(madeFiles));a.appendChild(md(lastAnswer));linkFiles(a);}
    const people=peopleOf(chat).map(n=>{
      const mine=workItems.filter(w=>w.who===n),cur=[...mine].reverse().find(w=>w.state==='running'||w.state==='waiting');
      const lead=n===chat.lead,state=cur?cur.state:(lead&&running?'running':'idle'),card=Object.values(cards).reverse().find(c=>c.name===n&&c.state==='running');
      return {n,lead,state,task:cur?(card?card.doing+'・'+cur.task:cur.task):(lead?(running?(c.running+c.waiting?'等組員交回成果':'調度與整合'):'等你交代'):(mine.length?'交回'+mine.filter(w=>w.state==='done').length+'件':'還沒派到工作')),
        done:mine.filter(w=>w.state==='done').length,all:mine.length};});
    syncSig(box.querySelector('.wv-mates'),people,p=>p.n,p=>JSON.stringify(p),p=>{
      const m=mateOf(p.n),d=h('div','wv-mate'),hd=h('div','hd'),nm=h('div');nm.style.minWidth='0';nm.style.flex='1';
      nm.append(h('div','nm',p.n+(p.lead?'（組長）':'')),h('div','ds',m.description||''));
      hd.append(avatar(m.avatar,34),nm,h('span','sp '+p.state,MSTATE[p.state]));
      d.append(hd,h('div','now',p.task+(p.all&&!p.lead?'・完成'+p.done+'/'+p.all:'')));return d;});
    const ib=$('#wv-items-box');ib.hidden=!total;
    const sq=ib.querySelector('.wv-items');
    workItems.forEach((w,i)=>{let b=sq.children[i];
      if(!b){b=h('button','wsq');b.onclick=()=>{selItem=workItems[i]&&workItems[i].id;workChanged();};sq.appendChild(b);}
      const cls='wsq '+w.state+(selItem===w.id?' sel':'');if(b.className!==cls)b.className=cls;
      const tip=fill('第%s件・',w.id)+w.who+'・'+({running:'處理中',waiting:'等你判斷',done:'完成',failed:'沒做完'}[w.state]||w.state);
      if(b.title!==tip){b.title=tip;b.setAttribute('aria-label',tip);}});
    while(sq.children.length>workItems.length)sq.lastChild.remove();
    const det=ib.querySelector('.wv-detail'),sel=workItems.find(w=>w.id===selItem);det.hidden=!sel;
    if(sel){const sig=[sel.id,sel.state,sel.about,sel.interrupted,(sel.answer||'').length].join('|');
      if(det.dataset.sig!==sig){det.dataset.sig=sig;det.textContent='';
        det.appendChild(h('div','wd-task',fill('第%s件・交給「',sel.id)+sel.who+'」'+(sel.about?'・'+sel.about:'')+(sel.interrupted?'（服務重開時中斷）':'')+'\n'+sel.task));
        if(sel.answer){const r=h('div','wd-result');r.append(h('div','wd-h','「'+sel.who+'」交回的成果'+(sel.file?'・已存成'+sel.file:'')),md(sel.answer));det.appendChild(r);}}}
    const waits=Object.values(pendQ).map(q=>Object.assign({kind:'question',chat},q)).concat(Object.values(pendA).map(a=>Object.assign({kind:'approval',chat},a)));
    syncKeyed($('#wv-wait'),waits,x=>x.kind+':'+x.id,x=>decideCard(x,conv,null),()=>h('div','dq-empty','組員目前都照規則在做，沒有要你決定的事。'));
    const used=Object.entries(rulesApplied).sort((a,b)=>b[1]-a[1]);const rb=$('#wv-rules-box');rb.hidden=!used.length;
    syncSig(rb.lastChild,used,u=>u[0],u=>u.join(':')+ruleText(u[0]),u=>{const d=h('div','wv-rule');d.append(h('b',null,u[0]),h('span',null,ruleText(u[0])||'（規則已刪除）'),h('span','x','照辦'+u[1]+'次'));return d;});
  }
  async function reintegrate(){
    if(running||!conv)return;
    const files=workItems.filter(w=>w.file).map(w=>fill('- 第%s件「',w.id)+w.who+'」：'+w.file).join('\n');
    const text='上一次整合沒有完成。組員的成果都已存檔，請直接讀下面這些檔案，整合成一份答覆，說明每位組員做了哪一塊；不要再派工作給組員。\n'+files;
    try{await api('/api/conversations/'+conv+'/messages',{method:'POST',body:{text,keep_work:true}});}catch(e){toast(e.message,true);}
  }
  function plainText(t){return String(t||'').replace(/[`*#>\[\]]|\b_+|_+\b/g,'').replace(/\s+/g,' ').trim();}

  // ---- rules page
  let ruleFilter='all',ruleGroup='';
  function fmtDay(ts){return ts?new Date(ts*1000).toLocaleDateString('zh-TW',{timeZone:'Asia/Taipei'}):'';}
  async function renderRules(){
    const data=await loadRules(),list=$('#rule-list'),sel=$('#rule-group');
    const groups=[...new Set(data.groups.concat(...data.items.map(r=>r.groups||[])))].sort();
    const keep=sel.value;sel.textContent='';sel.appendChild(h('option',null,'所有群組')).value='';
    groups.forEach(g=>{const o=h('option',null,g);o.value=g;sel.appendChild(o);});sel.value=groups.includes(keep)?keep:'';ruleGroup=sel.value;
    const shown=data.items.filter(r=>(ruleFilter==='mine'?r.mine:ruleFilter==='off'?r.active===false:true)&&(!ruleGroup||!(r.groups||[]).length||(r.groups||[]).includes(ruleGroup)))
      .sort((a,b)=>(b.active!==false)-(a.active!==false)||(b.hits||0)-(a.hits||0));
    setText($('#rule-count'),'共'+data.items.length+'條，顯示'+shown.length+'條');
    list.textContent='';
    if(!shown.length){list.appendChild(h('div','dempty',data.items.length?'沒有符合篩選的規則。':'還沒有規則。組員在「等你判斷」問你時，勾「以後同樣情況照這樣辦」，你的判斷就會記在這裡；也可以按「新增規則」直接寫。'));return;}
    const head=h('div','rrow rhead');['編號','規則與適用群組','誰定的、從哪次判斷來','用了幾次',''].forEach(x=>head.appendChild(h('div',null,x)));list.appendChild(head);
    shown.forEach(r=>list.appendChild(ruleRow(r,groups)));
  }
  function ruleRow(r,groups){
    const row=h('div','rrow'+(r.active===false?' off':'')),body=h('div'),gc=h('div','gchips');
    body.append(h('div','rt',r.text));(r.groups&&r.groups.length?r.groups:['所有群組']).forEach(g=>gc.appendChild(h('span',null,g)));
    if(r.active===false)gc.appendChild(h('span',null,'已停用'));body.appendChild(gc);
    const src=h('div');src.append(h('div',null,(r.author||'本機操作者')+'・'+fmtDay(r.created)));
    if(r.edited_by)src.appendChild(h('div','src',r.edited_by+'於'+fmtDay(r.updated)+'改過'));
    const s=r.source||{};if(s.chat||s.about)src.appendChild(h('div','src','從'+(s.chat?'「'+s.chat+'」':'')+(s.about?s.about:'')+'的判斷來'+(s.answer?'：'+s.answer:'')));
    const use=h('div');use.append(h('div',null,(r.hits||0)+'次'));if(r.last_used)use.appendChild(h('div','meta','上次'+ago(r.last_used)));
    const acts=h('div','acts');
    if(r.can_edit){
      const e=h('button','linkbtn','修改'),t=h('button','linkbtn',r.active===false?'啟用':'停用'),d=h('button','linkbtn','刪除');
      e.onclick=()=>row.replaceWith(ruleForm(r,groups));
      t.onclick=()=>saveRule({action:'update',id:r.id,active:r.active===false},t);
      d.onclick=async()=>{if(await askConfirm('刪除規則'+r.id+'？','刪掉後組員不會再照這條辦，套用次數也一起刪除，不能復原。若只是暫時不用，請改按「停用」。','刪除'))saveRule({action:'delete',id:r.id},d);};
      acts.append(e,t,d);
    }
    row.append(h('div','rid',r.id),body,src,use,acts);return row;
  }
  async function saveRule(body,btn,errEl){
    if(btn)btn.disabled=true;
    try{await api('/api/rules',{method:'POST',body});ruleCache=null;await renderRules();return true;}
    catch(e){if(btn)btn.disabled=false;if(errEl)errEl.textContent=e.message;else toast(e.message,true);return false;}
  }
  function ruleForm(r,groups){
    const f=h('div','rform'),t=h('textarea','field'),gp=h('div','gpick'),err=h('div','err'),acts=h('div','acts');
    t.rows=2;t.maxLength=300;t.value=r?r.text:'';t.placeholder='例：小額差異100元以內，視為四捨五入，照付';t.setAttribute('aria-label','規則內容');
    const allL=h('label'),all=h('input');all.type='checkbox';all.checked=!r||!(r.groups||[]).length;allL.append(all,document.createTextNode('所有群組'));gp.append(h('span',null,'適用：'),allL);
    const boxes=[...new Set(groups.concat(r?r.groups||[]:[]))].map(g=>{const l=h('label'),c=h('input');c.type='checkbox';c.value=g;c.checked=!!(r&&(r.groups||[]).includes(g));l.append(c,document.createTextNode(g));gp.appendChild(l);return c;});
    const sync=()=>boxes.forEach(b=>{b.disabled=all.checked;});all.onchange=sync;sync();
    const cancel=h('button','btn','取消'),ok=h('button','btn primary',r?'儲存':'新增');
    cancel.onclick=()=>{if(r)renderRules();else $('#rule-form').textContent='';};
    ok.onclick=async()=>{const gs=all.checked?[]:boxes.filter(b=>b.checked).map(b=>b.value);
      if(!all.checked&&!gs.length){err.textContent='請勾選適用的群組，或勾「所有群組」';return;}
      if(await saveRule(r?{action:'update',id:r.id,text:t.value,groups:gs}:{action:'add',text:t.value,groups:gs},ok,err)&&!r)$('#rule-form').textContent='';};
    acts.append(cancel,ok);f.append(h('div','sect'),t,gp,err,acts);f.firstChild.append(h('h2',null,r?'修改規則'+r.id:'新增規則'),h('span','m','組長與組員做事前會先看到這條'));
    setTimeout(()=>t.focus(),0);return f;
  }
  $('#rule-add').onclick=async()=>{const data=await loadRules();const box=$('#rule-form');box.textContent='';
    box.appendChild(ruleForm(null,[...new Set(data.groups.concat(...data.items.map(r=>r.groups||[])))].sort()));};
  $('#rule-seg').querySelectorAll('button').forEach(b=>b.onclick=()=>{ruleFilter=b.dataset.rf;$('#rule-seg').querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));renderRules();});
  $('#rule-group').onchange=()=>{ruleGroup=$('#rule-group').value;renderRules();};

  // ---- action plans -----------------------------------------------------------------------------
  // A meeting ends in a draft; the convener fixes what the program flagged and issues it. Each owner
  // works their steps in order, ticks the completion criteria, or says where they are stuck.
  const PKIND={plan:'會議產出的計畫草稿，確認後發出',step:'輪到你做的步驟',returned:'組員交回結果，等你確認',stuck:'有步驟卡住了',lost:'交給組員的步驟中斷了，要重新交辦',meeting:'會議沒有產出計畫'};
  const PMODES=[['roundtable','圓桌討論：每人輪流發言'],['review','審查：第一位寫，其他人審'],['debate','辯論：正反兩方'],['free','自由討論：主持人點名']];
  let planWaitN=0,planMeetings=[],planList=null,planSel='',planCur=null,planFilter='open',planOpen='',planPeople=null,planTimer=null,planBusy=false;
  const STEP_KEYS=['id','action','owner','after','due','done_when','needs','proposed_by','round','one_sided','agent'];
  function planReq(path,body){return api('/api/plans'+path,body?{method:'POST',body}:undefined);}
  async function loadPlans(){
    try{const r=await planReq('');planList=r.items;planMeetings=r.meetings||[];}catch(e){planList=planList||[];}
    setFacts({plans:planList.filter(p=>p.status!=='closed').length,planNow:planList.reduce((n,p)=>n+(p.my_now||0),0)});
    const n=planList.reduce((t,p)=>t+(p.waiting||0),0)+planMeetings.filter(m=>m.state==='failed').length;
    heroTiles($('#plan-tiles'),[{icon:'plan',hue:'blue',n:railFacts.plans,label:'份計畫進行中'},
      {icon:'flag',hue:'orange',n:railFacts.planNow,label:'步輪到你做',hot:railFacts.planNow>0},
      {icon:'bell',hue:'red',n:n,label:'件等你確認',hot:n>0},
      {icon:'done',hue:'green',n:planList.filter(p=>p.status==='closed').length,label:'份已結案'}]);
    if(n!==planWaitN){planWaitN=n;if(view!=='desk')setDeskBadge(((chatData&&chatData.items)||[]).reduce((t,it)=>t+(it.pending||0),0)+n);}
    return planList;
  }
  async function loadPlanPeople(force){
    if(!planPeople||force){try{planPeople=await planReq('/people');}catch(e){planPeople={people:[],notify:{channels:[],bound:null}};}}
    return planPeople;
  }
  function planShown(){
    return (planList||[]).filter(p=>planFilter==='closed'?p.status==='closed':planFilter==='mine'?p.my_total>0&&p.status!=='closed':p.status!=='closed');
  }
  function progressBar(pr){const bar=h('div','pbar'),i=h('i');i.style.width=(pr.total?pr.done/pr.total*100:0)+'%';bar.appendChild(i);return bar;}
  function planItem(p){
    const b=h('button','pitem'+(p.id===planSel?' on':'')),pr=p.progress;b.type='button';
    const top=h('div','pi-row');top.append(h('span','pt',p.title),h('span','sp '+(p.status==='draft'?'waiting':p.status==='closed'?'done':'running'),p.status==='draft'?'草稿':p.status==='closed'?'已結案':'執行中'));
    b.append(top,progressBar(pr),h('div','pm',[pr.done+'/'+pr.total+'步完成',pr.overdue?pr.overdue+'步逾期':'',pr.stuck?pr.stuck+'步卡住':'',p.my_now?p.my_now+'步輪到你':'',p.is_convener?'我召集':''].filter(Boolean).join('・')));
    b.onclick=()=>openPlan(p.id);return b;
  }
  function meetingCard(m){
    const n=h('div','pcard pnote'),a=h('div','acts'),running=m.state==='running';
    n.append(h('b',null,m.title),h('p',null,running?fmtTime(m.started)+'開始，還在開。散會後'+(m.revise?'修訂的':'')+'草稿會出現在這裡與調度台。':'沒有產出計畫：'+m.why));
    if(running){const w=h('button','btn sm','旁聽會議');w.type='button';w.onclick=()=>{showView('chat');openById(m.id,m.session);};a.appendChild(w);}
    else{const x=h('button','btn sm quiet','不用了'),r=h('button','btn sm primary','重新開會');x.type=r.type='button';
      x.onclick=()=>planAct('/meetings/'+m.id+'/dismiss',{},x);r.onclick=()=>planAct('/meetings/'+m.id+'/retry',{},r,'會議重新開始了');a.append(x,r);}
    n.appendChild(a);return n;
  }
  function renderPlanList(){
    const box=$('#plan-list'),shown=planShown();
    syncSig($('#plan-meetings'),planMeetings,m=>m.id,m=>JSON.stringify(m),meetingCard);
    if(!shown.length&&planMeetings.length&&!(planList&&planList.length)){box.textContent='';return;}
    if(!shown.length){if(!box.querySelector('.dempty')){box.textContent='';
      box.appendChild(h('div','dempty',planList&&planList.length?'這個篩選下沒有計畫。':'還沒有行動計畫。按「開會訂計畫」，挑幾位同事討論；散會後主持人把結論寫成步驟，你確認後發出。'));}return;}
    const empty=box.querySelector('.dempty');if(empty)empty.remove();
    syncSig(box,shown,p=>p.id,p=>JSON.stringify([p,p.id===planSel]),planItem);
  }
  async function renderPlans(){
    await Promise.all([loadPlans(),loadPlanPeople()]);if(view!=='plans')return;renderPlanList();
    const nb=$('#plan-notify');if(!nb.firstChild)nb.appendChild(notifyCard());
    if(!planSel&&planShown().length)planSel=planShown()[0].id;
    if(planSel)await openPlan(planSel,true);else{$('#plan-detail').textContent='';}
  }
  async function openPlan(id,quiet){
    planSel=id;if(!quiet)planOpen='';
    try{planCur=await planReq('/'+encodeURIComponent(id));}
    catch(e){planCur=null;$('#plan-detail').textContent='';if(!quiet)toast(e.message,true);return;}
    renderPlanList();drawPlan();
  }
  // Polling only replaces the list and, when nobody is typing in it, the plan itself.
  async function refreshPlans(){
    if(planBusy)return;await loadPlans();if(view!=='plans')return;renderPlanList();
    if(!planSel&&planShown().length){await openPlan(planShown()[0].id,true);return;}
    const d=$('#plan-detail');if(!planSel||d.contains(document.activeElement)||d.querySelector('.editing'))return;
    let fresh;try{fresh=await planReq('/'+encodeURIComponent(planSel));}catch(e){return;}
    if(JSON.stringify(fresh)!==JSON.stringify(planCur)){planCur=fresh;drawPlan();}
  }
  async function planAct(path,body,btn,okText){
    if(btn)btn.disabled=true;planBusy=true;
    try{const r=await planReq(path,body||{});if(okText)toast(okText);loadPlans().then(()=>{if(view==='plans')renderPlanList();});return r;}
    catch(e){toast(e.message,true);return null;}
    finally{planBusy=false;if(btn)btn.disabled=false;}
  }
  async function planDownload(fmt){
    try{
      const headers={'X-XHarness-Client':'1'};if(token)headers['Authorization']='Bearer '+token;
      const r=await fetch('/api/plans/'+encodeURIComponent(planCur.id)+'/export?format='+fmt,{headers});
      if(!r.ok)throw new Error('HTTP '+r.status);
      const url=URL.createObjectURL(await r.blob()),a=document.createElement('a');a.href=url;
      a.download=(planCur.title||'行動計畫').replace(/[\\/:*?"<>|\s]+/g,'_').slice(0,40)+fill('-第%s版.',planCur.version)+fmt;a.click();URL.revokeObjectURL(url);
    }catch(e){toast('匯出失敗：'+e.message,true);}
  }
  async function planFile(f){
    try{
      const headers={'X-XHarness-Client':'1'};if(token)headers['Authorization']='Bearer '+token;
      const r=await fetch('/api/plans/'+encodeURIComponent(planCur.id)+'/files/'+encodeURIComponent(f.stored),{headers});
      if(!r.ok)throw new Error('HTTP '+r.status);
      const url=URL.createObjectURL(await r.blob()),a=document.createElement('a');a.href=url;a.download=f.name;a.click();URL.revokeObjectURL(url);
    }catch(e){toast('下載失敗：'+e.message,true);}
  }
  function stepsForSave(steps){return steps.map(s=>{const o={};STEP_KEYS.forEach(k=>{o[k]=s[k];});return o;});}
  function whoName(name){if(!planCur)return name;const r=(planCur.roster||[]).find(x=>x.name===name);return r?(r.display||r.name):name;}

  function drawPlan(){
    const p=planCur,box=$('#plan-detail');box.textContent='';if(!p)return;
    const conv=p.convener_view,pr=p.progress,head=h('div','pcard');
    const eb=h('div','eyebrow',[p.status_label,fill('第%s版',p.version),p.convener?'召集人：'+whoName(p.convener):''].filter(Boolean).join('・'));
    head.append(eb,h('h2',null,p.title));
    if(p.goal)head.appendChild(h('p','pgoal','目標：'+p.goal));
    const meta=h('div','pmeta'),w=p.deadline||{};
    if(w.from||w.to)meta.appendChild(h('span',null,'期限：'+(w.from||'不限')+' 到 '+(w.to||'不限')));
    meta.appendChild(h('span',null,pr.done+'/'+pr.total+'步完成'+(pr.overdue?'，'+pr.overdue+'步逾期':'')+(pr.stuck?'，'+pr.stuck+'步卡住':'')));
    head.append(meta,progressBar(pr));
    const acts=h('div','acts');
    const btn=(text,cls,fn)=>{const b=h('button','btn sm'+(cls?' '+cls:''),text);b.type='button';b.onclick=()=>fn(b);acts.appendChild(b);return b;};
    if(conv&&p.status==='draft'){
      btn('修改計畫資訊','',()=>planInfoForm());
      btn('發出','primary',async b=>{if(p.problems.length){toast(fill('還有%s個問題要先修正',p.problems.length),true);return;}
        if(!await askConfirm('發出這份計畫？','每位負責人會收到通知；輪到誰做，誰就會在調度台看到。','發出'))return;
        if(await planAct('/'+p.id+'/issue',{},b,'已發出'))openPlan(p.id,true);});
    }
    if(conv&&p.status==='issued'){
      btn('交給組員','',()=>planDelegateForm());
      btn('重開會議','',()=>planReopenForm());
      btn('修改計畫資訊','',()=>planInfoForm());
      btn('結案','',async b=>{if(!await askConfirm('結案？','結案後計畫就不能再修改或回報進度，只能查看與匯出。','結案'))return;
        if(await planAct('/'+p.id+'/close',{},b,'已結案'))renderPlans();});
    }
    btn('匯出Markdown','quiet',()=>planDownload('md'));btn('匯出Word','quiet',()=>planDownload('docx'));
    if(conv&&p.status!=='issued')btn('刪除','quiet',async b=>{
      if(!await askConfirm('刪除「'+p.title+'」？','計畫、舊版本與附件會一起刪掉，不能復原。','刪除'))return;
      if(await planAct('/'+p.id+'/delete',{},b,'已刪除')){planSel='';planCur=null;renderPlans();}});
    head.appendChild(acts);
    const slot=h('div');slot.id='plan-slot';head.appendChild(slot);
    box.appendChild(head);
    if(p.problems.length&&p.status!=='closed'){
      const pb=h('div','pprob');pb.appendChild(h('h3',null,'程式核對出'+p.problems.length+'個問題'+(p.status==='draft'?'，修正後才能發出':'')));
      const ul=h('ul');p.problems.forEach(x=>ul.appendChild(h('li',null,x.text)));pb.appendChild(ul);box.appendChild(pb);
    }
    const list=h('div','pcard psteps');
    const sh=h('div','sect');sh.append(h('h2',null,'步驟'),h('span','m',p.status==='draft'?'由上往下照順序做；點一步看細節或修改':'由上往下照順序做；點一步看細節、回報結果'));
    list.appendChild(sh);
    const ol=h('ol','plist-steps');p.steps.forEach(s=>ol.appendChild(stepRow(s)));list.appendChild(ol);
    if(conv&&p.status!=='closed'){const add=h('button','btn sm','新增步驟');add.type='button';add.onclick=()=>stepForm(null,add);list.appendChild(add);}
    box.appendChild(list);
    const more=h('div','pcard pmore');
    const part=(title,items)=>{if(!items||!items.length)return;const d=h('div');d.appendChild(h('h3',null,title));const ul=h('ul');items.forEach(x=>ul.appendChild(h('li',null,x)));d.appendChild(ul);more.appendChild(d);};
    part('風險',p.risks);part('待確認',p.open);
    part('不同意見',(p.dissent||[]).map(d=>(d.who||'')+(d.step?'（'+d.step+'）':'')+'：'+d.why));
    part('人員',(p.roster||[]).map(r=>(r.display||r.name)+(r.role?'：'+r.role:'')+(r.kind==='agent'?'（同事）':'')));
    part('改版紀錄',(p.history||[]).slice(-6).reverse().map(x=>fill('第%s版・',x.version)+fmtTime(x.at)+'・'+whoName(x.by||'')+'：'+(x.why||'')+((x.changed||[]).length?'（改了'+x.changed.join('、')+'）':'')));
    if(more.children.length){
      const n=[p.risks,p.open,p.dissent,p.roster].reduce((t,x)=>t+((x||[]).length),0);
      const d=h('details','pcard pextra'),sum=h('summary',null,'風險、待確認、人員與改版紀錄（'+n+'項）');
      d.append(sum,more);more.className='pmore';box.appendChild(d);
    }
  }
  function fmtTime(ts){return ts?new Date(ts*1000).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'';}

  function stepRow(s){
    const p=planCur,li=h('li','pstep '+s.status+(planOpen===s.id?' open':'')),row=h('button','pstep-h');row.type='button';
    const num=h('span','pnum',String(s.n)),main=h('span','pmain');
    main.appendChild(h('span','pa',s.action||'（沒有寫要做什麼）'));
    const sub=[ '負責：'+whoName(s.owner),s.due?'期限'+s.due:'',s.after.length?'前置：'+s.after.map(a=>{const x=p.steps.find(y=>y.id===a);return x?fill('第%s步',x.n):a;}).join('、'):''].filter(Boolean).join('・');
    main.appendChild(h('span','ps',sub));
    const tags=h('span','ptags');
    if(s.one_sided&&s.proposed_by)tags.appendChild(h('span','ptag',fill('僅%s提出',s.proposed_by)));
    if(s.task&&s.task.state==='running')tags.appendChild(h('span','ptag','「'+s.task.group+'」處理中'));
    if(s.task&&s.task.state==='returned')tags.appendChild(h('span','ptag hot','組員已交回，等確認'));
    if(s.task&&s.task.state==='lost'&&s.status==='now')tags.appendChild(h('span','ptag hot','交辦中斷，請重新交給組員'));
    if(s.mine)tags.appendChild(h('span','ptag','我負責'));
    if(tags.children.length)main.appendChild(tags);
    row.append(num,main,h('span','sp '+({done:'done',now:'running',stuck:'failed',blocked:''}[s.status]||''),s.label));
    row.onclick=()=>{planOpen=planOpen===s.id?'':s.id;drawPlan();};
    li.appendChild(row);
    if(planOpen===s.id)li.appendChild(stepBody(s));
    return li;
  }
  function stepBody(s){
    const p=planCur,b=h('div','pbody'),issued=p.status==='issued',canAct=issued&&(s.mine||p.convener_view)&&s.status!=='done';
    if(canAct&&!s.mine){
      const who=(p.roster||[]).find(x=>x.name===s.owner),accounts=(planPeople&&planPeople.people)||[];
      if(who&&who.kind==='agent')b.appendChild(h('p','pm',(who.display||who.name)+'是同事（AI）：按上面的「交給組員」讓群組去做，或由你代為回報。'));
      else if(who&&accounts.length&&!accounts.some(a=>a.name===s.owner))b.appendChild(h('p','pm',(who.display||who.name)+'沒有帳號，看不到這份計畫；這一步的進度由你代為回報。'));
    }
    if(s.done_when.length){
      b.appendChild(h('h4',null,'完成標準'+(canAct?'（全部勾選才能按完成）':'')));
      const ul=h('div','pcrit');
      s.done_when.forEach((c,i)=>{const l=h('label'),x=h('input');x.type='checkbox';x.checked=!!s.checked[i]||s.status==='done';x.disabled=!canAct;x.dataset.i=i;l.append(x,document.createTextNode(c));ul.appendChild(l);});
      b.appendChild(ul);
    }
    if(s.needs)b.append(h('h4',null,'需要的資料'),h('p',null,s.needs));
    p.steps.filter(x=>s.after.includes(x.id)&&x.result).forEach(x=>{b.append(h('h4',null,fill('第%s步交出的結果',x.n)),h('div','pres',x.result));});
    if(s.status==='stuck'&&s.stuck_reason)b.append(h('h4',null,'卡在哪裡'),h('p','pstuck',s.stuck_reason));
    b.appendChild(h('h4',null,'結果'));
    let res=null;
    // What a group handed back is read before it is edited: rendered, with the text box one click away.
    const back=canAct&&p.convener_view&&s.task&&s.task.state==='returned'&&!!s.result;
    if(canAct||(issued&&s.status==='done'&&(s.mine||p.convener_view))){res=h('textarea','field');res.rows=3;res.maxLength=4000;res.value=s.result||'';res.placeholder='做了什麼、成果放在哪裡';res.setAttribute('aria-label','這一步的結果');
      if(back){const shown=h('div','pres pback m-ai'),edit=h('button','linkbtn','改寫結果');shown.appendChild(md(s.result));edit.type='button';res.hidden=true;
        edit.onclick=()=>{res.hidden=false;res.rows=10;shown.hidden=edit.hidden=true;res.focus();};
        b.append(h('p','pm','「'+s.task.group+'」交回的結果。看過後勾選完成標準、按「完成這一步」；不能接受就按「退回重做」。'),shown,edit);}
      b.appendChild(res);}
    else b.appendChild(h('div','pres',s.result||(p.status==='draft'?'計畫發出之後，負責人在這裡回報。':'還沒有回報。')));
    if(s.done_at)b.appendChild(h('div','pm',whoName(s.done_by||'')+'於'+s.done_at+'完成'));
    if(s.files.length){const fl=h('div','pfiles');s.files.forEach(f=>{const a=h('button','linkbtn',f.name);a.type='button';a.onclick=()=>planFile(f);fl.appendChild(a);});b.append(h('h4',null,'附件'),fl);}
    const err=h('div','err'),acts=h('div','acts');
    const btn=(text,cls,fn)=>{const x=h('button','btn sm'+(cls?' '+cls:''),text);x.type='button';x.onclick=()=>fn(x);acts.appendChild(x);return x;};
    const checked=()=>[...b.querySelectorAll('.pcrit input')].map(x=>x.checked);
    const send=async(body,x,ok)=>{err.textContent='';const r=await planAct('/'+p.id+'/steps/'+s.id,body,x,ok);if(r){planCur=Object.assign({},planCur,r);loadPlans().then(renderPlanList);drawPlan();}};
    if(canAct){
      btn('儲存','',x=>send({action:'save',result:res.value,checked:checked()},x,'已儲存'));
      const done=btn('完成這一步','primary',x=>send({action:'done',result:res.value,checked:checked()},x,'這一步完成了'));
      if(s.status==='blocked')done.disabled=true;
      if(back)btn('退回重做','',()=>{const f=h('div','pform editing'),t=h('textarea','field'),a=h('div','acts'),c=h('button','btn sm quiet','取消'),go=h('button','btn sm primary','退回');
        t.rows=2;t.maxLength=600;t.placeholder='哪裡不行、要怎麼改；「'+s.task.group+'」會照這段重做';t.setAttribute('aria-label','退回的原因');c.type=go.type='button';
        c.onclick=()=>f.remove();go.onclick=async()=>{if(!t.value.trim()){err.textContent='請寫退回的原因';return;}
          const r=await planAct('/'+p.id+'/delegate',{steps:[s.id],conv:s.task.conv,session:s.task.session,note:t.value.trim()},go,'已退回給「'+s.task.group+'」');if(r)openPlan(p.id,true);};
        imeGuard([t]);a.append(c,go);f.append(t,a);acts.after(f);t.focus();});
      btn('卡住了','',()=>{const f=h('div','pform editing'),t=h('textarea','field'),a=h('div','acts'),c=h('button','btn sm quiet','取消'),go=h('button','btn sm primary','送出');
        t.rows=2;t.maxLength=600;t.placeholder='卡在哪裡、缺什麼；召集人會看到，可能重開會議改計畫';t.setAttribute('aria-label','卡在哪裡');c.type=go.type='button';
        c.onclick=()=>f.remove();go.onclick=()=>send({action:'stuck',reason:t.value,result:res.value,checked:checked()},go,'已通知召集人');
        imeGuard([t]);a.append(c,go);f.append(t,a);acts.after(f);t.focus();});
      const up=h('input');up.type='file';up.hidden=true;
      up.onchange=async()=>{const file=up.files[0];if(!file)return;const fd=new FormData();fd.append('file',file,file.name);
        const headers={'X-XHarness-Client':'1'};if(token)headers['Authorization']='Bearer '+token;
        try{const r=await fetch('/api/plans/'+p.id+'/steps/'+s.id+'/files',{method:'POST',headers,body:fd});const d=await r.json();
          if(!r.ok)throw new Error(d.error||('HTTP '+r.status));planCur=Object.assign({},planCur,d);drawPlan();toast('已附加');}
        catch(e){toast('附加失敗：'+e.message,true);}};
      btn('附加檔案','quiet',()=>up.click());b.appendChild(up);
    }else if(issued&&s.status==='done'&&(s.mine||p.convener_view)){
      btn('改回未完成','quiet',x=>send({action:'reopen'},x,'已改回未完成'));
    }
    if(p.convener_view&&p.status!=='closed'&&s.status!=='done'){
      btn('修改這一步','quiet',x=>stepForm(s,x));
      btn('刪除這一步','quiet',async x=>{if(!await askConfirm(fill('刪除第%s步？',s.n),'其他步驟若以它為前置，會被程式標出來要你修正。','刪除'))return;
        const r=await planAct('/'+p.id+'/edit',{steps:stepsForSave(p.steps.filter(y=>y.id!==s.id)),why:fill('刪除第%s步',s.n)},x,'已刪除');if(r){planCur=Object.assign({},planCur,r);planOpen='';drawPlan();}});
    }
    if(res)imeGuard([res]);
    b.append(err,acts);return b;
  }
  function stepForm(s,anchor){
    const p=planCur,f=h('div','pform editing'),err=h('div','err');
    const sec=h('div','sect');sec.append(h('h2',null,s?fill('修改第%s步',s.n):'新增步驟'),h('span','m','動詞開頭，寫清楚做到什麼算完成'));f.appendChild(sec);
    const form=document.createElement('form');form.autocomplete='off';
    const act=formRow(form,'要做什麼',Object.assign(h('input','field'),{value:s?s.action:'',maxLength:300,placeholder:'例：整理近三年各系招生資料'}));
    const own=Object.assign(h('select','field'));[{name:'待指派'}].concat(p.roster||[]).forEach(r=>{const o=h('option',null,(r.display||r.name)+(r.role?'・'+r.role:''));o.value=r.name;own.appendChild(o);});
    own.value=s?s.owner:'待指派';formRow(form,'負責人',own,(p.roster||[]).length?'只能從人員名單挑；名單在「修改計畫資訊」裡改。':'這份計畫還沒有人員名單；先到「修改計畫資訊」加上執行的人，才能指派。');
    const after=h('div','gpick'),others=p.steps.filter(x=>!s||x.id!==s.id);
    others.forEach(x=>{const l=h('label'),c=h('input');c.type='checkbox';c.value=x.id;c.checked=!!(s&&s.after.includes(x.id));l.append(c,document.createTextNode(fill('第%s步',x.n)));after.appendChild(l);});
    if(others.length)formRow(form,'要先完成',after);
    const due=formRow(form,'期限',Object.assign(h('input','field'),{type:'date',value:s?s.due:''}));
    const crit=formRow(form,'完成標準',Object.assign(h('textarea','field'),{rows:3,value:s?s.done_when.join('\n'):'',placeholder:'一行一條，做到才算完成'}));
    const needs=formRow(form,'需要的資料',Object.assign(h('input','field'),{value:s?s.needs:'',maxLength:300}));
    const acts=h('div','acts'),c=h('button','btn quiet','取消'),go=h('button','btn primary',s?'儲存':'新增');c.type='button';go.type='submit';
    c.onclick=()=>f.remove();acts.append(c,go);form.append(err,acts);f.appendChild(form);
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';
      const item={id:s?s.id:'',action:act.value.trim(),owner:own.value,after:[...after.querySelectorAll('input:checked')].map(x=>x.value),due:due.value,
        done_when:crit.value.split('\n').map(x=>x.trim()).filter(Boolean),needs:needs.value.trim()};
      if(!item.action){err.textContent='請寫要做什麼';return;}
      if(!s){let n=p.steps.length+1;while(p.steps.some(x=>x.id==='S'+n))n++;item.id='S'+n;}
      const steps=stepsForSave(p.steps).map(x=>x.id===item.id?Object.assign(x,item):x);if(!s)steps.push(item);
      const r=await planAct('/'+p.id+'/edit',{steps,why:s?fill('修改第%s步',s.n):'新增步驟'},go,'已儲存');
      if(r){planCur=Object.assign({},planCur,r);if(!s)planOpen='';drawPlan();}};
    imeGuard([act,needs]);
    document.querySelectorAll('#plans .pform.editing').forEach(x=>x.remove());
    (anchor.closest('.plist-steps')||anchor).after(f);f.scrollIntoView({block:'nearest'});act.focus({preventScroll:true});
  }
  function rosterPicker(initial,people){
    const box=h('div','proster'),rows=[];
    const add=(name,display,role,kind,on)=>{const l=h('label','pr-row'+(on?' on':'')),c=h('input'),r=h('input','field');c.type='checkbox';c.checked=on;
      r.value=role||'';r.placeholder='在這件事的角色';r.maxLength=60;r.setAttribute('aria-label',display+'的角色');
      c.onchange=()=>l.classList.toggle('on',c.checked);l.append(c,h('span','pn',display+(kind==='agent'?'（同事）':'')),r);box.appendChild(l);
      rows.push({name,display,kind,c,r});imeGuard([r]);};
    const seen=new Set();
    (initial||[]).forEach(x=>{seen.add(x.name);add(x.name,x.display||x.name,x.role,x.kind,true);});
    (people.people||[]).forEach(x=>{if(!seen.has(x.name)){seen.add(x.name);add(x.name,x.display,'','person',false);}});
    ((mateData&&mateData.items)||[]).forEach(m=>{if(!seen.has(m.name)){seen.add(m.name);add(m.name,m.name,'','agent',false);}});
    const more=h('div','own'),nm=h('input','field'),ab=h('button','btn sm','加入');nm.placeholder='不在名單上的人，輸入名字';nm.maxLength=40;ab.type='button';
    ab.onclick=()=>{const v=nm.value.trim();if(!v||seen.has(v))return;seen.add(v);add(v,v,'','person',true);nm.value='';box.appendChild(more);};
    imeSafeEnter(nm,()=>ab.click());more.append(nm,ab);box.appendChild(more);
    box.value=()=>rows.filter(x=>x.c.checked).map(x=>({name:x.name,display:x.display,role:x.r.value.trim(),kind:x.kind}));
    return box;
  }
  function mateChecks(min,max){
    const pick=h('div','mpick'),hint=h('div','chhint'),chosen=[];
    const items=(mateData&&mateData.items)||[];
    const count=()=>{hint.textContent='已選'+chosen.length+'位，要'+min+'到'+max+'位。'+(items.length<min?'同事不夠，先到「團隊」的「準備同事」新增。':'');};
    items.forEach(m=>{const l=h('label'),c=h('input');c.type='checkbox';c.setAttribute('aria-label',m.name);
      const t=h('span');t.append(document.createTextNode(m.name),h('small',null,m.description||''));l.append(c,avatar(m.avatar,34),t);
      c.onchange=()=>{if(c.checked){if(chosen.length>=max){c.checked=false;return;}chosen.push(m.name);}else chosen.splice(chosen.indexOf(m.name),1);l.classList.toggle('on',c.checked);count();};
      pick.appendChild(l);});
    count();const w=h('div');w.append(pick,hint);w.value=()=>chosen.slice();return w;
  }
  // An inline form under the plan's header: rows go in `rows`, the buttons stay last.
  function slotForm(title,note){
    const slot=$('#plan-slot');slot.textContent='';
    const f=h('div','chform editing'),sec=h('div','sect');sec.append(h('h2',null,title),h('span','m',note));f.appendChild(sec);
    const form=document.createElement('form'),rows=h('div');form.autocomplete='off';f.appendChild(form);
    const err=h('div','err'),acts=h('div','acts'),c=h('button','btn quiet','取消'),go=h('button','btn primary','送出');c.type='button';go.type='submit';
    c.onclick=()=>{slot.textContent='';};
    acts.append(c,go);form.append(rows,err,acts);slot.appendChild(f);
    setTimeout(()=>{const first=rows.querySelector('input,textarea,select');if(first)first.focus();f.scrollIntoView({behavior:'smooth',block:'nearest'});},0);
    return {slot,rows,form,go,err};
  }
  async function planMeetForm(){
    await Promise.all([loadMates(),loadPlanPeople()]);
    if($('#plan-slot'))$('#plan-slot').textContent='';
    const box=$('#plan-form');box.textContent='';
    const f=h('div','chform editing'),sec=h('div','sect');
    sec.append(h('h2',null,'開會訂計畫'),h('span','m','與會的是同事；散會後主持人把結論寫成步驟，只會從你列的人員裡挑負責人'));f.appendChild(sec);
    const form=document.createElement('form');form.autocomplete='off';f.appendChild(form);
    const topic=formRow(form,'要討論什麼',Object.assign(h('textarea','field'),{rows:2,maxLength:500,placeholder:'例：下學期招生分析要怎麼做、誰負責哪一塊'}));
    const goal=formRow(form,'計畫要達成的目標',Object.assign(h('input','field'),{maxLength:500,placeholder:'例：三月底前交出各系招生分析報告'}));
    const roster=rosterPicker([],planPeople);formRow(form,'執行的人',roster,'勾選會執行計畫的人並寫角色。名字只留在這台機器，模型只看到「成員1、成員2」。沒有勾人，每一步都寫待指派。');
    const win=h('div','own'),from=Object.assign(h('input','field'),{type:'date'}),to=Object.assign(h('input','field'),{type:'date'});
    from.setAttribute('aria-label','開始日');to.setAttribute('aria-label','最晚完成日');win.append(from,h('span',null,'到'),to);formRow(form,'期限',win);
    const cons=formRow(form,'資源與限制',Object.assign(h('textarea','field'),{rows:2,maxLength:1000,placeholder:'例：預算、可用的人力、不能動的系統'}));
    const mates=mateChecks(2,6);formRow(form,'與會同事',mates);
    const mode=h('select','field');PMODES.forEach(([v,l])=>{const o=h('option',null,l);o.value=v;mode.appendChild(o);});formRow(form,'開會方式',mode);
    const rounds=h('select','field');[1,2,3,4,5].forEach(n=>{const o=h('option',null,n+'輪');o.value=n;rounds.appendChild(o);});rounds.value=3;formRow(form,'討論幾輪',rounds);
    const err=h('div','err'),acts=h('div','acts'),c=h('button','btn quiet','取消'),go=h('button','btn primary','開始開會');c.type='button';go.type='submit';
    c.onclick=()=>{box.textContent='';};acts.append(c,go);form.append(err,acts);box.appendChild(f);
    imeGuard([goal]);topic.focus();
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';
      if(!topic.value.trim()){err.textContent='請寫要討論什麼';return;}
      if(mates.value().length<2){err.textContent='至少選兩位與會同事';return;}
      go.disabled=true;
      try{const r=await planReq('/meet',{topic:topic.value.trim(),goal:goal.value.trim(),roster:roster.value(),deadline:{from:from.value,to:to.value},
          constraints:cons.value.trim(),participants:mates.value(),mode:mode.value,rounds:Number(rounds.value)});
        box.textContent='';toast('會議開始了，散會後草稿會出現在這裡與調度台');await loadPlans();renderPlanList();}
      catch(x){err.textContent=x.message;}finally{go.disabled=false;}};
  }
  async function planInfoForm(){
    await Promise.all([loadMates(),loadPlanPeople()]);
    const p=planCur;
    const {rows,form,go,err}=slotForm('修改計畫資訊',p.status==='issued'?'發出後的修改會存成新的一版':'草稿可以直接改，改完再發出');
    const title=formRow(rows,'名稱',Object.assign(h('input','field'),{value:p.title||'',maxLength:80}));
    const goal=formRow(rows,'目標',Object.assign(h('input','field'),{value:p.goal||'',maxLength:500}));
    const roster=rosterPicker(p.roster,planPeople);formRow(rows,'執行的人',roster,'拿掉的人如果還負責某一步，程式會標出來要你改負責人。');
    const win=h('div','own'),w=p.deadline||{},from=Object.assign(h('input','field'),{type:'date',value:w.from||''}),to=Object.assign(h('input','field'),{type:'date',value:w.to||''});
    from.setAttribute('aria-label','開始日');to.setAttribute('aria-label','最晚完成日');win.append(from,h('span',null,'到'),to);formRow(rows,'期限',win);
    const cons=formRow(rows,'資源與限制',Object.assign(h('textarea','field'),{rows:2,value:p.constraints||'',maxLength:1000}));
    const risks=formRow(rows,'風險',Object.assign(h('textarea','field'),{rows:2,value:(p.risks||[]).join('\n'),placeholder:'一行一條'}));
    const open=formRow(rows,'待確認',Object.assign(h('textarea','field'),{rows:2,value:(p.open||[]).join('\n'),placeholder:'一行一條'}));
    imeGuard([title,goal]);go.textContent='儲存';
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';
      const lines=t=>t.value.split('\n').map(x=>x.trim()).filter(Boolean);
      const r=await planAct('/'+p.id+'/edit',{title:title.value.trim(),goal:goal.value.trim(),roster:roster.value(),deadline:{from:from.value,to:to.value},
        constraints:cons.value.trim(),risks:lines(risks),open:lines(open),why:'修改計畫資訊'},go,'已儲存');
      if(r){planCur=Object.assign({},planCur,r);loadPlans().then(renderPlanList);drawPlan();}};
  }
  async function planDelegateForm(){
    const p=planCur,ready=p.steps.filter(s=>s.status==='now'&&!(s.task&&s.task.state==='running'));
    let groups=[];try{const c=await api('/api/chats');groups=c.items.filter(x=>x.chat&&x.chat.kind==='group'&&(x.conv||x.session));}catch(e){}
    const {rows,form,go,err}=slotForm('交給組員','勾選的步驟交給一個群組去做；做完的結果回到這裡，由你確認後才算完成');
    if(!ready.length){rows.appendChild(h('div','note','現在沒有可以交辦的步驟：前置步驟還沒完成，或都已經交出去了。'));go.disabled=true;return;}
    const pick=h('div','gpick');ready.forEach(s=>{const l=h('label'),c=h('input');c.type='checkbox';c.value=s.id;c.checked=true;l.append(c,document.createTextNode(fill('第%s步 ',s.n)+s.action));pick.appendChild(l);});
    formRow(rows,'步驟',pick);
    if(!groups.length){
      const n=h('div','note','你還沒有群組。先開一個群組（一位組長帶幾位組員），再回來交辦。'),b=h('button','btn sm','開群組');
      b.type='button';b.onclick=()=>openGroupForm();n.append(' ',b);rows.appendChild(n);go.disabled=true;return;}
    const sel=h('select','field');groups.forEach((g,i)=>{const o=h('option',null,g.chat.name||g.title);o.value=i;sel.appendChild(o);});formRow(rows,'交給哪個群組',sel);
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';
      const steps=[...pick.querySelectorAll('input:checked')].map(x=>x.value);if(!steps.length){err.textContent='請勾選步驟';return;}
      const g=groups[+sel.value],r=await planAct('/'+p.id+'/delegate',{steps,conv:g.conv||'',session:g.session||''},go,'已交給組員');if(r)openPlan(p.id,true);};
  }
  async function planReopenForm(){
    await loadMates();
    const p=planCur,stuck=p.steps.filter(s=>s.status==='stuck');
    const {slot,rows,form,go,err}=slotForm('重開會議','同事會看到目前的進度與卡住的原因；已完成的步驟不會被改，改完會變成新的草稿等你重新發出');
    if(stuck.length)rows.appendChild(h('div','note','卡住的步驟：'+stuck.map(s=>fill('第%s步（',s.n)+(s.stuck_reason||'沒寫原因')+'）').join('；')));
    const note=formRow(rows,'補充說明',Object.assign(h('textarea','field'),{rows:2,maxLength:500,placeholder:'例：主管名單要等人事室，先改成用去年的名單'}));
    const mates=mateChecks(2,6);formRow(rows,'與會同事',mates);
    go.textContent='開始開會';
    form.onsubmit=async e=>{e.preventDefault();err.textContent='';
      if(mates.value().length<2){err.textContent='至少選兩位與會同事';return;}
      const r=await planAct('/'+p.id+'/reopen',{note:note.value.trim(),participants:mates.value(),rounds:2},go,null);
      if(r){slot.textContent='';toast('重開的會議開始了，散會後修訂的草稿會出現在這裡');}};
  }
  function notifyCard(){
    const card=h('div','pcard pnotify'),sec=h('div','sect');
    sec.append(h('h2',null,'通知我的方式'),h('span','m','輪到你、快到期、逾期時傳給你；沒設定就只出現在調度台'));card.appendChild(sec);
    const body=h('div');card.appendChild(body);
    loadPlanPeople().then(d=>{
      const n=d.notify||{channels:[],bound:null};body.textContent='';
      if(!n.channels.length){body.appendChild(h('p','pm','這台還沒有通知頻道；請管理者到「管理」的「設定通知頻道」新增。'));return;}
      const row=h('div','own'),sel=h('select','field'),tg=h('input','field'),save=h('button','btn sm primary','儲存'),off=h('button','btn sm quiet','不要通知');
      save.type=off.type='button';sel.setAttribute('aria-label','通知頻道');tg.setAttribute('aria-label','你在這個頻道的代號');tg.maxLength=80;
      const none=h('option',null,'選一個頻道');none.value='';sel.appendChild(none);
      n.channels.forEach(c=>{const o=h('option',null,c.name);o.value=c.id;sel.appendChild(o);});
      sel.value=n.bound?n.bound.channel:'';
      const sync=()=>{const c=n.channels.find(x=>x.id===sel.value);tg.hidden=!c||!c.needs_target;
        tg.placeholder=c&&c.type==='telegram'?'你的Telegram聊天代號（數字）':'你的LINE使用者代號';};
      sel.onchange=sync;sync();
      const put=async(channel,b)=>{const r=await planAct('/notify',{channel,target:tg.value.trim()},b,channel?'已設定通知':'已取消通知');if(r){planPeople.notify=r;drawPlan();}};
      save.onclick=()=>{if(!sel.value){toast('請先選頻道',true);return;}put(sel.value,save);};off.onclick=()=>put('',off);
      imeSafeEnter(tg,()=>save.click());row.append(sel,tg,save);if(n.bound)row.appendChild(off);body.appendChild(row);
      body.appendChild(h('p','pm',n.bound?'目前送到：'+((n.channels.find(c=>c.id===n.bound.channel)||{}).name||'')+(n.bound.target?'（'+n.bound.target+'）':''):'代號要先由管理者加進頻道的接收對象，這裡才收得到。'));
    });
    return card;
  }
  function planTodo(x,onDone){
    const card=h('div','dcard'),from=h('div','from');
    from.append(h('b',null,x.title),h('span',null,PKIND[x.kind]||''));
    const text=x.kind==='meeting'?x.why:x.kind==='plan'?x.steps+'個步驟'+(x.problems?'，程式核對出'+x.problems+'個問題要先修正':'，程式核對通過'):
      fill('第%s步：',x.n)+x.text+(x.due?'（期限'+x.due+(x.overdue?'，已逾期':'')+'）':'')+(x.why?'；'+x.why:'');
    const o=h('div','opts'),go=h('button','opt pick',x.kind==='meeting'?'去重新開會':x.kind==='plan'?'去確認':'去看這一步');go.type='button';
    go.onclick=()=>{if(x.plan)planSel=x.plan;planOpen=x.kind==='plan'?'':x.id;showView('plans');if(onDone)onDone();};
    o.appendChild(go);card.append(from,h('div','q',text),o);return card;
  }
  $('#plan-meet').onclick=()=>planMeetForm();
  $('#plan-seg').querySelectorAll('button').forEach(b=>b.onclick=()=>{planFilter=b.dataset.pf;$('#plan-seg').querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));
    renderPlanList();const s=planShown();if(s.length&&!s.some(p=>p.id===planSel))openPlan(s[0].id);});

  // ---- areas and the step rail ----------------------------------------------------------
  // The top bar holds four areas; the rail lists the current area's pages in the order a person
  // uses them. Setup areas number their steps and work out each step's state from live data.
  const AREAS={
    work:{label:'工作',items:[
      {id:'desk',icon:'list',title:'調度台',why:'進行中的工作一次看完；組員拿不定主意、規則沒寫到的事在這裡等你判斷。'},
      {id:'board',icon:'board',title:'工作看板',why:'每件工作現在在哪一步：等你判斷、進行中、等你驗收、已完成。'},
      {id:'plans',icon:'check',title:'行動計畫',why:'開會討論出的做法寫成步驟，誰做、先後、期限、做到什麼算完成都清楚，照順序做完。'},
      {id:'forge',icon:'branch',title:'程式審閱',why:'GitHub與GitLab上等你審的變更，在這裡看差異、留言、核准與合併。'},
      {id:'events',icon:'refresh',title:'事件觸發',why:'GitHub上有人開議題、推程式或檢查沒過時，助理自動開始工作。'}]},
    team:{label:'團隊',setup:true,items:[
      {id:'team',title:'準備同事',why:'每位同事負責一件事，用自己的模型與工具；群組要從同事裡挑人。'},
      {id:'group',title:'開群組',why:'一位組長帶幾位組員，你交代的事由組長拆給組員去做。',needs:['team']},
      {id:'rules',title:'記下規則',why:'把判斷過的例外記成規則，組員照規則辦，同樣的事不再來問。',optional:true},
      {id:'mcp',title:'接外部工具',why:'接上GitHub、Notion這類系統，助理與同事就能直接在裡面查資料、做事。',optional:true}]},
    fleet:{label:'機器',items:[
      {id:'fleet',title:'每台機器在做什麼',why:'各節點上誰在跑、誰在等你、用了多少，可以直接在這裡核准或停止。'},
      {id:'agent',title:'常駐代理',why:'代理自己聽GitHub與群組的事件，接下的工作交給隔離的工作代理去做。',extra:true,cond:'agentOn'}]},
    admin:{label:'管理',setup:true,items:[
      {id:'mdl',title:'加入模型',why:'沒有模型，助理與同事都沒辦法工作。'},
      {id:'usr',title:'建立帳號',why:'每位同仁用自己的帳號登入，用量與權限才分得清楚。'},
      {id:'dir',title:'開放資料夾',why:'讓同仁在交談裡使用共用磁碟上的檔案。',optional:true},
      {id:'ssh',title:'連上其他機器',why:'讓同仁在交談裡交代助理到別台機器看檔案、執行指令。',optional:true},
      {id:'plg',title:'加裝外掛',why:'裝上別人做好的技能、同事與工具，或把工作交給本機的Codex與Claude Code。',optional:true},
      {id:'spk',title:'設定語音',why:'接上語音服務後，同仁可以用說的交代事情，也能聽助理唸回覆。',optional:true},
      {id:'ch',title:'設定通知頻道',why:'任務完成、失敗或等你核准時傳到手機，不必一直盯著網頁。',optional:true},
      {id:'tls',title:'換上正式憑證',why:'暫用的自簽憑證會讓瀏覽器跳出警告，同仁也無法確認連到的是這台。'},
      {id:'sec',title:'機密防護檢查',why:'確認金鑰與密碼放在對的地方，外人讀不到。'},
      {id:'rep',title:'服務使用報告',why:'多少人在用、花多少、系統健不健康，給主管看的月報。',extra:true}]}
  };
  const VIEW_AREA={chat:'work',desk:'work',board:'work',plans:'work',forge:'work',events:'work',team:'team',group:'team',rules:'team',mcp:'team',fleet:'fleet',agent:'fleet',admin:'admin'};
  const ADM=['mdl','usr','dir','ssh','plg','spk','ch','tls','sec','rep'];
  const VERDICT={pass:'通過',warn:'有建議事項',fail:'有必須修正的項目'};
  const lastIn={};
  let area='',admTab='mdl',railFacts={},adminFactsAt=0,deskSeen=null;
  function factOf(id){
    const f=railFacts;
    switch(id){
      case 'desk':return f.waiting?{text:f.waiting+'件等你',hot:true}:{text:'沒有等你的事'};
      case 'forge':return f.reviews?{text:f.reviews+'件待審',hot:true}:{};
      case 'events':return f.triggers?{text:f.triggers+'條使用中'}:{};
      case 'plans':return f.planNow?{text:f.planNow+'步輪到你',hot:true}:{text:f.plans==null?'':f.plans?f.plans+'份進行中':'還沒有計畫'};
      case 'team':return f.mates==null?{}:{done:f.mates>0,text:f.mates+'位同事'};
      case 'group':return f.groups==null?{}:{done:f.groups>0,text:f.groups?f.groups+'個群組':''};
      case 'rules':return f.rules==null?{}:{done:f.rules>0,text:f.rules?f.rules+'條規則':''};
      case 'mcp':return f.mcp==null?{}:{done:f.mcp>0,text:f.mcp?f.mcp+'台可以用':''};
      case 'fleet':return f.fleet?{text:f.fleet.running+'件執行中'+(f.fleet.waiting?'・'+f.fleet.waiting+'件等你':''),hot:!!f.fleet.waiting}:{};
      case 'agent':return f.agent?{text:f.agent+'件待處理',hot:true}:{};
      case 'mdl':return f.models==null?{}:{done:f.models>0,text:f.models?f.models+'個模型':''};
      case 'usr':return f.identity===false?{done:null,skip:'這台沒有啟用帳號'}:f.users==null?{}:{done:f.users>1,text:f.users+'個帳號'};
      case 'dir':return f.dirs==null?{}:{done:f.dirs>0,text:f.dirs?f.dirs+'個資料夾':''};
      case 'ssh':return f.machines==null?{}:{done:f.machines>0,text:f.machines?f.machines+'台機器':''};
      case 'plg':return f.plugins==null?{}:{done:f.plugins>0,text:f.plugins?f.plugins+'個啟用中':''};
      case 'spk':return f.speech==null?{}:{done:f.speech>0,text:f.speech?f.speech+'項使用中':''};
      case 'ch':return f.channels==null?{}:{done:f.channels>0,text:f.channels?f.channels+'個頻道':''};
      case 'tls':return f.tls==null?{}:f.tls==='off'?{done:null,skip:'這台只開http'}:{done:f.tls==='ok',text:f.tls==='ok'?'正式憑證':'目前是暫用自簽'};
      case 'sec':return f.sec==null?{}:{done:f.sec==='pass',text:VERDICT[f.sec]||''};
      default:return {};
    }
  }
  function resolve(a){
    const def=AREAS[a],out=[];let n=0,nowSet=false;
    def.items.forEach(it=>{
      if(it.cond&&!railFacts[it.cond])return;
      const x=factOf(it.id),r={it,n:it.extra?0:++n,state:'',label:''};
      if(!def.setup||it.extra){r.state=x.hot?'hot':'';r.label=x.text||'';}
      else if(x.done===null){r.state='skip';r.label=x.skip||'可略過';}
      else if(x.done===undefined){r.label='讀取中';}
      else if(x.done){r.state='done';r.label='已完成'+(x.text?'・'+x.text:'');}
      else{
        const need=(it.needs||[]).map(k=>out.find(o=>o.it.id===k)).find(o=>o&&o.state!=='done'&&o.state!=='skip');
        if(need){r.state='blocked';r.label=fill('還不能做：要先完成第%s步',need.n);}
        else if(!nowSet&&!it.optional){r.state='now';r.label='現在做這步'+(x.text?'・'+x.text:'');nowSet=true;}
        else{r.state='todo';r.label=(it.optional?'可略過・還沒做':'還沒做')+(x.text?'・'+x.text:'');}
      }
      out.push(r);});
    return out;
  }
  function isOn(id){return ADM.includes(id)?view==='admin'&&admTab===id:view===id;}
  const CHECK='<svg class="i ck" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  function buildRail(){
    if(!area)return;
    document.body.classList.toggle('area-work',area==='work');$('#rail-title').textContent=AREAS[area].label;
    const list=$('#rail-list');list.textContent='';let sep=false;
    resolve(area).forEach(r=>{
      if(r.it.extra&&!sep){sep=true;list.appendChild(h('li','rsep','其他'));}
      const li=h('li','ri');li.dataset.id=r.it.id;
      const b=h('button','rl-b');b.title=r.it.why;
      const num=h('span','rl-n');if(r.it.icon)num.appendChild(icon(r.it.icon));else{num.innerHTML=CHECK;num.prepend(h('span','rl-d',r.n?String(r.n):''));}
      const t=h('span','rl-t');t.append(h('b',null,r.it.title),h('span','rl-s',''));
      b.append(num,t);b.onclick=()=>{go(r.it.id);railSheet(false);};
      li.appendChild(b);list.appendChild(li);});
    const tabs=$('#rail-areas');tabs.textContent='';
    document.querySelectorAll('#areas .tab').forEach(t=>{if(t.hidden)return;
      const b=h('button','ra'+(t.dataset.area===area?' on':''),AREAS[t.dataset.area].label);
      b.onclick=()=>enterArea(t.dataset.area);tabs.appendChild(b);});
    paintRail();
  }
  function paintRail(){
    if(!area)return;
    const rs=resolve(area),setup=AREAS[area].setup;let done=0,total=0,next=null;
    if(rs.length!==$('#rail-list').querySelectorAll('.ri').length){buildRail();return;}
    rs.forEach(r=>{const li=$('#rail-list').querySelector('.ri[data-id="'+r.it.id+'"]');if(!li)return;
      const cls='ri'+(r.state?' '+r.state:'')+(isOn(r.it.id)?' on':'');if(li.className!==cls)li.className=cls;
      const s=li.querySelector('.rl-s');if(s.textContent!==r.label)s.textContent=r.label;
      if(setup&&!r.it.extra&&!r.it.optional&&r.state!=='skip'){total++;if(r.state==='done')done++;else if(!next&&r.state==='now')next=r;}});
    const sum=setup&&total?done+'/'+total+'步完成':'';if($('#rail-sum').textContent!==sum)$('#rail-sum').textContent=sum;
    paintNext(rs,setup,done,total,next);
    lens($('#rail-list'),$('#rail-list .ri.on'));
  }
  // One line in the page's dark band: how far this area is and the next step. Opening it shows
  // every step with why it matters; the choice is remembered per area.
  function paintNext(rs,setup,done,total,next){
    const line=$('#nextline'),panel=$('#steps');
    if(!setup||view==='chat'){line.hidden=true;panel.hidden=true;return;}
    const head=document.querySelector('#'+(view==='group'?'groupnew':view)+' .page-head');
    if(head&&line.parentNode!==head){head.appendChild(line);head.after(panel);}
    line.hidden=false;
    const open=readLS('xh-steps-'+area)==='1';
    const txt=done+'/'+total+'步完成'+(next?'・下一步：'+next.n+'. '+next.it.title:(done===total?'・都設定好了':''));
    if($('#nl-text').textContent!==txt)$('#nl-text').textContent=txt;
    const goBtn=$('#nl-go');goBtn.hidden=!next||isOn(next.it.id);goBtn.onclick=()=>next&&go(next.it.id);
    $('#nl-more').textContent=open?'收起步驟':'看每一步';$('#nl-more').setAttribute('aria-expanded',open?'true':'false');
    panel.hidden=!open;
    if(!open)return;
    const sig=rs.map(r=>r.it.id+r.state+r.label).join('|');if(panel.dataset.sig===sig)return;panel.dataset.sig=sig;
    panel.textContent='';const g=h('div','steps');
    rs.filter(r=>!r.it.extra).forEach(r=>{const st=h('button','step '+(r.state||''));
      st.append(h('span','sn',fill('第%s步',r.n)),h('span','st',r.it.title),h('span','sw',r.it.why),h('span','ss',r.label));
      st.onclick=()=>go(r.it.id);g.appendChild(st);});
    panel.appendChild(g);
  }
  $('#nl-more').onclick=()=>{writeLS('xh-steps-'+area,readLS('xh-steps-'+area)==='1'?'0':'1');paintRail();};
  function readLS(k){try{return localStorage.getItem(k);}catch(e){return null;}}
  function writeLS(k,v){try{localStorage.setItem(k,v);}catch(e){}}
  const TILE_ICO={
    bell:'<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
    work:'<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    plan:'<path d="m3 17 2 2 4-4M3 7l2 2 4-4M13 6h8M13 12h8M13 18h8"/>',
    group:'<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',
    chat:'<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    done:'<path d="M22 11.1V12a10 10 0 1 1-5.9-9.1M22 4 12 14l-3-3"/>',
    flag:'<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1zM4 22v-7"/>',
    node:'<path d="M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01"/>',
    bolt:'<path d="M13 2 3 14h9l-1 8 10-12h-9z"/>',
    bot:'<path d="M12 8V4H8M4 8h16v12H4zM2 14h2M20 14h2M9 13v2M15 13v2"/>'};
  const HUE={red:'#ff8e93',blue:'#6b9cf5',green:'#34c49a',violet:'#a78bfa',orange:'#f59a5c',cyan:'#3fbfd9'};
  // The stat tiles in a page's dark band. A poll changes the numbers in place; the nodes are
  // built once, so nothing re-enters or shifts while the page is open.
  function heroTiles(box,tiles){
    if(box.children.length!==tiles.length){box.textContent='';tiles.forEach(t=>{
      const el=h(t.go?'button':'div','htile'),ic=h('span','hi'),tx=h('span','hx');if(t.go)el.type='button';
      ic.innerHTML='<svg class="i" viewBox="0 0 24 24">'+TILE_ICO[t.icon]+'</svg>';tx.append(h('b','hn'),h('span','hl'));el.append(ic,tx);box.appendChild(el);});}
    tiles.forEach((t,i)=>{const el=box.children[i],n=el.querySelector('.hn'),l=el.querySelector('.hl'),v=t.n==null?'0':String(t.n);
      el.style.setProperty('--c',HUE[t.hue]);el.classList.toggle('hot',!!t.hot);el.onclick=t.go||null;
      roll(n,v);if(l.textContent!==t.label)l.textContent=t.label;});
  }
  function setFacts(part){let changed=false;for(const k in part){if(railFacts[k]!==part[k]){railFacts[k]=part[k];changed=true;}}if(changed){paintRail();deskTiles();}}
  async function loadAdminFacts(force){
    if(!admin||(!force&&Date.now()-adminFactsAt<30000))return;adminFactsAt=Date.now();
    const [m,u,c,t,x,d,s,g,v]=await Promise.allSettled(['/api/model-providers','/api/users','/api/channels','/api/tls','/api/security-check','/api/folders','/api/machines','/api/plugins','/api/speech'].map(p=>api(p)));
    const part={};
    if(m.status==='fulfilled')part.models=m.value.models.length+m.value.file_models.length;
    if(u.status==='fulfilled')part.users=u.value.users.filter(x=>!x.disabled).length;
    if(c.status==='fulfilled')part.channels=c.value.channels.length+(c.value.config_telegram?1:0);
    if(t.status==='fulfilled')part.tls=!t.value.enabled?'off':(t.value.current&&!t.value.current.selfSigned?'ok':'self');
    if(x.status==='fulfilled')part.sec=x.value.verdict;
    if(d.status==='fulfilled')part.dirs=d.value.all.length;
    if(s.status==='fulfilled')part.machines=s.value.all.length;
    if(g.status==='fulfilled')part.plugins=plgOn(g.value);
    if(v.status==='fulfilled')part.speech=Object.values(v.value.offered).filter(Boolean).length;
    part.identity=!!(meta&&meta.identity);
    setFacts(part);
  }
  function go(id){
    if(ADM.includes(id)){showView('admin');admShow(id);return;}
    if(id==='group'){openGroupForm();return;}
    if(id==='team')loadMates();
    showView(id);
  }
  function enterArea(a){railSheet(false);go(lastIn[a]||(a==='work'?HOME():a==='admin'?admTab:AREAS[a].items[0].id));}
  document.querySelectorAll('#areas .tab').forEach(t=>t.onclick=()=>enterArea(t.dataset.area));
  function railSheet(open){document.body.classList.toggle('rail-open',open);$('#btn-rail').setAttribute('aria-expanded',open?'true':'false');}
  $('#btn-rail').onclick=()=>railSheet(!document.body.classList.contains('rail-open'));
  $('#rail-back').onclick=()=>railSheet(false);
  function railFold(fold){document.body.classList.toggle('rail-fold',fold);writeLS('xh-rail',fold?'fold':'');
    $('#rail-fold').title=fold?'展開左側':'收合左側';$('#rail-fold').setAttribute('aria-label',$('#rail-fold').title);}
  $('#rail-fold').onclick=()=>railFold(!document.body.classList.contains('rail-fold'));
  railFold(readLS('xh-rail')==='fold');

  // ---- views --------------------------------------------------------------------------
  let fleetTimer=null,trigTimer=null;
  function showView(name){
    const moved=view!==name;
    view=name;['desk','board','chat','plans','forge','events','fleet','admin','agent','team','group','rules','mcp'].forEach(k=>document.body.classList.toggle('view-'+k,k===name));
    const a=VIEW_AREA[name];if(name!=='admin')lastIn[a]=name;
    document.querySelectorAll('#areas .tab').forEach(t=>{const on=t.dataset.area===a;t.classList.toggle('on',on);if(on)lens($('#areas'),t);});
    if(a!==area){area=a;buildRail();}else paintRail();
    if(moved){const page=name==='chat'?null:document.getElementById(name==='group'?'groupnew':name);
      if(page){page.scrollTop=0;page.classList.remove('enter');void page.offsetWidth;page.classList.add('enter');setTimeout(()=>page.classList.remove('enter'),1300);}}
    if(a==='admin')loadAdminFacts(false);
    if(a==='team'){loadRules().then(r=>setFacts({rules:r.items.length}));if(name!=='mcp')api('/api/mcp').then(mcpFacts).catch(()=>{});}
    if(name==='team')renderMates();
    if(name==='group')renderGroupForm();
    if(deskTimer){clearInterval(deskTimer);deskTimer=null;}
    if(name==='desk'||name==='board'){renderDesk();deskTimer=setInterval(()=>{if(!document.hidden&&!gateOn)renderDesk();},3000);}
    if(name==='mcp')loadMcp();
    if(name==='rules'){$('#rule-form').textContent='';renderRules();}
    if(planTimer){clearInterval(planTimer);planTimer=null;}
    if(name==='forge')openForge();
    if(trigTimer){clearInterval(trigTimer);trigTimer=null;}
    if(name==='events'){renderTriggers();trigTimer=setInterval(()=>{if(!document.hidden&&!gateOn)renderTriggers();},10000);}
    if(name==='plans'){if(moved)$('#plan-form').textContent='';renderPlans();planTimer=setInterval(()=>{if(!document.hidden&&!gateOn)refreshPlans();},10000);}
    if(fleetTimer){clearInterval(fleetTimer);fleetTimer=null;}
    if(name==='fleet'){renderFleet();loadUsage();fleetTimer=setInterval(()=>{if(!document.hidden&&!gateOn)renderFleet();},2500);}
    if(agTimer){clearInterval(agTimer);agTimer=null;}
    if(name==='agent'){agShow(agTab,true);agTimer=setInterval(()=>{if(!document.hidden&&!gateOn&&(agTab==='inbox'||agTab==='tickets'))agRefresh();},5000);}
  }
  $('#logo').onclick=e=>{e.preventDefault();showView(HOME());};

  // ---- fleet --------------------------------------------------------------------------
  function fmtState(s){return s==='running'?'執行中':s==='waiting'?'等你回應':'閒置';}
  async function renderFleet(){
    try{
      const f=await api('/api/fleet');const k=Object.assign({},f.summary);
      (f.nodes||[]).forEach(n=>{const s=n.summary||{};['conversations','running','waiting','children'].forEach(key=>{k[key]=(k[key]||0)+(s[key]||0);});});
      const nodesUp=(f.nodes||[]).filter(n=>n.ok).length,nodesAll=(f.nodes||[]).length;
      // Redrawn every 2.5 s: only what changed is touched, and the entrance animation
      // plays once per element -- rebuilding everything made the whole page jump.
      const kp=$('#kpis');
      heroTiles(kp,[{icon:'chat',hue:'blue',n:k.conversations,label:'件任務'},{icon:'work',hue:'green',n:k.running,label:'件執行中'},
        {icon:'bell',hue:'red',n:k.waiting,label:'件等你回應',hot:k.waiting>0},
        nodesAll?{icon:'node',hue:'violet',n:nodesUp+'/'+nodesAll,label:'個節點在線'}:{icon:'bot',hue:'violet',n:k.children,label:'個代理'}]);
      const fc=$('#fleet-cnt');fc.hidden=!k.waiting;fc.textContent=k.waiting||'';setFacts({fleet:{running:k.running||0,waiting:k.waiting||0}});
      const lh=$('#local-head'),head='本機：'+f.node+'|v'+f.version+'・'+f.model;
      if(lh.dataset.sig!==head){lh.dataset.sig=head;lh.textContent='';lh.append(h('h2',null,'本機：'+f.node),h('span','m','v'+f.version+'・'+f.model));}
      syncCards($('#fleet-grid'),f.items,null,'本機還沒有任務。到「調度台」或「交談」交代第一件事。');
      const nb=$('#nodes');
      (f.nodes||[]).forEach(n=>{let sec=nb.querySelector('[data-node="'+CSS.escape(n.name)+'"]');
        if(!sec){sec=h('div');sec.dataset.node=n.name;sec.append(h('div','sect'),h('div','grid'));nb.appendChild(sec);}
        const hd=sec.firstChild,line=n.url+(n.ok?'・v'+(n.version||'?')+'・'+(n.model||'')+'・'+n.latency_ms+'ms':'');
        if(hd.dataset.sig!==line+(n.error||'')){hd.dataset.sig=line+(n.error||'');hd.textContent='';hd.append(h('h2',null,'節點：'+n.name),h('span','m',line));
          if(!n.ok)hd.appendChild(h('span','down','離線：'+(n.error||'')));}
        syncCards(sec.lastChild,n.ok?(n.items||[]):[],n,n.ok?'此節點沒有任務。':'');});
      [...nb.children].forEach(sec=>{if(!(f.nodes||[]).some(n=>n.name===sec.dataset.node))sec.remove();});
    }catch(e){console.error(e)}
  }
  function enter(el){el.classList.add('enter');el.addEventListener('animationend',()=>el.classList.remove('enter'),{once:true});return el;}
  function syncCards(grid,items,node,emptyText){
    // Keyed by conversation: unchanged cards stay put (a card being typed into is never replaced),
    // a card whose only change is the running time just updates that number.
    const seen=new Set();
    if(items.length||!emptyText)grid.querySelectorAll(':scope > .empty').forEach(e=>e.remove());
    items.forEach((it,i)=>{const key=it.id;seen.add(key);const sig=JSON.stringify(Object.assign({},it,{elapsed:null,last_activity:null}));
      let el=grid.querySelector(':scope > [data-key="'+CSS.escape(key)+'"]');
      if(el&&el.dataset.sig!==sig&&!el.contains(document.activeElement)){const fresh=card(it,node);fresh.dataset.key=key;fresh.dataset.sig=sig;el.replaceWith(fresh);el=fresh;}
      if(!el){el=enter(card(it,node));el.dataset.key=key;el.dataset.sig=sig;}
      const tm=el.querySelector('.tm'),txt=it.elapsed!=null?it.elapsed+'秒':'';if(tm&&tm.textContent!==txt)tm.textContent=txt;
      if(grid.children[i]!==el)grid.insertBefore(el,grid.children[i]||null);});
    [...grid.children].forEach(el=>{if(el.dataset.key&&!seen.has(el.dataset.key))el.remove();});
    if(!items.length&&emptyText&&!grid.children.length)grid.appendChild(h('div','empty',emptyText));
  }
  function card(it,node){
    const mine=!node&&it.id===conv,c=h('div','fc'+(mine?' current':''));
    const base=node?'/api/nodes/'+encodeURIComponent(node.name)+'/conversations/'+it.id:'/api/conversations/'+it.id;
    const u=it.usage||{};
    const head=h('div','head');const pill=h('span','pill '+it.state);pill.append(h('span','dot '+it.state),document.createTextNode(fmtState(it.state)));head.appendChild(pill);
    if(mine)head.appendChild(h('span','pill running','目前開著'));
    head.appendChild(h('span','grow'));head.appendChild(h('span','tm',it.elapsed!=null?it.elapsed+'秒':''));
    c.append(head,h('div','prev',it.preview||'（尚未送出訊息）'));
    const meta=h('div','meta');[fmtNum(u.total_tokens)+' tokens',(u.calls||0)+'次模型呼叫',(it.tool_calls||0)+'個步驟',it.model,'session '+it.session].forEach(t=>meta.appendChild(h('span',null,t)));c.appendChild(meta);
    const working=(it.agents||[]).filter(a=>a.status==='running');
    if(working.length){const kids=h('div','kids','代理：');working.forEach(a=>{const s=h('span',null,a.name+(a.role?'（'+a.role+'）':''));s.title=a.activity||a.task||'';kids.appendChild(s);});c.appendChild(kids);}
    else if(it.children.length){const kids=h('div','kids','子代理：');it.children.forEach(ch=>{const s=h('span',null,ch.name);s.title=ch.task;kids.appendChild(s);});c.appendChild(kids);}
    const ap=h('div','apprs');
    it.pending_approvals.forEach(a=>{const d=h('div','appr');d.appendChild(h('span','s',a.summary));
      const ok=h('button','btn primary sm','允許'),no=h('button','btn sm','拒絕');
      ok.onclick=()=>api(base+'/approvals',{method:'POST',body:{id:a.id,allow:true}}).then(renderFleet);
      no.onclick=()=>api(base+'/approvals',{method:'POST',body:{id:a.id,allow:false}}).then(renderFleet);
      d.append(ok,no);ap.appendChild(d);});
    (it.pending_questions||[]).forEach(q=>{
      const box=h('div','qbox');
      const qq=h('div','qq',q.question);box.appendChild(qq);
      const row=h('div','qrow');
      const reply=answer=>{answer=(answer||'').trim();if(!answer)return;
        api(base+'/answers',{method:'POST',body:{id:q.id,answer}}).then(renderFleet).catch(e=>{qq.textContent=q.question+'（送出失敗：'+e.message+'）';});};
      q.options.forEach(o=>{const b=h('button','btn sm',o.label);
        if(o.description)b.title=o.description;b.onclick=()=>reply(o.label);row.appendChild(b);});
      const field=h('input');field.placeholder='或自己輸入';
      imeSafeEnter(field,()=>reply(field.value));
      row.appendChild(field);box.appendChild(row);ap.appendChild(box);});
    c.appendChild(ap);
    const acts=h('div','acts');
    const open=h('button','btn sm'+(mine?' primary':''),node?'在節點開啟':(mine?'回到這個任務':'開啟'));
    if(node){open.onclick=()=>window.open(node.url,'_blank','noopener');}
    else{open.onclick=()=>openConversation(it);}
    acts.appendChild(open);
    if(it.running){const st=h('button','btn quiet sm','停止');st.onclick=()=>api(base+'/stop',{method:'POST',body:{}}).then(renderFleet);acts.appendChild(st);}
    c.appendChild(acts);
    return c;
  }
  // usage trend: one axis, one fixed hue per node, crosshair tooltip, legend, table view
  let usageSince='7d',usageData=null;
  const SERIES=8;
  function nodeColor(i){return 'var(--series-'+(Math.min(i,SERIES-1)+1)+')';}
  async function loadUsage(){
    try{
      const u=await api('/api/fleet/usage?since='+usageSince);
      const series=[{name:'本機：'+u.node,history:u.history}];
      (u.nodes||[]).forEach(n=>{if(n.ok)series.push({name:n.name,history:n.history});else series.push({name:n.name+'（離線）',history:null});});
      // more than 8 series fold into "其他" (never a generated hue)
      let shown=series.slice(0,SERIES);
      if(series.length>SERIES){const rest=series.slice(SERIES-1);const base=rest[0].history;shown=series.slice(0,SERIES-1);
        const other={name:'其他（'+rest.length+'）',history:base?{bucket:base.bucket,series:base.series.map((b,i)=>({start:b.start,total_tokens:rest.reduce((a,r)=>a+((r.history&&r.history.series[i])?r.history.series[i].total_tokens:0),0),calls:0,tool_calls:0,tasks:0}))}:null};shown.push(other);}
      usageData={bucket:(u.history||{}).bucket,series:shown};renderUsage();
    }catch(e){console.error(e)}
  }
  function fmtBucket(iso,bucket){const d=new Date(iso);return bucket==='hour'?(d.getMonth()+1)+'/'+d.getDate()+' '+String(d.getHours()).padStart(2,'0')+':00':(d.getMonth()+1)+'/'+d.getDate();}
  function swatch(si){const s=h('span','sw');s.style.background=nodeColor(si);return s;}
  function renderUsage(){
    const box=$('#usage-chart');box.textContent='';if(!usageData)return;
    const ref=usageData.series.find(s=>s.history);if(!ref){box.appendChild(h('div','empty','還沒有用量資料。'));return;}
    const buckets=ref.history.series,n=buckets.length,W=box.clientWidth||800,H=240,padL=56,padR=16,padT=12,padB=28;
    const top=Math.max(1,...usageData.series.flatMap(s=>s.history?s.history.series.map(b=>b.total_tokens):[0]));
    // Round tick steps (1, 2, 5 x 10^n): with a small maximum, quarters of it rounded to 0, 0, 1, 1, 1.
    let step=Math.max(1,Math.pow(10,Math.floor(Math.log10(top/4))));step=[1,2,5,10].map(m=>m*step).find(v=>v*4>=top)||step*10;
    const max=step*4;
    const x=i=>padL+(n<=1?0:(W-padL-padR)*i/(n-1)),y=v=>padT+(H-padT-padB)*(1-v/max);
    const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 '+W+' '+H);
    const grid=document.createElementNS(ns,'g');grid.setAttribute('class','grid');const axis=document.createElementNS(ns,'g');axis.setAttribute('class','axis');
    for(let t=0;t<=4;t++){const v=max*t/4,ln=document.createElementNS(ns,'line');ln.setAttribute('x1',padL);ln.setAttribute('x2',W-padR);ln.setAttribute('y1',y(v));ln.setAttribute('y2',y(v));grid.appendChild(ln);
      const tx=document.createElementNS(ns,'text');tx.setAttribute('x',padL-8);tx.setAttribute('y',y(v)+4);tx.setAttribute('text-anchor','end');tx.textContent=v>=1000?(Math.round(v/100)/10)+'k':Math.round(v);axis.appendChild(tx);}
    const ticks=Math.min(n,6);for(let k=0;k<ticks;k++){const i=Math.round(k*(n-1)/Math.max(1,ticks-1));const tx=document.createElementNS(ns,'text');tx.setAttribute('x',x(i));tx.setAttribute('y',H-8);tx.setAttribute('text-anchor',k===0?'start':k===ticks-1?'end':'middle');tx.textContent=fmtBucket(buckets[i].start,usageData.bucket);axis.appendChild(tx);}
    svg.append(grid,axis);
    usageData.series.forEach((s,si)=>{if(!s.history)return;const g=document.createElementNS(ns,'g');g.setAttribute('class','series');const p=document.createElementNS(ns,'path');
      p.setAttribute('d',s.history.series.map((b,i)=>(i?'L':'M')+x(i)+' '+y(b.total_tokens)).join(' '));p.setAttribute('stroke',nodeColor(si));g.appendChild(p);
      s.history.series.forEach((b,i)=>{if(!b.total_tokens)return;const c=document.createElementNS(ns,'circle');c.setAttribute('cx',x(i));c.setAttribute('cy',y(b.total_tokens));c.setAttribute('r',4);c.setAttribute('fill',nodeColor(si));g.appendChild(c);});
      svg.appendChild(g);});
    const cross=document.createElementNS(ns,'line');cross.setAttribute('class','crosshair');cross.setAttribute('y1',padT);cross.setAttribute('y2',H-padB);svg.appendChild(cross);
    const tip=h('div','viz-tip');box.append(svg,tip);
    svg.addEventListener('mousemove',ev=>{const r=svg.getBoundingClientRect();const px=(ev.clientX-r.left)*W/r.width;let i=0,best=1e9;for(let k=0;k<n;k++){const d=Math.abs(x(k)-px);if(d<best){best=d;i=k;}}
      cross.setAttribute('x1',x(i));cross.setAttribute('x2',x(i));cross.style.opacity=1;
      tip.textContent='';tip.appendChild(h('div','t',fmtBucket(buckets[i].start,usageData.bucket)));
      usageData.series.forEach((s,si)=>{const b=s.history?s.history.series[i]:null;const r2=h('div','r');r2.append(swatch(si),document.createTextNode(s.name+'：'+(b?fmtNum(b.total_tokens)+' tokens・'+b.calls+'次呼叫':'—')));tip.appendChild(r2);});
      const left=Math.min(r.width-160,Math.max(0,(x(i)*r.width/W)+12));tip.style.left=left+'px';tip.style.top='8px';tip.style.opacity=1;});
    svg.addEventListener('mouseleave',()=>{cross.style.opacity=0;tip.style.opacity=0;});
    const lg=$('#usage-legend');lg.textContent='';usageData.series.forEach((s,si)=>{const sp=h('span');sp.append(swatch(si),document.createTextNode(s.name));lg.appendChild(sp);});
    const tb=$('#usage-table');tb.textContent='';const table=h('table'),hr=h('tr');hr.appendChild(h('th',null,'時段'));usageData.series.forEach(s=>hr.appendChild(h('th',null,s.name)));table.appendChild(hr);
    buckets.forEach((b,i)=>{const tr=h('tr');tr.appendChild(h('td',null,fmtBucket(b.start,usageData.bucket)));usageData.series.forEach(s=>tr.appendChild(h('td',null,s.history?fmtNum(s.history.series[i].total_tokens):'—')));table.appendChild(tr);});
    tb.appendChild(table);
  }
  document.querySelectorAll('#usage [data-since]').forEach(b=>b.onclick=()=>{usageSince=b.dataset.since;document.querySelectorAll('#usage [data-since]').forEach(o=>o.classList.toggle('on',o===b));loadUsage();});
  $('#usage-table-toggle').onclick=()=>{const t=$('#usage-table');t.hidden=!t.hidden;$('#usage-table-toggle').textContent=t.hidden?'表格':'圖表';$('#usage-chart').style.display=t.hidden?'':'none';};
  window.addEventListener('resize',()=>{if(view==='fleet')renderUsage();});

  // --- identity ---------------------------------------------------
  function saveToken(){try{token?localStorage.setItem('xh-token',token):localStorage.removeItem('xh-token')}catch(e){}}
  function loadToken(){try{token=localStorage.getItem('xh-token')||null}catch(e){token=null}}
  let gateMode='users';
  function showGate(on,mode){
    gateOn=on!==false;
    if(mode)gateMode=mode;
    const tokenMode=gateMode==='token';
    $('#gate-users').hidden=tokenMode;
    $('#gate-token-box').hidden=!tokenMode;
    // A hidden field marked required silently blocks the submit; disabled
    // fields are left out of validation, so disable whichever is not shown.
    $('#gate-user').disabled=$('#gate-pass').disabled=tokenMode;
    $('#gate-token').disabled=!tokenMode;
    $('#gate-sub').textContent=tokenMode
      ?'這台節點以存取權杖保護。權杖存放在啟動服務時指定的檔案裡，請向管理者索取。'
      :'請以你的帳號登入。';
    $('#gate-go').textContent=tokenMode?'進入':'登入';
    $('#gate').classList.toggle('on',gateOn);
    // A late 401 must not pull the cursor out of a field the person is typing in.
    if(gateOn&&!$('#gate').contains(document.activeElement))setTimeout(()=>$(tokenMode?'#gate-token':'#gate-user').focus(),50);
  }
  async function signIn(user,password){
    const r=await fetch('/api/login',{method:'POST',
      headers:{'Content-Type':'application/json','X-XHarness-Client':'1'},
      body:JSON.stringify({user,password})});
    let d={};try{d=await r.json()}catch(e){}
    if(!r.ok)throw new Error(d.error||('HTTP '+r.status));
    token=d.token;saveToken();return d.user;
  }
  // The submit is driven by Enter, so an IME confirming a candidate must not send
  // a half-typed form: three checks, any one of them is enough.
  let gateComposing=false;
  ['#gate-user','#gate-pass','#gate-token'].forEach(sel=>{
    $(sel).addEventListener('compositionstart',()=>{gateComposing=true;});
    $(sel).addEventListener('compositionend',()=>{gateComposing=false;});
    $(sel).addEventListener('keydown',e=>{
      if(e.key==='Enter'&&(gateComposing||e.isComposing||e.keyCode===229))e.preventDefault();
    });
  });
  $('#gate-form').addEventListener('submit',async e=>{
    e.preventDefault();
    if(gateComposing)return;
    const btn=$('#gate-go');btn.disabled=true;$('#gate-err').textContent='';
    try{
      if(gateMode==='token'){
        const candidate=$('#gate-token').value.trim();
        // Check it before keeping it: a wrong token saved to storage would
        // only bring the gate straight back after the reload.
        const r=await fetch('/api/meta',{headers:{'Authorization':'Bearer '+candidate,'X-XHarness-Client':'1'}});
        if(!r.ok)throw new Error('權杖不正確');
        token=candidate;saveToken();
      }else{
        await signIn($('#gate-user').value.trim(),$('#gate-pass').value);
      }
      $('#gate-pass').value='';$('#gate-token').value='';showGate(false);location.reload();
    }catch(err){$('#gate-err').textContent=err.message;}
    finally{btn.disabled=false;}
  });
  $('#btn-logout').onclick=async()=>{
    try{await api('/api/logout',{method:'POST',body:{}})}catch(e){}
    token=null;saveToken();location.reload();
  };

  const APPROVAL_TEXT={prompt:'手動：每個動作先問你',review:'自動：收不回來的事才問你',auto:'自動：所有動作都不問你'};
  function applyMeta(m){
    meta=m;
    $('#model-name').textContent=m.model;$('#modelchip').title='模型'+m.model+'・'+m.base_url;
    $('#menu-model').textContent=m.model;
    $('#menu-sandbox').textContent=m.sandbox||'未啟用';
    $('#menu-approval').textContent=APPROVAL_TEXT[m.approval]||m.approval;
    $('#menu-node').textContent=(m.node||'-')+'・v'+m.version;
    fillAccess();
    $('#hero-sub').textContent=m.approval==='auto'?'目前設定為自動核准：代理改東西之前不會先問你。':'';$('#hero-sub').hidden=m.approval!=='auto';
    me=m.user;admin=!!m.admin;
    tlsBar(m.tls);
    if(m.identity&&me){
      $('#who-name').textContent=me.display;
      $('#who-initial').textContent=(me.display||me.name).trim().charAt(0);
      $('#menu-name').textContent=me.display;
      $('#menu-role').textContent=me.role==='admin'?'管理者':'一般使用者';
      $('#btn-logout').hidden=$('#btn-devices').hidden=false;
    }
    $('#nav-admin').hidden=!admin;
    if(admin)api('/api/superagent').then(agBadge).catch(()=>{});
    loadPlans();
    buildRail();
    refreshQuota();
  }
  async function refreshQuota(){
    if(!me)return;
    try{
      const d=await api('/api/me');
      const q=d.quota&&d.quota.day;dayQuota=q&&q.limit?q:null;
      if(q&&q.limit){
        const pct=Math.min(100,Math.round(q.used/q.limit*100));
        $('#menu-quota-row').hidden=false;
        $('#menu-quota-bar').style.width=pct+'%';
        $('#menu-quota-text').textContent=pct+'%';
      }
    }catch(e){}
  }

  // --- admin ------------------------------------------------------
  let repSince='30d';

  // ---- the resident agent ---------------------------------------------------------------
  let agTimer=null,agTab='inbox',agTk='open',agData=null,agSettings=null,agSig={};
  const AG_STAGE={answer:'等你回答',review:'待驗收',blocked:'卡住了',failed:'失敗',delivery:'送不進去',queued:'排隊中'};
  const AG_WHERE={filtered:'篩掉',ignore:'忽略',accept:'接成工單',stop:'停止',unavailable:'未完成評估',ticket:'送到工單',evaluating:'評估中',queued:'排隊中'};
  const AG_OUT={completed:'完成',merged:'PR已合併',closed:'PR已關閉',dropped:'不需處理',stopped:'被停止'};
  const tpe=t=>t?new Date(t).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',hour12:false,month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'';
  function agBadge(d){setFacts({agentOn:true,agent:(d.person||[]).length+(d.problems||[]).length});}
  function agShow(which,fresh){
    agTab=which;['inbox','tickets','events','settings'].forEach(k=>{$('#ag-'+k).hidden=(k!==which);});
    document.querySelectorAll('[data-ag]').forEach(b=>b.classList.toggle('on',b.dataset.ag===which));
    if(fresh||!agSettings)agLoadSettings();
    agRefresh();
  }
  document.querySelectorAll('[data-ag]').forEach(b=>b.onclick=()=>agShow(b.dataset.ag));
  document.querySelectorAll('[data-tk]').forEach(b=>b.onclick=()=>{agTk=b.dataset.tk;document.querySelectorAll('[data-tk]').forEach(x=>x.classList.toggle('on',x===b));agSig.tk='';agRefresh();});
  async function agLoadSettings(){try{agSettings=await api('/api/superagent/settings');agTrack();if(agTab==='settings')agForm();}catch(e){toast(e.message,true);}}
  // Re-render a block only when its data changed: polling never rebuilds an unchanged page.
  function agPut(key,data,render){const s=JSON.stringify(data);if(agSig[key]===s)return;agSig[key]=s;render();}
  async function agRefresh(){
    try{agData=await api('/api/superagent');}catch(e){return;}
    agBadge(agData);
    const m=$('#ag-mode');m.textContent=agData.paused?'已暫停':({off:'不主動',observe:'觀察中',auto:'自動接單'}[agData.mode]||agData.mode);
    m.className='pill '+(agData.paused?'error':agData.mode==='auto'?'running':'waiting');
    $('#ag-pause').textContent=agData.paused?'恢復':'暫停';
    $('#ag-inbox-cnt').textContent=(agData.person.length||'')+'';
    agTrack();
    if(agTab==='inbox')agPut('inbox',[agData.person,agData.problems,agData.pendingWrites,agData.counts,agData.workers,agData.working.length],agInbox);
    if(agTab==='tickets'){const d=await api('/api/superagent/tickets?state='+agTk);agPut('tk',[agTk,d],()=>agTickets(d.tickets));}
    if(agTab==='events'){const d=await api('/api/superagent/threads');agPut('ev',d,()=>agEvents(d.threads));}
  }
  $('#ag-pause').onclick=async()=>{try{await api('/api/superagent',{method:'POST',body:{action:agData&&agData.paused?'resume':'pause'}});agRefresh();}catch(e){toast(e.message,true);}};
  function agSteps(){
    const s=agSettings&&agSettings.settings;if(!s)return [];
    const srcs=Object.entries(s.sources),health=k=>(agData&&agData.sources[k])||{};
    const ok=srcs.filter(([k,v])=>(v.kind!=='github'||v.tokenSet)&&health(k).state!=='error');
    const bad=srcs.map(([k])=>health(k)).find(x=>x.state==='error');
    const allowed=srcs.reduce((n,[k])=>n+((s.policy.sources[k]||{}).allowed||[]).length,0);
    const rules=s.policy.rules.filter(r=>r.enabled).length,mode=s.eval.mode;
    return [
      {t:'接上來源',w:'GitHub存放庫或Telegram群組；代理才收得到事件',done:ok.length>0,bad:bad?bad.detail:''},
      {t:'設定誰能叫它',w:'名單上的人點名代理，就是明確的要求',done:allowed>0,need:1},
      {t:'寫主動規則',w:'哪些事不用點名也能做；不寫也能用',done:rules>0,opt:true},
      {t:'先觀察',w:'只記錄「本來會接」，核對對不對',done:mode!=='off'},
      {t:'開自動接單',w:'觀察沒問題再開；對外寫入仍要核准',done:mode==='auto',opt:true,need:4},
    ];
  }
  function agTrack(){
    const steps=agSteps(),box=$('#ag-track');if(!steps.length){box.textContent='';return;}
    agPut('track',[steps],()=>{
      box.textContent='';const done=steps.filter(x=>x.done).length,next=steps.findIndex(x=>!x.done&&!x.opt);
      const th=h('div','th');th.append(h('b',null,done+'/'+steps.length+'步完成'),h('span',null,next>=0?'下一步：'+(next+1)+'. '+steps[next].t:'基本設定都完成了'));box.appendChild(th);
      const g=h('div','steps');
      steps.forEach((x,i)=>{
        const blocked=x.need&&!steps[x.need-1].done;
        const b=h('button','step '+(x.done?'done':blocked?'blocked':i===next?'now':x.opt?'skip':''));b.type='button';
        b.append(h('span','sn',fill('第%s步',(i+1))),h('span','st',x.t),h('span','sw',x.bad||x.w),
          h('span','ss',x.done?'已完成':blocked?fill('要先完成第%s步',x.need):i===next?'現在做這步':x.opt?'可略過':'未完成'));
        b.onclick=()=>agShow('settings');g.appendChild(b);
      });
      box.appendChild(g);
    });
  }
  function agInbox(){
    const d=agData,k=$('#ag-kpis');k.textContent='';
    const kpi=(n,l,hot)=>{const b=h('div','kpi'+(hot?' hot':''));b.append(h('div','n',String(n)),h('div','l',l));k.appendChild(b);};
    kpi(d.person.length,'等你處理',d.person.length>0);kpi(d.working.length,'進行中');
    kpi(d.counts['trigger.received']||0,'24小時收到的事件');kpi(d.workers+' / '+d.maxWorkers,'工作代理');
    const p=$('#ag-person');p.textContent='';
    if(d.pendingWrites)p.appendChild(h('div','sect')).append(h('h2',null,d.pendingWrites+'則對外留言等你核准'),h('span','m','在「常駐代理：對外寫入待核准」對話或Telegram按核准。'));
    if(!d.person.length&&!d.pendingWrites){p.appendChild(h('div','empty')).append(h('b',null,'沒有等你處理的事'),document.createTextNode('有結果要驗收、有問題要你決定時，會出現在這裡並通知你。'));}
    else if(d.person.length){
      p.appendChild(h('div','sect')).appendChild(h('h2',null,'等你處理'));
      const g=h('div','chgrid');d.person.forEach(t=>g.appendChild(agCard(t)));p.appendChild(g);
    }
    const pr=$('#ag-problems');pr.textContent='';
    if(d.problems.length){
      pr.appendChild(h('div','sect')).append(h('h2',null,'系統問題'),h('span','m','來源斷線、寫回失敗、評估逾時。'));
      d.problems.forEach(x=>{const r=h('div','agrow');r.append(h('span','where','問題'),h('div','tx',x.kind+'：'+(x.error||'')),h('span','tm',tpe(x.at)));
        if(x.decisionId){const b=h('button','btn sm quiet','知道了');b.onclick=()=>agAct({action:'dismiss',decision:x.decisionId});r.appendChild(b);}
        else if(!/^source|^stored/.test(x.kind)){const b=h('button','btn sm quiet','清除');b.onclick=()=>agAct({action:'clear-problem',kind:x.kind});r.appendChild(b);}
        pr.appendChild(r);});
    }
  }
  function agCard(t){
    const c=h('div','agcard'),hd=h('div','hd');
    hd.append(h('h3',null,t.title),h('span','pill '+(t.stage.stage==='person'?'waiting':'running'),AG_STAGE[t.stage.action]||(t.ended?AG_OUT[t.ended.outcome]:t.stage.stage==='idle'?'等下一則訊息':'進行中')));
    c.appendChild(hd);
    if(t.attention)c.appendChild(h('div','q','問你：'+t.attention.question));
    else if(t.report&&t.report.summary)c.appendChild(h('div','ln',t.report.summary.slice(0,400)));
    c.appendChild(h('div','ln','範圍：'+t.scope+(t.origin.actor?'・來自'+t.origin.actor:'')+'・'+tpe(t.updatedAt)));
    const a=h('div','acts');
    if(t.conversation){const b=h('button','btn sm','看工作過程');b.onclick=()=>openConversation({id:t.conversation});a.appendChild(b);}
    if(t.origin.url){const l=h('a','btn sm quiet','原始訊息');l.href=t.origin.url;l.target='_blank';l.rel='noopener';a.appendChild(l);}
    if(t.stage.action==='blocked'||t.stage.action==='failed'||t.stage.action==='delivery'){const b=h('button','btn sm','重試');b.onclick=()=>agAct({action:'retry',ticket:t.id});a.appendChild(b);}
    if(!t.ended){const b=h('button','btn sm quiet','停止');b.onclick=async()=>{if(await askConfirm('停止這張工單？','停止後它不再收任何訊息；要重做得重新點名代理。','停止'))agAct({action:'stop',ticket:t.id});};a.appendChild(b);}
    c.appendChild(a);return c;
  }
  function agTickets(list){
    const box=$('#ag-tk-list');box.textContent='';
    if(!list.length){box.appendChild(h('div','empty',agTk==='open'?'目前沒有進行中的工單。':'還沒有結束的工單。'));return;}
    const g=h('div','chgrid');g.style.padding='8px';list.forEach(t=>g.appendChild(agCard(t)));box.appendChild(g);
  }
  function agEvents(threads){
    const box=$('#ag-ev-list');box.textContent='';
    if(!threads.length){box.appendChild(h('div','empty',agData&&agData.sources&&Object.keys(agData.sources).length?'還沒有收到事件。':'還沒接上任何來源：先到「設定」接上GitHub。'));return;}
    threads.forEach(th=>{
      const w=h('div','agthread');w.appendChild(h('h4',null,th.key+(th.subscriptions.length?'・'+th.subscriptions.length+'張工單訂閱':'')+(th.evaluating?'・評估中':'')));
      th.triggers.forEach(t=>{
        const r=h('div','agrow');r.appendChild(h('span','where'+(t.where==='ticket'||t.where==='accept'?' ticket':''),AG_WHERE[t.where]||t.where));
        const tx=h('div','tx');tx.append(h('b',null,(t.actor||'CI')+(t.addressed?'（點名）':'')+'：'),document.createTextNode(t.text.slice(0,200)));
        if(t.reason)tx.appendChild(h('div','muted',t.reason));r.appendChild(tx);r.appendChild(h('span','tm',tpe(t.at)));
        if(t.human&&(t.where==='ignore'||t.where==='filtered'||t.where==='unavailable')){const b=h('button','btn sm quiet','重新評估');b.onclick=()=>agAct({action:'requeue',trigger:t.id});r.appendChild(b);}
        w.appendChild(r);
      });
      box.appendChild(w);
    });
  }
  async function agAct(body){try{await api('/api/superagent',{method:'POST',body});toast('已送出');agSig={};agRefresh();}catch(e){toast(e.message,true);}}
  function agForm(){
    const f=$('#ag-form');f.textContent='';const s=JSON.parse(JSON.stringify(agSettings.settings));
    const ghEntry=Object.entries(s.sources).find(([k,v])=>v.kind==='github')||['github',{kind:'github',enabled:true,config:{receive:{}},tokenSet:false}];
    const sid=ghEntry[0],src=ghEntry[1],cfg=src.config||{};cfg.receive=cfg.receive||{};
    const part=s.policy.sources[sid]||{allowed:[],bots:[],admission:{}};
    const form=document.createElement('form');form.autocomplete='off';
    const sec=t=>form.appendChild(h('h3',null,t));
    function row(label,input,hint){const r=h('div','chrow'),l=h('label',null,label),w=h('div');if(input.id)l.htmlFor=input.id;w.appendChild(input);if(hint)w.appendChild(h('div','chhint',hint));r.append(l,w);form.appendChild(r);return input;}
    const field=(tag,props)=>Object.assign(h(tag,'field'),props);
    sec('1. 接上GitHub');
    const repo=row('存放庫',field('input',{id:'agf-repo',value:cfg.repository||'',placeholder:'owner/name',spellcheck:false}),'代理只看這個存放庫。');
    const login=row('代理帳號',field('input',{id:'agf-login',value:cfg.login||'',placeholder:'留空會用權杖查出來',spellcheck:false}),'建議用專用帳號；有人在留言裡@這個帳號，就是點名代理。');
    const tok=row('權杖',field('input',{id:'agf-token',type:'password',autocomplete:'new-password',placeholder:src.tokenSet?'已加密保存；留空表示不變':'貼上只限這個存放庫的權杖'}),'權限只給Issues、Pull requests、Contents。加密保存，本頁不再顯示；工作代理拿不到它。');
    const recv=h('div','chevents');[['issues','新Issue'],['pulls','新PR'],['comments','所有留言'],['ci','預設分支CI']].forEach(([k,l])=>{const lb=h('label'),cb=document.createElement('input');cb.type='checkbox';cb.dataset.k=k;cb.checked=!!cfg.receive[k];lb.append(cb,document.createTextNode(l));recv.appendChild(lb);});
    row('全部都收',recv,'不勾也收得到點名代理的訊息與已訂閱的討論；勾了才會評估沒點名的訊息（要配合主動規則）。');
    const tgEntry=Object.entries(s.sources).find(([k,v])=>v.kind==='telegram')||['telegram',{kind:'telegram',enabled:true,config:{chats:[]}}];
    const tgid=tgEntry[0],tgcfg=tgEntry[1].config||{chats:[]},tgpart=s.policy.sources[tgid]||{allowed:[],bots:[],admission:{}};
    const chats=row('Telegram群組',field('textarea',{id:'agf-chats',value:(tgcfg.chats||[]).map(c=>c.id+(c.all?' *':'')+(c.name?' '+c.name:'')).join('\n'),placeholder:'-1001234567890 * 研發群'}),
      '一行一個群組chat id（負數），後面加 * 表示全收、再加名稱。用節點已掛的Telegram機器人；要收沒點名的訊息，機器人要關掉隱私模式或設成管理員。');
    sec('2. 誰能叫它');
    const allowed=row('名單',field('textarea',{id:'agf-allowed',value:(part.allowed||[]).map(x=>x.id).join('\n'),placeholder:'GitHub帳號，一行一個'}),'名單上的人點名代理，就是明確的要求；其他人點名預設不理。');
    const bots=row('可信的機器人',field('textarea',{id:'agf-bots',value:(part.bots||[]).map(x=>x.id).join('\n'),placeholder:'例如dependabot[bot]'}),'它們的訊息最多只能是「推斷」，要符合主動規則才會接。');
    const tgAllowed=row('Telegram名單',field('textarea',{id:'agf-tgallowed',value:(tgpart.allowed||[]).map(x=>x.id+(x.name?' '+x.name:'')).join('\n'),placeholder:'Telegram使用者id（數字），一行一個，可加名字'}),
      '用數字id，不用顯示名稱（名稱可以改，冒名就擋不住）。不知道id：先在群組裡講一句話，到「事件」看。');
    sec('3. 主動規則');
    const rules=h('div','rules');
    function ruleBox(r){const b=h('div','rulebox'),hd=h('div','chevents'),lb=h('label'),cb=document.createElement('input');cb.type='checkbox';cb.checked=r.enabled;lb.append(cb,document.createTextNode('啟用'));
      const nm=field('input',{value:r.name,placeholder:'規則名稱'}),ins=field('textarea',{value:r.instruction,placeholder:'什麼情況下、做到哪裡為止'});
      const del=h('button','btn sm quiet','刪除');del.type='button';del.onclick=()=>b.remove();hd.append(lb,del);b.append(hd,nm,ins);b.dataset.id=r.id;b._get=()=>({id:r.id,name:nm.value.trim(),enabled:cb.checked,instruction:ins.value.trim()});return b;}
    s.policy.rules.forEach(r=>rules.appendChild(ruleBox(r)));
    const add=h('button','btn sm','新增規則');add.type='button';add.onclick=()=>rules.appendChild(ruleBox({id:'rule-'+Date.now().toString(36),name:'',enabled:true,instruction:''}));
    row('規則',rules,'代理不經點名主動做事，一定要符合其中一條；每條都會被逐一判斷。');form.lastChild.lastChild.appendChild(add);
    sec('4. 接單模式與寫回');
    const mode=field('select',{id:'agf-mode'});[['off','不主動：只做被點名的事'],['observe','觀察：只記錄本來會接的'],['auto','自動接單：符合規則就接']].forEach(([v,l])=>{const o=new Option(l,v);o.selected=s.eval.mode===v;mode.appendChild(o);});
    row('接單模式',mode,'建議先觀察一週，在「事件」核對紀錄再開自動。');
    const writes=field('select',{id:'agf-writes'});[['approve','每一則都要核准（建議）'],['auto','接下的工作直接留言']].forEach(([v,l])=>{const o=new Option(l,v);o.selected=s.writes===v;writes.appendChild(o);});
    row('對外寫入',writes,'留言、開PR都算；核准在網頁或Telegram按。');
    sec('5. 工作代理');
    const workers=row('同時幾個',field('input',{id:'agf-workers',type:'number',min:1,max:16,value:s.executor.maxWorkers}),'另外永遠保留一個給人的跟進，新工作擋不住你。');
    const check=row('開PR前檢查',field('input',{id:'agf-check',value:s.executor.check||'',placeholder:'例如python -m pytest -q',spellcheck:false}),'由系統執行（沙箱內），失敗就不開PR。');
    const acts=h('div','acts'),save=h('button','btn primary','儲存');save.type='submit';acts.appendChild(save);form.appendChild(acts);
    form.onsubmit=async e=>{e.preventDefault();
      const lines=t=>t.value.split(/\n|,/).map(x=>x.trim()).filter(Boolean).map(id=>({id}));
      const receive={};recv.querySelectorAll('input').forEach(cb=>receive[cb.dataset.k]=cb.checked);
      const config={...cfg,repository:repo.value.trim(),login:login.value.trim(),receive};if(tok.value.trim())config.token=tok.value.trim();
      const chatList=chats.value.split('\n').map(l=>l.trim()).filter(Boolean).map(l=>{const m=l.match(/^(-?\d+)\s*(\*)?\s*(.*)$/);return m?{id:Number(m[1]),all:!!m[2],name:m[3]||''}:null;}).filter(Boolean);
      const people=t=>t.value.split('\n').map(l=>l.trim()).filter(Boolean).map(l=>{const [id,...rest]=l.split(/\s+/);return {id,name:rest.join(' ')};});
      const srcs=Object.fromEntries(Object.entries(s.sources).map(([k,v])=>[k,{kind:v.kind,enabled:v.enabled,config:v.config}]));
      if(repo.value.trim())srcs[sid]={kind:'github',enabled:true,config};else delete srcs[sid];
      if(chatList.length)srcs[tgid]={kind:'telegram',enabled:true,config:{chats:chatList}};else delete srcs[tgid];
      const next={...s,sources:srcs,
        policy:{rules:[...rules.querySelectorAll('.rulebox')].map(b=>b._get()).filter(r=>r.name&&r.instruction),
          sources:{...s.policy.sources,[sid]:{...part,allowed:lines(allowed),bots:lines(bots)},[tgid]:{...tgpart,allowed:people(tgAllowed)}}},
        eval:{...s.eval,mode:mode.value},writes:writes.value,executor:{...s.executor,maxWorkers:parseInt(workers.value,10)||3,check:check.value.trim()}};
      save.disabled=true;
      try{await api('/api/superagent',{method:'POST',body:{action:'save',settings:next}});toast('已儲存');tok.value='';await agLoadSettings();agSig={};}
      catch(err){toast(err.message,true);}finally{save.disabled=false;}
    };
    f.appendChild(form);
  }
  function admShow(which){
    admTab=which;ADM.forEach(k=>{$('#adm-'+k).hidden=(k!==which);});
    const r=resolve('admin').find(x=>x.it.id===which);
    if(r){$('#adm-eb').textContent=r.n?fill('管理・第%s步',r.n):'管理';$('#adm-h1').textContent=r.it.title;$('#adm-p').textContent=r.it.why;}
    paintRail();
    if(which==='mdl')loadModelAdmin();
    if(which==='sec')loadSecurity();
    if(which==='tls')loadTls();
    if(which==='rep')loadReport();
    if(which==='usr')loadUsers();
    if(which==='ch')loadChannels();
    if(which==='dir'){closeDirForm();loadDirs();}
    if(which==='ssh'){sshForm();loadMachines();}
    if(which==='plg')plgShow('mine');
    if(which==='spk')loadSpeechAdmin();
  }
  function checkRow(state,label,title,detail,fix){
    const row=h('div','chk');row.append(h('span','st '+state,label));
    const bd=h('div','bd');bd.append(h('div','ti',title),h('div','de',detail));if(fix)bd.appendChild(h('div','fx',fix));row.appendChild(bd);return row;
  }
  // ---- HTTPS and certificates (admin) ----------------------------------------
  let tlsData=null,tlsPane='hosts',tlsFiles=[],tlsNeed={pw:false,kpw:false};
  function tlsBar(t){
    const bar=$('#tlsbar');
    if(!t||!(t.level==='urgent'||t.level==='expired')){bar.hidden=true;return;}
    bar.textContent='';bar.className='tlsbar'+(t.level==='expired'?' bad':'');
    bar.append(h('b',null,t.level==='expired'?'HTTPS憑證已過期':fill('HTTPS憑證剩%s天',t.daysLeft)),
      h('span',null,t.level==='expired'?t.validToTaipei+'（台北時間）過期，使用者連線會看到憑證錯誤。':t.validToTaipei+'（台北時間）到期，請向憑證廠商續約後上傳。'));
    const fix=h('button','btn sm primary','去換憑證');fix.onclick=()=>go('tls');
    bar.appendChild(fix);bar.hidden=false;
  }
  function tlsSteps(d){
    const c=d.current||{},imported=c.source==='imported';
    return [
      {t:'確認使用者會打的網址',w:'憑證必須涵蓋這些主機名稱與IP',done:(d.hosts||[]).length>0,pane:'hosts'},
      {t:'取得憑證',w:'已有憑證就直接上傳；沒有就在這裡產生CSR交給憑證廠商',done:imported||!!d.csr,pane:'get'},
      {t:'上傳並檢查',w:'先看懂哪裡有問題再決定套不套',done:imported,pane:'up'},
      {t:'套用',w:'不用重新啟動，失敗會自動換回舊的',done:imported&&!c.selfSigned,pane:'up'},
      {t:'開啟HSTS',w:'讓瀏覽器以後一律走HTTPS',done:!!c.hsts,need:4,pane:'more'},
    ];
  }
  function tlsTrack(d){
    const steps=tlsSteps(d),box=$('#tls-track');box.textContent='';
    const done=steps.filter(x=>x.done).length,next=steps.findIndex(x=>!x.done);
    const th=h('div','th');th.append(h('b',null,done+'/'+steps.length+'步完成'),h('span',null,next>=0?'下一步：'+(next+1)+'. '+steps[next].t:'憑證都設定好了'));box.appendChild(th);
    const g=h('div','steps');
    steps.forEach((x,i)=>{
      const blocked=x.need&&!steps[x.need-1].done;
      const b=h('button','step '+(x.done?'done':blocked?'blocked':i===next?'now':''));b.type='button';
      b.append(h('span','sn',fill('第%s步',(i+1))),h('span','st',x.t),h('span','sw',x.w),
        h('span','ss',x.done?'已完成':blocked?fill('要先完成第%s步',x.need):i===next?'現在做這步':'未完成'));
      b.onclick=()=>tlsShow(x.pane);g.appendChild(b);
    });
    box.appendChild(g);
    const dot={hosts:!steps[0].done,get:!steps[1].done,up:!steps[3].done,more:steps[3].done&&!steps[4].done};
    document.querySelectorAll('[data-tls]').forEach(b=>b.classList.toggle('todo',!!dot[b.dataset.tls]));
  }
  function tlsCard(d){
    const box=$('#tls-card'),c=d.current;box.textContent='';box.className='tlscard';
    if(!c){box.append(h('div','v','讀不到目前的憑證；到「4 HSTS與還原」重產暫用自簽。'));return;}
    if(c.level==='expired'||c.level==='urgent')box.classList.add('bad');else if(c.level==='warn'||c.selfSigned)box.classList.add('warn');
    const kv=(k,v,mono)=>{const d2=h('div');d2.append(h('div','k',k),h('div','v'+(mono?' mono':''),v));box.appendChild(d2);};
    kv('來源',c.source==='imported'?(c.selfSigned?'已匯入（自簽）':'已匯入'):'暫用自簽（瀏覽器會警告）');
    kv('網址涵蓋',[...c.dns,...c.ips].join('、')||'無');
    kv('發行者',c.issuer);
    kv('到期（台北時間）',(c.daysLeft<0?'已過期':fill('剩%s天',c.daysLeft))+'\n'+c.validToTaipei);
    kv('指紋（SHA-256前16碼）',c.fingerprint256.replace(/:/g,'').slice(0,16),true);
    kv('HSTS',c.hsts?'已開啟':'未開啟');
  }
  function tlsShow(which){
    tlsPane=which;
    ['hosts','get','up','more'].forEach(k=>{$('#tls-'+k).hidden=(k!==which);});
    document.querySelectorAll('[data-tls]').forEach(b=>b.classList.toggle('on',b.dataset.tls===which));
  }
  document.querySelectorAll('[data-tls]').forEach(b=>{b.onclick=()=>tlsShow(b.dataset.tls);});
  function tlsRow(label,input,hint){
    const r=h('div','chrow');const l=h('label',null,label);r.appendChild(l);const w=h('div');w.appendChild(input);if(hint)w.appendChild(h('div','chhint',hint));r.appendChild(w);return r;
  }
  function tlsInput(type,ph,val){const i=h('input','field');i.type=type;i.placeholder=ph||'';if(val!=null)i.value=val;i.autocomplete='off';i.spellcheck=false;return i;}
  async function tlsAct(action,body,btn){
    if(btn)btn.disabled=true;
    try{const r=await api('/api/tls/'+action,{method:'POST',body:body||{}});toast(r.message||'完成');tlsRender(r);return r;}
    catch(e){toast(e.message,true);return null;}
    finally{if(btn)btn.disabled=false;}
  }
  function tlsRender(d){
    tlsData=Object.assign({enabled:true},tlsData||{},d);
    tlsTrack(tlsData);tlsCard(tlsData);tlsHosts();tlsGet();tlsUp();tlsMore();
  }
  function tlsHosts(){
    const f=$('#tls-hosts');f.textContent='';
    f.append(h('h3',null,'使用者會打的網址'),h('p','chhint','填使用者在瀏覽器網址列打的主機名稱或IP，一行一個。上傳的憑證必須涵蓋全部；暫用自簽會自動跟著重產。'));
    const ta=h('textarea','tlscsr');ta.style.minHeight='90px';ta.value=(tlsData.hosts||[]).join('\n');ta.spellcheck=false;
    f.appendChild(ta);
    const acts=h('div','acts');const save=h('button','btn primary','儲存網址');
    save.onclick=()=>tlsAct('hosts',{hosts:ta.value.split(/[\s,，、]+/).filter(Boolean)},save);
    acts.appendChild(save);f.appendChild(acts);
  }
  function tlsGet(){
    const f=$('#tls-get');f.textContent='';
    f.append(h('h3',null,'取得憑證'),h('p','chhint','已經有憑證（.pfx、.cer加.key、.p7b）就直接到「3 上傳並套用」。還沒有的話，在這裡產生CSR交給憑證廠商或貴單位的CA；私鑰在這台伺服器產生並加密保存，不會離開伺服器。'));
    const csr=tlsData.csr;
    if(csr){
      f.appendChild(h('p','chhint','待配對的CSR：'+csr.createdTaipei+'（台北時間）產生，涵蓋'+csr.hosts.join('、')+'。廠商簽回憑證後，到「3 上傳並套用」只上傳憑證即可，不必附私鑰。'));
      const ta=h('textarea','tlscsr');ta.readOnly=true;ta.value=csr.pem;f.appendChild(ta);
      const acts=h('div','acts');
      const dl=h('button','btn','下載CSR');dl.onclick=()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([csr.pem],{type:'application/pkcs10'}));a.download='xharness.csr';a.click();};
      const cp=h('button','btn','複製');cp.onclick=async()=>{try{await navigator.clipboard.writeText(csr.pem);toast('已複製');}catch(e){ta.select();}};
      const del=h('button','btn','刪除這份CSR');del.onclick=()=>{if(confirm('刪除後，用這份CSR申請的憑證就配對不到私鑰了。確定刪除？'))tlsAct('csr-clear',{},del);};
      acts.append(dl,cp,del);f.appendChild(acts);
      f.appendChild(h('h3',null,'重新產生CSR'));
    }
    const hosts=tlsData.hosts||[];
    const cn=tlsInput('text','例如 ai.example.edu.tw',hosts[0]||'');
    const more=tlsInput('text','其他網址，用逗號分開',hosts.slice(1).join(', '));
    const org=tlsInput('text','例如 國立○○大學');
    const kt=h('select','field');[['rsa2048','RSA 2048（相容性最好）'],['ec256','ECC P-256（較新、較小）']].forEach(([v,t])=>{const o=h('option',null,t);o.value=v;kt.appendChild(o);});
    f.append(tlsRow('主要網址',cn,'憑證的Common Name，也會放進主體別名'),tlsRow('其他網址',more),tlsRow('單位名稱',org,'選填'),tlsRow('金鑰類型',kt));
    const acts=h('div','acts');const go=h('button','btn primary','產生CSR');
    go.onclick=()=>tlsAct('csr',{common_name:cn.value.trim(),hosts:more.value.split(/[\s,，、]+/).filter(Boolean),org:org.value,key_type:kt.value},go);
    acts.appendChild(go);f.appendChild(acts);
  }
  function tlsUp(){
    const f=$('#tls-up');f.textContent='';
    f.append(h('h3',null,'上傳並套用'),h('p','chhint','支援.pfx／.p12（含Windows匯出的舊式加密）、.pem／.cer／.crt加.key、中繼憑證、.p7b；可以一次拖進多個檔案，順序不拘。'));
    const pick=document.createElement('input');pick.type='file';pick.multiple=true;pick.hidden=true;
    pick.accept='.pfx,.p12,.pem,.cer,.crt,.der,.key,.p7b,.p7c,.ca-bundle';
    const drop=h('div','tlsdrop');drop.append(h('b',null,'把憑證檔拖到這裡'),h('span',null,'或點一下選擇檔案；每個不超過1 MB，最多4個'));
    drop.onclick=()=>pick.click();
    drop.ondragover=e=>{e.preventDefault();drop.classList.add('over');};
    drop.ondragleave=()=>drop.classList.remove('over');
    const files=h('div','tlsfiles'),res=h('div','tlsres');
    const pw=tlsInput('password','匯出PFX時設定的密碼'),kpw=tlsInput('password','私鑰的密碼');
    const pwRow=tlsRow('PFX密碼',pw),kpwRow=tlsRow('私鑰密碼',kpw);
    const showFiles=()=>{files.textContent='';tlsFiles.forEach(x=>files.appendChild(h('span','pill',x.name)));pwRow.hidden=!tlsNeed.pw;kpwRow.hidden=!tlsNeed.kpw;};
    const take=list=>{tlsFiles=[...list].slice(0,4);tlsNeed={pw:tlsFiles.some(x=>/\.(pfx|p12)$/i.test(x.name)),kpw:false};res.textContent='';showFiles();if(tlsFiles.length)check();};
    pick.onchange=()=>take(pick.files);
    drop.ondrop=e=>{e.preventDefault();drop.classList.remove('over');take(e.dataTransfer.files);};
    const acts=h('div','acts');const chk=h('button','btn','重新檢查');chk.onclick=()=>check();acts.appendChild(chk);
    async function check(){
      if(!tlsFiles.length){toast('請先選擇檔案',true);return;}
      const fd=new FormData();tlsFiles.forEach(x=>fd.append('file',x,x.name));
      if(pw.value)fd.append('password',pw.value);if(kpw.value)fd.append('key_password',kpw.value);
      chk.disabled=true;res.textContent='';res.appendChild(h('p','chhint','檢查中…'));
      try{
        const headers={'X-XHarness-Client':'1'};if(token)headers['Authorization']='Bearer '+token;
        const r=await fetch('/api/tls/inspect',{method:'POST',headers,body:fd});
        const d=await r.json().catch(()=>({}));
        if(!r.ok)throw new Error(d.error||('HTTP '+r.status));
        tlsNeed={pw:tlsNeed.pw||!!d.needPassword,kpw:!!d.needKeyPassword};showFiles();
        tlsResult(res,d);
      }catch(e){res.textContent='';res.appendChild(h('p','chhint','檢查失敗：'+e.message));}
      finally{chk.disabled=false;}
    }
    // Enter in a password field never submits: the buttons do.
    [pw,kpw].forEach(i=>i.addEventListener('keydown',e=>{if(e.key==='Enter')e.preventDefault();}));
    f.append(pick,drop,files,pwRow,kpwRow,acts,res);showFiles();
  }
  function tlsResult(res,d){
    res.textContent='';
    const block=(title,list,state)=>{if(!list||!list.length)return;const b=h('div','chk');b.append(h('span','st '+state,title));const bd=h('div','bd');const ul=h('ul');list.forEach(t=>ul.appendChild(h('li',null,t)));bd.appendChild(ul);b.appendChild(bd);res.appendChild(b);};
    block('不能套用',d.errors,'fail');block('要注意',d.warnings,'warn');block('可以套用',d.passes,'pass');
    if(d.ok&&d.token){
      const s=d.summary,acts=h('div','acts');
      acts.appendChild(h('span','chhint','將換成：'+s.subject+'，'+s.issuer+'簽發，'+s.validToTaipei+'（台北時間）到期'));
      const go=h('button','btn primary','套用這張憑證');
      go.onclick=async()=>{const r=await tlsAct('apply',{token:d.token},go);if(r&&r.ok){tlsFiles=[];res.textContent='';tlsShow('more');}};
      acts.appendChild(go);res.appendChild(acts);
    }
  }
  function tlsMore(){
    const f=$('#tls-more');f.textContent='';const c=tlsData.current||{};
    f.append(h('h3',null,'HSTS'),h('p','chhint','開啟後，瀏覽器一年內都會直接走HTTPS，連「略過警告」都沒有；所以只有正式憑證、而且確認大家都連得上之後才能開。'));
    const acts=h('div','acts');
    const hs=h('button','btn'+(c.hsts?'':' primary'),c.hsts?'關閉HSTS':'開啟HSTS');hs.disabled=!c.hsts&&!tlsData.hstsAllowed;
    if(hs.disabled)acts.appendChild(h('span','chhint','目前是暫用自簽，要先完成第4步才能開'));
    hs.onclick=()=>tlsAct('hsts',{on:!c.hsts},hs);acts.appendChild(hs);f.appendChild(acts);
    f.append(h('h3',null,'還原與重產'),h('p','chhint','每次套用前都會留一份上一張，最多保留10張。'));
    const a2=h('div','acts');
    const rb=h('button','btn','還原上一張');rb.disabled=!(tlsData.history||[]).length;
    rb.onclick=()=>{if(confirm('換回上一張憑證？新連線會立即使用上一張。'))tlsAct('rollback',{},rb);};
    const bs=h('button','btn','重產暫用自簽');
    bs.onclick=async()=>{
      try{const r=await api('/api/tls/bootstrap',{method:'POST',body:{}});toast(r.message);tlsRender(r);}
      catch(e){if(e.confirm&&confirm(e.message)){tlsAct('bootstrap',{confirm:true},bs);}else toast(e.message,true);}
    };
    a2.append(rb,bs);f.appendChild(a2);
    const hist=tlsData.history||[];
    if(hist.length){
      const box=h('div','tlshist');box.appendChild(h('h4',null,'先前用過的憑證'));
      hist.forEach(x=>box.appendChild(h('div',null,(x.source==='imported'?'已匯入':'暫用自簽')+'・'+x.subject+'・'+x.issuer+'・'+x.validToTaipei+'（台北時間）到期')));
      f.appendChild(box);
    }
  }
  async function loadTls(){
    try{
      const d=await api('/api/tls');
      if(!d.enabled){
        tlsData=null;$('#tls-track').textContent='';const c=$('#tls-card');c.textContent='';c.className='tlscard bad';
        c.appendChild(h('div','v','這台伺服器只有http，沒有憑證可以管理。對外服務請用xharness web --tls on啟動（容器版預設已開）。'));
        ['hosts','get','up','more'].forEach(k=>{$('#tls-'+k).textContent='';});return;
      }
      tlsRender(d);tlsShow(tlsPane);
    }catch(e){toast(e.message,true);}
  }
  async function loadSecurity(){
    const box=$('#sec-list');box.textContent='';
    try{
      const d=await api('/api/security-check');
      $('#sec-verdict').textContent='檢查結果：'+(VERDICT[d.verdict]||d.verdict)+'（通過'+d.summary.pass+'、建議'+d.summary.warn+'、必修'+d.summary.fail+'）';
      d.items.forEach(it=>box.appendChild(checkRow(it.state,{pass:'通過',warn:'建議',fail:'必修'}[it.state]||it.state,it.title,it.detail,it.fix?'修法：'+it.fix:'')));
    }catch(e){$('#sec-verdict').textContent='檢查失敗：'+e.message;}
  }
  $('#sec-rerun').onclick=loadSecurity;
  function repCard(title,value,metaText){const b=h('div','b');b.append(h('h3',null,title),h('div','n',value),h('div','m',metaText||''));return b;}
  async function loadReport(){
    const cards=$('#rep-cards'),detail=$('#rep-detail');cards.textContent='';detail.textContent='';
    try{
      const d=await api('/api/usage-report?since='+encodeURIComponent(repSince));
      const gen=new Date(d.generated);
      $('#rep-range').textContent='近'+d.since+'，產生於'+gen.toLocaleString('zh-TW',{timeZone:'Asia/Taipei',hour12:false})+'（台北時間）';
      cards.append(
        repCard('多少人在用',String(d.people.active),d.people.accounts+'個帳號・身分驗證'+(d.people.identity==='on'?'已啟用':'未啟用')),
        repCard('花多少',fmtNum(d.spend.tokens)+' tokens',d.spend.cost.estimate!=null?('估算'+fmtNum(d.spend.cost.estimate)):d.spend.cost.assumption),
        repCard('自建vs外購',fmtNum(d.hosting.self_hosted.tokens)+' / '+fmtNum(d.hosting.external.tokens),'地端自建／外購API（tokens）'),
        repCard('設備',String(d.machines.configured_nodes)+'個節點',d.machines.unreachable.length?('連不上'+d.machines.unreachable.join('、')):'全部可連線'),
        repCard('對外串接',d.outbound.unsafe.length?'有缺口':'無缺口',d.outbound.unsafe.length?d.outbound.unsafe.join('、'):'沙箱、身分、對外連線皆符合建議'),
        repCard('健康與治理',String(d.health.issues.length)+'項待處理',d.health.errors+'次失敗・'+d.health.failed_signins+'次登入失敗'),
        repCard('HTTPS憑證',d.tls?(d.tls.daysLeft<0?'已過期':fill('剩%s天',d.tls.daysLeft)):'只有http',
          d.tls?((d.tls.selfSigned?'暫用自簽，待換正式憑證・':d.tls.issuer+'簽發・')+d.tls.validToTaipei+'（台北時間）到期'):'登入密碼以明文傳送，待改善'));
      const hd=h('div','sect');hd.appendChild(h('h2',null,'用量前幾名'));detail.appendChild(hd);
      const table=h('table','tbl'),hr=h('tr');['使用者','任務','tokens','工具呼叫'].forEach(t=>hr.appendChild(h('th',null,t)));table.appendChild(hr);
      d.people.top.forEach(r=>{const tr=h('tr');[r.user,r.tasks,fmtNum(r.tokens),r.tool_calls].forEach(v=>tr.appendChild(h('td',null,String(v))));table.appendChild(tr);});
      detail.appendChild(table);
      if(d.health.issues.length){
        const h2=h('div','sect');h2.append(h('h2',null,'待處理事項'),h('span','m','報表不是只報喜：這些是系統自己的問題'));detail.appendChild(h2);
        d.health.issues.forEach(it=>detail.appendChild(checkRow('warn','待處理',it.item,it.detail,'建議：'+it.action)));
      }
    }catch(e){detail.textContent='報告產生失敗：'+e.message;}
  }
  document.querySelectorAll('#adm-rep [data-since]').forEach(b=>{
    b.onclick=()=>{repSince=b.dataset.since;document.querySelectorAll('#adm-rep [data-since]').forEach(x=>x.classList.toggle('on',x===b));loadReport();};
  });
  $('#rep-json').onclick=async()=>{
    try{
      const d=await api('/api/usage-report?since='+encodeURIComponent(repSince));
      const url=URL.createObjectURL(new Blob([JSON.stringify(d,null,2)],{type:'application/json'}));
      const a=document.createElement('a');a.href=url;a.download='xharness-usage-report.json';a.click();
      URL.revokeObjectURL(url);
    }catch(e){toast('下載失敗：'+e.message,true);}
  };
  async function loadUsers(){
    const box=$('#usr-list');box.textContent='';
    try{
      const d=await api('/api/users');
      const table=h('table','tbl'),hr=h('tr');['帳號','顯示名稱','角色','每日上限','狀態',''].forEach(t=>hr.appendChild(h('th',null,t)));table.appendChild(hr);
      d.users.forEach(u=>{
        const tr=h('tr');
        [u.name,u.display,u.role==='admin'?'管理者':'一般',u.quota_tokens_per_day?fmtNum(u.quota_tokens_per_day):'無限制'].forEach(v=>tr.appendChild(h('td',null,v)));
        const stt=h('td');stt.appendChild(h('span','pill '+(u.disabled?'skipped':'idle'),u.disabled?'已停用':'使用中'));tr.appendChild(stt);
        const td=h('td');
        if(!u.disabled){
          const b=h('button','btn sm quiet','停用');
          b.onclick=async()=>{
            if(!await askConfirm('停用'+u.name+'？','歷史用量會保留，帳號不會被刪除；停用後這個人無法再登入。','停用'))return;
            try{await api('/api/users',{method:'POST',body:{action:'disable',user:u.name}});loadUsers();toast('已停用'+u.name);}
            catch(e){$('#usr-err').textContent=e.message;}
          };
          td.appendChild(b);
        }
        tr.appendChild(td);table.appendChild(tr);
      });
      box.appendChild(d.users.length?table:h('div','dempty','這台還沒有帳號。在上面填帳號、顯示名稱與密碼，按「新增帳號」；第一位請選管理者。'));
    }catch(e){box.textContent='讀取失敗：'+e.message;}
  }
  $('#usr-form').addEventListener('submit',async e=>{
    e.preventDefault();$('#usr-err').textContent='';
    try{
      await api('/api/users',{method:'POST',body:{action:'add',
        user:$('#usr-name').value.trim(),password:$('#usr-pass').value,
        role:$('#usr-role').value,display:$('#usr-display').value.trim()}});
      const name=$('#usr-name').value.trim();
      $('#usr-name').value='';$('#usr-pass').value='';$('#usr-display').value='';
      loadUsers();toast('已新增'+name);
    }catch(err){$('#usr-err').textContent=err.message;}
  });
  // forms submit on Enter; an IME confirming a candidate must not
  function imeGuard(fields){
    fields.forEach(f=>{
      let busy=false;
      f.addEventListener('compositionstart',()=>{busy=true;});f.addEventListener('compositionend',()=>{busy=false;});
      f.addEventListener('keydown',e=>{if(e.key==='Enter'&&(busy||e.isComposing||e.keyCode===229))e.preventDefault();});
    });
  }
  imeGuard(['#usr-name','#usr-display','#usr-pass'].map(sel=>$(sel)));

  // --- notification channels ------------------------------------------
  // Loaded when the tab opens and after each action; nothing polls, so nothing redraws under the reader.
  let chData=null,chEditing=null;
  const CH_HOW={
    telegram:['在Telegram搜尋@BotFather，傳/newbot，照指示取名字，最後會拿到一串權杖（像123456789:AAH…）。',
      '把權杖貼到下面，按「新增並驗證」。',
      '在Telegram搜尋你的機器人，傳任何一句話給它；回到本頁按「重新整理」，在卡片上按「授權」。'],
    line:['到LINE Developers（developers.line.biz）建立Provider，再建立一個Messaging API channel，會一併建立LINE官方帳號。',
      '在channel的「Messaging API」分頁最下方按Issue，複製Channel access token（長效）。',
      '在「Basic settings」分頁最下方複製Your user ID（U開頭），再用手機掃Messaging API分頁的QR code，把官方帳號加為好友。'],
    teams:['在Teams要收通知的頻道，按頻道名稱旁的「…」，選「工作流程」。',
      '選「收到webhook要求時張貼在頻道」，確認團隊與頻道後建立。',
      '複製它給的網址貼到下面。這個網址等同密碼，拿到的人就能往頻道發訊息，請勿外流。']
  };
  const CH_SECRET={telegram:'機器人權杖',line:'Channel access token',teams:'Webhook網址'};
  const CH_DESC={telegram:'雙向：手機上直接下指令、按按鈕核准。',line:'只通知：用LINE官方帳號推播給你。',teams:'只通知：發到Teams頻道，團隊一起看。'};
  const CH_ACCOUNT={telegram:'機器人 ',line:'官方帳號 ',teams:'Teams '};
  function fmtTaipei(t){return new Date(t*1000).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',hour12:false,month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})+'（台北時間）';}
  async function loadChannels(){
    try{chData=await api('/api/channels');}catch(e){$('#ch-list').textContent='讀取失敗：'+e.message;return;}
    renderChannels();
  }
  async function chAct(body,done){
    try{await api('/api/channels',{method:'POST',body});toast(done);}catch(e){toast(e.message,true);}
    await loadChannels();
  }
  function renderChannels(){
    const d=chData,alerts=$('#ch-alerts'),list=$('#ch-list');alerts.textContent='';list.textContent='';
    $('#ch-add').disabled=!d.available;
    if(!d.available)alerts.appendChild(checkRow('fail','必修','這台伺服器缺少加密套件','沒有它就無法安全保存金鑰，所以先不開放新增頻道。',
      '修法：在執行xharness的環境執行pip install cryptography，然後重新啟動xharness。'));
    if(d.config_telegram){
      const row=checkRow('warn','建議','Telegram機器人目前寫在設定檔裡',
        '它照常運作（'+d.config_telegram.chats+'個對象），但在網頁上看不到也改不了。搬進來之後由本頁管理，權杖改為加密保存。','');
      row.classList.add('chcheck');
      const b=h('button','btn sm primary','搬到網頁管理');b.onclick=()=>chAct({action:'import'},'已搬入，之後在本頁管理');
      row.querySelector('.bd').appendChild(b);alerts.appendChild(row);
    }
    if(!d.channels.length){
      const e=h('div','empty');
      e.append(h('b',null,'還沒有通知頻道'),document.createTextNode('按「新增頻道」選Telegram、LINE或Teams；存好後按「測試發送」確認收得到。'));
      list.appendChild(e);
    }
    d.channels.forEach(c=>list.appendChild(channelCard(c)));
  }
  function channelCard(c){
    const card=h('div','chcard'+(c.enabled?'':' off')),hd=h('div','hd');
    hd.append(h('span','pill',c.type_label),h('h3',null,c.name),h('span','pill '+(c.enabled?'idle':'skipped'),c.enabled?'啟用中':'已停用'));
    card.appendChild(hd);
    card.appendChild(h('div','ln',CH_ACCOUNT[c.type]+(c.account||'')));
    if(c.type!=='teams'){
      const t=c.targets||[];
      card.appendChild(h('div','ln','對象：'+(t.length?t.map(x=>c.type==='line'?x.slice(0,5)+'…'+x.slice(-4):x).join('、'):'尚未授權任何人')));
    }
    const ev=(c.events||[]).map(k=>k==='done'&&c.min_seconds?chData.events[k]+'（'+c.min_seconds+'秒以上）':chData.events[k]).join('・');
    card.appendChild(h('div','ln','通知：'+ev+(c.include_text?'；附上回覆內容':'；不附內容')));
    const last=c.last;
    card.appendChild(h('div','ln'+(last&&!last.ok?' bad':''),last?('最近一次'+(last.ok?'成功':'失敗')+'，'+fmtTaipei(last.at)+'：'+last.detail):'還沒送過；按「測試發送」確認收得到。'));
    if(c.type==='telegram'&&c.enabled)card.appendChild(pairBox(c));
    const acts=h('div','acts');
    const test=h('button','btn sm','測試發送');
    test.onclick=async()=>{
      test.disabled=true;test.textContent='傳送中…';
      try{const r=await api('/api/channels',{method:'POST',body:{action:'test',id:c.id}});toast(r.ok?'已送出，請看手機或頻道':'沒送成功：'+r.detail,!r.ok);}
      catch(e){toast(e.message,true);}
      await loadChannels();
    };
    const edit=h('button','btn sm quiet','編輯');edit.onclick=()=>openChForm(c);
    const tog=h('button','btn sm quiet',c.enabled?'停用':'啟用');
    tog.onclick=()=>chAct({action:c.enabled?'disable':'enable',id:c.id},c.enabled?'已停用'+c.name:'已啟用'+c.name);
    const del=h('button','btn sm quiet','刪除');
    del.onclick=async()=>{
      if(!await askConfirm('刪除「'+c.name+'」？','金鑰會一起刪掉，之後不會再收到這個頻道的通知。','刪除'))return;
      chAct({action:'delete',id:c.id},'已刪除'+c.name);
    };
    acts.append(test,edit,tog,del);card.appendChild(acts);
    return card;
  }
  function pairBox(c){
    const box=h('div','chpair'),strangers=chData.strangers||[],bot=c.account||'你的機器人';
    if(!chData.telegram_running){box.appendChild(h('div',null,'機器人目前沒有在運作；按「測試發送」看原因。'));return box;}
    if(!strangers.length){
      box.appendChild(h('div',null,(c.targets||[]).length?'要加人：請對方在Telegram傳一句話給'+bot+'，再按重新整理。'
        :'下一步：在Telegram搜尋'+bot+'，傳任何一句話，再按重新整理。'));
    }else{
      box.appendChild(h('div',null,'這些人傳了訊息給機器人，還沒授權：'));
      strangers.forEach(s=>{
        const row=h('div','chprow'),who=(s.name||'（沒有名稱）')+(s.username?' @'+s.username:'');
        row.appendChild(h('span','grow',who+'，chat id '+s.chat));
        const b=h('button','btn sm primary','授權');
        b.onclick=async()=>{
          if(!await askConfirm('授權'+who+'？','授權後他可以用Telegram指揮這台節點做事，需要核准的動作照樣會問。','授權'))return;
          chAct({action:'authorize',id:c.id,chat:String(s.chat)},'已授權'+who);
        };
        row.appendChild(b);box.appendChild(row);
      });
    }
    const r=h('button','btn sm quiet','重新整理');r.onclick=loadChannels;box.appendChild(r);
    return box;
  }
  function openChForm(c){
    chEditing=c?{type:c.type,c}:{type:''};
    renderChForm();
    const f=$('#ch-form');f.hidden=false;f.scrollIntoView({behavior:'smooth',block:'nearest'});
  }
  function closeChForm(){chEditing=null;const f=$('#ch-form');f.hidden=true;f.textContent='';}
  function renderChForm(){
    const f=$('#ch-form'),c=chEditing.c,type=chEditing.type;f.textContent='';
    f.appendChild(h('h3',null,c?'編輯「'+c.name+'」':'新增通知頻道'));
    if(!c){
      const types=h('div','chtypes');
      Object.keys(chData.types).forEach(k=>{
        const taken=k==='telegram'&&chData.channels.some(x=>x.type==='telegram');
        const b=h('button','chtype'+(type===k?' on':''));b.type='button';b.disabled=taken;
        b.append(h('b',null,chData.types[k]),h('span',null,taken?'已經有一個機器人，請直接編輯它。':CH_DESC[k]));
        b.onclick=()=>{chEditing.type=k;renderChForm();};
        types.appendChild(b);
      });
      f.appendChild(types);
    }
    if(!type){
      const a=h('div','acts'),x=h('button','btn quiet','取消');x.type='button';x.onclick=closeChForm;a.appendChild(x);f.appendChild(a);
      return;
    }
    const how=h('ol','chhow');CH_HOW[type].forEach(t=>how.appendChild(h('li',null,t)));f.appendChild(how);
    const form=document.createElement('form');form.autocomplete='off';
    function row(label,input,hint){
      const r=h('div','chrow'),l=h('label',null,label),w=h('div');
      if(input.id&&/^(INPUT|TEXTAREA|SELECT)$/.test(input.tagName))l.htmlFor=input.id;
      w.appendChild(input);if(hint)w.appendChild(h('div','chhint',hint));r.append(l,w);form.appendChild(r);return input;
    }
    const field=(tag,props)=>Object.assign(h(tag,'field'),props);
    const name=row('名稱',field('input',{id:'chf-name',value:c?c.name:'',placeholder:chData.types[type],maxLength:40}));
    const secret=row(CH_SECRET[type],field('input',{id:'chf-secret',type:'password',autocomplete:'new-password',
      placeholder:c?'已加密保存；留空表示不變':'貼上'+(/^[A-Za-z]/.test(CH_SECRET[type])?' ':'')+CH_SECRET[type]}),'存好之後本頁不會再顯示，只用來發通知。');
    let targets=null;
    if(type!=='teams'){
      targets=row(type==='line'?'接收對象User ID':'已授權的chat id',field('textarea',{id:'chf-targets',value:(c?c.targets:[]).join('\n'),
        placeholder:type==='line'?'U開頭33碼，一行一個':'可以先留空，存好後在卡片上授權'}),
        type==='line'?'一行一個。LINE群組ID要有對外網址才拿得到，目前只支援傳給個人。':'一行一個數字，群組是負數。授權的人可以用Telegram指揮這台節點。');
    }
    const ev=h('div','chevents'),chosen=new Set(c?c.events:['done','error','approval','external']);
    Object.entries(chData.events).forEach(([k,label])=>{
      const l=h('label'),cb=document.createElement('input');cb.type='checkbox';cb.value=k;cb.checked=chosen.has(k);
      l.append(cb,document.createTextNode(label));ev.appendChild(l);
    });
    row('要通知的事件',ev);
    const mins=row('多久以上才通知',field('input',{id:'chf-min',type:'number',min:0,max:86400,value:c?c.min_seconds:30}),
      '秒，只影響「任務完成」：很快做完的時候你人還在電腦前，不必叫手機。失敗與核准一律通知。');
    const incl=document.createElement('input');incl.type='checkbox';incl.checked=c?!!c.include_text:type==='telegram';
    const il=h('label','chinc');il.append(incl,document.createTextNode('附上回覆內容（最多800字）'));
    row('內容',il,type==='telegram'?'這是你自己的機器人，預設附上。':'勾選後，回覆內容會經過'+chData.types[type]+'的伺服器；公務或含個資的內容建議不勾，到網頁看。');
    const err=h('div','err');form.appendChild(err);
    const acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary',c?'儲存並驗證':'新增並驗證');
    cancel.type='button';save.type='submit';cancel.onclick=closeChForm;acts.append(cancel,save);form.appendChild(acts);
    form.addEventListener('submit',async e=>{
      e.preventDefault();err.textContent='';save.disabled=true;const label=save.textContent;save.textContent='驗證中…';
      const body={action:'save',id:c?c.id:'',channel:{type,name:name.value.trim(),secret:secret.value.trim(),
        targets:targets?targets.value.split(/[\s,，、]+/).filter(Boolean):[],
        events:[...ev.querySelectorAll('input:checked')].map(x=>x.value),min_seconds:Number(mins.value||0),include_text:incl.checked}};
      try{
        await api('/api/channels',{method:'POST',body});
        toast(c?'已儲存'+(body.channel.name||c.name):'已新增，按「測試發送」確認收得到');
        closeChForm();await loadChannels();
      }catch(x){err.textContent=x.message;save.disabled=false;save.textContent=label;}
    });
    imeGuard([name,secret,mins]);
    f.appendChild(form);
    (c?name:secret).focus({preventScroll:true});
  }
  $('#ch-add').onclick=()=>openChForm(null);

  // ---- external tools (MCP) --------------------------------------------------------------
  let mcpData=null;
  const MCP_AUTH={none:'不用登入',token:'共用一把金鑰',oauth:'每個人各自登入'};
  const mcpPost=body=>api('/api/mcp',{method:'POST',body});
  function mcpFacts(d){const on=d.servers.filter(x=>x.enabled);
    setFacts({mcp:on.filter(x=>x.auth!=='oauth'||x.signed_in).length});}
  async function loadMcp(){
    try{mcpData=await api('/api/mcp');}catch(e){$('#mcp-list').textContent='讀取失敗：'+e.message;return;}
    mcpFacts(mcpData);renderMcp();
  }
  async function mcpAct(body,done){
    try{await mcpPost(body);toast(done);}catch(e){toast(e.message,true);}
    await loadMcp();
  }
  function renderMcp(){
    const d=mcpData,list=$('#mcp-list'),alerts=$('#mcp-alerts');list.textContent='';alerts.textContent='';
    $('#mcp-add').hidden=$('#mcp-import').hidden=!d.admin;$('#mcp-add').disabled=!d.encryption;
    if(d.admin&&!d.encryption)alerts.appendChild(checkRow('fail','必修','這台伺服器缺少加密套件','沒有它就無法安全保存金鑰與登入，所以先不開放新增。',
      '修法：在執行xharness的環境執行pip install cryptography，然後重新啟動xharness。'));
    if(!d.servers.length){
      const e=h('div','empty');
      e.append(h('b',null,'還沒有外部工具'),document.createTextNode(d.admin?'按「新增伺服器」貼上MCP伺服器的網址；在Claude Code、Codex或Cursor設定過的，按「匯入設定」搬過來。'
        :'請管理者在這一頁加入MCP伺服器，加好後你就能在這裡登入。'));
      list.appendChild(e);
    }
    d.servers.forEach(x=>list.appendChild(mcpCard(x)));
    const shelf=$('#mcp-offers'),rest=d.connectors.filter(c=>!c.added);shelf.textContent='';$('#mcp-shelf').hidden=!rest.length||!d.encryption;
    rest.forEach(c=>{const r=h('div','sv'),w=h('div'),b=h('button','btn sm','加入');w.append(h('b',null,c.label),h('span',null,c.about));b.setAttribute('aria-label','加入'+c.label);
      b.onclick=()=>addConnector(c,b);r.append(w,b);shelf.appendChild(r);});
  }
  async function addConnector(c,b){
    if(c.auth==='token'){openMcpForm(null,c);return;}
    if(!await askConfirm('加入'+c.label+'？','這是外部服務：助理用它的工具時，查詢內容會送到對方。'+c.how,'加入'))return;
    b.disabled=true;try{await mcpPost({action:'connect',name:c.id});toast(c.auth==='oauth'?'已加入'+c.label+'，按「登入」就能用':'已加入'+c.label+'，新開的交談就能用');}catch(e){toast(e.message,true);}
    await loadMcp();
  }
  function mcpCard(x){
    const d=mcpData,card=h('div','chcard'+(x.enabled?'':' off')),hd=h('div','hd'),needs=x.auth==='oauth'&&!x.signed_in;
    hd.append(h('h3',null,x.label),h('span','pill '+(!x.enabled?'skipped':needs?'waiting':'idle'),!x.enabled?'已停用':needs?'等你登入':'可以用'));
    card.appendChild(hd);
    if(x.where)card.appendChild(h('div','ln',x.transport==='http'?x.where:'在這台伺服器執行：'+x.where));
    card.appendChild(h('div','ln','登入方式：'+(MCP_AUTH[x.auth]||x.auth)+(d.admin&&x.auth==='token'&&!x.key_set?'（還沒填金鑰）':'')+(d.admin&&x.people?'，'+x.people+'人已登入':'')));
    if(x.external)card.appendChild(h('div','ln','這是外部服務：交給它的內容會離開公司網路。'));
    if(x.signed_in&&x.signed_in_at)card.appendChild(h('div','ln','你在'+fmtTaipei(x.signed_in_at)+'登入'));
    const last=x.last_test;
    if(last)card.appendChild(h('div','ln'+(last.ok?'':' bad'),'最近一次試連'+(last.ok?'成功，有'+last.tools+'個工具':'失敗：'+last.detail)+'，'+fmtTaipei(last.at)));
    const out=h('div','mcptools');out.hidden=true;card.appendChild(out);
    const acts=h('div','acts'),btn=(text,cls,fn)=>{const b=h('button','btn sm '+cls,text);b.onclick=()=>fn(b);acts.appendChild(b);};
    if(x.enabled&&needs)btn('登入','primary',b=>mcpSignIn(x,b));
    if(x.auth==='oauth'&&x.signed_in)btn('登出','quiet',async()=>{if(await askConfirm('登出'+x.label+'？','你的登入會從這台伺服器刪掉，之後新開的交談不能再用它的工具。','登出'))mcpAct({action:'signout',name:x.name},'已登出'+x.label);});
    if(d.admin){
      if(x.enabled&&!needs)btn('試連','',async b=>{
        b.disabled=true;b.textContent='連線中…';
        try{const r=await mcpPost({action:'test',name:x.name});out.textContent='';
          r.tools.forEach(t=>{const n=h('div','t');n.append(h('b',null,t.name),document.createTextNode((t.read_only?'（唯讀）':'')+(t.description?'　'+t.description:'')));out.appendChild(n);});
          out.hidden=!r.tools.length;toast(x.label+'接得通，有'+r.tools.length+'個工具');}
        catch(e){toast('接不通：'+e.message,true);await loadMcp();return;}
        b.disabled=false;b.textContent='試連';});
      if(x.source==='page'){
        btn('編輯','quiet',()=>openMcpForm(x));
        btn(x.enabled?'停用':'啟用','quiet',()=>mcpAct({action:x.enabled?'disable':'enable',name:x.name},(x.enabled?'已停用':'已啟用')+x.label));
        btn('刪除','quiet',async()=>{if(await askConfirm('刪除「'+x.label+'」？','金鑰與所有人的登入會一起刪掉，新開的交談不能再用它的工具。','刪除'))mcpAct({action:'delete',name:x.name},'已刪除'+x.label);});
      }else acts.appendChild(h('span','m','由xharness.toml設定，網頁上只能看'));
    }
    if(acts.childNodes.length)card.appendChild(acts);
    return card;
  }
  async function mcpSignIn(x,b){
    b.disabled=true;b.textContent='準備登入…';
    try{location.href=(await mcpPost({action:'signin',name:x.name,origin:location.origin})).url;}
    catch(e){toast(e.message,true);b.disabled=false;b.textContent='登入';}
  }
  // Back from the other site's sign-in: the code leaves the address bar before anything else happens.
  let mcpReturn=null;
  function takeMcpReturn(){
    if(location.pathname!=='/mcp/callback')return;
    const q=new URLSearchParams(location.search);mcpReturn={};
    ['state','code','iss','error'].forEach(k=>{if(q.get(k))mcpReturn[k]=q.get(k);});
    history.replaceState(null,'','/');
    try{sessionStorage.setItem('xh-mcp-return',JSON.stringify(mcpReturn));}catch(e){}
  }
  async function finishMcpReturn(){
    // Signing in to xHarness itself reloads the page, so the answer waits in this tab.
    try{mcpReturn=mcpReturn||JSON.parse(sessionStorage.getItem('xh-mcp-return')||'null');sessionStorage.removeItem('xh-mcp-return');}catch(e){}
    if(!mcpReturn)return;
    const answer=mcpReturn;mcpReturn=null;
    try{const r=await mcpPost(Object.assign({action:'finish'},answer));toast('已登入'+r.name+'，新開的交談就能用它的工具');}catch(e){toast(e.message,true);}
    go('mcp');
  }
  function closeMcpForm(){const f=$('#mcp-form');f.hidden=true;f.textContent='';}
  function mcpFormRow(form){return (label,input,hint)=>{
    const r=h('div','chrow'),l=h('label',null,label),w=h('div');if(input.id)l.htmlFor=input.id;
    w.appendChild(input);if(hint)w.appendChild(h('div','chhint',hint));r.append(l,w);form.appendChild(r);return input;};}
  function openMcpForm(x,ready){
    const f=$('#mcp-form');f.textContent='';f.hidden=false;
    f.appendChild(h('h3',null,x?'編輯「'+x.label+'」':'新增MCP伺服器'));
    const form=document.createElement('form');form.autocomplete='off';const row=mcpFormRow(form);
    const field=(tag,props)=>Object.assign(h(tag,'field'),props);
    const url=row('網址',field('input',{id:'mcf-url',value:x?x.where:'',placeholder:'https://mcp.example.com/mcp',inputMode:'url',spellcheck:false}),'對方說明文件裡的MCP網址。公司以外的服務一定要用https。');
    const name=x?null:row('代號',field('input',{id:'mcf-name',maxLength:40,placeholder:'github',spellcheck:false}),'英文小寫、數字與連字號；工具名稱會以它開頭，之後不能改。');
    const label=row('顯示名稱',field('input',{id:'mcf-label',value:x?x.label:'',maxLength:60,placeholder:'GitHub'}));
    const auth=row('登入方式',field('select',{id:'mcf-auth'}),'對方支援登入時選「每個人各自登入」，做的事會記在本人名下，權限也照本人的。');
    Object.entries(MCP_AUTH).forEach(([k,t])=>{const o=h('option',null,t);o.value=k;auth.appendChild(o);});auth.value=x?x.auth:'none';
    let asked=!!(x||ready);if(ready){url.value=ready.url;name.value=ready.id;label.value=ready.label;auth.value=ready.auth;}auth.addEventListener('change',()=>{asked=true;show();});
    const token=row('金鑰',field('input',{id:'mcf-token',type:'password',autocomplete:'new-password',placeholder:x&&x.key_set?'已加密保存；留空表示不變':'貼上金鑰'}),'加密保存，之後不再顯示。所有人共用，請用權限最小的那一把。');
    const more=document.createElement('details');more.append(h('summary',null,'進階設定'));form.appendChild(more);const mrow=mcpFormRow(more);
    const heads=mrow('額外標頭',field('textarea',{id:'mcf-headers',rows:2,spellcheck:false,placeholder:x&&x.headers.length?'已有'+x.headers.join('、')+'；留空表示不變':'X-Api-Key: …'}),'一行一個「名稱: 內容」，加密保存。填了就整組換掉。');
    const cid=mrow('Client ID',field('input',{id:'mcf-cid',value:x?x.client_id:'',spellcheck:false}),'各自登入時，對方不支援自動登記才要填。');
    const csec=mrow('Client secret',field('input',{id:'mcf-csec',type:'password',autocomplete:'new-password',placeholder:x&&x.client_id?'留空表示不變':''}));
    const wait=mrow('最多等幾秒',field('input',{id:'mcf-wait',type:'number',min:5,max:600,value:x&&x.timeout_seconds?x.timeout_seconds:60}));
    const ca=mrow('對方的CA憑證',field('textarea',{id:'mcf-ca',rows:3,spellcheck:false,placeholder:'-----BEGIN CERTIFICATE-----',value:x?x.ca_pem:''}),'只有對方用自建CA才要填，連線照樣驗證對方。');
    function show(){const o=auth.value==='oauth';token.closest('.chrow').hidden=auth.value!=='token';cid.closest('.chrow').hidden=csec.closest('.chrow').hidden=!o;}
    show();
    url.addEventListener('change',async()=>{
      if(asked||!url.value.trim())return;
      try{const r=await mcpPost({action:'check',server:{url:url.value.trim(),ca_pem:ca.value}});if(!asked&&r.sign_in){auth.value='oauth';show();toast('這台伺服器支援登入，已改成「每個人各自登入」');}}catch(e){}
    });
    const err=h('div','err');form.appendChild(err);
    const acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary',x?'儲存':'新增');
    cancel.type='button';save.type='submit';cancel.onclick=closeMcpForm;acts.append(cancel,save);form.appendChild(acts);
    form.addEventListener('submit',async e=>{
      e.preventDefault();err.textContent='';
      const headers={};
      for(const line of heads.value.split('\n').map(t=>t.trim()).filter(Boolean)){const i=line.indexOf(':');
        if(i<1){err.textContent='額外標頭要寫成「名稱: 內容」，一行一個。';return;}headers[line.slice(0,i).trim()]=line.slice(i+1).trim();}
      const body={action:x?'update':'create',name:x?x.name:name.value.trim().toLowerCase(),server:{url:url.value.trim(),label:label.value.trim(),auth:auth.value,
        timeout_seconds:wait.value,ca_pem:ca.value,client_id:cid.value.trim()}};
      if(token.value.trim())body.token=token.value.trim();
      if(csec.value.trim())body.server.client_secret=csec.value.trim();
      if(Object.keys(headers).length)body.headers=headers;
      save.disabled=true;
      try{await mcpPost(body);closeMcpForm();toast(x?'已儲存':auth.value==='oauth'?'已新增，按「登入」就能用':'已新增，按「試連」確認接得通');await loadMcp();}
      catch(e2){err.textContent=e2.message;save.disabled=false;}
    });
    imeGuard([url,label,token,cid,csec,wait].concat(name?[name]:[]));
    if(ready)f.appendChild(h('div','chhint',ready.how));
    f.appendChild(form);(ready?token:url).focus({preventScroll:true});f.scrollIntoView({behavior:'smooth',block:'nearest'});
  }
  function openMcpImport(){
    const f=$('#mcp-form');f.textContent='';f.hidden=false;
    f.append(h('h3',null,'匯入設定'),h('div','chhint','貼上其他程式的MCP設定（JSON或TOML），或直接讀這台伺服器上找到的設定檔。先列出來讓你挑，不會直接加入。'));
    const text=Object.assign(h('textarea','field'),{rows:5,spellcheck:false,placeholder:'{"mcpServers": {…}}'});text.setAttribute('aria-label','要匯入的設定');
    text.style.width='100%';const out=h('div'),err=h('div','err'),acts=h('div','acts');
    const look=async from=>{
      err.textContent='';out.textContent='';
      let r;try{r=await mcpPost(Object.assign({action:'import'},from));}catch(e){err.textContent=e.message;return;}
      if(!r.found.length){err.textContent='裡面沒有MCP伺服器。';return;}
      const boxes=r.found.map(x=>{const l=h('label','chinc'),cb=document.createElement('input');cb.type='checkbox';cb.value=x.name;cb.checked=!x.problem;cb.disabled=!!x.problem;
        l.append(cb,document.createTextNode(x.name+'　'+x.where+(x.headers.length?'　含標頭'+x.headers.join('、'):'')+(x.problem?'　'+x.problem:'')));out.appendChild(l);return cb;});
      const b=h('button','btn sm primary','加入勾選的');b.type='button';b.style.marginTop='10px';
      b.onclick=async()=>{const pick=boxes.filter(c=>c.checked).map(c=>c.value);if(!pick.length){err.textContent='還沒有勾選。';return;}
        b.disabled=true;try{const a=await mcpPost(Object.assign({action:'import',pick},from));closeMcpForm();toast('已加入'+a.added.length+'台');await loadMcp();}catch(e){err.textContent=e.message;b.disabled=false;}};
      if(boxes.some(c=>!c.disabled))out.appendChild(b);
    };
    const cancel=h('button','btn quiet','取消'),read=h('button','btn primary','讀取貼上的設定');
    cancel.onclick=closeMcpForm;read.onclick=()=>{if(text.value.trim())look({text:text.value});else err.textContent='請先貼上設定。';};
    acts.appendChild(cancel);
    mcpData.sources.forEach(x=>{const b=h('button','btn','讀取'+x.label);b.onclick=()=>look({source:x.source});acts.appendChild(b);});
    acts.appendChild(read);f.append(text,out,err,acts);text.focus({preventScroll:true});
  }
  $('#mcp-add').onclick=()=>openMcpForm(null);
  $('#mcp-import').onclick=openMcpImport;

  // ---- models (admin) -------------------------------------------------------------------
  let mdData=null,mdEditing=null;
  const WHERE_LABEL={local:'本機',private:'私有雲',public:'雲端'};
  const LOCAL_PRESETS=['llama-cpp','ollama','vllm','lmstudio','litellm','xstudio'];
  async function loadModelAdmin(){
    try{mdData=await api('/api/model-providers');}catch(e){$('#md-list').textContent='讀取失敗：'+e.message;return;}
    renderModelAdmin();
  }
  // The cause first; the service's own message is kept for the tooltip.
  function mdCause(note){return String(note||'').split('。')[0];}
  async function mdPost(body){const r=await api('/api/model-providers',{method:'POST',body});loadModels();return r;}
  async function mdAct(body,done){
    try{await mdPost(body);toast(done);}catch(e){toast(e.message,true);}
    await loadModelAdmin();
  }
  function renderModelAdmin(){
    const d=mdData,alerts=$('#md-alerts'),list=$('#md-list');alerts.textContent='';list.textContent='';
    $('#md-add').disabled=!d.available;
    if(!d.available)alerts.appendChild(checkRow('fail','必修','這台伺服器缺少加密套件','沒有它就無法安全保存金鑰，所以先不開放加入模型。',
      '修法：在執行xharness的環境執行pip install cryptography，然後重新啟動xharness。'));
    d.file_models.forEach(m=>{
      if(m.key_from==='inline')alerts.appendChild(checkRow('fail','必修','模型'+m.name+'的金鑰明文寫在設定檔',
        '設定檔常被備份、複製或傳給別人，金鑰會跟著外流。','修法：在本頁用同一個服務重新加入這個模型（金鑰會加密保存），再把設定檔裡的那一段刪掉。'));
      else if(m.key_from==='env')alerts.appendChild(checkRow('warn','建議','模型'+m.name+'的金鑰放在環境變數',
        '環境變數會出現在docker inspect、/proc與任何一次環境傾印。','修法：在本頁重新加入這個模型，或改用檔案掛載（變數名稱加_FILE指向金鑰檔）。'));
    });
    if(d.routed&&d.models.some(m=>!d.routed.includes(m.name)))alerts.appendChild(checkRow('warn','注意','這台開著自動路由',
      '自動路由只在設定檔 [routing.models] 列出的模型之間挑選（目前是'+d.routed.join('、')+'），所以本頁加入、沒列在裡面的模型使用者還選不到。',
      '要讓它參與路由，請主機管理者在設定檔加上 [routing.models.代號]（標明位置、能力與成本）後重新啟動。'));
    renderPolicy();renderAux();
    if(!d.models.length){
      const e=h('div','empty');
      e.append(h('b',null,'還沒有從網頁加入的模型'),document.createTextNode('按「加入模型」選地端服務（llama.cpp、vLLM、xStudio…）或雲端廠商；加入後會自動問一題確認接得通。'));
      list.appendChild(e);
    }
    d.models.forEach(m=>list.appendChild(modelCard(m)));
    const file=$('#md-file');file.textContent='';
    if(d.file_models.length){
      file.appendChild(h('h3',null,'設定檔裡的模型'));
      file.appendChild(h('div','chhint','寫在xharness.toml，由主機管理者維護，本頁只能看。'));
      const g=h('div','chgrid');
      d.file_models.forEach(m=>{
        const c=h('div','chcard'),hd=h('div','hd');
        hd.append(h('span','pill',WHERE_LABEL[m.where]||m.where),h('h3',null,m.name));
        if(m.name===d.default)hd.appendChild(h('span','pill idle','預設'));
        c.append(hd,h('div','ln','模型：'+m.model),h('div','ln','位置：'+(m.endpoint||'未設定')),
          h('div','ln'+(m.key_from==='inline'||m.key_from==='env'?' bad':''),'金鑰：'+({inline:'明文寫在設定檔',env:'環境變數',file:'檔案掛載',none:'不需要或未設定'}[m.key_from])));
        g.appendChild(c);
      });
      file.appendChild(g);
    }
  }
  const AUX_WHY={title:'交談開始後取一個名字，小模型就夠用。',compaction:'交談太長時整理前文；要讀得長、記得準的模型。',
    review:'「自動」時判斷每個動作能不能做；選判斷力好的模型。'};
  function renderAux(){
    const box=$('#md-aux');box.textContent='';
    box.append(h('h3',null,'雜務用哪個模型'),h('div','chhint','這些小事可以交給別的模型，不必排隊等寫程式的那一個。改了馬上生效，進行中的交談也一樣。'));
    mdData.auxiliary.forEach(x=>{
      const row=h('div','auxrow'),l=h('label',null,x.label),sel=h('select','field');sel.id='aux-'+x.slot;l.htmlFor=sel.id;
      const add=(v,t)=>{const o=h('option',null,t);o.value=v;sel.appendChild(o);};
      add('','跟著交談的模型');mdData.usable.forEach(n=>add(n,n));if(x.model&&!mdData.usable.includes(x.model))add(x.model,x.model+'（目前不能用）');
      sel.value=x.model;sel.disabled=x.locked;
      sel.onchange=()=>mdAct({action:'auxiliary',slot:x.slot,name:sel.value},x.label+'改用'+(sel.value||'交談的模型'));
      row.append(l,sel,h('span','m',x.locked?'由設定檔[auxiliary]決定':AUX_WHY[x.slot]||''));box.appendChild(row);});
  }
  function renderPolicy(){
    const st=mdData.settings,box=$('#md-policy');box.textContent='';
    const cloud=h('div','prow');
    cloud.append(h('b',null,'雲端模型'),h('span','pill '+(st.cloud_enabled?'waiting':'idle'),st.cloud_enabled?'已開放':'未開放'));
    if(st.cloud_locked)cloud.appendChild(h('span','m','由設定檔[models] cloud_enabled決定'));
    else{
      const b=h('button','btn sm'+(st.cloud_enabled?' quiet':' primary'),st.cloud_enabled?'關閉雲端模型':'開放雲端模型');
      b.onclick=async()=>{
        if(!st.cloud_enabled&&!await askConfirm('開放雲端模型？',
          '開放後，本頁加入的雲端模型會出現在使用者的模型清單。用雲端模型時，對話內容（含使用者貼上的資料）會送到該廠商的伺服器處理；公務或含個資的內容，請搭配自動路由規則讓它留在地端。這個動作會寫入稽核紀錄。','開放'))return;
        mdAct({action:'settings',cloud_enabled:!st.cloud_enabled},st.cloud_enabled?'已關閉雲端模型，使用中的對話改回地端模型':'已開放雲端模型');
      };
      cloud.appendChild(b);
    }
    box.appendChild(cloud);
    box.appendChild(h('div','ph',st.cloud_enabled?'雲端模型目前可以使用。關閉後，正在用雲端模型的對話會自動改回預設模型。'
      :'雲端模型可以先加入、先測試，但要開放後使用者才看得到。地端與私有雲（這個網路內）的模型不受影響。'));
    const deny=h('div','prow');deny.appendChild(h('b',null,'不允許的來源國'));
    const boxes=h('div','deny'),chosen=new Set(st.deny_origins);
    Object.entries(mdData.origins).forEach(([k,label])=>{
      const l=h('label'),cb=document.createElement('input');cb.type='checkbox';cb.value=k;cb.checked=chosen.has(k);cb.disabled=st.deny_locked;
      l.append(cb,document.createTextNode(label));boxes.appendChild(l);
    });
    deny.appendChild(boxes);
    if(st.deny_locked)deny.appendChild(h('span','m','由設定檔[models] deny_origins決定'));
    else{
      const save=h('button','btn sm quiet','儲存');
      save.onclick=async()=>{
        const next=[...boxes.querySelectorAll('input:checked')].map(x=>x.value);
        if(!next.includes('cn')&&chosen.has('cn')&&!await askConfirm('允許中國來源的模型？',
          '政府、學校與醫療單位的交付環境不得使用中國來源的模型。只有內部測試才建議這樣設定。','允許'))return;
        mdAct({action:'settings',deny_origins:next},'已更新來源國限制');
      };
      deny.appendChild(save);
    }
    box.appendChild(deny);
  }
  function modelCard(m){
    const card=h('div','chcard'+(m.blocked?' off':'')),hd=h('div','hd');
    hd.append(h('span','pill',WHERE_LABEL[m.where]||m.where),h('h3',null,m.label));
    hd.appendChild(h('span','pill '+(m.blocked?'skipped':'idle'),m.blocked||'可使用'));
    if(m.name===mdData.default)hd.appendChild(h('span','pill idle','預設'));
    card.appendChild(hd);
    card.appendChild(h('div','ln','代號：'+m.name+'・模型：'+m.model+(m.api==='anthropic'?'・Anthropic原生介面':'')));
    card.appendChild(h('div','ln','位置：'+m.endpoint+'・來源國：'+m.origin_label+(m.vision?'・看得懂圖片':'')));
    card.appendChild(h('div','ln','金鑰：'+(m.key_set?(m.key_last4?'末四碼：'+m.key_last4:'已設定'):'未設定')
      +(m.price_in!=null||m.price_out!=null?'・每百萬token輸入NT$'+(m.price_in??'-')+'／輸出NT$'+(m.price_out??'-'):'')));
    const t=m.last_test;
    const tl=h('div','ln'+(t&&!t.ok?' bad':''),t?('最近測試'+(t.ok?'成功':'失敗')+'，'+fmtTaipei(t.at)+'，'+(t.ok?(t.ms/1000).toFixed(1)+'秒，回答：'+t.note:mdCause(t.note))):'還沒測試；按「測試連線」問它一題。');
    if(t&&!t.ok)tl.title=t.note;
    card.appendChild(tl);
    const acts=h('div','acts');
    const test=h('button','btn sm','測試連線');
    test.onclick=async()=>{
      test.disabled=true;test.textContent='詢問中…';
      try{const r=await mdPost({action:'test',name:m.name});toast(r.ok?'接得通，'+(r.ms/1000).toFixed(1)+'秒回答：'+r.text:'接不通：'+mdCause(r.text),!r.ok);}
      catch(e){toast(e.message,true);}
      await loadModelAdmin();
    };
    const edit=h('button','btn sm quiet','編輯');edit.onclick=()=>openMdForm(m);
    acts.append(test,edit);
    if(m.key_restorable_until){
      const back=h('button','btn sm quiet','還原舊金鑰');
      back.onclick=async()=>{
        if(!await askConfirm('還原上一把金鑰？','換金鑰後24小時內可以還原（期限'+fmtTaipei(m.key_restorable_until)+'）。','還原'))return;
        mdAct({action:'restore_key',name:m.name},'已還原'+m.label+'的舊金鑰');
      };
      acts.appendChild(back);
    }
    const tog=h('button','btn sm quiet',m.enabled?'停用':'啟用');
    tog.onclick=()=>mdAct({action:m.enabled?'disable':'enable',name:m.name},m.enabled?'已停用'+m.label:'已啟用'+m.label);
    const del=h('button','btn sm quiet','刪除');
    del.onclick=async()=>{
      if(!await askConfirm('刪除「'+m.label+'」？','金鑰會一起刪掉；正在用它的對話會改用預設模型。','刪除'))return;
      mdAct({action:'delete',name:m.name},'已刪除'+m.label);
    };
    acts.append(tog,del);card.appendChild(acts);
    return card;
  }
  function openMdForm(m){
    mdEditing=m?{preset:m.preset||'_other',m}:{preset:''};
    renderMdForm();
    const f=$('#md-form');f.hidden=false;f.scrollIntoView({behavior:'smooth',block:'nearest'});
  }
  function closeMdForm(){mdEditing=null;const f=$('#md-form');f.hidden=true;f.textContent='';}
  function renderMdForm(){
    const f=$('#md-form'),m=mdEditing.m,pid=mdEditing.preset;f.textContent='';
    const preset=mdData.presets.find(p=>p.id===pid)||null;
    f.appendChild(h('h3',null,m?'編輯「'+m.label+'」':'加入模型'));
    if(!m&&pid){
      const p=pid==='_other'?{label:'其他OpenAI相容服務'}:preset,bar=h('div','prow');
      bar.append(h('span','pill',p.label));
      const again=h('button','btn sm quiet','換一個服務');again.type='button';again.onclick=()=>{mdEditing.preset='';renderMdForm();};
      bar.appendChild(again);f.appendChild(bar);
    }
    if(!m&&!pid){
      const pick=(title,ids)=>{
        f.appendChild(h('div','mdgroup',title));
        const g=h('div','chtypes');
        ids.forEach(id=>{
          const p=id==='_other'?{label:'其他OpenAI相容服務',notes:'自己填網址'}:mdData.presets.find(x=>x.id===id);if(!p)return;
          const b=h('button','chtype'+(pid===id?' on':''));b.type='button';
          b.append(h('b',null,p.label),h('span',null,id==='_other'?'自己填網址與模型名稱。':id==='xstudio'?'公司的模型閘道，金鑰與額度由它管':
            p.origin?'來源國：'+mdData.origins[p.origin]:LOCAL_PRESETS.includes(id)?'裝在自己的機器上':'轉接多家模型，依模型判斷來源國'));
          b.onclick=()=>{mdEditing.preset=id;renderMdForm();};g.appendChild(b);
        });
        f.appendChild(g);
      };
      pick('地端與私有雲',LOCAL_PRESETS.concat('_other'));
      pick('雲端廠商',mdData.presets.map(p=>p.id).filter(id=>!LOCAL_PRESETS.includes(id)));
    }
    if(!pid){
      const a=h('div','acts'),x=h('button','btn quiet','取消');x.type='button';x.onclick=closeMdForm;a.appendChild(x);f.appendChild(a);
      return;
    }
    const form=document.createElement('form');form.autocomplete='off';
    function row(label,input,hint){
      const r=h('div','chrow'),l=h('label',null,label),w=h('div');
      if(input.id&&/^(INPUT|TEXTAREA|SELECT)$/.test(input.tagName))l.htmlFor=input.id;
      w.appendChild(input);if(hint)w.appendChild(typeof hint==='string'?h('div','chhint',hint):hint);r.append(l,w);form.appendChild(r);return input;
    }
    const field=(tag,props)=>Object.assign(h(tag,'field'),props);
    const placeholderUrl=preset&&/YOUR-/.test(preset.base_url);
    const name=row('代號',field('input',{id:'mdf-name',value:m?m.name:'',disabled:!!m,maxLength:40,autocapitalize:'off',spellcheck:false,
      placeholder:pid==='_other'?'例如my-model':pid.replace(/[^a-z0-9]+/g,'-')}),m?'代號建立後不能改。':'小寫英文、數字、- 與_；使用者切換模型時看到的就是它。');
    const label=row('顯示名稱',field('input',{id:'mdf-label',value:m?m.label:'',maxLength:80,placeholder:preset?preset.label:'例如 公司vLLM'}));
    const url=row('服務網址',field('input',{id:'mdf-url',value:m?m.base_url:(preset&&!placeholderUrl?preset.base_url:''),autocapitalize:'off',spellcheck:false,
      placeholder:preset?preset.base_url:'https://主機/v1'}),
      pid==='azure-openai'?'換成你的資源名稱，例如https://my-team.openai.azure.com/openai/v1。':
      pid==='xstudio'?'xStudio閘道的網址，例如https://xstudio.example.com/v1；雲端廠商金鑰與額度由閘道管。':
      preset&&preset.notes&&LOCAL_PRESETS.includes(pid)?'預設是本機；裝在別台就換成那台的位址。':'');
    const key=row('金鑰',field('input',{id:'mdf-key',type:'password',autocomplete:'new-password',
      placeholder:m?(m.key_set?'已加密保存（末四碼'+(m.key_last4||'－')+'）；留空表示不變':'未設定'):(LOCAL_PRESETS.includes(pid)&&pid!=='xstudio'&&pid!=='litellm'?'本機服務多半不需要，可以留空':'貼上API金鑰')}),
      m&&m.key_set?'填新金鑰就會換掉；舊金鑰保留24小時可還原。':'存好之後本頁不會再顯示，只用來呼叫這個模型。');
    const modelWrap=h('div','mdpick'),model=field('input',{id:'mdf-model',value:m?m.model:'',autocapitalize:'off',spellcheck:false,
      placeholder:pid==='anthropic'?'claude-opus-5-5':pid==='azure-openai'?'部署名稱':'服務端認得的模型名稱'});
    const list=h('button','btn sm quiet','列出可用模型');list.type='button';modelWrap.append(model,list);
    const found=h('div','mdfound');
    const modelHint=h('div');modelHint.append(h('div','chhint',pid==='azure-openai'?'Azure OpenAI填你在Azure建立的部署名稱。':'按「列出可用模型」向服務查詢，點一下就填入。'),found);
    row('模型名稱',modelWrap,modelHint);
    list.onclick=async()=>{
      list.disabled=true;list.textContent='查詢中…';found.textContent='';
      try{
        const r=await mdPost({action:'probe',name:m?m.name:'',key:key.value.trim()||undefined,model:{preset:pid==='_other'?'':pid,base_url:url.value.trim()}});
        if(!r.ok)found.appendChild(h('span','chhint','查不到：'+(r.detail||'服務沒有回應')));
        else if(!r.models.length)found.appendChild(h('span','chhint','服務有回應，但沒有列出模型；請直接填名稱。'));
        r.models.slice(0,60).forEach(id=>{const b=h('button',null,id);b.type='button';b.onclick=()=>{model.value=id;};found.appendChild(b);});
      }catch(e){found.appendChild(h('span','chhint',e.message));}
      finally{list.disabled=false;list.textContent='列出可用模型';}
    };
    const origin=field('select',{id:'mdf-origin'});
    origin.appendChild(Object.assign(document.createElement('option'),{value:'',textContent:'自動判斷'}));
    Object.entries(mdData.origins).forEach(([k,l])=>origin.appendChild(Object.assign(document.createElement('option'),{value:k,textContent:l})));
    origin.value=m?m.origin:'';
    row('來源國',origin,'自動判斷依模型名稱與服務廠商；認不出來時請選。中國廠商的模型一律標為中國，不能改。');
    const ctx=row('上下文長度',field('input',{id:'mdf-ctx',type:'number',min:1024,step:1024,value:m&&m.context_tokens?m.context_tokens:'',placeholder:'例如131072'}),
      'token數；用來判斷對話何時要整理。不知道可以留空。');
    const par=row('同時處理幾個請求',field('input',{id:'mdf-par',type:'number',min:1,max:256,step:1,value:m&&m.parallel?m.parallel:'',placeholder:'例如1'}),
      '模型伺服器一次算得了幾個請求（llama-server的--parallel、Strata的parallel）。填了以後組員照這個數字輪流，一位做完一段再換下一位，伺服器的提示快取才用得上；不知道可以留空。');
    const think=row('思考上限',field('input',{id:'mdf-think',type:'number',min:256,step:256,value:m&&m.thinking_budget?m.thinking_budget:'',placeholder:'例如6144'}),
      '每一次回覆最多想多少token，避免一題想上萬token、讓整組等十幾分鐘。Strata會照這個數字截斷思考；llama-server要在伺服器啟動時設--reasoning-budget。留空就照伺服器預設。');
    const vis=document.createElement('input');vis.type='checkbox';vis.checked=m?m.vision:false;
    const vl=h('label','chinc');vl.append(vis,document.createTextNode('這個模型看得懂圖片'));row('圖片',vl);
    const priceWrap=h('div','mdpick'),pin=field('input',{id:'mdf-pin',type:'number',min:0,step:'any',value:m&&m.price_in!=null?m.price_in:'',placeholder:'輸入'}),
      pout=field('input',{type:'number',min:0,step:'any',value:m&&m.price_out!=null?m.price_out:'',placeholder:'輸出'});
    pout.setAttribute('aria-label','輸出價格');priceWrap.append(pin,pout);
    row('價格',priceWrap,'新台幣，每百萬token；用來算用量報告裡的花費。地端模型可以留空。');
    const ca=field('textarea',{id:'mdf-ca',placeholder:'-----BEGIN CERTIFICATE-----',spellcheck:false});ca.className='field tlscsr';ca.style.minHeight='80px';ca.value=m&&m.ca_pem?m.ca_pem:'';
    row('對方的CA憑證',ca,'只有模型伺服器用自建CA或自簽憑證時才要填：貼上對方CA憑證的PEM，連線時照樣驗證對方，不會關掉驗證。');
    const err=h('div','err');form.appendChild(err);
    const acts=h('div','acts'),cancel=h('button','btn quiet','取消'),save=h('button','btn primary',m?'儲存並測試':'加入並測試');
    cancel.type='button';save.type='submit';cancel.onclick=closeMdForm;acts.append(cancel,save);form.appendChild(acts);
    form.addEventListener('submit',async e=>{
      e.preventDefault();err.textContent='';save.disabled=true;const text=save.textContent;save.textContent='儲存中…';
      const target=m?m.name:name.value.trim().toLowerCase();
      const body={action:m?'update':'create',name:target,model:{preset:pid==='_other'?'':pid,label:label.value.trim(),base_url:url.value.trim(),
        model:model.value.trim(),origin:origin.value,context_tokens:ctx.value,parallel:par.value,thinking_budget:think.value,vision:vis.checked,price_in:pin.value,price_out:pout.value,ca_pem:ca.value}};
      if(key.value.trim())body.key=key.value.trim();
      try{
        const saved=await mdPost(body);key.value='';
        closeMdForm();await loadModelAdmin();
        toast((m?'已儲存 ':'已加入 ')+saved.label+'，正在問它一題確認接得通…');
        const r=await mdPost({action:'test',name:saved.name});
        toast(r.ok?saved.label+'接得通，'+(r.ms/1000).toFixed(1)+'秒回答：'+r.text:saved.label+'接不通：'+mdCause(r.text),!r.ok);
        await loadModelAdmin();
      }catch(x){err.textContent=x.message;save.disabled=false;save.textContent=text;}
    });
    imeGuard([name,label,url,key,model,ctx,pin,pout]);
    f.appendChild(form);
    (m?label:(placeholderUrl?url:name)).focus({preventScroll:true});
  }
  $('#md-add').onclick=()=>openMdForm(null);

/*workbench.js*/
/*keys.js*/
/*events.js*/
  // ---- menus and keys -------------------------------------------------------------------
  const whoMenu=$('#who-menu');
  $('#btn-who').onclick=e=>{
    e.stopPropagation();
    const open=whoMenu.classList.toggle('open');
    $('#btn-who').setAttribute('aria-expanded',String(open));
    if(open)refreshQuota();
  };
  document.addEventListener('click',e=>{if(!whoMenu.contains(e.target))whoMenu.classList.remove('open');});
  document.addEventListener('keydown',e=>{
    if(e.key!=='Escape')return;
    if($('#dlg').classList.contains('on')){$('#dlg-no').click();return;}
    if(whoMenu.classList.contains('open')){whoMenu.classList.remove('open');return;}
    if($('#plus-menu').classList.contains('open')){plusMenu(false);return;}
    if(document.body.classList.contains('rail-open')){railSheet(false);return;}
    if(innerWidth<1280&&document.body.classList.contains('review-open')&&!e.target.closest('.xterm'))closeReview();
  });
  setInterval(()=>{if(!document.hidden&&!gateOn)refreshTasks();},5000);

  (async function init(){
    // The saved credential must be loaded before any request goes out: the desk
    // view polls as soon as it is shown, and a request without the token gets a
    // 401 that clears the stored token and brings the gate straight back.
    loadToken();takeMcpReturn();
    const pair=location.hash.match(/^#pair=([\w-]+)$/);
    if(pair){history.replaceState(null,'',location.pathname);await phoneSide(pair[1]);}
    showView(HOME());
    setState('idle');renderChanges();autosize();
    // With no saved token the HttpOnly sign-in cookie carries this request, so the session resumes without the gate.
    try{applyMeta(await api('/api/meta'));}
    catch(e){if(!gateOn)addError(e.message);return;}
    loadFiles();   // also learns whether uploads are possible
    loadVoice();countReviews();refreshTasks(true);loadMates();loadModels();loadOpened('folders');loadOpened('machines');if(view==='desk')renderDesk();
    try{commands=await api('/api/commands');}catch(e){}
    await finishMcpReturn();
    if(view!=='mcp')input.focus();
    // A page left open across an upgrade keeps running the old interface: say so once, with a reload button.
    const loaded=meta.version;let told=false;
    setInterval(async()=>{if(told||document.hidden||gateOn)return;
      try{const m=await api('/api/meta');if(m.version&&m.version!==loaded){told=true;
        const t=h('div','toast update');t.append(document.createTextNode('xHarness已更新到'+m.version+'，重新整理才會用到新版。'));
        const b=h('button',null,'重新整理');b.onclick=()=>location.reload();t.appendChild(b);document.body.appendChild(t);}}catch(e){}   // top, clear of the composer
    },60000);
  })();
})();
</script>
</body>
</html>
"""
for _name in ("shared.js", "workbench.css", "glass.css", "workbench.js", "desk.js", "keys.js", "events.js"):
    INDEX_HTML = INDEX_HTML.replace(f"/*{_name}*/\n", workroutes.asset(_name).decode("utf-8"))
SHARE_HTML = workroutes.asset("share.html").decode("utf-8").replace("/*shared.js*/\n", workroutes.asset("shared.js").decode("utf-8"))
