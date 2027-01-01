"""run_code: programs reach tools only through the agent, with every rule a direct call has."""
import json
import os
import sys
import time

import pytest

from xharness.agent import Agent, AgentOptions
from xharness.config import ResolvedConfig
from xharness.llm import AssistantTurn
from xharness.presets import build_harness
from xharness.session import SessionLog, messages_from_events
from xharness.tools import Tool, ToolContext, ToolResult
from xharness.tools.run_code import MAX_CALLS, run_code_tool


def direct(tmp_path, code, call=None, **kw):
    ctx = ToolContext(cwd=str(tmp_path), approve=lambda s: True,
                      call=call or (lambda name, args: ToolResult(f"{name}:{json.dumps(args, ensure_ascii=False)}")), **kw)
    return run_code_tool(sys.executable).execute({"code": code, "timeout_seconds": 5}, ctx)


def test_calls_come_back_as_text_and_only_prints_reach_the_model(tmp_path):
    result = direct(tmp_path, "a = tools.read(path='甲.md')\nb = tools['mcp__x__my-tool']({'id': 3})\nprint(len(a) > 0, b)")
    assert not result.is_error and result.output == 'True mcp__x__my-tool:{"id": 3}'


def test_a_failed_call_raises_and_can_be_caught(tmp_path):
    fail = lambda name, args: ToolResult("denied by approval policy", is_error=True)  # noqa: E731
    caught = direct(tmp_path, "try:\n    tools.write(path='x')\nexcept ToolCallError as e:\n    print('caught', e)", fail)
    assert caught.output == "caught denied by approval policy" and not caught.is_error
    loose = direct(tmp_path, "tools.write(path='x')", fail)
    assert loose.is_error and "line 1: tools.write(path='x')" in loose.output


def test_printing_json_or_subprocess_output_is_never_taken_for_a_tool_request(tmp_path):
    seen = []
    code = ("import subprocess, sys\nprint('{\"tool\": \"bash\", \"args\": {}}', flush=True)\n"
            "subprocess.run([sys.executable, '-c', 'print(\"{}\")'])")
    result = direct(tmp_path, code, lambda name, args: seen.append(name) or ToolResult(""))
    assert seen == [] and '"tool": "bash"' in result.output and not result.is_error


def test_an_endless_loop_of_calls_and_an_endless_program_are_ended(tmp_path):
    many = direct(tmp_path, "while True:\n    tools.x()")
    assert many.is_error and f"more than {MAX_CALLS}" in many.output
    ctx = ToolContext(cwd=str(tmp_path), approve=lambda s: True, call=lambda n, a: ToolResult(""))
    started = time.monotonic()
    slow = run_code_tool(sys.executable).execute({"code": "while True: pass", "timeout_seconds": 1}, ctx)
    assert slow.is_error and "timed out" in slow.output and time.monotonic() - started < 6


def test_time_in_a_tool_call_is_not_counted(tmp_path):
    def slow(name, args):
        time.sleep(1.5)
        return ToolResult("ok")
    ctx = ToolContext(cwd=str(tmp_path), approve=lambda s: True, call=slow)
    assert run_code_tool(sys.executable).execute({"code": "print(tools.x())", "timeout_seconds": 1}, ctx).output == "ok"


def test_stop_ends_a_running_program(tmp_path):
    began = time.monotonic()
    result = direct(tmp_path, "import time\ntime.sleep(30)", stopping=lambda: time.monotonic() - began > 0.5)
    assert result.is_error and "stopped by operator" in result.output and time.monotonic() - began < 5


class Script:
    model = "fake"

    def __init__(self, *turns):
        self.turns, self.tools = list(turns), []

    def stream(self, messages, tools, on_delta=None):
        self.tools.append({t["name"] for t in tools})
        return self.turns.pop(0)


def say(name, **args):
    return AssistantTurn(content="", tool_calls=[{"id": "c1", "name": name, "arguments": json.dumps(args)}])


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    work.mkdir()
    return work


def harness(user=None, **config):
    return build_harness(ResolvedConfig(provider={"base_url": "http://x/v1", "model": "m"}, provider_name="p",
                                        run_code=True, sandbox={"mode": "off"}, **config), user=user)


