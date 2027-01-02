"""The work area's right column and entrances: who may see what, and what never leaves."""
import base64
import http.client
import io
import json
import os
import re
import threading
import time
import wave
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from test_web_connect import site  # noqa: F401 - a fixture
from test_web_continue import app_with
from test_web_work import config, home  # noqa: F401 - home is a fixture

from xharness import forge, lang, workspace
from xharness.pairing import Pairing, PairingError, device_name
from xharness.preview import view
from xharness.web import CSRF_HEADER, INDEX_HTML, PAGE_CSP, make_handler
from xharness.webterm import Terminals

DIFF = "@@ -1,2 +1,3 @@\n import os\n-old = 1\n+new = 1\n+more = 2"
PULL = {"title": "加上設定", "body": "說明", "user": {"login": "ann"}, "state": "open", "html_url": "https://x/1", "mergeable": True,
        "mergeable_state": "clean", "head": {"ref": "feat", "sha": "abc"}, "base": {"ref": "main"}, "updated_at": "2027-01-01T00:00:00Z"}


def raw(call, who, method, path, body=None, headers=None):
    """The answer as it is, for what is not JSON."""
    link = http.client.HTTPConnection(*call.address, timeout=20)
    token = call.app.users.issue(call.app.users.profile(who)) if who else ""
    link.request(method, path, body, {"Authorization": f"Bearer {token}", CSRF_HEADER: "1", **(headers or {})})
    answer = link.getresponse()
    return answer.status, dict(answer.getheaders()), answer.read()


@pytest.fixture
def host():
    """A GitHub and two speech services in one, remembering what it was sent."""
    seen = []

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _go(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, self.path, self.headers.get("Authorization"), body))
            path = self.path.split("?")[0]
            kind, answer = "application/json", {
                "/api/v3/user": {"login": "amy-gh"}, "/api/v3/repos/a/b/pulls/1": PULL,
                "/api/v3/search/issues": {"items": [{"repository_url": "https://x/repos/a/b", "number": 1, "title": "加上設定",
                                                     "user": {"login": "ann"}, "updated_at": "2027-01-01T00:00:00Z"}]},
                "/api/v3/repos/a/b/pulls/1/files": [{"filename": "a.py", "status": "modified", "patch": DIFF}],
                "/v1/audio/transcriptions": {"text": " 你好 "}}.get(path, [] if self.command == "GET" else {})
            if path == "/v1/audio/speech":
                kind, answer = "audio/mpeg", None
            data = b"ID3sound" if answer is None else json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = _go

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.seen, server.url = seen, f"http://127.0.0.1:{server.server_address[1]}"
    yield server
    server.shutdown()
    server.server_close()


def test_nobody_gets_in_without_signing_in(site):
    for path in ("work/roots", "work/raw?path=a", "forge", "forge/list", "terminals", "terminals/x", "speech", "pair/state", "devices"):
        assert site(None, "GET", f"/api/{path}")[0] == 401, path
    for path in ("forge/sign-in", "forge/merge", "terminals/open", "speech/save", "speech/speak", "speech/listen", "pair/start",
                 "pair/decide", "devices/sign-out"):
        assert site(None, "POST", f"/api/{path}", {})[0] == 401, path


def test_files_are_the_persons_own_and_the_folders_opened_to_them(site, tmp_path):
    for who in ("root", "amy"):
        with open(os.path.join(workspace.ensure(who), "note.md"), "w", encoding="utf-8") as handle:
            handle.write(f"# {who}")
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "page.html").write_text("<script>alert(1)</script>", encoding="utf-8")
    (shared / "out").symlink_to(workspace.ensure("root"))
    assert site("root", "POST", "/api/folders", {"action": "save", "folder": {"name": "案件", "path": str(shared), "write": False, "users": ["amy"]}})[0] == 200
    assert site("amy", "GET", "/api/work/roots")[1]["roots"] == ["", "案件"]
    assert site("root", "GET", "/api/work/roots")[1]["roots"] == [""]
    name = "%E6%A1%88%E4%BB%B6"
    assert [e["name"] for e in site("amy", "GET", f"/api/work/list?root={name}")[1]["entries"]] == ["out", "page.html"]
    assert site("amy", "GET", "/api/work/view?path=note.md")[1]["text"] == "# amy"
    status, headers, data = raw(site, "amy", "GET", f"/api/work/raw?root={name}&path=page.html")
    assert status == 200 and data.startswith(b"<script>") and headers["Content-Type"] == "application/octet-stream"
    assert headers["Content-Disposition"].startswith("attachment") and "default-src 'none'" in headers["Content-Security-Policy"]
    for bad in (f"view?root={name}&path=out/note.md", "view?path=../root/note.md", "raw?path=../root/note.md", "view?path=/etc/hosts",
                "list?path=.xharness", "view?root=nobody&path=a", "page?path=note.md&n=1", "raw?path=."):
        assert site("amy", "GET", f"/api/work/{bad}")[0] == 400, bad
    assert site("root", "GET", f"/api/work/view?root={name}&path=page.html")[0] == 400


