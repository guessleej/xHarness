"""Plugins installed on this machine, and the indexes they can come from.

A plugin is a folder with a plugin.toml. It may hold skills (skills/<name>/SKILL.md), colleagues
(agents/<name>.md) and code (the file named by `entry`, which exposes a Plugin called `plugin`).
A Claude Code plugin (.claude-plugin/plugin.json) is taken as it is, for its skills and agents.

Installing unpacks and checks; nothing is used until the plugin is switched on, and switching off
keeps it. Both reach open conversations at their next request (see Loader).

Code runs inside the service with everything the service can do; there is no sandbox around it.
So the web page may install a plugin with code but not switch it on: that takes the command line
on this machine, or `[plugin_store] web_code = true` from whoever owns the configuration file.
What was switched on is pinned by a digest of its files, and changed files are not loaded.

An index is a JSON file somebody publishes ({"plugins": [{id, version, url, sha256, ...}]}).
There is none until an administrator adds one, and nothing is fetched until they open the market.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Callable

from . import channels
from .context import Context, Harness, Plugin
from .llm import hosting_of, peer_context
from .session import harness_home

STORE_FILE = "plugins.json"
MANIFEST, CLAUDE_MANIFEST = "plugin.toml", ".claude-plugin/plugin.json"
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
VERSION = re.compile(r"^\d+(\.\d+){0,3}([.+-][0-9A-Za-z.+-]{1,20})?$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
PLATFORMS = {"linux": "linux", "darwin": "macos", "win32": "windows"}
MAX_ARCHIVE_BYTES = 20_000_000
MAX_UNPACKED_BYTES = 60_000_000
MAX_FILES = 2000
MAX_INDEX_BYTES = 1_000_000
MAX_INDEX_ROWS = 500
MAX_SOURCES = 10
FETCH_SECONDS = 30
_lock = threading.RLock()
#: plugin id -> (digest, why it would not load), for the page; the last attempt in this process.
load_errors: dict[str, tuple[str, str]] = {}


class PluginError(ValueError):
    """A problem the person can fix, in words the page can show as is."""


def version_key(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", re.split(r"[+-]", text)[0]))


# ----- what a package says about itself ---------------------------------------------------


def _text(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def read_manifest(files: dict[str, bytes]) -> dict[str, Any]:
    """The checked description of an unpacked package ({path: content})."""
    try:
        if MANIFEST in files:
            raw = tomllib.loads(files[MANIFEST].decode("utf-8"))
        elif CLAUDE_MANIFEST in files:
            raw = json.loads(files[CLAUDE_MANIFEST].decode("utf-8"))
            raw = {**raw, "id": raw.get("name"), "entry": None, "version": raw.get("version") or "0.0.0"}
        else:
            raise PluginError("這個壓縮檔不是外掛：裡面沒有plugin.toml。")
    except (UnicodeDecodeError, ValueError) as error:
        if isinstance(error, PluginError):
            raise
        raise PluginError("外掛的說明檔格式不正確，讀不出來。") from None
    if not isinstance(raw, dict):
        raise PluginError("外掛的說明檔格式不正確，讀不出來。")
    plugin_id, version, entry = str(raw.get("id") or ""), str(raw.get("version") or ""), str(raw.get("entry") or "")
    if not NAME.match(plugin_id):
        raise PluginError("外掛的id只能用小寫英文、數字、- 與_，最多48字。")
    if not VERSION.match(version):
        raise PluginError("外掛要寫版本，例如1.0.0。")
    if entry and (entry not in files or not entry.endswith(".py")):
        raise PluginError(f"外掛說明檔寫的程式{entry[:60]}不在壓縮檔裡。")
    author = raw.get("author")
    platforms = raw.get("platforms") if isinstance(raw.get("platforms"), list) else []
    skills = sorted({path.split("/")[1] for path in files if re.fullmatch(r"skills/[^/]+/SKILL\.md", path)})
    agents = sorted(path[7:-3] for path in files if re.fullmatch(r"agents/[^/]+\.md", path))
    if not (entry or skills or agents):
        raise PluginError("這個外掛是空的：沒有技能、同事，也沒有程式。")
    unused = [name for name, prefix in (("掛鉤", "hooks/"), ("指令", "commands/"), ("外部工具", ".mcp.json"))
              if any(path.startswith(prefix) for path in files)]
    return {"id": plugin_id, "version": version, "entry": entry, "skills": skills, "agents": agents, "unused": unused,
            "label": _text(raw.get("label") or (raw.get("name") if MANIFEST in files else "") or plugin_id, 60),
            "description": _text(raw.get("description"), 400),
            "author": _text(author.get("name") if isinstance(author, dict) else author, 80),
            "homepage": str(raw.get("homepage") or "")[:300] if str(raw.get("homepage") or "").startswith("https://") else "",
            "min_xharness": str(raw.get("min_xharness") or "") if VERSION.match(str(raw.get("min_xharness") or "")) else "",
            "platforms": [str(p) for p in platforms if str(p) in PLATFORMS.values()]}


def unfit(manifest: dict[str, Any]) -> str:
    """Why this package cannot be used here; empty when it can."""
    from . import __version__

    here = PLATFORMS.get(sys.platform, sys.platform)
    if manifest["platforms"] and here not in manifest["platforms"]:
        return f"這個外掛只支援{'、'.join(manifest['platforms'])}，這台是{here}。"
    if manifest["min_xharness"] and version_key(manifest["min_xharness"]) > version_key(__version__):
        return f"需要xHarness {manifest['min_xharness']}以上，這台是{__version__}。"
    return ""


def unpack(data: bytes) -> dict[str, bytes]:
    """A package's files, read in memory: nothing touches the disk before every name and size is checked."""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise PluginError(f"外掛壓縮檔最大{MAX_ARCHIVE_BYTES // 1_000_000}MB。")
    files: dict[str, bytes] = {}
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [m for m in archive.infolist() if not m.is_dir()]
            if len(members) > MAX_FILES:
                raise PluginError(f"外掛最多{MAX_FILES}個檔案。")
            for member in members:
                parts = member.filename.split("/")
                if (not all(parts) or ".." in parts or "." in parts or re.search(r'[\\:\x00-\x1f]', member.filename)
                        or stat.S_ISLNK(member.external_attr >> 16)):
                    raise PluginError("壓縮檔裡有不安全的路徑或連結，不能安裝。")
                if "__MACOSX" in parts or "__pycache__" in parts or parts[-1] == ".DS_Store":
                    continue
                with archive.open(member) as handle:
                    content = handle.read(MAX_UNPACKED_BYTES - total + 1)
                total += len(content)
                if total > MAX_UNPACKED_BYTES:
                    raise PluginError("外掛解開後太大，不能安裝。")
                files[member.filename] = content
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as error:
        raise PluginError("這不是能讀的zip檔，可能下載不完整或有密碼。") from error
    tops = {path.split("/")[0] for path in files}
    if MANIFEST not in files and CLAUDE_MANIFEST not in files and len(tops) == 1:
        prefix = len(tops.pop()) + 1
        files = {path[prefix:]: content for path, content in files.items() if len(path) > prefix}
    if len({path.lower() for path in files}) != len(files):
        raise PluginError("壓縮檔裡有只差大小寫的同名檔案，不能安裝。")
    return files


