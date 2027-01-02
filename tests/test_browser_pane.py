"""The browser pane and image search: the person's hands on the assistant's tabs, and pictures as results."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

import pytest
from test_web_work import app_with, config, home  # noqa: F401

from xharness.tools import ToolContext
from xharness.tools.browser import (Browser, InteractiveBrowser, _make_tools, _pictures, fetch_thumb, refuse_address,
                                    thumb_address)
from xharness.turns import replay
from xharness.workroutes import Work

THUMB = "https://tse1.mm.bing.net/th?id=OIP.abc&pid=15.1"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40
ITEMS = [{"title": "台北 101", "url": "https://photo.example/a", "image": "https://photo.example/a.jpg", "thumb": THUMB},
         {"title": "junk", "url": "javascript:void(0)", "image": "", "thumb": THUMB},
         {"title": "no thumb", "url": "https://photo.example/b", "image": "file:///etc/passwd", "thumb": "http://169.254.169.254/x"}]


class Camofox(BaseHTTPRequestHandler):
    calls: list = []
    bing_works = True

    def _reply(self, data, kind="application/json"):
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        action = urlsplit(self.path).path.rsplit("/", 1)[-1]
        Camofox.calls.append((action, body))
        if action == "open":
            return self._reply({"tabId": "bing" if "bing.com" in body["url"] else f"t{len(Camofox.calls)}"})
        said = body.get("expression", "")
        if "iacf_imglnk" in said:
            return self._reply({"result": json.dumps({"name": "艾菲爾鐵塔", "items": ITEMS})})
        if "iusc" in said or "figure" in said:
            return self._reply({"result": json.dumps(ITEMS if "figure" in said or Camofox.bing_works else [])})
        if "location.href" in said:
            return self._reply({"result": json.dumps({"url": "https://a.example/now", "title": "現在這頁"})})
        return self._reply({"result": "marked"})

    def do_GET(self):  # noqa: N802
        self._reply(PNG, "image/png")

    def do_DELETE(self):  # noqa: N802
        Camofox.calls.append(("delete", unquote(urlsplit(self.path).path)))
        self._reply({})

    def log_message(self, *_):
        pass


@pytest.fixture()
def camofox():
    server = HTTPServer(("127.0.0.1", 0), Camofox)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Camofox.calls.clear()
    Camofox.bing_works = True
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def search(camofox, tmp_path, allow=True, **args):
    asked, found = [], []
    tool = next(t for t in _make_tools(Browser(camofox, settle=0), True, found.append) if t.name == "image_search")
    return tool.execute(args, ToolContext(cwd=str(tmp_path), approve=lambda s: asked.append(s) or allow)), asked, found


def test_pictures_by_words_fall_back_to_the_next_engine(camofox, tmp_path):
    Camofox.bing_works = False
    result, _, found = search(camofox, tmp_path, query="台北 101")
    assert "[DuckDuckGo]" in result.output and "junk" not in result.output and not result.is_error
    first, second = found[0]["items"]
    assert first["thumb"] == THUMB and first["site"] == "photo.example"
    assert second["thumb"] == "" and second["image"] == ""


def test_a_local_picture_is_sent_only_after_asking(camofox, tmp_path):
    (tmp_path / "a.png").write_bytes(PNG)
    (tmp_path / "secret.txt").write_text("not a picture")
    denied, asked, _ = search(camofox, tmp_path, allow=False, path="a.png")
    assert denied.is_error and "to Bing" in asked[0] and not Camofox.calls
    result, _, found = search(camofox, tmp_path, path="a.png")
    assert "艾菲爾鐵塔" in result.output and found[0]["by"] == "picture"
    assert any(base64.b64encode(PNG).decode() in body.get("expression", "") for _, body in Camofox.calls if isinstance(body, dict))
    Camofox.calls.clear()
    assert search(camofox, tmp_path, path="secret.txt")[0].is_error and not Camofox.calls
    assert search(camofox, tmp_path, path="a.png", query="x")[0].is_error


@pytest.mark.parametrize("url", ["http://127.0.0.1/th?x", "https://bing.net.evil.example/th?x", "https://tse1.mm.bing.net/other",
                                 "https://tse1.mm.bing.net@evil.example/th?x", "https://www.bing.com/ck/a?u=x", "file:///etc/passwd"])
def test_only_the_search_engines_own_thumbnails_are_fetched(url):
    assert thumb_address(url) == ""
    with pytest.raises(RuntimeError):
        fetch_thumb(url)


def test_thumbnails_behind_duckduckgo_are_unwrapped():
    wrapped = "https://external-content.duckduckgo.com/iu/?u=https%3A%2F%2Ftse1.mm.bing.net%2Fth%3Fid%3DOIP.abc%26pid%3D15.1&f=1"
    assert thumb_address(wrapped) == THUMB
    assert thumb_address("https://external-content.duckduckgo.com/iu/?u=http%3A%2F%2F10.0.0.1%2Fth%3Fx") == ""


def test_addresses_no_tab_may_open():
    service = "http://127.0.0.1:9377"
    for url in ("http://127.0.0.1:9377/tabs", "http://localhost:9377/", "http://169.254.169.254/latest", "ftp://a.example", "about:config"):
        assert refuse_address(url, service), url
    assert not refuse_address("http://127.0.0.1:3000/", service)


def test_what_the_person_does_reaches_the_tab_and_outdates_the_assistants_view(camofox):
    tabs = InteractiveBrowser(camofox, "u1")
    tab = tabs.open("http://127.0.0.1:1/")
    tabs.tabs[tab]["snapshot"] = "- button [e1]"
    tabs.hand(tab, "click", {"x": 10, "y": "20"})
    tabs.hand(tab, "type", {"text": "it's \"注音\""})
    tabs.hand(tab, "press", {"key": "Enter"})
    done = [(a, b) for a, b in Camofox.calls if a in ("click", "press")]
    assert done[0][1]["selector"] == "[data-xh-at]" and done[1][1]["key"] == "Enter" and tabs.tabs[tab]["snapshot"] == ""
    assert json.dumps("it's \"注音\"") in next(b["expression"] for a, b in Camofox.calls if "insertText" in b.get("expression", ""))
    for action, body in (("press", {"key": "F12"}), ("navigate", {})):
        with pytest.raises(RuntimeError):
            tabs.hand(tab, action, body)
    shown = tabs.look(tab)
    assert base64.b64decode(shown["image"]) == PNG and shown["title"] == "現在這頁"
    assert tabs.look(tab, shown["mark"])["image"] is None
    tabs.end()
    assert ("delete", "/sessions/u1") in Camofox.calls and not tabs.tabs


def test_pictures_come_back_with_the_conversation():
    events = [{"type": "turn-start", "turn": 1, "text": "找圖"}, {"type": "pictures", "query": "q", "by": "text", "items": ITEMS[:1], "ts": "x"},
              {"type": "message", "role": "assistant", "content": "好"}, {"type": "turn-end", "state": "done"}]
    shown = replay(events)
    assert shown[-1] == {"type": "pictures", "query": "q", "by": "text", "items": ITEMS[:1], "replay": True}


def test_the_pane_shows_the_tabs_of_ones_own_conversation(camofox):
    app = app_with(cfg=config(browser=camofox))
    conv = app.create()
    said = []
    web = SimpleNamespace(_json=lambda status, body: said.append((status, body)))
    mine = Work(app, web, None, True)
    mine.get("browse", [], {})
    assert said.pop() == (200, {"on": True, "tabs": [], "view": None})
    mine.post("browse", ["go", conv.id], {"url": "http://127.0.0.1:1/"})
    status, shown = said.pop()
    assert status == 200 and shown["view"]["image"] and len(shown["tabs"]) == 1
    mine.post("browse", ["go", conv.id], {"url": "http://169.254.169.254/latest"})
    assert said.pop()[0] == 400
    app.users = SimpleNamespace(enabled=True)
    Work(app, web, "an-administrator", True).get("browse", [conv.id], {"tab": [shown["view"]["id"]]})
    assert said.pop()[0] == 400
    app.delete_chats(None, [conv.session_id])
    assert any(call[0] == "delete" and "/sessions/" in call[1] for call in Camofox.calls)


def test_a_match_that_has_not_loaded_yet_still_has_its_thumbnail_and_source():
    link = ("https://www.bing.com/images/search?view=detailV2&thid=OIP.pkXt-uyu&mediaurl="
            "https%3a%2f%2fwww.taiwan.net.tw%2fa.jpg")
    (shown,) = _pictures([{"title": "a", "url": link, "thumb": "data:image/gif;base64,R0lGOD"}])
    assert shown["thumb"] == "https://www.bing.com/th/id/OIP.pkXt-uyu"
    assert shown["image"] == "https://www.taiwan.net.tw/a.jpg" and shown["site"] == "taiwan.net.tw"
