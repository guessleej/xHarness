"""Handing work to Codex or Claude Code: how they are started, what they are given, what comes back."""
import json
import os
import sys
import threading

import pytest

from xharness import outside
from xharness.context import Harness
from xharness.outside import OutsideError, OutsideStore
from xharness.tools import ToolContext, tools_plugin

#: The agents get no LD_LIBRARY_PATH from us, and some Python builds do not start without it.
START = f"""#!/bin/sh
LD_LIBRARY_PATH='{os.environ.get("LD_LIBRARY_PATH", "")}' exec '{sys.executable}' "$0.py" "$@"
"""
FAKE = """
import json, os, sys, time
task = sys.stdin.read()
seen = json.dumps({"argv": sys.argv[1:], "task": task, "secret": os.environ.get("MY_API_KEY"), "cwd": os.getcwd()})
if task == "hang":
    time.sleep(60)
if task == "fail":
    print("not signed in, key sk-abcdefghijklmnop1234", file=sys.stderr); sys.exit(3)
if "exec" in sys.argv:
    open(sys.argv[sys.argv.index("--output-last-message") + 1], "w").write(seen)
else:
    print(json.dumps({"result": seen, "is_error": False}))
"""

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in programs are scripts")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MY_API_KEY", "secret")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in outside.AGENTS:
        (binaries / name).write_text(START)
        (binaries / f"{name}.py").write_text(FAKE)
        (binaries / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(binaries))
    harness = Harness()
    harness.use("tools", tools_plugin)
    harness.use("outside", outside.outside_agents_plugin())
    return harness.ctx.get("tools").get("hand_over"), tmp_path


def call(tool, cwd, agent, task, allow=True, **more):
    asked = []
    result = tool.execute({"agent": agent, "task": task}, ToolContext(str(cwd), lambda s: asked.append(s) or allow, **more))
    return result, asked


def test_off_until_switched_on_and_gone_when_uninstalled(setup, monkeypatch):
    tool, cwd = setup
    assert not tool.offered() and call(tool, cwd, "codex", "x")[0].is_error
    OutsideStore().save("codex", {"enabled": True})
    assert tool.offered() and call(tool, cwd, "claude", "x")[0].is_error
    monkeypatch.setenv("PATH", "/nowhere")
    assert not tool.offered()
    with pytest.raises(OutsideError):
        OutsideStore().save("claude", {"enabled": True})


@pytest.mark.parametrize("agent", ["codex", "claude"])
@pytest.mark.parametrize("write", [False, True])
def test_it_gets_the_task_and_the_folder_but_not_our_keys_nor_more_than_was_allowed(setup, agent, write):
    tool, cwd = setup
    OutsideStore().save(agent, {"enabled": True, "write": write, "model": "some-model"})
    task = "--dangerously-skip-permissions; $(rm -rf x)"
    result, asked = call(tool, cwd, agent, task)
    seen = json.loads(result.output)
    assert (seen["task"], seen["secret"], os.path.realpath(seen["cwd"])) == (task, None, os.path.realpath(cwd))
    assert task not in seen["argv"] and "some-model" in seen["argv"] and not any("danger" in a or "bypass" in a for a in seen["argv"])
    assert outside.AGENTS[agent][1] in asked[0]
    if agent == "codex":
        assert seen["argv"][seen["argv"].index("--sandbox") + 1] == ("workspace-write" if write else "read-only")
    else:
        assert "--restricted" in seen["argv"] and ("acceptEdits" in seen["argv"]) is write and ("Read,Grep,Glob" in seen["argv"]) is not write


def test_refusal_failure_and_stop_are_told_apart(setup):
    tool, cwd = setup
    OutsideStore().save("claude", {"enabled": True})
    assert "denied" in call(tool, cwd, "claude", "x", allow=False)[0].output
    failed = call(tool, cwd, "claude", "fail")[0]
    assert failed.is_error and "exit code 3" in failed.output and "abcdefghijklmnop" not in failed.output
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    stopped = call(tool, cwd, "claude", "hang", stopping=stop.is_set)[0]
    assert stopped.is_error and "stopped" in stopped.output


@pytest.mark.parametrize("form", [{"model": "--config x"}, {"model": "a b"}, {"minutes": 0.5}, {"minutes": 999}, {"minutes": "x"}])
def test_settings_that_could_become_options_are_refused(setup, form):
    with pytest.raises(OutsideError):
        OutsideStore().save("codex", {"enabled": True, **form})