def test_a_review_is_signed_with_the_persons_own_sealed_token(site, host):
    add = {"kind": "github", "url": host.url}
    assert site("amy", "POST", "/api/forge/host-add", add)[0] == 403
    where = site("root", "POST", "/api/forge/host-add", add)[1]["id"]
    at = {"host": where, "repo": "a/b", "number": 1}
    assert site("amy", "POST", "/api/forge/sign-in", {"host": where, "token": "tok-amy"})[1] == {"login": "amy-gh"}
    with open(site.app.forge_store.path, encoding="utf-8") as handle:
        assert "tok-amy" not in handle.read()
    assert "tok-amy" not in json.dumps(site("amy", "GET", "/api/forge")[1])
    assert site("amy", "GET", "/api/forge/list?which=review")[1]["items"][0]["host"] == where
    assert site("root", "GET", "/api/forge/list?which=review")[1]["items"] == []
    assert site("root", "POST", "/api/forge/merge", {**at, "method": "merge", "head": "abc"})[0] == 400     # not signed in there
    change = site("amy", "GET", f"/api/forge/change?host={where}&repo=a/b&number=1")[1]
    assert change["can_merge"] and change["files"][0]["lines"][3] == {"k": "+", "x": "more = 2", "new": 3} or change["files"][0]["lines"][4]["new"] == 3
    comment = {"path": "a.py", "line": 2, "side": "new", "body": "為什麼改名"}
    assert site("amy", "POST", "/api/forge/review", {**at, "verdict": "comment", "head": "abc", "comments": [{**comment, "line": 99}]})[0] == 400
    assert site("amy", "POST", "/api/forge/review", {**at, "verdict": "change", "head": "abc", "comments": []})[0] == 400
    assert site("amy", "POST", "/api/forge/review", {**at, "verdict": "comment", "head": "abc", "comments": [comment]})[0] == 200
    sent = [row for row in host.seen if row[1].endswith("/pulls/1/reviews") and row[0] == "POST"]
    assert len(sent) == 1 and sent[0][2] == "Bearer tok-amy" and json.loads(sent[0][3])["comments"][0]["line"] == 2
    assert site("amy", "POST", "/api/forge/merge", {**at, "method": "merge", "head": "abc"})[0] == 200
    assert site("amy", "POST", "/api/forge/merge", {**at, "repo": "../x", "method": "merge"})[0] == 400
    brief = site("amy", "POST", "/api/forge/brief", at)[1]["path"]
    with open(os.path.join(workspace.ensure("amy"), brief), encoding="utf-8") as handle:
        assert "2 +new = 1" in handle.read()
    found = site("amy", "POST", "/api/forge/findings", {**at, "text": "- `a.py:2` 名稱不清楚\na.py:77 不在這裡"})[1]["comments"]
    assert found == [{"path": "a.py", "line": 2, "side": "new", "body": "名稱不清楚"}]
    assert {"forge-sign-in", "forge-review", "forge-merge"} <= {row["action"] for row in site.app.users.audit_tail()}


def test_a_token_is_not_sent_on_to_another_host():
    redirect = forge._SameHostOnly()
    request = forge.urllib.request.Request("https://git.example/api", headers={"Authorization": "Bearer x"})
    with pytest.raises(forge.ForgeError):
        redirect.redirect_request(request, None, 302, "", {}, "https://elsewhere.example/api")


