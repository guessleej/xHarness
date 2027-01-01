"""Pull requests and merge requests: read, comment, review and merge on GitHub and GitLab.

An administrator says which hosts may be reached; github.com and gitlab.com are there from the
start. Each person signs in with a token of their own, sealed with AES-256-GCM before it is
stored, so what they see and do is what that account may see and do on the host.

Both kinds of host answer in the same shape here. A line of a diff is named by its number in the
new file ("new"), or in the old file ("old") for a removed line.
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from . import channels
from .llm import hosting_of, peer_context
from .modelstore import ModelError, check_ca_pem
from .redact import scrub
from .session import harness_home

STORE_FILE = "forge.json"
TIMEOUT_SECONDS = 25
MAX_ANSWER = 20 * 2**20
MAX_FILES = 300
MAX_PATCH_LINES = 1500
MAX_COMMENTS = 50
MAX_TEXT = 20_000
LISTS = ("review", "mine", "involved")
KINDS = {"github": "GitHub", "gitlab": "GitLab"}
BUILT_IN = [{"id": "github.com", "kind": "github", "url": "https://github.com"},
            {"id": "gitlab.com", "kind": "gitlab", "url": "https://gitlab.com"}]
REPO = re.compile(r"^[\w.-]+(/[\w.-]+)+$")
FINDING = re.compile(r"^\s*(?:[-*]|\d+[.)])?\s*`?([\w./@+-]+\.?[\w-]*):(\d+)`?\s*[:：\-–—]?\s*(\S.*)$")
_lock = threading.RLock()


class ForgeError(ValueError):
    """A problem in words the page can show as is."""


class _SameHostOnly(urllib.request.HTTPRedirectHandler):
    """A token must not follow a redirect to another host."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            raise ForgeError("主機把請求轉到別的網址，為了不讓權杖外流，已經停下來。請確認主機網址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Host:
    """One host as one person: every call carries that person's token."""

    def __init__(self, row: dict[str, Any], token: str) -> None:
        self.row, self.token = row, token
        url = str(row["url"]).rstrip("/")
        if row["kind"] == "gitlab":
            self.api = url + "/api/v4"
        else:
            self.api = "https://api.github.com" if url == "https://github.com" else url + "/api/v3"
        self.opener = urllib.request.build_opener(_SameHostOnly, urllib.request.HTTPSHandler(context=peer_context(ca_pem=row.get("ca"))))

    def call(self, method: str, path: str, body: Any = None) -> Any:
        request = urllib.request.Request(self.api + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                                                  "Accept": "application/json", "User-Agent": "xharness"})
        try:
            with self.opener.open(request, timeout=TIMEOUT_SECONDS) as answer:
                raw = answer.read(MAX_ANSWER + 1)
        except urllib.error.HTTPError as error:
            raise ForgeError(_why(error)) from error
        except (urllib.error.URLError, OSError) as error:
            raise ForgeError(f"連不上{self.row['id']}：{scrub(str(getattr(error, 'reason', error)))[:200]}") from error
        if len(raw) > MAX_ANSWER:
            raise ForgeError("內容太大，請到主機的網頁上看。")
        try:
            return json.loads(raw) if raw.strip() else None
        except ValueError as error:
            raise ForgeError("主機回的不是資料，請確認網址是不是這套系統。") from error

    def every(self, path: str, limit: int) -> list[Any]:
        rows: list[Any] = []
        for page in range(1, limit // 100 + 2):
            part = self.call("GET", f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            rows += part if isinstance(part, list) else []
            if len(part or []) < 100 or len(rows) >= limit:
                break
        return rows[:limit]


def _why(error: urllib.error.HTTPError) -> str:
    try:
        told = json.loads(error.read(20_000))
        detail = told.get("message") or told.get("error") or ""
        more = [e.get("message", "") if isinstance(e, dict) else str(e) for e in told.get("errors") or []] if isinstance(told, dict) else []
        detail = "；".join(str(part) for part in [detail, *more] if part)
    except (ValueError, AttributeError, OSError):
        detail = ""
    said = {401: "登入失效或權杖不正確，請重新貼上權杖。", 403: "這個權杖的權限不夠，或已經到主機的使用上限。",
            404: "找不到，或這個權杖看不到它。", 405: "主機不接受這個動作，通常是還有檢查沒過或有衝突。",
            409: "內容已經有新的變更，請重新整理後再試。", 422: "主機不接受這次送出的內容。"}.get(error.code, f"主機回應HTTP {error.code}。")
    return said + (f"（{scrub(detail)[:300]}）" if detail else "")


# ----- diffs --------------------------------------------------------------------------

def patch_lines(patch: str) -> list[dict[str, Any]]:
    """A unified diff as rows that know their own line numbers."""
    rows: list[dict[str, Any]] = []
    old = new = 0
    for line in patch.split("\n"):
        start = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", line)
        if start:
            old, new = int(start.group(1)), int(start.group(2))
            rows.append({"k": "@", "x": line})
        elif rows and line[:1] in ("+", "-", " "):
            row: dict[str, Any] = {"k": line[0], "x": line[1:]}
            if line[0] != "+":
                row["old"], old = old, old + 1
            if line[0] != "-":
                row["new"], new = new, new + 1
            rows.append(row)
    return rows


def _file(path: str, status: str, patch: str | None, was: str = "") -> dict[str, Any]:
    rows = patch_lines(patch or "")
    return {"path": path, "was": was if was != path else "", "status": status,
            "added": sum(row["k"] == "+" for row in rows), "removed": sum(row["k"] == "-" for row in rows),
            "lines": rows[:MAX_PATCH_LINES], "cut": len(rows) > MAX_PATCH_LINES or (patch is None)}


def _by_thread(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted((row for row in rows if row["notes"]), key=lambda row: row["notes"][0]["at"] or "")


def _note(who: Any, body: Any, at: Any) -> dict[str, str]:
    return {"who": str(who or ""), "body": str(body or "")[:MAX_TEXT], "at": str(at or "")}


# ----- GitHub -------------------------------------------------------------------------

class GitHub(Host):
    verdicts = ("comment", "approve", "change")

    def me(self) -> str:
        return str(self.call("GET", "/user")["login"])

    def list(self, which: str, me: str) -> list[dict[str, Any]]:
        query = {"review": "review-requested:@me", "mine": "author:@me", "involved": "involves:@me"}[which]
        found = self.call("GET", "/search/issues?" + urllib.parse.urlencode(
            {"q": f"is:pr is:open archived:false {query}", "sort": "updated", "per_page": 50}))
        return [{"repo": row["repository_url"].split("/repos/", 1)[-1], "number": row["number"], "title": row["title"],
                 "author": (row.get("user") or {}).get("login", ""), "updated": row.get("updated_at"), "draft": bool(row.get("draft"))}
                for row in found.get("items", [])]

    def detail(self, repo: str, number: int) -> dict[str, Any]:
        base = f"/repos/{repo}/pulls/{number}"
        pull = self.call("GET", base)
        sha = pull["head"]["sha"]
        checks = [{"name": c["name"], "state": _state(c.get("conclusion") or c.get("status")), "url": c.get("html_url") or ""}
                  for c in (self._try(f"/repos/{repo}/commits/{sha}/check-runs?per_page=100") or {}).get("check_runs", [])]
        checks += [{"name": s["context"], "state": _state(s["state"]), "url": s.get("target_url") or ""}
                   for s in (self._try(f"/repos/{repo}/commits/{sha}/status") or {}).get("statuses", [])]
        notes = [{"id": "", "path": "", "notes": [_note((n.get("user") or {}).get("login"), n["body"], n["created_at"])]}
                 for n in self.every(f"/repos/{repo}/issues/{number}/comments", 200)]
        said = {"APPROVED": "核准", "CHANGES_REQUESTED": "要求修改", "COMMENTED": "留言", "DISMISSED": "已撤回"}
        for review in self.every(base + "/reviews", 200):
            if review.get("body") or review["state"] in ("APPROVED", "CHANGES_REQUESTED"):
                note = _note((review.get("user") or {}).get("login"), review.get("body"), review.get("submitted_at"))
                notes.append({"id": "", "path": "", "verdict": said.get(review["state"], ""), "notes": [note]})
        threads: dict[int, dict[str, Any]] = {}
        for n in self.every(base + "/comments", 500):
            key = n.get("in_reply_to_id") or n["id"]
            line = n.get("line") or n.get("original_line")
            thread = threads.setdefault(key, {"id": str(key), "path": n["path"], "line": line, "side": "old" if n.get("side") == "LEFT" else "new",
                                              "stale": n.get("line") is None, "notes": []})
            thread["notes"].append(_note((n.get("user") or {}).get("login"), n["body"], n["created_at"]))
        state = "merged" if pull.get("merged") else "draft" if pull.get("draft") and pull["state"] == "open" else pull["state"]
        why = {"dirty": "跟目標分支有衝突，要先處理。", "blocked": "還沒符合合併條件，例如檢查沒過或還沒有人核准。",
               "behind": "落後目標分支，要先更新。", "unknown": "主機還在計算能不能合併，稍後再看。"}.get(pull.get("mergeable_state") or "", "")
        return {"title": pull["title"], "body": str(pull.get("body") or "")[:MAX_TEXT], "author": (pull.get("user") or {}).get("login", ""),
                "state": state, "url": pull["html_url"], "from": pull["head"]["ref"], "to": pull["base"]["ref"], "head": sha,
                "updated": pull.get("updated_at"), "verdicts": self.verdicts, "checks": checks, "threads": _by_thread(notes + list(threads.values())),
                "can_merge": state == "open" and pull.get("mergeable") is True and pull.get("mergeable_state") != "blocked", "why": why}

    def _try(self, path: str) -> Any:
        """Checks are a separate permission; without it the rest is still worth showing."""
        try:
            return self.call("GET", path)
        except ForgeError:
            return None

    def files(self, repo: str, number: int) -> list[dict[str, Any]]:
        return [_file(f["filename"], f["status"], f.get("patch"), f.get("previous_filename") or "")
                for f in self.every(f"/repos/{repo}/pulls/{number}/files", MAX_FILES)]

    def review(self, repo: str, number: int, verdict: str, body: str, comments: list[dict[str, Any]], head: str) -> None:
        event = {"approve": "APPROVE", "change": "REQUEST_CHANGES", "comment": "COMMENT"}[verdict]
        self.call("POST", f"/repos/{repo}/pulls/{number}/reviews", {
            "commit_id": head, "event": event, "body": body,
            "comments": [{"path": c["path"], "line": c["line"], "side": "LEFT" if c["side"] == "old" else "RIGHT", "body": c["body"]} for c in comments]})

    def reply(self, repo: str, number: int, thread: str, body: str) -> None:
        if thread:
            self.call("POST", f"/repos/{repo}/pulls/{number}/comments/{int(thread)}/replies", {"body": body})
        else:
            self.call("POST", f"/repos/{repo}/issues/{number}/comments", {"body": body})

    def merge(self, repo: str, number: int, method: str, head: str) -> None:
        self.call("PUT", f"/repos/{repo}/pulls/{number}/merge", {"merge_method": method, "sha": head})


# ----- GitLab -------------------------------------------------------------------------

class GitLab(Host):
    #: Asking for changes would arrive as a plain comment, so it is not offered.
    verdicts = ("comment", "approve")

    def me(self) -> str:
        return str(self.call("GET", "/user")["username"])

    def list(self, which: str, me: str) -> list[dict[str, Any]]:
        mine = {"review": {"reviewer_username": me}, "mine": {"author_username": me}, "involved": {"assignee_username": me}}[which]
        rows = self.call("GET", "/merge_requests?" + urllib.parse.urlencode(
            {"scope": "all", "state": "opened", "order_by": "updated_at", "per_page": 50, **mine}))
        return [{"repo": row["references"]["full"].rsplit("!", 1)[0], "number": row["iid"], "title": row["title"],
                 "author": (row.get("author") or {}).get("username", ""), "updated": row.get("updated_at"), "draft": bool(row.get("draft"))}
                for row in rows or []]

    @staticmethod
    def _base(repo: str, number: int) -> str:
        return f"/projects/{urllib.parse.quote(repo, safe='')}/merge_requests/{number}"

    def detail(self, repo: str, number: int) -> dict[str, Any]:
        base = self._base(repo, number)
        merge = self.call("GET", base)
        threads = []
        for talk in self.every(base + "/discussions", 300):
            notes = [n for n in talk["notes"] if not n.get("system")]
            at = (notes[0].get("position") or {}) if notes else {}
            side = "new" if at.get("new_line") else "old"
            threads.append({"id": talk["id"], "path": at.get(f"{side}_path") or "", "line": at.get(f"{side}_line"), "side": side,
                            "stale": bool(at) and at.get("head_sha") != merge["sha"],
                            "notes": [_note((n.get("author") or {}).get("username"), n["body"], n["created_at"]) for n in notes]})
        pipeline = merge.get("head_pipeline")
        checks = [{"name": "Pipeline", "state": _state(pipeline["status"]), "url": pipeline.get("web_url") or ""}] if pipeline else []
        state = {"opened": "draft" if merge.get("draft") else "open"}.get(merge["state"], merge["state"])
        ready = merge.get("detailed_merge_status")
        why = "" if ready == "mergeable" or state != "open" else {
            "conflict": "跟目標分支有衝突，要先處理。", "need_rebase": "落後目標分支，要先更新。", "checking": "主機還在計算能不能合併，稍後再看。",
        }.get(str(ready), "還沒符合合併條件，例如檢查沒過或還沒有人核准。")
        return {"title": merge["title"], "body": str(merge.get("description") or "")[:MAX_TEXT],
                "author": (merge.get("author") or {}).get("username", ""), "state": state, "url": merge["web_url"],
                "from": merge["source_branch"], "to": merge["target_branch"], "head": merge["sha"], "updated": merge.get("updated_at"),
                "verdicts": self.verdicts, "checks": checks, "threads": _by_thread(threads), "can_merge": state == "open" and ready == "mergeable", "why": why}

    def files(self, repo: str, number: int) -> list[dict[str, Any]]:
        found = []
        for f in self.every(self._base(repo, number) + "/diffs", MAX_FILES):
            status = "added" if f["new_file"] else "removed" if f["deleted_file"] else "renamed" if f["renamed_file"] else "modified"
            found.append(_file(f["new_path"], status, None if f.get("too_large") or f.get("collapsed") else f["diff"], f["old_path"]))
        return found

    def review(self, repo: str, number: int, verdict: str, body: str, comments: list[dict[str, Any]], head: str) -> None:
        base = self._base(repo, number)
        if comments:
            refs = self.call("GET", base)["diff_refs"]
            if refs["head_sha"] != head:
                raise ForgeError("內容已經有新的變更，請重新整理後再試。")
            was = {f["path"]: f["was"] or f["path"] for f in self.files(repo, number)}
            for c in comments:
                spot = {"position_type": "text", "base_sha": refs["base_sha"], "start_sha": refs["start_sha"], "head_sha": refs["head_sha"],
                        "new_path": c["path"], "old_path": was.get(c["path"], c["path"])}
                # GitLab wants both numbers on an unchanged line.
                spot.update({f"{side}_line": c[key] for side, key in (("new", "new"), ("old", "old")) if c.get(key)})
                self.call("POST", base + "/discussions", {"body": c["body"], "position": spot})
        if body:
            self.call("POST", base + "/notes", {"body": body})
        if verdict == "approve":
            self.call("POST", base + "/approve", {"sha": head})

    def reply(self, repo: str, number: int, thread: str, body: str) -> None:
        base = self._base(repo, number)
        self.call("POST", f"{base}/discussions/{urllib.parse.quote(thread, safe='')}/notes" if thread else base + "/notes", {"body": body})

    def merge(self, repo: str, number: int, method: str, head: str) -> None:
        self.call("PUT", self._base(repo, number) + "/merge", {"sha": head, "squash": method == "squash"})


def _state(word: Any) -> str:
    word = str(word or "").lower()
    if word in ("success", "neutral", "skipped"):
        return "ok"
    return "bad" if word in ("failure", "failed", "error", "timed_out", "cancelled", "canceled", "action_required", "startup_failure") else "wait"


# ----- who is signed in where ---------------------------------------------------------

class ForgeStore:
    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(harness_home(), STORE_FILE)

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as error:
            raise ForgeError("程式審閱的設定檔讀不出來，請管理者檢查或從備份還原。") from error
        return {"hosts": data.get("hosts", []), "accounts": data.get("accounts", {})}

    def _save(self, data: dict[str, Any]) -> None:
        channels._write_private(self.path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))

    def hosts(self) -> list[dict[str, Any]]:
        return [*BUILT_IN, *self._load()["hosts"]]

    def listing(self, user: str | None) -> list[dict[str, Any]]:
        mine = self._load()["accounts"].get(user or "", {})
        fixed = {row["id"] for row in BUILT_IN}
        return [{"id": row["id"], "kind": row["kind"], "label": KINDS[row["kind"]], "url": row["url"], "fixed": row["id"] in fixed,
                 "login": mine.get(row["id"], {}).get("login", "")} for row in self.hosts()]

    def add_host(self, form: dict[str, Any]) -> dict[str, Any]:
        kind, url = str(form.get("kind") or ""), str(form.get("url") or "").strip().rstrip("/")
        parts = urllib.parse.urlsplit(url)
        if kind not in KINDS:
            raise ForgeError("請選GitHub Enterprise或GitLab。")
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment:
            raise ForgeError("網址要以https:// 開頭，例如https://git.example.com。")
        if parts.scheme == "http" and hosting_of(url) != "self-hosted":
            raise ForgeError("外部的主機一定要用https://，否則權杖會被看到。")
        try:
            ca = check_ca_pem(form.get("ca"))
        except ModelError as error:
            raise ForgeError(str(error)) from error
        row = {"id": parts.netloc.lower(), "kind": kind, "url": url, **({"ca": ca} if ca else {})}
        with _lock:
            data = self._load()
            if any(known["id"] == row["id"] for known in [*BUILT_IN, *data["hosts"]]):
                raise ForgeError("這台主機已經在清單裡了。")
            data["hosts"].append(row)
            self._save(data)
        return row

    def remove_host(self, host: str) -> None:
        """The host goes, and everybody's token for it with it."""
        with _lock:
            data = self._load()
            left = [row for row in data["hosts"] if row["id"] != host]
            if len(left) == len(data["hosts"]):
                raise ForgeError("找不到這台主機；內建的兩台不能移除。")
            data["hosts"] = left
            for accounts in data["accounts"].values():
                accounts.pop(host, None)
            self._save(data)

    def _row(self, host: str) -> dict[str, Any]:
        row = next((row for row in self.hosts() if row["id"] == host), None)
        if row is None:
            raise ForgeError("這台主機沒有開放，請管理者先加入。")
        return row

    @staticmethod
    def _aad(user: str | None, host: str) -> bytes:
        return "\0".join(("xharness-forge", user or "", host)).encode()

    def sign_in(self, user: str | None, host: str, token: Any) -> str:
        token = str(token or "").strip()
        if not token or len(token) > 4096 or not token.isascii() or any(ch.isspace() for ch in token):
            raise ForgeError("請貼上完整的權杖。")
        if not channels.crypto_available():
            raise ForgeError("這台伺服器少裝了cryptography套件，不能安全保存權杖；請管理者安裝xharness[secure]。")
        login = self.open(self._row(host), token).me()
        sealed = channels.encrypt(token, aad=self._aad(user, host))
        with _lock:
            data = self._load()
            data["accounts"].setdefault(user or "", {})[host] = {"login": login, "token": sealed}
            self._save(data)
        return login

    def sign_out(self, user: str | None, host: str) -> None:
        with _lock:
            data = self._load()
            data["accounts"].get(user or "", {}).pop(host, None)
            self._save(data)

    @staticmethod
    def open(row: dict[str, Any], token: str) -> GitHub | GitLab:
        return (GitHub if row["kind"] == "github" else GitLab)(row, token)

    def session(self, user: str | None, host: str) -> tuple[GitHub | GitLab, str]:
        """The host as this person, and their login there."""
        row, account = self._row(host), self._load()["accounts"].get(user or "", {}).get(host)
        if not account:
            raise ForgeError("還沒有登入這台主機，請先貼上權杖。")
        try:
            token = channels.decrypt(account["token"], aad=self._aad(user, host))
        except channels.ChannelError as error:
            raise ForgeError("保存的權杖解不開，請重新貼上。") from error
        return self.open(row, token), account["login"]


def target(body: dict[str, Any]) -> tuple[str, int]:
    repo, number = str(body.get("repo") or ""), str(body.get("number") or "")
    if not REPO.match(repo) or ".." in repo.split("/") or not number.isdigit():
        raise ForgeError("沒有指定要看哪一個。")
    return repo, int(number)


def listing(store: ForgeStore, user: str | None, which: str) -> dict[str, Any]:
    """One list over every host this person is signed in to; a host that fails is named, not hidden."""
    if which not in LISTS:
        raise ForgeError("沒有這份清單。")
    rows: list[dict[str, Any]] = []
    failed = []
    for host in store.listing(user):
        if host["login"]:
            try:
                client, login = store.session(user, host["id"])
                rows += [{**row, "host": host["id"]} for row in client.list(which, login)]
            except ForgeError as error:
                failed.append({"host": host["id"], "why": str(error)})
    rows.sort(key=lambda row: str(row["updated"] or ""), reverse=True)
    return {"items": rows, "failed": failed}


def clean_comments(given: Any, files: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Draft comments that really sit on a line of this diff."""
    if not isinstance(given, list) or not given:
        return []
    if len(given) > MAX_COMMENTS:
        raise ForgeError(f"一次最多送出{MAX_COMMENTS}則行內留言。")
    known = {(f["path"], side, row[side]): row for f in files() for row in f["lines"] for side in ("new", "old") if side in row}
    clean = []
    for item in given:
        item = item if isinstance(item, dict) else {}
        side, text = "old" if item.get("side") == "old" else "new", str(item.get("body") or "").strip()[:MAX_TEXT]
        row = known.get((str(item.get("path")), side, item.get("line")))
        if row is None:
            raise ForgeError(f"{str(item.get('path'))[:120]}第{str(item.get('line'))[:9]}行不在這次的變更裡，不能留言。")
        if text:
            clean.append({"path": str(item["path"]), "line": item["line"], "side": side, "body": text, "new": row.get("new"), "old": row.get("old")})
    return clean


def findings(text: str, files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The assistant's remarks written as `path:line text`, kept only where that line is in the diff."""
    lines = {(f["path"], row["new"]) for f in files for row in f["lines"] if "new" in row}
    found = []
    for line in text.splitlines():
        match = FINDING.match(line.replace("**", ""))
        if match and (match.group(1), int(match.group(2))) in lines:
            found.append({"path": match.group(1), "line": int(match.group(2)), "side": "new", "body": match.group(3).strip()})
    return found[:MAX_COMMENTS]


def brief(detail: dict[str, Any], files: list[dict[str, Any]], repo: str, number: int) -> str:
    """The change as one text file for the assistant; its line numbers are the ones it has to quote."""
    out = [f"# {repo} #{number}: {detail['title']}", f"{detail['author']}: {detail['from']} -> {detail['to']}", "", detail["body"], ""]
    for f in files:
        out.append(f"## {f['path']} ({f['status']}, +{f['added']} -{f['removed']})")
        out += [f"{row.get('new', '') or '':>6} {row['k']}{row['x']}" for row in f["lines"]]
        if f["cut"]:
            out.append("(the rest of this file is not shown)")
        out.append("")
    return "\n".join(out)
