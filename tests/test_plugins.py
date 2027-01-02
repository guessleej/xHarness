"""Plugins: what may be unpacked, who may switch on code, and that a switch reaches open conversations."""
import io
import json
import os
import stat
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from xharness import plugin_cli, plugins
from xharness.config import ResolvedConfig
from xharness.plugins import PluginError, PluginStore, pack, read_index, unpack
from xharness.presets import build_harness

CODE = '''from xharness.context import Plugin
from xharness.tools import Tool, ToolResult, register_tools
from .words import WORD

def _apply(ctx, config):
    register_tools(ctx, [Tool("greet", "says hello", {"type": "object", "properties": {}}, lambda a, c: ToolResult(config.get("word", WORD)))])

plugin = Plugin("greet", _apply)
'''


def zipped(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def package(version="1.0.0", code=False, plugin_id="helper", **more):
    files = {"plugin.toml": f'id = "{plugin_id}"\nversion = "{version}"\nname = "小幫手"\n' + ('entry = "main.py"\n' if code else "")
             + "".join(f"{k} = {json.dumps(v)}\n" for k, v in more.items()),
             "skills/letter/SKILL.md": "---\nname: letter\ndescription: writes letters\n---\nBe brief."}
    if code:
        files |= {"main.py": CODE, "words.py": 'WORD = "hello"\n'}
    return zipped(files)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    plugins.load_errors.clear()
    return tmp_path


@pytest.fixture
def harness(home):
    made = build_harness(ResolvedConfig(provider={"base_url": "http://x/v1", "model": "m"}, provider_name="p",
                                        plugin_store={"settings": {"helper": {"word": "configured"}}}), no_session=True)
    yield made
    made.dispose()


def test_paths_that_would_leave_the_folder_are_refused():
    for name in ("../x", "/etc/x", "a/../../x", "a\\b", "C:/x", "a//b"):
        with pytest.raises(PluginError):
            unpack(zipped({"plugin.toml": "", name: "x"}))
    link = zipfile.ZipInfo("skills/l")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(PluginError):
        unpack(zipped({link: "/etc/passwd"}))
    with pytest.raises(PluginError):
        unpack(b"not a zip")


def test_a_package_that_unpacks_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(plugins, "MAX_UNPACKED_BYTES", 1000)
    with pytest.raises(PluginError, match="太大"):
        unpack(zipped({"plugin.toml": "x", "big": "0" * 5000}))


@pytest.mark.parametrize("files", [{"readme": "x"}, {"plugin.toml": 'id="Bad Id"\nversion="1"'}, {"plugin.toml": 'id="a"\nversion="new"'},
                                   {"plugin.toml": 'id="a"\nversion="1"'}, {"plugin.toml": 'id="a"\nversion="1"\nentry="gone.py"'},
                                   {"plugin.toml": "= ="}])
def test_a_package_that_does_not_say_what_it_is_is_refused(files):
    with pytest.raises(PluginError):
        plugins.read_manifest(unpack(zipped(files)))


def test_a_claude_code_plugin_is_taken_for_its_skills_and_says_what_is_left_out():
    found = plugins.read_manifest(unpack(zipped({"top/.claude-plugin/plugin.json": '{"name": "docs", "author": {"name": "A"}}',
                                                 "top/skills/x/SKILL.md": "x", "top/hooks/hooks.json": "{}"})))
    assert (found["id"], found["author"], found["skills"], found["unused"], found["entry"]) == ("docs", "A", ["x"], ["掛鉤"], "")


def test_one_that_does_not_fit_this_machine_is_not_installed(home):
    for more in ({"min_xharness": "99.0"}, {"platforms": ["windows" if os.name != "nt" else "linux"]}):
        with pytest.raises(PluginError):
            PluginStore().install(package(**more), "boss", "x")


def test_a_switch_reaches_an_open_conversation_and_code_needs_someone_at_the_machine(harness):
    store, tools, sync = PluginStore(), harness.ctx.get("tools"), harness.ctx.get("plugins").sync
    row = store.install(package(code=True), "boss", "x")
    assert not row["enabled"] and not sync()
    with pytest.raises(PluginError, match="xharness plugin enable"):
        store.set_enabled("helper", True)
    store.set_enabled("helper", True, trust_code=True)
    assert sync() and not sync()
    assert tools.get("greet").execute({}, None).output == "configured"
    assert "letter" in {s.name for s in harness.ctx.get("skills").discover(None)}
    store.set_enabled("helper", False)
    assert sync() and tools.get("greet") is None
    assert "letter" not in {s.name for s in harness.ctx.get("skills").discover(None)}


def test_new_code_from_the_page_waits_for_consent_but_new_words_do_not(home):
    store = PluginStore()
    store.install(package(), "boss", "x")
    store.set_enabled("helper", True)
    assert store.install(package("1.1.0"), "boss", "x")["enabled"]
    assert not store.install(package("1.2.0", code=True), "boss", "x")["enabled"]
    assert PluginStore({"web_code": True}).list()[0]["web_may_enable"]
    assert len(os.listdir(os.path.join(store.root, "helper"))) == 1


def test_files_changed_after_installing_are_not_run(harness):
    store = PluginStore()
    row = store.install(package(code=True, plugin_id="tampered"), "boss", "x")
    store.set_enabled("tampered", True, trust_code=True)
    with open(os.path.join(store.folder(row), "words.py"), "a", encoding="utf-8") as handle:
        handle.write("WORD = 'other'\n")
    harness.ctx.get("plugins").sync()
    assert harness.ctx.get("tools").get("greet") is None and "改過" in store.list()[0]["problem"]


def test_a_broken_plugin_is_named_and_leaves_the_rest_working(harness):
    store = PluginStore()
    store.install(zipped({"plugin.toml": 'id="broken"\nversion="1"\nentry="m.py"', "m.py": "1/0"}), "boss", "x")
    store.set_enabled("broken", True, trust_code=True)
    harness.ctx.get("plugins").sync()
    assert "ZeroDivisionError" in store.list()[0]["problem"] and harness.ctx.get("tools").get("read")


def test_a_tool_denied_to_a_person_stays_denied_when_a_plugin_brings_it(home):
    from xharness.identity import User

    user = User(name="amy", role="user", denied_tools=("greet",))
    made = build_harness(ResolvedConfig(provider={"base_url": "http://x/v1", "model": "m"}, provider_name="p"), no_session=True, user=user)
    PluginStore().install(package(code=True), "cli", "x")
    PluginStore().set_enabled("helper", True, trust_code=True)
    assert made.ctx.get("plugins").sync() and made.ctx.get("tools").get("greet") is None
    made.dispose()


@pytest.fixture
def shop(home):
    """A published folder behind a local web server."""
    os.makedirs("src/skills/letter")
    for path, text in (("src/plugin.toml", 'id="helper"\nversion="1.0.0"\nname="小幫手"'), ("src/skills/letter/SKILL.md", "Be brief.")):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
    assert plugin_cli.main(["pack", "src", "--into", "pub"]) == 0

    class Files(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/away":
                self.send_response(302)
                self.send_header("Location", "http://example.com/index.json")
                self.end_headers()
                return
            with open("pub" + self.path, "rb") as handle:
                data = handle.read()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_the_market_offers_installs_and_notices_a_newer_version(shop):
    store, source = PluginStore(), f"{shop}/index.json"
    store.add_source(source)
    assert [(o["id"], o["state"]) for o in store.market()["offers"]] == [("helper", "new")]
    store.install_offer(source, "helper", "1.0.0", "boss")
    assert store.market()["offers"][0]["state"] == "installed"
    with open("src/plugin.toml", "w", encoding="utf-8") as handle:
        handle.write('id="helper"\nversion="1.0.1"')
    plugin_cli.main(["pack", "src", "--into", "pub"])
    assert store.market()["offers"][0]["state"] == "update"


def test_a_swapped_download_and_a_redirect_to_an_open_address_are_refused(shop):
    store, source = PluginStore(), f"{shop}/index.json"
    store.add_source(source)
    with open("pub/helper-1.0.0.zip", "wb") as handle:
        handle.write(package("1.0.0", code=True))
    with pytest.raises(PluginError, match="換過"):
        store.install_offer(source, "helper", "1.0.0", "boss")
    with pytest.raises(PluginError, match="https"):
        read_index(f"{shop}/away")
    with pytest.raises(PluginError):
        plugins.check_url("file:///etc/passwd")


def test_packing_the_same_folder_twice_gives_the_same_bytes(shop):
    assert pack("src")[1] == pack("src")[1]


def test_the_command_line_installs_enables_and_removes(home, capsys):
    with open("h.zip", "wb") as handle:
        handle.write(package(code=True))
    assert [plugin_cli.main(a) for a in (["install", "h.zip"], ["enable", "helper"], ["list"])] == [0, 0, 0]
    assert "含程式" in capsys.readouterr().out
    assert plugin_cli.main(["remove", "helper"]) == 0 and PluginStore().list() == []
    assert plugin_cli.main(["enable", "helper"]) == 1