def digest_of(files: dict[str, bytes]) -> str:
    total = hashlib.sha256()
    for path in sorted(files):
        total.update(f"{path}\0{len(files[path])}\0".encode())
        total.update(files[path])
    return total.hexdigest()


def read_folder(root: str) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for current, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", "node_modules")]
        for name in names:
            path = os.path.join(current, name)
            if os.path.islink(path) or name.endswith(".pyc") or name == ".DS_Store":
                continue
            with open(path, "rb") as handle:
                files[os.path.relpath(path, root).replace(os.sep, "/")] = handle.read()
            if len(files) > MAX_FILES:
                raise PluginError(f"外掛最多{MAX_FILES}個檔案。")
    return files


def pack(folder: str) -> tuple[dict[str, Any], bytes]:
    """A folder as a package, and what it says about itself. The same files always give the same bytes."""
    files = read_folder(folder)
    manifest = read_manifest(files)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.writestr(zipfile.ZipInfo(path, (1980, 1, 1, 0, 0, 0)), files[path], zipfile.ZIP_DEFLATED)
    return manifest, buffer.getvalue()


# ----- fetching ---------------------------------------------------------------------------


def check_url(value: Any) -> str:
    url = str(value or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or len(url) > 1000:
        raise PluginError("網址要以https:// 開頭。")
    if parts.username or parts.password:
        raise PluginError("網址裡不能放帳號密碼。")
    if parts.scheme == "http" and hosting_of(url) != "self-hosted":
        raise PluginError("外部的網址一定要用https://，否則內容可能被掉包。")
    return url


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        check_url(newurl)
        if req.full_url.startswith("https://") and not newurl.startswith("https://"):
            raise PluginError("對方把連線轉到沒有加密的網址，為了安全停止下載。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, limit: int, ca_pem: str = "") -> bytes:
    opener = urllib.request.build_opener(_CheckedRedirects, urllib.request.HTTPSHandler(context=peer_context(None, ca_pem or None)))
    request = urllib.request.Request(check_url(url), headers={"User-Agent": "xharness"})
    try:
        with opener.open(request, timeout=FETCH_SECONDS) as response:
            data = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        raise PluginError(f"對方回覆錯誤{error.code}，請檢查網址。") from None
    except (urllib.error.URLError, OSError) as error:
        raise PluginError(f"連不上{urllib.parse.urlsplit(url).hostname}：{getattr(error, 'reason', error)}") from None
    if len(data) > limit:
        raise PluginError("下載的檔案超過大小上限。")
    return data


def read_index(url: str, ca_pem: str = "") -> dict[str, Any]:
    try:
        raw = json.loads(fetch(url, MAX_INDEX_BYTES, ca_pem).decode("utf-8"))
        rows = raw["plugins"]
        if not isinstance(rows, list):
            raise TypeError
    except PluginError:
        raise
    except (ValueError, KeyError, TypeError):
        raise PluginError("這個網址的內容不是外掛清單。") from None
    found = []
    for row in rows[:MAX_INDEX_ROWS]:
        if not isinstance(row, dict) or not NAME.match(str(row.get("id") or "")) or not VERSION.match(str(row.get("version") or "")) \
                or not DIGEST.match(str(row.get("sha256") or "").lower()):
            continue
        try:
            where = check_url(urllib.parse.urljoin(url, str(row.get("url") or "")))
        except PluginError:
            continue
        found.append({"id": str(row["id"]), "version": str(row["version"]), "url": where, "sha256": str(row["sha256"]).lower(),
                      "label": _text(row.get("label") or row["id"], 60), "description": _text(row.get("description"), 400),
                      "author": _text(row.get("author"), 80), "code": bool(row.get("code"))})
    return {"name": _text(raw.get("name"), 60) or urllib.parse.urlsplit(url).hostname, "plugins": found, "skipped": len(rows) - len(found)}


# ----- what is installed ------------------------------------------------------------------


class PluginStore:
    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        settings = settings or {}
        self.web_code = bool(settings.get("web_code", False))
        self.settings = settings.get("settings") if isinstance(settings.get("settings"), dict) else {}

    @property
    def path(self) -> str:
        return os.path.join(harness_home(), STORE_FILE)

    @property
    def root(self) -> str:
        return os.path.join(harness_home(), "plugins")

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            data = {}
        except (OSError, json.JSONDecodeError) as error:
            raise PluginError(f"外掛設定檔{self.path}讀不出來，請檢查檔案或從備份還原。") from error
        data.setdefault("installed", {})
        data.setdefault("sources", [])
        return data

    def _save(self, data: dict[str, Any]) -> None:
        channels._write_private(self.path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))

    def _row(self, data: dict[str, Any], plugin_id: str) -> dict[str, Any]:
        if plugin_id not in data["installed"]:
            raise PluginError("找不到這個外掛，可能已經移除。")
        return data["installed"][plugin_id]

    def folder(self, row: dict[str, Any]) -> str:
        return os.path.join(self.root, row["id"], row["digest"][:16])

    def list(self) -> list[dict[str, Any]]:
        rows = []
        for row in self._load()["installed"].values():
            digest, error = load_errors.get(row["id"], ("", ""))
            rows.append({**row, "problem": unfit(row) or (error if digest == row["digest"] and row["enabled"] else ""),
                         "web_may_enable": self.web_code or not row["entry"]})
        return sorted(rows, key=lambda row: row["label"])

    def enabled(self) -> list[dict[str, Any]]:
        return [row for row in self._load()["installed"].values() if row["enabled"] and not unfit(row)]

    def install(self, data: bytes, who: str, source: str, *, trust_code: bool = False, sha256: str = "") -> dict[str, Any]:
        """Unpack a package beside the others. A newer version of one that is on stays on, unless it brings
        code and the caller may not vouch for code."""
        if sha256 and hashlib.sha256(data).hexdigest() != sha256:
            raise PluginError("下載的檔案跟清單登記的不一樣，可能被換過，沒有安裝。")
        files = unpack(data)
        manifest = read_manifest(files)
        if problem := unfit(manifest):
            raise PluginError(problem)
        row = {**manifest, "digest": digest_of(files), "source": source, "installed_at": time.time(), "installed_by": who}
        target = self.folder(row)
        with _lock:
            store = self._load()
            old = store["installed"].get(row["id"])
            row["enabled"] = bool(old and old["enabled"]) and (not row["entry"] or trust_code or self.web_code
                                                               or old["digest"] == row["digest"])
            if not os.path.isdir(target):
                self._write_files(target, files)
            store["installed"][row["id"]] = row
            self._save(store)
            if old and old["digest"] != row["digest"]:
                shutil.rmtree(self.folder(old), ignore_errors=True)
        load_errors.pop(row["id"], None)
        return row

    def _write_files(self, target: str, files: dict[str, bytes]) -> None:
        staging = f"{target}.new"
        shutil.rmtree(staging, ignore_errors=True)
        for path, content in files.items():
            full = os.path.join(staging, *path.split("/"))
            os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
            with open(full, "wb") as handle:
                handle.write(content)
        os.replace(staging, target)

    def set_enabled(self, plugin_id: str, on: bool, *, trust_code: bool = False) -> None:
        with _lock:
            data = self._load()
            row = self._row(data, plugin_id)
            if on and row["entry"] and not (trust_code or self.web_code):
                raise PluginError(f"這個外掛帶有會在伺服器上執行的程式，要在伺服器上確認：xharness plugin enable {plugin_id}")
            if on and (problem := unfit(row)):
                raise PluginError(problem)
            row["enabled"] = on
            self._save(data)
        load_errors.pop(plugin_id, None)

    def remove(self, plugin_id: str) -> None:
        with _lock:
            data = self._load()
            self._row(data, plugin_id)
            del data["installed"][plugin_id]
            self._save(data)
            shutil.rmtree(os.path.join(self.root, plugin_id), ignore_errors=True)
        load_errors.pop(plugin_id, None)

    # ----- indexes ------------------------------------------------------------------

    def sources(self) -> list[dict[str, str]]:
        return [{"url": row["url"], "name": row["name"]} for row in self._load()["sources"]]

    def add_source(self, url: Any, ca_pem: str = "") -> dict[str, Any]:
        """Remember an index, once it has answered with one."""
        url = check_url(url)
        index = read_index(url, ca_pem)
        with _lock:
            data = self._load()
            data["sources"] = [row for row in data["sources"] if row["url"] != url]
            if len(data["sources"]) >= MAX_SOURCES:
                raise PluginError(f"最多{MAX_SOURCES}個來源。")
            data["sources"].append({"url": url, "name": index["name"], "ca_pem": ca_pem})
            self._save(data)
        return index

    def remove_source(self, url: str) -> None:
        with _lock:
            data = self._load()
            data["sources"] = [row for row in data["sources"] if row["url"] != url]
            self._save(data)

    def market(self) -> dict[str, Any]:
        """Every index as it is now, each offer compared with what is installed."""
        data = self._load()
        offers, problems = [], []
        for source in data["sources"]:
            try:
                index = read_index(source["url"], source.get("ca_pem") or "")
            except PluginError as error:
                problems.append({"url": source["url"], "name": source["name"], "error": str(error)})
                continue
            for row in index["plugins"]:
                have = data["installed"].get(row["id"])
                state = "new" if have is None else "update" if version_key(row["version"]) > version_key(have["version"]) else "installed"
                offers.append({**row, "source": source["url"], "source_name": index["name"], "state": state,
                               "installed_version": have["version"] if have else ""})
        return {"offers": offers, "problems": problems}

    def install_offer(self, source: str, plugin_id: str, version: str, who: str) -> dict[str, Any]:
        """Install what an index lists now. The page names it; the address and digest come from the index."""
        known = next((row for row in self._load()["sources"] if row["url"] == source), None)
        if known is None:
            raise PluginError("這個來源已經移除，請重新整理。")
        ca_pem = known.get("ca_pem") or ""
        offer = next((row for row in read_index(source, ca_pem)["plugins"] if row["id"] == plugin_id and row["version"] == version), None)
        if offer is None:
            raise PluginError("來源的清單剛剛變了，請重新整理再選一次。")
        return self.install(fetch(offer["url"], MAX_ARCHIVE_BYTES, ca_pem), who, source, sha256=offer["sha256"])


def content_dirs(part: str) -> list[tuple[str, str]]:
    """(folder, where it comes from) of every switched-on plugin's skills or agents."""
    store = PluginStore()
    try:
        rows = store.enabled()
    except PluginError as error:
        print(f"[xharness] {error}", file=sys.stderr)
        return []
    return [(os.path.join(store.folder(row), part), f"外掛{row['label']}") for row in rows if row[part]]


# ----- running their code -----------------------------------------------------------------


def _module(folder: str, row: dict[str, Any]) -> Plugin:
    name = f"xharness_plugin_{row['id'].replace('-', '_')}_{row['digest'][:16]}"
    module = sys.modules.get(name)
    if module is None:
        if digest_of(read_folder(folder)) != row["digest"]:
            raise PluginError("檔案在安裝之後被改過，為了安全沒有載入。請重新安裝。")
        path = os.path.join(folder, *row["entry"].split("/"))
        spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[os.path.dirname(path)])
        if spec is None or spec.loader is None:
            raise PluginError("外掛的程式讀不出來。")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules[name]
            raise
    plugin = getattr(module, "plugin", None)
    if not isinstance(plugin, Plugin):
        raise PluginError("外掛的程式裡沒有名為plugin的Plugin。")
    return plugin


