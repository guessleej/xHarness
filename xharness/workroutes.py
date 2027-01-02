"""The routes behind the work area's right column and its entrances: files and previews, code review,
terminals, speech, and signing a phone in.

web.py decides who is calling; everything here then works as that person. A hub forwarding an action
is not a person and gets none of it.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
from typing import Any, Callable

from . import forge, preview, qr, workspace
from .mentions import list_files
from .pairing import PairingError, device_name
from .plan_desk import Download
from .preview import PreviewError
from .speech import MAX_AUDIO, SpeechError
from .webterm import TerminalError

AREAS = {"work", "forge", "terminals", "speech", "pair", "devices"}
#: What a phone calls before it has a session.
OPEN = {("pair", "claim"), ("pair", "collect")}
#: The page's own files, by the address it asks for.
ASSETS = {"xterm.js": "text/javascript; charset=utf-8", "xterm.css": "text/css; charset=utf-8"}
MAX_BRIEF = 400_000
PROBLEMS = (forge.ForgeError, PairingError, PreviewError, SpeechError, TerminalError)


def asset(name: str) -> bytes:
    with open(os.path.join(os.path.dirname(__file__), "ui", name), "rb") as handle:
        return handle.read()


class Work:
    """One request: `web` is the HTTP handler, `who` the person's name or None without accounts."""

    def __init__(self, app: Any, web: Any, who: str | None, admin: bool) -> None:
        self.app, self.web, self.who, self.admin = app, web, who, admin

    def answer(self, handle: Callable[[], Any]) -> None:
        try:
            result = handle()
        except PROBLEMS as error:
            self.web._json(400, {"error": str(error)})
        except PermissionError as error:
            self.web._json(403, {"error": str(error) or "administrator only"})
        except (KeyError, TypeError, AttributeError) as error:
            if self.area != "forge":
                raise
            self.web._json(502, {"error": f"主機回的內容看不懂（{type(error).__name__}），請確認它的版本。"})
        else:
            if isinstance(result, Download):
                self.web._download(result)
            elif result is not None:
                self.web._json(200, result)

    def get(self, area: str, rest: list[str], query: dict[str, list[str]]) -> None:
        self.area = area
        q = {key: values[0] for key, values in query.items()}
        self.answer(lambda: getattr(self, f"get_{area}")(rest, q))

    def post(self, area: str, rest: list[str], body: dict[str, Any]) -> None:
        self.area = area
        self.answer(lambda: getattr(self, f"post_{area}")(rest[0] if rest else "", rest[1:], body))

    def audit(self, action: str, detail: str = "", ok: bool = True) -> None:
        self.app.users.audit(action, self.who or "operator", ok, detail)

    def only_admin(self) -> None:
        if not self.admin:
            raise PermissionError

    # ----- files ----------------------------------------------------------------------

    def roots(self) -> dict[str, str]:
        """"" is the person's own working directory; the others are the folders opened to them."""
        return {"": workspace.ensure(self.who) or os.getcwd(),
                **{f.name: f.path for f in self.app.folder_store.list(self.who) if f.usable()}}

    def get_work(self, rest: list[str], q: dict[str, str]) -> Any:
        what, roots = "/".join(rest), self.roots()
        if what == "roots":
            return {"roots": list(roots)}
        root = q.get("root", "")
        path = preview.locate(roots, root, q.get("path", ""))
        if what == "list":
            return preview.listing(path)
        if what == "find":
            return list_files(roots[root], q.get("q", "")[:100])
        if what == "view":
            return {**preview.view(path), "path": os.path.relpath(path, os.path.realpath(roots[root]))}
        if what == "page":
            number = q.get("n", "1")
            return Download("page.png", "image/png", preview.pdf_page(path, int(number) if number.isdigit() and len(number) < 6 else 0))
        if what == "raw":
            self._send_file(path)
            return None
        raise PreviewError("沒有這個功能。")

    def _send_file(self, path: str) -> None:
        if not os.path.isfile(path):
            raise PreviewError("這不是檔案。")
        # Always an attachment of no particular type: a page from someone's folder must not run on this site.
        with open(path, "rb") as source:
            self.web._download_head(os.path.basename(path), "application/octet-stream", os.fstat(source.fileno()).st_size)
            shutil.copyfileobj(source, self.web.wfile)

    # ----- code review ----------------------------------------------------------------

    def get_forge(self, rest: list[str], q: dict[str, str]) -> Any:
        store = self.app.forge_store
        if not rest:
            return {"hosts": store.listing(self.who), "admin": self.admin}
        if rest == ["list"]:
            return forge.listing(store, self.who, q.get("which", "review"))
        if rest == ["change"]:
            repo, number = forge.target(q)
            client, login = store.session(self.who, q.get("host", ""))
            return {**client.detail(repo, number), "files": client.files(repo, number), "me": login}
        raise forge.ForgeError("沒有這個功能。")

    def post_forge(self, action: str, rest: list[str], body: dict[str, Any]) -> Any:
        store, host = self.app.forge_store, str(body.get("host") or "")
        if action == "sign-in":
            login = store.sign_in(self.who, host, body.get("token"))
            self.audit("forge-sign-in", f"{host} {login}")
            return {"login": login}
        if action == "sign-out":
            store.sign_out(self.who, host)
            self.audit("forge-sign-out", host)
            return {"ok": True}
        if action in ("host-add", "host-remove"):
            self.only_admin()
            if action == "host-add":
                host = store.add_host(body)["id"]
            else:
                store.remove_host(host)
            self.audit(f"forge-{action}", host)
            return {"id": host}
        repo, number = forge.target(body)
        client, _ = store.session(self.who, host)
        if action == "findings":
            return {"comments": forge.findings(str(body.get("text") or "")[:200_000], client.files(repo, number))}
        if action == "brief":
            return {"path": self._keep_brief(repo, number, forge.brief(client.detail(repo, number), client.files(repo, number), repo, number))}
        text, head = str(body.get("body") or "").strip()[:forge.MAX_TEXT], str(body.get("head") or "")
        if action == "review":
            verdict = str(body.get("verdict") or "")
            if verdict not in client.verdicts:
                raise forge.ForgeError("請選擇核准、要求修改或只留言。")
            comments = forge.clean_comments(body.get("comments"), lambda: client.files(repo, number))
            if verdict != "approve" and not text and not comments:
                raise forge.ForgeError("請寫下意見，或在差異裡留言。")
            client.review(repo, number, verdict, text, comments, head)
        elif action == "reply":
            if not text:
                raise forge.ForgeError("請寫下回覆。")
            client.reply(repo, number, str(body.get("thread") or ""), text)
        elif action == "merge":
            if body.get("method") not in ("merge", "squash", "rebase"):
                raise forge.ForgeError("請選擇合併方式。")
            client.merge(repo, number, str(body["method"]), head)
        else:
            raise forge.ForgeError("沒有這個功能。")
        self.audit(f"forge-{action}", f"{host} {repo}#{number} {body.get('verdict') or body.get('method') or ''}".strip())
        return {"ok": True}

    def _keep_brief(self, repo: str, number: int, text: str) -> str:
        """The change as a file the assistant can read, kept where pasted pictures are."""
        folder = os.path.join(self.roots()[""], ".xharness")
        os.makedirs(os.path.join(folder, "review"), exist_ok=True)
        ignore = os.path.join(folder, ".gitignore")
        if not os.path.exists(ignore):
            with open(ignore, "w", encoding="utf-8") as handle:
                handle.write("*\n")
        name = f"{re.sub(r'[^A-Za-z0-9_-]+', '-', repo)}-{number}.md"
        with open(os.path.join(folder, "review", name), "w", encoding="utf-8") as handle:
            handle.write(text[:MAX_BRIEF])
        return f".xharness/review/{name}"

    # ----- terminals ------------------------------------------------------------------

    def get_terminals(self, rest: list[str], q: dict[str, str]) -> Any:
        terminals = self.app.terminals
        why = terminals.why_not(self.admin)
        if not rest:
            return {"why": why, "items": [] if why else [s.public() for s in terminals.mine(self.who)]}
        if why:
            raise PermissionError(why)
        session = terminals.get(self.who, rest[0])
        after = q.get("after", "0")
        self._watch(session, int(after) if after.isdigit() else 0)
        return None

    def _watch(self, session: Any, after: int) -> None:
        web = self.web
        web.send_response(200)
        web.send_header("Content-Type", "text/event-stream; charset=utf-8")
        web.send_header("Cache-Control", "no-store")
        web.send_header("Connection", "close")
        web.end_headers()
        session.viewers += 1
        try:
            over = False
            while not over:
                chunk, after, over = session.read(after, timeout=15)
                if chunk or over:
                    event = {"at": after, "data": base64.b64encode(chunk).decode("ascii"), **({"code": session.code} if over else {})}
                    web.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                else:
                    web.wfile.write(b": keepalive\n\n")
                web.wfile.flush()
        except OSError:
            return
        finally:
            session.viewers -= 1

    def post_terminals(self, target: str, rest: list[str], body: dict[str, Any]) -> Any:
        terminals = self.app.terminals
        why = terminals.why_not(self.admin)
        if why:
            raise PermissionError(why)
        if target == "open":
            session = terminals.open(self.who, self.roots()[""], body.get("rows"), body.get("cols"))
            self.audit("terminal-open", session.id)
            return session.public()
        session, action = terminals.get(self.who, target), "/".join(rest)
        if action == "write":
            terminals.write(session, str(body.get("text") or ""))
        elif action == "resize":
            terminals.resize(session, body.get("rows"), body.get("cols"))
        elif action == "close":
            terminals.close(session)
            self.audit("terminal-close", session.id)
        else:
            raise TerminalError("沒有這個功能。")
        return {"ok": True}

    # ----- speech ---------------------------------------------------------------------

    def get_speech(self, rest: list[str], q: dict[str, str]) -> Any:
        return {"offered": self.app.speech_store.offered(), **({"set": self.app.speech_store.public()} if self.admin else {})}

    def post_speech(self, action: str, rest: list[str], body: dict[str, Any]) -> Any:
        store = self.app.speech_store
        if action == "speak":
            audio, kind = store.speak(str(body.get("text") or ""))
            return Download("speech", kind, audio)
        self.only_admin()
        part = str(body.get("part") or "")
        if action == "save":
            store.save(part, body)
        elif action == "remove":
            store.remove(part)
        else:
            raise SpeechError("沒有這個功能。")
        self.audit(f"speech-{action}", f"{part} {str(body.get('url') or '')[:120]}".strip())
        return {"ok": True}

    def listen(self) -> None:
        self.area = "speech"
        length = int(self.web.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_AUDIO:
            self.web._json(413, {"error": "錄音太長，請分段說。"})
            return
        audio = self.web.rfile.read(length)
        self.answer(lambda: {"text": self.app.speech_store.listen(audio)})

    # ----- a phone, and every other device this person is signed in on ----------------

    def get_pair(self, rest: list[str], q: dict[str, str]) -> Any:
        return self.app.pairing.state(self.who)

    def post_pair(self, action: str, rest: list[str], body: dict[str, Any]) -> Any:
        if action == "start":
            if not self.app.users.enabled and not self.app.has_token:
                raise PairingError("這台只給本機使用，手機連不進來。要在手機上用，請先啟用帳號並開放區域網路連線。")
            code = self.app.pairing.start(self.who)
            base = str(body.get("base") or "")[:300].split("#")[0]
            if not re.match(r"https?://[^\s/]+", base):
                raise PairingError("網址要以https:// 開頭。")
            try:
                return {"code": code, "rows": qr.matrix(f"{base.rstrip('/')}/#pair={code}")}
            except ValueError as error:
                raise PairingError("這個網址太長，畫不進條碼。") from error
        if action == "decide":
            allow = body.get("allow") is True
            device = self.app.pairing.decide(self.who, allow)
            self.audit("pair", device, allow)
            return {"ok": True}
        raise PairingError("沒有這個功能。")

    def get_devices(self, rest: list[str], q: dict[str, str]) -> Any:
        return {"devices": self.app.users.devices(self.who, self.web._presented()) if self.who else []}

    def post_devices(self, action: str, rest: list[str], body: dict[str, Any]) -> Any:
        if action != "sign-out" or not self.who:
            raise PairingError("沒有這個功能。")
        if not self.app.users.revoke_device(self.who, str(body.get("id") or "")):
            raise PairingError("這台裝置已經登出了。")
        self.audit("device-sign-out")
        return {"ok": True}


def phone(app: Any, web: Any, action: str, body: dict[str, Any], access_token: str | None) -> None:
    """What the phone calls: it holds nothing yet but the code it scanned, then the claim that code gave."""
    try:
        if action == "claim":
            device = device_name(web.headers.get("User-Agent") or "")
            web._json(200, {"claim": app.pairing.claim(str(body.get("code") or ""), device)})
            return
        allowed, owner = app.pairing.collect(str(body.get("claim") or ""))
        if not allowed:
            web._json(200, {"wait": True})
        elif owner is None:
            web._json(200, {"token": access_token})
        elif (user := app.users.profile(owner)) is None:
            raise PairingError("這個帳號已經停用。")
        else:
            issued = app.users.issue(user, device_name(web.headers.get("User-Agent") or ""))
            web._json(200, {"token": issued}, cookie=web._session_cookie(issued))
    except PairingError as error:
        web._json(400, {"error": str(error)})