@pytest.mark.skipif(os.name == "nt", reason="no pseudo-terminal")
def test_a_terminal_is_off_until_enabled_and_then_only_for_administrators(site):
    assert "enabled = true" in site("root", "GET", "/api/terminals")[1]["why"]
    assert site("root", "POST", "/api/terminals/open", {"rows": 24, "cols": 80})[0] == 403
    os.environ["XH_TEST_SECRET"] = "do-not-show"
    site.app.terminals = Terminals({"enabled": True, "shell": "/bin/sh"})
    try:
        assert site("amy", "POST", "/api/terminals/open", {"rows": 24, "cols": 80})[0] == 403
        assert site("root", "POST", "/api/terminals/open", {"rows": "x", "cols": 80})[0] == 400
        session = site("root", "POST", "/api/terminals/open", {"rows": 24, "cols": 80})[1]
        line = 'echo "[$XH_TEST_SECRET]" $((40+2)); pwd; exit 3\n'
        assert site("root", "POST", f"/api/terminals/{session['id']}/write", {"text": line})[0] == 200
        status, _, data = raw(site, "root", "GET", f"/api/terminals/{session['id']}?after=0")
        events = [json.loads(row[6:]) for row in data.decode().split("\n\n") if row.startswith("data: ")]
        text = b"".join(base64.b64decode(e["data"]) for e in events).decode()
        assert status == 200 and "[] 42" in text and "do-not-show" not in text and os.path.realpath(workspace.ensure("root")) in text
        assert events[-1]["code"] == 3
        assert site("amy", "POST", f"/api/terminals/{session['id']}/write", {"text": "x"})[0] == 403
        assert site("root", "POST", f"/api/terminals/{session['id']}/close", {})[0] == 200
        assert site("root", "GET", "/api/terminals")[1]["items"] == []
    finally:
        del os.environ["XH_TEST_SECRET"]
        site.app.terminals.shutdown()


@pytest.mark.skipif(os.name == "nt", reason="no pseudo-terminal")
def test_closing_ends_what_runs_in_the_terminal(tmp_path):
    terminals = Terminals({"enabled": True, "shell": "/bin/sh"})
    session = terminals.open("root", str(tmp_path))
    terminals.write(session, "sleep 300\n")
    time.sleep(0.5)
    terminals.close(session)
    for _ in range(50):
        if session.code is not None:
            break
        time.sleep(0.1)
    assert session.code is not None and session.process.poll() is not None


def test_speech_goes_only_where_an_administrator_said(site, host):
    form = {"url": f"{host.url}/v1", "model": "asr", "key": "secret-key"}
    assert site("amy", "POST", "/api/speech/save", {"part": "listen", **form})[0] == 403
    for part in ("listen", "speak"):
        assert site("root", "POST", "/api/speech/save", {"part": part, **form})[0] == 200
    assert site("root", "POST", "/api/speech/save", {"part": "listen", **form, "model": "qwen3-asr"})[0] == 400
    assert site("root", "POST", "/api/speech/save", {"part": "listen", "url": "http://203.0.113.9/v1", "model": "x"})[0] == 400
    assert site("amy", "GET", "/api/speech")[1] == {"offered": {"listen": True, "speak": True}}
    assert "secret-key" not in json.dumps(site("root", "GET", "/api/speech")[1])
    sound = io.BytesIO()
    with wave.open(sound, "wb") as writer:
        writer.setparams((1, 2, 16000, 0, "NONE", ""))
        writer.writeframes(b"\0\0" * 1600)
    status, _, answer = raw(site, "amy", "POST", "/api/speech/listen", sound.getvalue(), {"Content-Type": "audio/wav"})
    assert status == 200 and json.loads(answer) == {"text": "你好"}
    assert raw(site, "amy", "POST", "/api/speech/listen", b"not sound", {"Content-Type": "audio/wav"})[0] == 400
    status, headers, answer = raw(site, "amy", "POST", "/api/speech/speak", json.dumps({"text": "你好"}), {"Content-Type": "application/json"})
    assert status == 200 and headers["Content-Type"] == "audio/mpeg" and answer == b"ID3sound"
    assert host.seen[-1][2] == "Bearer secret-key"


def test_a_phone_gets_in_only_after_the_signed_in_screen_says_yes(site):
    started = site("amy", "POST", "/api/pair/start", {"base": "https://10.0.0.5:3080"})[1]
    assert len(started["rows"]) > 20
    assert site(None, "POST", "/api/pair/claim", {"code": "wrong"})[0] == 400
    claim = site(None, "POST", "/api/pair/claim", {"code": started["code"]})[1]["claim"]
    assert site(None, "POST", "/api/pair/claim", {"code": started["code"]})[0] == 400       # works once
    assert site(None, "POST", "/api/pair/collect", {"claim": claim})[1] == {"wait": True}
    assert site("root", "GET", "/api/pair/state")[1]["state"] == "over"
    assert site("root", "POST", "/api/pair/decide", {"allow": True})[0] == 400               # someone else's pairing
    assert site("amy", "GET", "/api/pair/state")[1]["state"] == "asking"
    assert site("amy", "POST", "/api/pair/decide", {"allow": True})[0] == 200
    token = site(None, "POST", "/api/pair/collect", {"claim": claim})[1]["token"]
    assert site.app.users.resolve(token).name == "amy"
    assert site(None, "POST", "/api/pair/collect", {"claim": claim})[0] == 400               # handed out once

    rows = site("amy", "GET", "/api/devices")[1]["devices"]
    assert sum(row["this"] for row in rows) == 1 and not any("token" in row for row in rows)
    phone = next(row["id"] for row in rows if site.app.users._digest(token).startswith(row["id"]))
    assert site("root", "POST", "/api/devices/sign-out", {"id": phone})[0] == 400            # not root's device
    assert site("amy", "POST", "/api/devices/sign-out", {"id": phone})[0] == 200
    assert site.app.users.resolve(token) is None