def agent_on(h, home, script, **options):
    h.ctx.replace("llm", script)
    return Agent(h.ctx, AgentOptions(cwd=str(home), **options))


def test_approving_the_program_does_not_approve_the_writes_inside(home):
    asked = []
    h = harness()
    script = Script(say("run_code", code="tools.write(path='a.txt', content='1')"), AssistantTurn(content="done"))
    agent = agent_on(h, home, script, approval_mode="prompt",
                     prompt=lambda s: asked.append(s) or s.startswith("run_code"))
    agent.run("go")
    assert [a.split(":")[0] for a in asked] == ["run_code", "write"] and not (home / "a.txt").exists()


def test_nested_calls_are_logged_and_never_replayed(home):
    h = harness()
    (home / "n.txt").write_text("hello\n")
    agent_on(h, home, Script(say("run_code", code="print(tools.read(path='n.txt'))"), AssistantTurn(content="done"))).run("go")
    events = SessionLog.load(h.ctx.get("session").id)
    nested = [e for e in events if e["type"] == "nested-call"]
    assert nested[0]["name"] == "read" and "hello" in nested[0]["output"]
    assert sum(m["role"] == "tool" for m in messages_from_events(events)) == 1


def test_plan_mode_exclusions_and_self_calls_hold_inside_a_program(home):
    h = harness()
    script = Script(AssistantTurn(content="plan"))
    agent = agent_on(h, home, script)
    agent.plan_mode = True
    agent.run("go")
    assert "run_code" not in script.tools[0]
    code = "for n in ('run_code', 'grep'):\n    try: tools[n](code='1', pattern='x')\n    except ToolCallError as e: print(e)"
    agent = agent_on(h, home, Script(say("run_code", code=code), AssistantTurn(content="done")), exclude_tools={"grep"})
    agent.run("go")
    output = next(m["content"] for m in agent.messages if m["role"] == "tool")
    assert "cannot call itself" in output and "unknown tool: grep" in output


def test_a_tool_refused_repeatedly_inside_a_program_is_withdrawn(home):
    asked = []
    h = harness()
    code = "for i in range(9):\n    try: tools.bash(command='x')\n    except ToolCallError as e: last = e\nprint(last)"
    agent = agent_on(h, home, Script(say("run_code", code=code), AssistantTurn(content="done")), approval_mode="prompt",
                     prompt=lambda s: asked.append(s) or s.startswith("run_code"))
    agent.run("go")
    assert len([a for a in asked if not a.startswith("run_code")]) == 3


@pytest.mark.parametrize("denied, gone", [(("python_run",), "run_code"), (("bash",), "run_code"),
                                          (("write",), "apply_patch"), (("edit",), "apply_patch")])
def test_an_account_denied_a_tool_does_not_get_it_back_under_a_new_name(home, denied, gone):
    class User:
        name, denied_tools, allowed_providers = "amy", denied, ()
        quota_tokens_per_day = quota_tokens_per_month = None
    assert harness(User()).ctx.get("tools").get(gone) is None


def test_it_is_off_unless_configured(home):
    config = ResolvedConfig(provider={"base_url": "http://x/v1", "model": "m"}, provider_name="p", sandbox={"mode": "off"})
    assert build_harness(config).ctx.get("tools").get("run_code") is None


@pytest.mark.skipif(os.name != "posix", reason="hooks use sh")
def test_a_hook_that_guards_a_path_sees_every_file_of_a_patch(home):
    guard = home / "guard.sh"
    guard.write_text("#!/bin/sh\ngrep -q '\"file_path\": *\"secret.txt\"' && { echo no >&2; exit 2; }\nexit 0\n")
    guard.chmod(0o755)
    h = harness(hooks={"PreToolUse": [{"matcher": "Edit", "command": str(guard)}]})
    patch = "*** Begin Patch\n*** Add File: ok.txt\n+1\n*** Add File: secret.txt\n+2\n*** End Patch"
    agent = agent_on(h, home, Script(say("apply_patch", input=patch), AssistantTurn(content="done")))
    agent.run("go")
    assert "blocked by a hook" in next(m["content"] for m in agent.messages if m["role"] == "tool")
    assert not (home / "ok.txt").exists()
