"""The default agent loop: call the model, execute tool calls, feed results
back, and stop when the model answers without tool calls or max_turns hits.
Model calls go through the interceptable "llm/stream" seam.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from .context import Context
from .llm import AssistantTurn, Usage, hosting_of
from .auxiliary import adapter_for
from .review import ALLOW, ASK, MAX_REFUSALS as MAX_REVIEW_REFUSALS, ReviewError, routine
from .session import SessionLog, person_words
from .tools import ToolContext, ToolRegistry, ToolResult

DEFAULT_MAX_TURNS = 40
#: Tool output beyond this many characters is saved to a file and the model
#: gets the head, the tail and the path. Granite on .70 serves 32k tokens; one
#: 50k-character build log used to fill most of that by itself.
INLINE_OUTPUT_CHARS = 16_000
SPILL_HEAD_CHARS = 12_000
SPILL_TAIL_CHARS = 3_000
SPILL_KEEP_FILES = 20
#: Same tool, same arguments, this many times in a row: tell the model the
#: answer will not change. Advice only -- the call still runs.
REPEAT_WARNINGS = (3, 5, 8)
#: Circuit breaker: a tool refused this many times in one task (hook, approval
#: policy, plan mode), or called identically this many times in a row, is
#: withdrawn for the rest of the task. Measured 2026-10-21: with bash blocked by
#: a hook, granite called it 37 times until the turn limit, ignoring the notes.
MAX_REFUSALS = 3
MAX_IDENTICAL_CALLS = 12
#: An empty reply (no text, no tool call) is asked for again this many times before the task stops
#: as unfinished: a model server that fails mid-reply can close the stream with nothing in it.
EMPTY_REPLY_RETRIES = 1
EMPTY_REPLY_STOP = "[stopped: the model returned an empty reply]"
#: Messages from other agents waiting for one agent; a full inbox refuses more.
MAX_INBOX = 20
REFUSED_PREFIXES = ("blocked by a hook", "denied by approval policy")
#: Tool results kept verbatim when the conversation no longer fits the model.
KEEP_RECENT_TOOL_RESULTS = 2
PRUNED_OUTPUT = "[output removed to fit the context window; run the tool again if you need it]"
#: Compaction: the model rewrites everything before the latest request as a
#: summary, so a long conversation keeps going instead of hitting the wall.
SUMMARY_PREFIX = "[Summary of the earlier conversation, written by xHarness to save context]\n"
SUMMARY_ACK = "Understood. I will continue from this summary."
SUMMARY_SYSTEM = (
    "You compact a conversation between a person and an AI agent so the work can continue with less "
    "context. Write a summary in the language and script the person used: the goal, what has been done, "
    "facts learned (file paths, commands, results, decisions) and what is still open. Keep names, paths "
    "and numbers exact; never add anything that is not in the conversation. Plain text, at most 400 words."
)
MAX_SUMMARY_SOURCE_CHARS = 60_000
#: Plan mode: look, propose, and wait for approval before changing anything.
PLAN_CONTEXT = (
    "Plan mode is on: do not change anything yet. Tools that write, edit or run commands are switched off. "
    "Investigate with the read-only tools, then reply with a numbered plan: what you will change and where, "
    "in what order, and how you will check the result. End your turn there; the person approves the plan "
    "before anything is changed."
)
_CONTEXT_OVERFLOW = re.compile(
    r"exceed\w*.{0,40}context|context.{0,20}(length|size|window)|maximum context|too many tokens|prompt is too long",
    re.IGNORECASE,
)
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
MAX_INSTRUCTIONS_CHARS = 24_000


def _read_instructions(directory: str) -> tuple[str, str] | None:
    """(filename, text) of the first instruction file in this directory."""
    for name in INSTRUCTION_FILES:
        try:
            with open(os.path.join(directory, name), encoding="utf-8", errors="replace") as handle:
                text = handle.read().strip()
        except OSError:
            continue
        if text:
            if len(text) > MAX_INSTRUCTIONS_CHARS:
                text = text[:MAX_INSTRUCTIONS_CHARS] + "\n[instructions truncated]"
            return name, text
    return None


def load_project_instructions(cwd: str, site_dir: str | None = None) -> str | None:
    """Agent instructions for this task: the site's, then the working directory's.

    `site_dir` is where the server itself was started. It matters once each
    person works in their own directory: an operator's AGENTS.md would
    otherwise stop reaching anybody the moment accounts are switched on,
    which is exactly when a shared policy is most wanted. The working
    directory's own file comes second so it can refine the site's.

    Content is treated like any other repo content: useful context, but a
    trust decision — see docs/ssdlc.md.
    """
    sections: list[str] = []
    seen: set[str] = set()
    for directory, label in ((site_dir, "site"), (cwd, "project")):
        if not directory:
            continue
        resolved = os.path.realpath(directory)
        if resolved in seen:
            continue
        seen.add(resolved)
        found = _read_instructions(directory)
        if found:
            name, text = found
            heading = "Site instructions" if label == "site" else "Project instructions"
            sections.append(f"## {heading} ({name})\n\n{text}")
    return "\n\n".join(sections) if sections else None


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def current_date_line(now: datetime | None = None) -> str:
    """Today in the server's local time zone, with the weekday.

    Without it the model assumes a date from its training data: asked on
    2026-10-14 to move a notice to "next Friday", granite stated today was
    2025-04-21. This line fixes the year and the day. It does not make the
    model good at date arithmetic -- measured 2026-10-14, granite still got
    "下週五" wrong in 8 of 8 runs even with every date of this week and next
    listed beside it, so that calendar was removed rather than kept as a
    remedy that does not work.
    """
    now = now or datetime.now().astimezone()
    # Offset only: zone abbreviations are ambiguous (Taipei reports "CST",
    # which is also US Central and China Standard Time).
    offset = now.strftime("%z")
    zone = f" (UTC{offset[:3]}:{offset[3:]})" if offset else ""
    # No clock: this line sits near the top of the system prompt, and a prompt
    # that changes every minute is one the model server can never reuse --
    # measured 2026-10-29 on Nemotron (.27), a new conversation re-read all
    # 10,700 tokens of it (65 s) instead of 20 (5 s). For the time of day the
    # model can run `date`.
    return (f"Today is {now:%Y-%m-%d} ({WEEKDAYS[now.weekday()]}){zone}. "
            "Use this date; do not assume one.")


def spill_output(output: str, cwd: str) -> str:
    """Keep an oversized tool result out of the context, but not out of reach.

    The full text goes to .xharness/spill/ in the working directory, where the
    read tool can page through it; the model sees the head, the tail (where
    build errors usually are) and the path. Dropping the rest, as the tools
    used to, left the model nothing to go back to.
    """
    if len(output) <= INLINE_OUTPUT_CHARS:
        return output
    directory = os.path.join(cwd, ".xharness", "spill")
    name = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.txt"
    try:
        os.makedirs(directory, exist_ok=True)
        ignore = os.path.join(cwd, ".xharness", ".gitignore")
        if not os.path.exists(ignore):
            with open(ignore, "w", encoding="utf-8") as handle:
                handle.write("*\n")  # never shows up in the user's git status
        with open(os.path.join(directory, name), "w", encoding="utf-8") as handle:
            handle.write(output)
        old = sorted(entry for entry in os.listdir(directory) if entry.endswith(".txt"))
        for entry in old[:-SPILL_KEEP_FILES]:
            os.remove(os.path.join(directory, entry))
        where = (f"the full output ({len(output):,} characters) is in .xharness/spill/{name}; "
                 "read it with offset and limit if you need the middle")
    except OSError:
        where = f"the middle was dropped ({len(output):,} characters in all)"
    return (f"{output[:SPILL_HEAD_CHARS]}\n\n[... {where} ...]\n\n{output[-SPILL_TAIL_CHARS:]}")


def is_context_overflow(error: Exception) -> bool:
    return bool(_CONTEXT_OVERFLOW.search(str(error)))


def default_system_prompt(cwd: str, model: str | None = None, external: bool = False) -> str:
    if model and external:
        identity = (f"You run on the model '{model}', reached through its vendor's API. If asked which "
                    "model you are, state exactly that model name.")
    elif model:
        identity = (f"You run on the model '{model}', an open-weight model served on the operator's own "
                    "infrastructure. If asked which model or vendor you are, state exactly that; never claim "
                    "to be GPT, Claude, Gemini, or any other vendor's model.")
    else:
        identity = ("You run on a model chosen per request by the operator's routing rules. If asked which "
                    "model you are, say that it depends on the request.")
    return "\n".join(
        [
            "You are xHarness, a coding agent by xCloudinfo.",
            identity,
            f"Working directory: {cwd}",
            "Use the available tools to inspect and change files and to run commands.",
            "Prefer small verified steps: read before you edit, run checks after you change.",
            # Taken from OpenManus's planning flow: a long task with a written
            # plan is easier for the person to follow and for a small model to finish.
            "For a task with more than three steps, write the plan with todo_write first, then work "
            "through it and keep the list current.",
            # Local models get sums, percentages and dates wrong; code does not.
            "Work out numbers -- sums, percentages, averages, dates -- with python_run when it is "
            "available, not in your head, and say that the figures were computed.",
            # Measured: granite mistyped a long absolute working directory and
            # concluded that existing files were missing.
            "Use paths relative to the working directory; do not retype its absolute path.",
            # Measured: half the runs of an ambiguous file task asked without
            # listing the directory, where the candidates were sitting.
            "Look before you ask: when the answer might be in the working directory (which file, "
            "what is already there), check with your tools first, then ask only about what is "
            "still unclear.",
            # Without this the model asks in prose and ends its turn, which a
            # headless run never sees and a phone gets as a wall of text.
            "If you need something only the person can tell you -- which of several things they "
            "meant, a preference, a fact you cannot find with your tools -- and an ask_user tool is "
            "available, call it instead of ending your turn with a question. Never fill such a gap "
            "with an invented command, file path or fact.",
            # Measured 2026-10-14: granite turned "下週五" into the wrong date in
            # 8 of 8 runs, even with the calendar beside it. A person catches
            # that in one glance; a file does not.
            "When the task gives a relative date (next Friday, in two weeks, 下週五) and you will "
            "write it into a file or message, work it out from today's date, then confirm the exact "
            "date with the person before writing it -- with ask_user if available, otherwise by "
            "stating the date you used in your reply.",
            # "Chinese" is one language to the model; left alone it answers a
            # Traditional-Chinese user in Simplified.
            "When the task is done, reply with a concise summary in the language the user used, "
            "in the same script: Traditional Chinese for a user writing Traditional Chinese.",
        ]
    )


@dataclass
class AgentOptions:
    system_prompt: str | None = None
    system_suffix: str | None = None  # appended to whichever system prompt applies (channel guidance etc.)
    max_turns: int = DEFAULT_MAX_TURNS
    cwd: str | None = None
    #: "auto" approves mutating tools silently; "prompt" asks via `prompt`; "review" has a
    #: model judge each call and asks via `prompt` only when it must (see review.py).
    approval_mode: str = "auto"
    #: Asks the human. Absent under approval_mode "prompt" means deny.
    #: (For an agent started by another, see `review` below.)
    prompt: Callable[[str], bool] | None = None
    #: Puts a question from the ask_user tool to the human; returns their reply
    #: or None. Absent means nobody is there to answer, and the tool says so.
    #: A third argument, when given, says who asks and about what (see subagent.py).
    ask: Callable[..., str | None] | None = None
    #: True while the person wants results without being asked; read at every call, so it can change mid-task.
    unasked: Callable[[], bool] | None = None
    on_delta: Callable[[str], None] | None = None
    on_tool_start: Callable[[str, str], None] | None = None
    on_tool_end: Callable[[str, str, bool], None] | None = None
    #: Resume: prior messages, including their system prompt if any.
    initial_messages: list[dict[str, Any]] = field(default_factory=list)
    #: Read AGENTS.md / CLAUDE.md from cwd into the system prompt.
    project_instructions: bool = True
    #: Where the server was started; its AGENTS.md applies to everyone, which
    #: matters once each person works in a directory of their own.
    site_instructions_dir: str | None = None
    #: Agent name; session events of non-main agents are tagged with it.
    name: str = "main"
    #: Tool names hidden from this agent (e.g. children may not spawn children).
    exclude_tools: set[str] = field(default_factory=set)
    #: auto: compact before the next model call once the prompt passes
    #: `threshold` of the endpoint's context_tokens.
    compaction: dict[str, Any] = field(default_factory=lambda: {"auto": True, "threshold": 0.8})
    #: Describes an image for a model that cannot see: (path, request) -> text.
    describe_image: Callable[[str, str], str] | None = None
    describer_name: str = ""
    #: The model this agent runs on; None means the harness's (see roles.py).
    llm: Any = None
    #: Under approval_mode "review", the starting agent's ToolContext.review.
    review: Callable[[str, dict[str, Any], str, str, list[str]], tuple[bool, str]] | None = None
    #: Token ceiling for this agent across its runs; None means only the
    #: harness-wide budget applies. A role sets it per agent.
    max_tokens: int | None = None


def render_transcript(messages: list[dict[str, Any]]) -> str:
    """Messages as plain text for the summariser, newest kept when too long."""
    parts: list[str] = []
    for message in messages:
        role = message.get("role")
        content = str(message.get("content") or "")
        if role == "user":
            parts.append(f"PERSON: {content}")
        elif role == "assistant":
            if content:
                parts.append(f"AGENT: {content}")
            for call in message.get("tool_calls") or []:
                parts.append(f"AGENT CALLS {call.get('name')}: {str(call.get('arguments') or '')[:400]}")
        elif role == "tool":
            parts.append(f"TOOL RESULT: {content[:1500]}")
    text = "\n\n".join(parts)
    return text[-MAX_SUMMARY_SOURCE_CHARS:]


MAX_STOP_CONTINUES = 3
#: Claude Code's tool names, so hook scripts written for it see familiar input.
CLAUDE_TOOL_NAMES = {"bash": "Bash", "terminal": "Bash", "read": "Read", "write": "Write", "edit": "Edit", "apply_patch": "Edit",
                     "glob": "Glob", "grep": "Grep", "webfetch": "WebFetch", "web_search": "WebSearch",
                     "subagent": "Task", "subagent_batch": "Task", "todo_write": "TodoWrite"}


def hook_tool_input(args: dict[str, Any]) -> dict[str, Any]:
    """Arguments as hooks expect them: Claude Code calls `path` file_path."""
    data = dict(args)
    if "path" in data and "file_path" not in data:
        data["file_path"] = data["path"]
    return data


def hook_tool_inputs(name: str, args: dict[str, Any]) -> list[dict[str, Any]]:
    """One input per file a patch touches: a hook that guards a path reads file_path and knows nothing of patches."""
    if name == "apply_patch":
        from .tools.patch import PatchError, parse_patch

        try:
            paths = [path for op in parse_patch(str(args.get("input") or "")) for path in (op.path, op.move_to) if path]
        except PatchError:
            paths = []
        if paths:
            return [{**args, "path": path, "file_path": path} for path in dict.fromkeys(paths)]
    return [hook_tool_input(args)]


def with_context(text: str, context: str | None) -> str:
    """A user message as the model receives it, with any harness context."""
    return f"{text}\n\n[{context}]" if context else text


class Agent:
    def __init__(self, ctx: Context, options: AgentOptions | None = None) -> None:
        self.ctx = ctx
        self.options = options or AgentOptions()
        self.messages: list[dict[str, Any]] = []
        self.total_usage = Usage()
        self._stop = threading.Event()
        #: Model calls this agent made, for the live-agent panel and the usage report.
        self.llm_calls = 0
        #: The date the model was last told; None means it has not been told.
        self._told_date: Any = None
        self._system_logged = False
        self._repeat: tuple[str, int] = ("", 0)
        self._compact_due = False
        #: Tools withdrawn for the rest of the current task by the circuit breaker.
        self._task_hidden: set[str] = set()
        self._refusals: dict[str, int] = {}
        self._review_refusals = 0
        self._review_lock = threading.Lock()
        #: Plan mode (see PLAN_CONTEXT): the change tools are hidden until it is switched off.
        self.plan_mode = False
        #: Messages other agents sent this one (agentcomm.py); read at the start of each turn.
        self._inbox: list[tuple[str, str]] = []
        self._inbox_lock = threading.Lock()
        mail = ctx.optional("agentmail")
        if mail is not None:
            mail.add(self)
        if self.options.initial_messages:
            self.messages.extend(self.options.initial_messages)
        if not any(message.get("role") == "system" for message in self.messages):
            self.messages.insert(0, {"role": "system", "content": self.build_system_prompt()})

    @property
    def llm(self) -> Any:
        return self.options.llm or self.ctx.optional("llm")

    def build_system_prompt(self) -> str:
        cwd = self.options.cwd or os.getcwd()
        llm = self.llm
        # A routed model changes between tasks, so the identity line must not name one of them.
        routed = getattr(llm, "routed", False)
        system = self.options.system_prompt or default_system_prompt(
            cwd, None if routed else getattr(llm, "model", None),
            external=not routed and hosting_of(getattr(llm, "base_url", "")) == "external")
        # Always, even under a custom system prompt: without it the model
        # assumes a date from its training data. Measured 2026-10-14 -- asked
        # to move a notice to "next Friday", granite stated today was
        # 2025-04-21 and wrote that wrong date into the file.
        system = f"{system}\n{current_date_line()}"
        self._told_date = datetime.now().astimezone().date()
        if self.options.system_suffix:
            system = f"{system}\n{self.options.system_suffix}"
        if self.options.project_instructions:
            instructions = load_project_instructions(cwd, self.options.site_instructions_dir)
            if instructions:
                system = f"{system}\n\n{instructions}"
        for kind in ("folders", "machines"):
            added = self.ctx.optional(kind)
            if added is not None and (others := added.brief()):
                system = f"{system}\n\n{others}"
        skills = self.ctx.optional("skills")
        if skills is not None and "skill" not in self.options.exclude_tools:
            index = skills.index(cwd)
            if index:
                system = f"{system}\n\n{index}"
        roles = self.ctx.optional("roles")
        # A group lead's members are in its own brief, and it may hand work to nobody else.
        if roles is not None and self.ctx.optional("team") is None \
                and not {"subagent", "workflow", "discussion"} <= set(self.options.exclude_tools):
            index = roles.index(cwd)
            if index:
                system = f"{system}\n\n{index}"
        return system

    def refresh_system_prompt(self) -> None:
        """Rebuild the system prompt (after a model switch, say) and log it again."""
        if self.messages and self.messages[0].get("role") == "system":
            self.messages[0] = {"role": "system", "content": self.build_system_prompt()}
            self._system_logged = False

    def compact(self, reason: str = "manual") -> dict[str, Any] | None:
        """Replace everything before the latest request with a model-written summary.

        Returns what happened, or None when there is nothing worth compacting
        (a single request, or only a previous summary before it). The cut is
        always at a person's message, so tool calls and their results are never
        separated. The summary is logged, and resume rebuilds the same history.
        """
        body = self.messages[1:] if self.messages and self.messages[0].get("role") == "system" else self.messages[:]
        head = self.messages[: len(self.messages) - len(body)]
        cut = max((i for i, m in enumerate(body) if m.get("role") == "user"), default=-1)
        middle = body[:cut] if cut > 0 else []
        if len(middle) < 2 or (len(middle) == 2 and str(middle[0].get("content", "")).startswith(SUMMARY_PREFIX)):
            return None
        veto = self._hook("PreCompact", {"trigger": reason})
        if veto and veto.block:
            return None
        llm = adapter_for(self.ctx, "compaction", self.llm)
        request = [{"role": "system", "content": SUMMARY_SYSTEM},
                   {"role": "user", "content": render_transcript(middle)}]
        reply: AssistantTurn = self.ctx.invoke(
            "llm/stream", {"messages": request, "tools": []},
            lambda current: llm.stream(current["messages"], current["tools"]),
        )
        summary = (reply.content or "").strip()
        if not summary:
            return None
        kept = body[cut:]
        self.messages[:] = head + [
            {"role": "user", "content": SUMMARY_PREFIX + summary, "requests": person_words(middle)},
            {"role": "assistant", "content": SUMMARY_ACK},
        ] + kept
        result = {"reason": reason, "replaced": len(middle), "kept": len(kept), "summary": summary}
        session: SessionLog | None = self.ctx.optional("session")
        if session:
            session.append({"type": "compaction", **result, **self._tag()})
        self.ctx.emit("agent/compacted", result)
        return result

    def reset(self) -> None:
        """Forget the conversation, keeping a fresh system prompt."""
        self.messages[:] = [{"role": "system", "content": self.build_system_prompt()}]
        self._system_logged = False
        self._repeat = ("", 0)

    def deliver(self, sender: str, text: str) -> bool:
        """Queue a message from another agent; False when the inbox is full."""
        with self._inbox_lock:
            if len(self._inbox) >= MAX_INBOX:
                return False
            self._inbox.append((sender, text))
        return True

    def _drain_inbox(self, session: SessionLog | None) -> None:
        with self._inbox_lock:
            waiting, self._inbox = self._inbox, []
        for sender, text in waiting:
            note = f"[Message from agent {sender}]\n{text}"
            self.messages.append({"role": "user", "content": note, "internal": True})
            if session:
                session.append({"type": "message", "role": "user", "content": note, "source": "agent", "internal": True,
                                **self._tag()})

    def stop(self) -> None:
        """Ask a running task to stop before its next model call or tool.

        An in-flight model request cannot be interrupted; the loop exits as
        soon as it returns.
        """
        self._stop.set()

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()

    def _hook(self, event: str, payload: dict[str, Any], tool: str | None = None) -> Any:
        """Run the operator's hooks for `event` (see hooks.py); None when none apply."""
        runner = self.ctx.optional("hooks")
        if not runner:
            return None
        session = self.ctx.optional("session")
        base = {"session_id": getattr(session, "id", ""), "transcript_path": getattr(session, "_file", "")}
        if self.options.name != "main":
            base["agent"] = self.options.name
        return runner.run(event, {**base, **payload}, self.options.cwd or os.getcwd(), tool=tool, log=session)

    def hidden_tools(self, registry: ToolRegistry) -> set[str]:
        """Tools this agent may not use right now: the configured exclusions, the
        change tools in plan mode, and goal_done when no goal is active."""
        hidden = set(self.options.exclude_tools) | self._task_hidden
        if self.plan_mode:
            # Subagents too: a child does not inherit plan mode and could change things.
            hidden |= {tool.name for tool in registry.list() if tool.mutating} | {"subagent", "subagent_batch"}
        goal = self.ctx.optional("goal")
        if goal is None or not goal.active:
            hidden.add("goal_done")
        if "python_run" in hidden or registry.get("python_run") is None:
            hidden.add("run_code")      # it runs Python too, so whoever may not do the one may not do the other
        hidden |= {tool.name for tool in registry.list() if tool.offered is not None and not tool.offered()}
        if self.options.name == "main":
            hidden.add("report")    # only an agent that someone started has anyone to report to
        else:
            # A child's approvals are forwarded to its parent's policy, which may approve silently.
            hidden |= {tool.name for tool in registry.list() if tool.always_ask}
        return hidden

    def _image_context(self, task: str, images: list[str], llm: Any) -> str | None:
        if not images or getattr(llm, "vision", False):
            return None
        names = ", ".join(os.path.basename(p) for p in images)
        if self.options.describe_image is None:
            return (f"The person attached {len(images)} image(s) ({names}), but this model cannot see images and no "
                    "image-describing model is configured. Say so instead of guessing what they show.")
        lines = []
        for index, path in enumerate(images, 1):
            try:
                text = self.options.describe_image(path, task)
            except Exception as error:  # noqa: BLE001 - one failed description must not stop the request
                text = f"(could not be described: {error})"
            lines.append(f"Image {index} ({os.path.basename(path)}), as described by {self.options.describer_name or 'a vision model'}:\n{text}")
        return "\n\n".join(lines)

    def run(self, task: str, extra_context: str | None = None, images: list[str] | None = None) -> str:
        self._stop.clear()
        llm = self.llm
        if llm is None:
            raise RuntimeError("no model is configured (llm)")
        plugins = self.ctx.optional("plugins") if self.options.name == "main" else None
        if plugins is not None and plugins.sync():
            self.refresh_system_prompt()
        registry: ToolRegistry = self.ctx.get("tools")
        session: SessionLog | None = self.ctx.optional("session")

        # Everything the model sees is in the log (a rule taken from DeepSeek
        # Harness): the system prompt -- identity, date, AGENTS.md -- included,
        # so a transcript shows what the model was actually told.
        first_run = not self._system_logged
        if session and first_run and self.messages and self.messages[0].get("role") == "system":
            session.append({"type": "context", "source": "system", "content": self.messages[0]["content"], **self._tag()})
        self._system_logged = True
        hook_context: list[str] = []
        if self.options.name == "main":
            if first_run:
                started = self._hook("SessionStart", {"source": "resume" if len(self.messages) > 1 else "startup"})
                if started:
                    hook_context += started.context
            submitted = self._hook("UserPromptSubmit", {"prompt": task})
            if submitted and submitted.block:
                if session:
                    session.append({"type": "message", "role": "user", "content": task, "blocked": submitted.reason, **self._tag()})
                self.ctx.emit("agent/task-end", {"turns": 0, "usage": self.total_usage, "stopped": True})
                return f"[blocked by a hook: {submitted.reason}]"
            if submitted:
                hook_context += submitted.context
        # Everything the harness adds to a request travels with it as context,
        # logged with the request: a new date (a conversation left open
        # overnight), background jobs that finished, plan mode, goal rounds,
        # @-attached files, and what images show for a model that cannot see.
        parts: list[str] = []
        today = datetime.now().astimezone().date()
        if self._told_date != today:
            parts.append(current_date_line())
            self._told_date = today
        jobs = self.ctx.optional("jobs")
        internal = False    # context that comes from this machine (files, hooks, jobs, pictures), see router.py
        for job in jobs.finished_unannounced() if jobs is not None and self.options.name == "main" else []:
            internal = True
            parts.append(f"Background job {job.id} ({job.command[:120]}) ended: {job.state}"
                         + (f", exit {job.exit_code}" if job.exit_code is not None else "")
                         + f". Log: {job.log_path}")
        if self.plan_mode:
            parts.append(PLAN_CONTEXT)
        if extra_context:
            internal = True
            parts.append(extra_context)
        parts += [f"From a hook: {text}" for text in hook_context]
        internal = internal or bool(hook_context)
        image_note = self._image_context(task, list(images or []), llm)
        if image_note:
            internal = True
            parts.append(image_note)
        context = "\n\n".join(parts) if parts else None
        message: dict[str, Any] = {"role": "user", "content": with_context(task, context), "request": task}
        if images:
            message["images"] = list(images)
            internal = True
        if internal:
            message["internal"] = True      # never sent on the wire; the router reads it
        self.messages.append(message)
        if session:
            event = {"type": "message", "role": "user", "content": task, **self._tag()}
            if context:
                event["context"] = context
            if images:
                event["images"] = list(images)
            if internal:
                event["internal"] = True
            session.append(event)
        self.ctx.emit("agent/task-start", {"task": task})

        stop_continues = empty_replies = 0
        self._task_hidden, self._refusals, self._review_refusals = set(), {}, 0
        for turn in range(self.options.max_turns):
            if self._stop.is_set():
                self.ctx.emit("agent/task-end", {"turns": turn, "usage": self.total_usage, "stopped": True})
                return "[stopped by operator]"
            spent = self.total_usage.prompt_tokens + self.total_usage.completion_tokens
            if self.options.max_tokens and spent >= self.options.max_tokens:
                if session:
                    session.append({"type": "budget-stop", "scope": "agent", "tokens": spent,
                                    "limit": self.options.max_tokens, **self._tag()})
                self.ctx.emit("agent/task-end", {"turns": turn, "usage": self.total_usage, "stopped": True})
                return f"[stopped: this agent used its {self.options.max_tokens:,}-token allowance]"
            self._drain_inbox(session)
            hidden = self.hidden_tools(registry)
            schemas = [
                {"name": tool.name, "description": tool.description, "parameters": tool.parameters}
                for tool in registry.list()
                if tool.name not in hidden
            ]
            if self._compact_due:
                self._compact_due = False
                try:
                    self.compact(reason="auto")
                except Exception as error:  # noqa: BLE001 - a failed summary must not end the task
                    print(f"[xharness] compaction failed: {error}", file=sys.stderr)
            reply = self._call_model(llm, schemas, session)
            self.llm_calls += 1
            window = getattr(llm, "context_tokens", None)
            if (window and reply.usage and self.options.compaction.get("auto", True)
                    and reply.usage.prompt_tokens >= float(self.options.compaction.get("threshold", 0.8)) * window):
                self._compact_due = True
            if reply.usage:
                self.total_usage.prompt_tokens += reply.usage.prompt_tokens
                self.total_usage.completion_tokens += reply.usage.completion_tokens

            if not reply.tool_calls and not (reply.content or "").strip():
                empty_replies += 1
                if session:
                    session.append({"type": "empty-reply", "attempt": empty_replies, **self._tag()})
                if empty_replies <= EMPTY_REPLY_RETRIES:
                    continue
                self.ctx.emit("agent/task-end", {"turns": turn + 1, "usage": self.total_usage, "stopped": True})
                return EMPTY_REPLY_STOP

            assistant: dict[str, Any] = {"role": "assistant", "content": reply.content}
            if reply.tool_calls:
                assistant["tool_calls"] = reply.tool_calls
            if reply.blocks:
                assistant["blocks"] = reply.blocks
            self.messages.append(assistant)
            if session:
                session.append(
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": reply.content,
                        "tool_calls": reply.tool_calls or None,
                        "usage": reply.usage.__dict__ if reply.usage else None,
                        **self._tag(),
                    }
                )

            if not reply.tool_calls:
                stop = self._hook("Stop", {"stop_hook_active": stop_continues > 0,
                                           "last_assistant_message": reply.content}) if self.options.name == "main" else None
                if stop and stop.block and stop_continues < MAX_STOP_CONTINUES:
                    stop_continues += 1
                    note = f"A hook asks you to continue: {stop.reason}"
                    self.messages.append({"role": "user", "content": note})
                    if session:
                        session.append({"type": "message", "role": "user", "content": note, "source": "hook", **self._tag()})
                    continue
                self.ctx.emit("agent/task-end", {"turns": turn + 1, "usage": self.total_usage})
                runner = self.ctx.optional("hooks")
                if runner and self.options.name == "main":
                    runner.notify({"type": "agent-turn-complete", "input-messages": [task],
                                   "last-assistant-message": reply.content, "cwd": self.options.cwd or os.getcwd()})
                return reply.content

            for call in reply.tool_calls:
                if self._stop.is_set():
                    result = ToolResult("skipped: stopped by operator", is_error=True)
                else:
                    result = self._execute_call(registry, call)
                    note = self._repeat_note(call) or ""
                    refused = self._count_refusal(call["name"], result)
                    if (self._refusals.get(call["name"], 0) >= MAX_REFUSALS or self._repeat[1] >= MAX_IDENTICAL_CALLS) \
                            and call["name"] not in self._task_hidden:
                        self._task_hidden.add(call["name"])
                        why = "it was refused repeatedly" if refused else "it was called with the same arguments too many times"
                        note = (f"[{call['name']} is no longer available for the rest of this task because {why}. "
                                "Use other tools, or tell the person what you could not do.]")
                        if session:
                            session.append({"type": "tool-withdrawn", "name": call["name"], "reason": why, **self._tag()})
                    if note:
                        result = ToolResult(f"{result.output}\n\n{note}", is_error=result.is_error)
                self.messages.append(
                    {"role": "tool", "content": result.output, "tool_call_id": call["id"]}
                )
                if session:
                    session.append(
                        {
                            "type": "tool-result",
                            "call_id": call["id"],
                            "name": call["name"],
                            "output": result.output,
                            "is_error": result.is_error,
                            **self._tag(),
                        }
                    )

        self.ctx.emit(
            "agent/task-end",
            {"turns": self.options.max_turns, "usage": self.total_usage, "stopped": True},
        )
        return "[stopped: max turns reached]"

    def _call_model(self, llm: Any, schemas: list[dict[str, Any]], session: SessionLog | None) -> AssistantTurn:
        def send() -> AssistantTurn:
            return self.ctx.invoke(
                "llm/stream",
                {"messages": self.messages, "tools": schemas},
                lambda current: llm.stream(current["messages"], current["tools"], on_delta=self.options.on_delta),
            )

        try:
            return send()
        except RuntimeError as error:
            if not is_context_overflow(error):
                raise
            try:
                if self.compact(reason="overflow"):
                    return send()
            except RuntimeError as again:
                if not is_context_overflow(again):
                    raise
            pruned = self._prune_tool_results()
            if not pruned:
                raise
            if session:
                session.append({"type": "context-pruned", "tool_results": pruned, **self._tag()})
            print(f"[xharness] context full; removed {pruned} older tool results and retried", file=sys.stderr)
            return send()

    def _prune_tool_results(self) -> int:
        """Blank all but the latest tool results. Returns how many changed.

        Deterministic, so a resumed session that overflows again prunes the
        same way; the log keeps the originals.
        """
        results = [message for message in self.messages if message.get("role") == "tool"]
        changed = 0
        for message in results[:-KEEP_RECENT_TOOL_RESULTS] if KEEP_RECENT_TOOL_RESULTS else results:
            if message.get("content") != PRUNED_OUTPUT:
                message["content"] = PRUNED_OUTPUT
                changed += 1
        return changed

    def _repeat_note(self, call: dict[str, str]) -> str | None:
        try:
            canonical = json.dumps(json.loads(call["arguments"] or "{}"), sort_keys=True, ensure_ascii=False)
        except (json.JSONDecodeError, TypeError):
            canonical = call["arguments"] or ""
        key = f"{call['name']}\0{canonical}"
        count = self._repeat[1] + 1 if self._repeat[0] == key else 1
        self._repeat = (key, count)
        if count not in REPEAT_WARNINGS:
            return None
        return (f"[note: this is call {count} in a row to {call['name']} with the same arguments, and the "
                "result will not change. Try something different, or ask the person if you are stuck.]")

    def _count_refusal(self, name: str, result: ToolResult) -> bool:
        refused = result.is_error and (result.output.startswith(REFUSED_PREFIXES) or "plan mode is on" in result.output)
        if refused:
            self._refusals[name] = self._refusals.get(name, 0) + 1
        return refused

    def _nested_call(self, registry: ToolRegistry, name: str, args: Any) -> ToolResult:
        """A tool called by a run_code program: the same path as a direct call, logged under its own type
        because the model never sees it and a resumed conversation must not replay it."""
        if self._stop.is_set():
            return ToolResult("stopped by operator", is_error=True)
        if self._refusals.get(name, 0) >= MAX_REFUSALS:
            return ToolResult(f"{name} was refused repeatedly and is not available for the rest of this task", is_error=True)
        call = {"id": "", "name": name, "arguments": json.dumps(args, ensure_ascii=False)}
        result = self._execute_call(registry, call, spill=False)
        self._count_refusal(name, result)
        session: SessionLog | None = self.ctx.optional("session")
        if session:
            session.append({"type": "nested-call", "name": name, "arguments": call["arguments"][:4000],
                            "output": result.output[:4000], "is_error": result.is_error, **self._tag()})
        return result

    def _review(self, tool: str, args: dict[str, Any], summary: str, cwd: str, delegated: list[str]) -> tuple[bool, str]:
        """(allowed, why not) for one call of this agent or of one it started."""
        if self.options.review is not None:
            return self.options.review(tool, args, summary, cwd, [*person_words(self.messages)[-1:], *delegated])
        reviewer = self.ctx.optional("reviewer")
        if reviewer is None or routine(tool, args, cwd):
            return (True, "") if reviewer is not None else (self._ask_person(summary), "")
        with self._review_lock:    # parallel children share one count, and one question at a time
            record: dict[str, Any] = {"tool": tool, "summary": summary[:300]}
            try:
                verdict = reviewer.judge(self.llm, self.messages, tool, args, summary, cwd, delegated,
                                         load_project_instructions(self.options.cwd or os.getcwd(),
                                                                   self.options.site_instructions_dir))
                self.total_usage.prompt_tokens += verdict.usage.prompt_tokens
                self.total_usage.completion_tokens += verdict.usage.completion_tokens
                record.update(relation=verdict.relation, risk=verdict.risk, reason=verdict.reason, model=verdict.model)
                outcome = verdict.outcome
            except ReviewError as error:
                record["reason"] = str(error)
                outcome = ASK
            if outcome != ALLOW:
                if self._review_refusals >= MAX_REVIEW_REFUSALS:
                    outcome = ASK
            record["outcome"] = outcome
            allowed = outcome == ALLOW
            if outcome == ASK:
                self.ctx.emit("agent/review", record)
                allowed = self._ask_person(f"{summary}\n\n自動審查請你決定：{record['reason']}")
                record["person"] = "allowed" if allowed else "refused"
            elif not allowed:
                self._review_refusals += 1
            session: SessionLog | None = self.ctx.optional("session")
            if session:
                session.append({"type": "review", **record, **self._tag()})
            if outcome != ASK:
                self.ctx.emit("agent/review", record)
        if allowed or outcome == ASK:
            return allowed, ""
        return False, record["reason"]

    def _ask_person(self, summary: str) -> bool:
        return bool(self.options.prompt and self.options.prompt(summary))

    def _tag(self) -> dict[str, str]:
        return {"agent": self.options.name} if self.options.name != "main" else {}

    def _execute_call(self, registry: ToolRegistry, call: dict[str, str], spill: bool = True) -> ToolResult:
        tool = registry.get(call["name"])
        if tool is None or call["name"] in self.options.exclude_tools:
            return ToolResult(f"unknown tool: {call['name']}", is_error=True)
        if call["name"] in self.hidden_tools(registry):
            reason = "plan mode is on: nothing may be changed until the plan is approved" if self.plan_mode else "not available now"
            return ToolResult(f"{call['name']} is {reason}", is_error=True)
        try:
            args = json.loads(call["arguments"]) if call["arguments"] else {}
            if not isinstance(args, dict):
                raise ValueError("arguments must decode to an object")
        except (json.JSONDecodeError, ValueError):
            return ToolResult("tool arguments are not valid JSON", is_error=True)

        hook_name = CLAUDE_TOOL_NAMES.get(call["name"], call["name"])
        permissions: set[str] = set()
        for tool_input in hook_tool_inputs(call["name"], args):
            pre = self._hook("PreToolUse", {"tool_name": hook_name, "tool_input": tool_input}, tool=call["name"])
            if pre and (pre.block or pre.permission == "deny"):
                return ToolResult(f"blocked by a hook: {pre.reason or 'denied'}", is_error=True)
            permissions.add((pre.permission if pre else "") or "")
        # A hook vouches for a patch only when it vouches for every file in it.
        permission = "ask" if "ask" in permissions else "allow" if permissions == {"allow"} else ""
        cwd = self.options.cwd or os.getcwd()
        refused_because: list[str] = []

        def approve(summary: str) -> bool:
            if permission == "allow":
                return True        # a hook vouched for this call
            if permission != "ask" and not tool.always_ask:
                if self.options.approval_mode == "auto":
                    return True
                if self.options.approval_mode == "review":
                    allowed, why = self._review(call["name"], args, summary, cwd, [])
                    if why:
                        refused_because.append(why)
                    return allowed
            return self._ask_person(summary)

        def confirm(summary: str) -> bool:
            if permission == "allow":
                return True        # a hook vouched for this call
            if self.options.name != "main" or self.options.prompt is None:
                return False       # a child's prompt is the parent's policy, which may say yes unasked
            return self.options.prompt(summary)

        tool_ctx = ToolContext(
            cwd=cwd,
            approve=approve,
            agent=self.options.name,
            ask=self.options.ask,
            unasked=bool(self.options.unasked and self.options.unasked()),
            confirm=confirm,
            call=lambda name, arguments: self._nested_call(registry, name, arguments),
            review=self._review if self.options.approval_mode == "review" else None,
            stopping=self._stop.is_set,
        )
        if self.options.on_tool_start:
            self.options.on_tool_start(call["name"], call["arguments"])
        try:
            folders = self.ctx.optional("folders")
            shut = folders.refuse(call["name"], args, cwd) if folders is not None else ""
            result = ToolResult(f"{call['name']}: {shut}", is_error=True) if shut else tool.execute(args, tool_ctx)
        except Exception as error:  # noqa: BLE001 - a broken tool must not kill the loop
            result = ToolResult(f"tool failed: {error}", is_error=True)
        if refused_because and result.is_error:
            result = ToolResult(f"{result.output}\nThe automatic review refused it: {refused_because[-1]}\n"
                                "Do not look for a way around this. Take a narrower step, or ask the person.", is_error=True)
        response = {"output": result.output[:20_000], "is_error": result.is_error}
        notes: list[str] = []
        for tool_input in hook_tool_inputs(call["name"], args):
            post = self._hook("PostToolUse", {"tool_name": hook_name, "tool_input": tool_input, "tool_response": response},
                              tool=call["name"])
            if post:
                notes += ([post.reason] if post.block else []) + post.context
        if notes:
            result = ToolResult(result.output + "\n\n" + "\n".join(f"[hook] {n}" for n in notes), is_error=result.is_error)
        if spill:
            result = ToolResult(spill_output(result.output, tool_ctx.cwd), is_error=result.is_error)
        if self.options.on_tool_end:
            self.options.on_tool_end(call["name"], result.output, result.is_error)
        return result
