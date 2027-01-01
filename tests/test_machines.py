"""Other machines over SSH. A stand-in for ssh runs the remote script here, so the scripts themselves are tested."""
import os
import sys

import pytest

from xharness import machines
from xharness.context import Harness
from xharness.folders import FolderError
from xharness.machines import Machine, MachineStore, explain, ssh_argv
from xharness.tools import ToolContext, tools_plugin

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the far side is a POSIX shell")
FAKE = f"""#!{sys.executable}
import os, sys
if os.environ.get("FAKE_SSH_DOWN"):
    print("ssh: connect to host x port 22: Connection refused", file=sys.stderr); sys.exit(255)
os.execvp("sh", ["sh", "-c", sys.argv[-1]])
"""


@pytest.fixture
def remote(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "ssh").write_text(FAKE)
    (tmp_path / "bin" / "ssh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    there = tmp_path / "it's here"
    there.mkdir()
    (there / "a.txt").write_text("one\ntwo\n三\n", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("secret")
    store = MachineStore()
    store.save({"name": "build", "host": "me@far", "dir": str(there), "run": True})
    store.save({"name": "look", "host": "far", "dir": str(there), "users": ["amy"]})
    harness = Harness()
    harness.use("tools", tools_plugin)
    harness.use("machines", machines.machines_plugin(None, "amy"))
    added = harness.ctx.get("machines")
    added.set(["build", "look"])

    def call(tool, machine="build", allow=True, **args):
        asked = []
        result = harness.ctx.get("tools").get(f"remote_{tool}").execute({"machine": machine, **args},
                                                                       ToolContext("/", lambda s: asked.append(s) or allow))
        call.asked = asked
        return result

    call.there, call.added, call.tools = there, added, harness.ctx.get("tools")
    return call


def test_reading_listing_writing_and_editing(remote):
    assert "two" in remote("read", path="a.txt", offset=2, limit=1).output and "1 more" in remote("read", path="a.txt", offset=2, limit=1).output
    assert "a.txt" in remote("read", path=".").output
    os.chmod(remote.there / "a.txt", 0o640)
    assert not remote("edit", path="a.txt", old_string="三", new_string="$(three)'\\n").is_error
    assert (remote.there / "a.txt").read_text(encoding="utf-8") == "one\ntwo\n$(three)'\\n\n"
    assert (remote.there / "a.txt").stat().st_mode & 0o777 == 0o640
    assert not remote("write", path="new file.txt", content="").is_error and (remote.there / "new file.txt").read_bytes() == b""
    assert sorted(os.listdir(remote.there)) == ["a.txt", "new file.txt"]


def test_files_outside_the_opened_directory_stay_shut(remote):
    os.symlink(remote.there.parent / "outside.txt", remote.there / "link")
    for path in ("../outside.txt", "link", "/etc/hosts", "../it's here/../outside.txt"):
        assert "outside the directory" in remote("read", path=path).output
        assert remote("write", path=path, content="x").is_error
    assert (remote.there.parent / "outside.txt").read_text() == "secret"


def test_commands_start_in_the_directory_name_the_machine_and_report_how_they_ended(remote):
    done = remote("run", command="pwd; echo oops >&2; exit 4")
    assert done.is_error and "it's here" in done.output and "oops" in done.output and "exit code 4" in done.output
    assert remote.asked == ["remote_run: [build] pwd; echo oops >&2; exit 4"]
    assert "denied" in remote("run", command="touch x", allow=False).output and not (remote.there / "x").exists()


def test_a_look_only_machine_and_one_not_added_or_closed_are_refused(remote):
    assert not remote("read", "look", path="a.txt").is_error
    assert "only be looked at" in remote("run", "look", command="id").output
    assert "no such machine" in remote("run", "other", command="id").output
    remote.added.store.save({"name": "look", "host": "far", "dir": "/", "users": ["bob"]}, replace="look")
    assert "no such machine" in remote("read", "look", path=".").output
    remote.added.set([])
    assert not any(t.offered() for t in remote.tools.list()) and remote.added.brief() == ""


def test_a_file_changed_meanwhile_and_a_cut_connection_change_nothing(remote, monkeypatch):
    path = str(remote.there / "a.txt")
    machine = remote.added.items()[0]
    stale = machines.over_ssh(machine, machines._inside(machine, path) + machines._write(1, "123 4"), data=b"x")
    short = machines.over_ssh(machine, machines._inside(machine, path) + machines._write(9, ""), data=b"x")
    assert (stale.code, short.code) == (machines.CHANGED, machines.CUT_SHORT)
    assert (remote.there / "a.txt").read_text(encoding="utf-8").startswith("one") and os.listdir(remote.there) == ["a.txt"]
    monkeypatch.setenv("FAKE_SSH_DOWN", "1")
    assert "look before doing it again" in remote("run", command="deploy").output
    assert "look before" not in remote("read", path="a.txt").output


def test_ssh_never_asks_never_trusts_a_new_key_and_forwards_nothing():
    argv = ssh_argv(Machine("x", "me@far", 2222, "/srv"), "true")
    for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "ForwardAgent=no", "ClearAllForwardings=yes", "PermitLocalCommand=no"):
        assert option in argv
    assert argv[argv.index("--") + 1] == "me@far"


@pytest.mark.parametrize("form", [{"host": "-oProxyCommand=id"}, {"host": "a b"}, {"host": "me@-x"}, {"dir": "srv"}, {"dir": "/a\nb"},
                                  {"port": 70000}, {"port": "x"}, {"name": "a b"}])
def test_an_address_that_ssh_could_read_as_an_option_is_refused(tmp_path, monkeypatch, form):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path))
    with pytest.raises(FolderError):
        MachineStore().save({"name": "x", "host": "far", "dir": "/srv", **form})


def test_ssh_failures_are_explained():
    assert "公鑰" in explain("me@far: Permission denied (publickey).") and "冒充" in explain("@ REMOTE HOST IDENTIFICATION HAS CHANGED! @")