class Loader:
    """Keeps one harness in step with the store. The main agent calls sync() before each request, when none
    of its tools are running, so a plugin switched on or off on the page counts from the next request."""

    def __init__(self, harness: Harness, settings: dict[str, Any] | None, after: Callable[[], None]) -> None:
        self.harness, self.store, self.after = harness, PluginStore(settings), after
        self.loaded: dict[str, str] = {}
        self._seen: list[tuple[str, str]] | None = None

    def sync(self) -> bool:
        """Load what was switched on, unload what was switched off; True when anything changed."""
        try:
            rows = {row["id"]: row for row in self.store.enabled()}
        except PluginError as error:
            print(f"[xharness] {error}", file=sys.stderr)
            return False
        now = sorted((plugin_id, row["digest"]) for plugin_id, row in rows.items())
        if now == self._seen:
            return False
        self._seen = now
        for plugin_id in [p for p, digest in self.loaded.items() if p not in rows or rows[p]["digest"] != digest]:
            self.harness.unload(f"plugin:{plugin_id}")
            del self.loaded[plugin_id]
        for plugin_id, row in rows.items():
            if not row["entry"] or plugin_id in self.loaded:
                continue
            try:
                self.harness.use(f"plugin:{plugin_id}", _module(self.store.folder(row), row), config=self.store.settings.get(plugin_id))
            except Exception as error:  # noqa: BLE001 - one broken plugin must not take the conversation down
                load_errors[plugin_id] = (row["digest"], f"載入失敗：{type(error).__name__}：{str(error)[:200]}")
                print(f"[xharness] plugin {plugin_id!r} not loaded: {error}", file=sys.stderr)
            else:
                self.loaded[plugin_id] = row["digest"]
                load_errors.pop(plugin_id, None)
        self.after()
        return True


def installed_plugins(harness: Harness, settings: dict[str, Any] | None, after: Callable[[], None]) -> Plugin:
    def apply(ctx: Context, _config: Any) -> None:
        loader = Loader(harness, settings, after)
        ctx.provide("plugins", loader)

    return Plugin("installed-plugins", apply)