def test_a_refused_or_late_pairing_gives_nothing(monkeypatch):
    pairing = Pairing()
    claim = pairing.claim(pairing.start("amy"), "Safari・iPhone")
    pairing.decide("amy", False)
    with pytest.raises(PairingError):
        pairing.collect(claim)
    code = pairing.start("amy")
    pairing.pairs["amy"].until = 0
    with pytest.raises(PairingError):
        pairing.claim(code, "x")
    assert device_name("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0) Version/19.0 Mobile Safari/604.1") == "Safari・iPhone"


def test_without_accounts_or_a_token_a_phone_cannot_be_paired(home):
    app = app_with()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, None))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        link = http.client.HTTPConnection(*server.server_address, timeout=10)
        link.request("POST", "/api/pair/start", "{}", {CSRF_HEADER: "1", "Content-Type": "application/json"})
        answer = link.getresponse()
        assert answer.status == 400 and "啟用帳號" in json.loads(answer.read())["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_the_page_may_load_only_its_own_scripts(site):
    status, headers, data = raw(site, None, "GET", "/ui/xterm.js")
    assert status == 200 and headers["Content-Type"].startswith("text/javascript") and len(data) > 100_000
    assert raw(site, None, "GET", "/ui/../web.py")[0] == 404 and raw(site, None, "GET", "/ui/xterm.LICENSE.txt")[0] == 404
    assert "script-src 'self' 'unsafe-inline'" in PAGE_CSP and "http" not in PAGE_CSP


def test_an_office_file_becomes_plain_data(tmp_path):
    path = tmp_path / "a.docx"
    space = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document {space}><w:body><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>&lt;b&gt;標題</w:t></w:r></w:p>'
                         '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>一</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
    shown = view(str(path))
    assert shown["kind"] == "doc" and shown["blocks"][0]["runs"] == [{"x": "<b>標題", "b": 1}]
    assert shown["blocks"][1]["rows"][0][0]["blocks"][0]["runs"][0]["x"] == "一"
    (tmp_path / "b.docx").write_bytes(b"PK broken")
    assert view(str(tmp_path / "b.docx"))["kind"] == "none"


def test_a_slide_shape_keeps_its_outline_and_transparency(tmp_path):
    """A template built from diamonds must not turn into a wall of rectangles."""
    import zipfile

    from xharness import preview

    shape = ('<p:sp><p:spPr><a:xfrm flipH="1"><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>{}'
             '<a:solidFill><a:srgbClr val="BF181F"><a:alpha val="50000"/></a:srgbClr></a:solidFill></p:spPr></p:sp>')
    two = "".join(f'<a:moveTo><a:pt x="{x}" y="0"/></a:moveTo><a:lnTo><a:pt x="{x + 10}" y="0"/></a:lnTo><a:lnTo><a:pt x="{x}" y="10"/></a:lnTo><a:close/>'
                  for x in (0, 50))
    slide = ('<p:sld xmlns:p="p" xmlns:a="a"><p:cSld><p:spTree>' + shape.format('<a:prstGeom prst="rtTriangle"/>')
             + shape.format(f'<a:custGeom><a:pathLst><a:path w="100" h="100">{two}</a:path></a:pathLst></a:custGeom>')
             + "</p:spTree></p:cSld></p:sld>")
    with zipfile.ZipFile(tmp_path / "a.pptx", "w") as out:
        out.writestr("ppt/slides/slide1.xml", slide)
    triangle, pieces = preview.view(str(tmp_path / "a.pptx"))["slides"][0]["boxes"]
    assert triangle["fill"] == "#bf181f80" and triangle["clip"] == [[100, 0], [0, 100], [100, 100]]
    assert pieces["clip"][3] == pieces["clip"][0] and pieces["clip"][-1] == pieces["clip"][0]     # closed, and walked back


UI = Path(workspace.__file__).parent / "ui"


def classes(css):
    """The names a stylesheet lays out on its own, such as `.tab{...}`; `.pane .tab{...}` and narrow screens are not counted."""
    css = re.sub(r"/\*.*?\*/|@media[^{]*\{(?:[^{}]*\{[^{}]*\})*\s*\}", "", css, flags=re.S)
    return {name for rule in re.findall(r"(?:^|\})\s*([^{}]+)\{", css) for name in re.findall(r"(?:^|,)\s*\.([\w-]+)\s*(?=,|$)", rule)}


def test_the_two_stylesheets_do_not_lay_out_the_same_class():
    sheet = (UI / "workbench.css").read_text(encoding="utf-8")
    page = "".join(re.findall(r"<style[^>]*>(.*?)</style>", INDEX_HTML.replace(sheet.strip(), ""), re.S))
    assert len(classes(page)) > 100 and len(classes(sheet)) > 50
    assert classes(page) & classes(sheet) == set()


def test_the_pairing_code_leaves_the_address_before_anything_is_sent():
    start = INDEX_HTML[INDEX_HTML.index("async function init()"):]
    assert start.index("history.replaceState") < start.index("phoneSide(") < start.index("api('/api/meta')")


def test_gitlab_answers_in_the_same_shape_and_takes_a_review(monkeypatch):
    sent = []
    merge = {"title": "加上設定", "description": "說明", "author": {"username": "ann"}, "state": "opened", "draft": False, "web_url": "https://x/1",
             "source_branch": "feat", "target_branch": "main", "sha": "abc", "updated_at": "2027-01-01T00:00:00Z",
             "detailed_merge_status": "mergeable", "head_pipeline": {"status": "failed", "web_url": "https://x/p"},
             "diff_refs": {"base_sha": "b", "start_sha": "s", "head_sha": "abc"}}
    talk = {"id": "t1", "notes": [{"author": {"username": "bob"}, "body": "這裡？", "created_at": "2027-01-01T00:00:00Z",
                                   "position": {"new_path": "b.py", "new_line": 2, "head_sha": "abc"}}]}
    change = {"old_path": "a.py", "new_path": "b.py", "new_file": False, "deleted_file": False, "renamed_file": True, "diff": DIFF}

    def call(self, method, path, body=None):
        if method != "GET":
            return sent.append((method, path.split("/merge_requests/1")[-1], body))
        assert path.startswith("/projects/a%2Fsub%2Fb/merge_requests/1")
        return [talk] if "/discussions" in path else [change] if "/diffs" in path else merge

    monkeypatch.setattr(forge.GitLab, "call", call)
    lab = forge.GitLab({"id": "git.x", "kind": "gitlab", "url": "https://git.x"}, "t")
    detail, files = lab.detail("a/sub/b", 1), lab.files("a/sub/b", 1)
    assert "change" not in detail["verdicts"]
    assert (detail["state"], detail["can_merge"], detail["checks"][0]["state"]) == ("open", True, "bad")
    assert [(t["path"], t["line"], t["side"], t["stale"]) for t in detail["threads"]] == [("b.py", 2, "new", False)]
    assert (files[0]["was"], files[0]["status"], files[0]["added"], files[0]["removed"]) == ("a.py", "renamed", 2, 1)

    drafts = forge.clean_comments([{"path": "b.py", "line": 1, "body": "沒變的行"}, {"path": "b.py", "line": 2, "side": "old", "body": "刪掉的行"}],
                                  lambda: files)
    lab.review("a/sub/b", 1, "approve", "可以", drafts, "abc")
    spots = [body["position"] for _, path, body in sent if path == "/discussions"]
    assert [(s.get("old_line"), s.get("new_line"), s["old_path"], s["new_path"]) for s in spots] == [(1, 1, "a.py", "b.py"), (2, None, "a.py", "b.py")]
    assert sent[2:] == [("POST", "/notes", {"body": "可以"}), ("POST", "/approve", {"sha": "abc"})]
    with pytest.raises(forge.ForgeError, match="新的變更"):
        lab.review("a/sub/b", 1, "comment", "", drafts, "older")
    lab.merge("a/sub/b", 1, "squash", "abc")
    assert sent[-1] == ("PUT", "/merge", {"sha": "abc", "squash": True})


def test_the_page_names_no_private_address():
    for page in (INDEX_HTML, lang.page(INDEX_HTML, "en")):
        assert re.findall(r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b", page) == []
