"""Folders opened beside the working directory: who may use them, and what stays shut."""
import json
import os
import subprocess
import sys

import pytest

from xharness import folders
from xharness.folders import ConversationFolders, FolderError, FolderStore
from xharness.mentions import expand, list_files
from xharness.sandbox import resolve_sandbox
from xharness.winlow import launcher_argv


@pytest.fixture
def places(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    found = {}
    for name in ("home", "work", "cases", "shared"):
        (tmp_path / name).mkdir()
        found[name] = os.path.realpath(tmp_path / name)
    return found


def opened(places, user=None, names=("cases", "shared")):
    store = FolderStore()
    store.save({"name": "cases", "path": places["cases"], "write": False})
    store.save({"name": "shared", "path": places["shared"], "write": True, "users": ["amy"]})
    added = ConversationFolders(store, user)
    added.set([n for n in names if n in {f.name for f in store.list(user)}])
    return added


@pytest.mark.parametrize("path", ["relative", "/", "/no/such/folder", "home", "home/sub"])
def test_a_folder_that_would_open_the_harness_itself_is_refused(places, path):
    os.makedirs(os.path.join(places["home"], "sub"))
    full = path.replace("home", places["home"], 1) if path.startswith("home") else path
    with pytest.raises(FolderError):
        FolderStore().save({"name": "x", "path": full})


def test_names_are_unique_and_one_can_be_renamed_and_removed(places):
    store = FolderStore([{"name": "fixed", "path": places["cases"]}])
    store.save({"name": "共用", "path": places["shared"]})
    for taken in ("fixed", "共用", "has space", "../x"):
        with pytest.raises(FolderError):
            store.save({"name": taken, "path": places["shared"]})
    store.save({"name": "專案", "path": places["shared"], "write": True}, replace="共用")
    assert [(f.name, f.write, f.source) for f in store.list()] == [("fixed", False, "config"), ("專案", True, "page")]
    store.delete("專案")
    with pytest.raises(FolderError):
        store.delete("fixed")


def test_a_configured_share_that_is_not_mounted_does_not_stop_the_service(places):
    store = FolderStore([{"name": "nas", "path": "/not/mounted"}])
    assert not store.list()[0].usable()


def test_only_people_on_the_list_can_add_it_and_losing_access_counts_at_once(places):
    added = opened(places, "amy")
    assert set(added.roots()) == {"cases", "shared"}
    added.store.save({"name": "shared", "path": places["shared"], "write": True, "users": ["bob"]}, replace="shared")
    assert set(added.roots()) == {"cases"} and added.writable() == []
    with pytest.raises(FolderError):
        added.set(["shared"])


def test_file_tools_respect_read_only_and_folders_not_added(places):
    added = opened(places, names=("cases",))
    inside, shared = os.path.join(places["cases"], "a.txt"), os.path.join(places["shared"], "b.txt")
    refuse = lambda tool, args: added.refuse(tool, args, places["work"])  # noqa: E731
    assert refuse("read", {"path": inside}) == ""
    assert "read only" in refuse("write", {"path": inside})
    assert "not been added" in refuse("read", {"path": shared})
    assert refuse("write", {"path": "own.txt"}) == ""
    patch = f"*** Begin Patch\n*** Add File: {inside}\n+x\n*** End Patch"
    assert "read only" in refuse("apply_patch", {"input": patch})
    os.symlink(places["shared"], os.path.join(places["work"], "link"))
    assert "not been added" in refuse("read", {"path": "link/b.txt"})


def test_a_link_put_in_place_of_an_opened_folder_shuts_it(places):
    added = opened(places)
    os.rmdir(places["cases"])
    os.symlink(places["home"], places["cases"])
    assert "cases" not in added.roots()


def test_at_mentions_reach_added_folders_and_nothing_above_them(places):
    for name, where in (("own.md", "work"), ("case.md", "cases"), ("secret.md", "home")):
        with open(os.path.join(places[where], name), "w", encoding="utf-8") as handle:
            handle.write(f"text of {name}")
    roots = {"cases": places["cases"]}
    assert {f["path"] for f in list_files(places["work"], "", folders=roots)} == {"own.md", os.path.join("cases", "case.md")}
    attached, files, _ = expand("看 @cases/case.md 和 @own.md 和 @cases/../home/secret.md", places["work"], roots)
    assert "text of case.md" in attached and "secret" not in json.dumps(files)


def test_the_windows_launcher_is_told_every_writable_folder():
    assert launcher_argv("C:/w", ["D:/x"])[-5:] == ["--cwd", "C:/w", "--also", "D:/x", "--"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sandbox")
def test_the_sandbox_lets_commands_write_only_where_the_folder_allows(places):
    sandbox = resolve_sandbox({"mode": "auto"})
    if sandbox is None:
        pytest.skip("no sandbox on this machine")
    home = os.path.expanduser("~")
    target = os.path.join(home, f".xh-folder-test-{os.getpid()}")
    os.mkdir(target)
    try:
        write = ["/bin/sh", "-c", f"echo hi > '{target}/f'"]
        assert subprocess.run(sandbox.wrap(write, places["work"]), capture_output=True).returncode != 0
        sandbox.also_writable = lambda: [target]
        assert subprocess.run(sandbox.wrap(write, places["work"]), capture_output=True).returncode == 0
    finally:
        for name in os.listdir(target):
            os.remove(os.path.join(target, name))
        os.rmdir(target)


def test_the_brief_says_what_may_be_done(places):
    text = opened(places).brief()
    assert "read only" in text and "read and write" in text and folders.ConversationFolders(FolderStore(), None).brief() == ""
