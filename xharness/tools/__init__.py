"""Tool registry and the vocabulary tools speak."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..context import Context, Plugin


@dataclass
class ToolResult:
    output: str
    is_error: bool = False


@dataclass
class ToolContext:
    cwd: str
    #: Ask the approval policy whether a side-effectful action may run.
    #: Mutating tools call this before acting; the policy is owned by the agent.
    approve: Callable[[str], bool]
    #: Name of the agent making the call, for audit trails.
    agent: str = "main"
    #: Puts a multiple-choice question to the person and returns their raw reply,
    #: or None if nobody answered. None as the channel itself means no person is
    #: attached (headless run, eval, sub-task) -- see tools/ask.py.
    ask: Callable[..., str | None] | None = None
    #: The person is there but chose not to be asked; see tools/ask.py.
    unasked: bool = False
    #: Asks the person even under approval mode "auto", for one call that cannot be
    #: undone (a browser click on "送出" or "付款"). A child agent gets a refusal:
    #: its approvals go to the parent's policy, which may approve silently.
    #: None means nobody can be asked, which is a refusal too.
    confirm: Callable[[str], bool] | None = None
    #: Runs another tool as the calling agent, through the same hooks, approval and audit
    #: as a direct call (run_code.py). None where no agent is behind the call.
    call: Callable[[str, Any], ToolResult] | None = None
    #: Decides a call of an agent this one started, when approvals are reviewed
    #: automatically: (tool, arguments, summary, cwd, tasks handed down) -> (allowed, why not).
    review: Callable[[str, dict[str, Any], str, str, list[str]], tuple[bool, str]] | None = None
    #: True once the person asked the task to stop.
    stopping: Callable[[], bool] | None = None


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    execute: Callable[[dict[str, Any], ToolContext], ToolResult]
    #: Marks tools with side effects, for documentation and policy surfaces.
    mutating: bool = False
    #: Ask the person on every call, even under approval mode "auto" (the desktop
    #: tools: the person's own screen). Only a conversation's main agent gets these.
    always_ask: bool = False
    #: Whether there is anything to use it on right now; while there is not, the model is not told of it.
    offered: Callable[[], bool] | None = None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Callable[[], None]:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool: {tool.name}")
        self._tools[tool.name] = tool
        return lambda: self._tools.pop(tool.name, None)

    def list(self) -> list[Tool]:
        return list(self._tools.values())

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def remove(self, names: list[str] | tuple[str, ...]) -> list[str]:
        """Drop tools a role may not use. Removing beats filtering at call time:
        a tool that is not in the list is never offered to the model, so it
        cannot be asked for and then refused."""
        dropped = []
        for name in names:
            if self._tools.pop(name, None) is not None:
                dropped.append(name)
        return dropped


def _apply_tools(ctx: Context, _config: Any) -> None:
    ctx.provide("tools", ToolRegistry())


tools_plugin = Plugin("tools", _apply_tools)


def register_tools(ctx: Context, tools: list[Tool]) -> None:
    """Helper for tool plugins: register tools and unwind them with the plugin."""
    registry: ToolRegistry = ctx.get("tools")
    for tool in tools:
        ctx.on_dispose(registry.register(tool))
