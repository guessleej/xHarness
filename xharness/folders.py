"""Folders beside the working directory that a conversation may use.

An administrator opens a folder on the web page (folders.json under the harness home) or in
xharness.toml ([[folders]]), says whether it may be written to and who may use it. A person then
adds it to a conversation; until they do, the file tools stay out of it there.

The file tools keep to this exactly. Commands (bash, python_run and the like) are held by the
sandbox, which makes an opened folder writable only where it was added for writing. It does not
stop a command from reading a file the service account can read; that is up to the permissions
of the files themselves.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass
from typing import Any

from .context import Context, Plugin
from .session import SAFE_USER, harness_home
from .tools.patch import PatchError, parse_patch

STORE_FILE = "folders.json"
NAME = re.compile(r"^[\w-]{1,32}$")
MAX_FOLDERS = 50
PATH_TOOLS = ("read", "write", "edit", "glob", "grep", "chart", "document_convert", "document_recalculate", "image_search")
WRITE_TOOLS = ("write", "edit", "apply_patch", "chart")
#: Tools that write to `output`, or next to (or into) `path` without one.
OUTPUT_TOOLS = ("document_convert", "document_recalculate")
_lock = threading.RLock()


class FolderError(ValueError):
    """A problem the person can fix, in words the page can show as is."""


@dataclass(frozen=True)
class Folder:
    name: str
    path: str
    write: bool = False
    #: Who may use it; empty means everybody.
    users: tuple[str, ...] = ()
    source: str = "page"

    def allows(self, user: str | None) -> bool:
        return not self.users or user is None or user in self.users

    def usable(self) -> bool:
        """Still the directory that was opened, not a link put in its place."""
        return os.path.isdir(self.path) and os.path.realpath(self.path) == self.path

    def public(self) -> dict[str, Any]:
        return {**asdict(self), "users": list(self.users), "ok": self.usable()}


def within(root: str, path: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def clean_path(value: Any, must_exist: bool = True) -> str:
    given = os.path.expanduser(str(value or "").strip())
    if not os.path.isabs(given):
        raise FolderError("請填這台伺服器上的完整路徑，例如/srv/share/案件資料。")
    path = os.path.realpath(given)
    if must_exist and not os.path.isdir(path):
        raise FolderError("這台伺服器上找不到這個資料夾，或服務的帳號看不到它。")
    home = os.path.realpath(harness_home())
    if within(path, home) or within(home, path):
        raise FolderError("這個範圍包含xHarness自己的資料（帳號、金鑰與所有人的交談），不能開放。請選更小的資料夾。")
    return path


def name_and_people(name: Any, users: Any) -> tuple[str, tuple[str, ...]]:
    name = str(name or "").strip()
    if not NAME.match(name):
        raise FolderError("名稱用1到32個中文、英文、數字、底線或連字號，不能有空格。")
    people = tuple(dict.fromkeys(str(u).strip() for u in users or [] if str(u).strip())) if isinstance(users, (list, tuple)) else ()
    if any(not SAFE_USER.match(user) for user in people):
        raise FolderError("可以使用的人要填帳號名稱。")
    return name, people


def make(name: Any, path: Any, write: Any, users: Any, source: str = "page") -> Folder:
    name, people = name_and_people(name, users)
    # A folder in the config file may be a share that is not mounted yet; it opens once it is there.
    return Folder(name, clean_path(path, must_exist=source == "page"), bool(write), people, source)


class OpenedStore:
    """Things an administrator opens to people: kept in a file, added to by the config file."""

    file = STORE_FILE
    limit = MAX_FOLDERS
    noun = "資料夾"

    def __init__(self, configured: list[dict[str, Any]] | None = None) -> None:
        self.configured = [self.make(row, "config") for row in configured or []]

    def make(self, form: dict[str, Any], source: str) -> Any:
        return make(form.get("name"), form.get("path"), form.get("write"), form.get("users"), source)

    def restore(self, row: dict[str, Any]) -> Any:
        return Folder(str(row["name"]), str(row["path"]), bool(row.get("write")), tuple(row.get("users") or ()))

    @property
    def path(self) -> str:
        return os.path.join(harness_home(), self.file)

    def _saved(self) -> list[Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                return [self.restore(row) for row in json.load(handle)]
        except FileNotFoundError:
            return []

    def list(self, user: str | None = None) -> list[Any]:
        """What this person may use; all of it for None (the operator and the page's list)."""
        names = {item.name for item in self.configured}
        rows = self.configured + [item for item in self._saved() if item.name not in names]
        return [item for item in rows if item.allows(user)]

    def _write(self, rows: list[Any]) -> None:
        os.makedirs(harness_home(), exist_ok=True)
        tmp = f"{self.path}.tmp"
        with os.fdopen(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:
            json.dump([{k: v for k, v in asdict(item).items() if k != "source"} for item in rows], handle, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def save(self, form: dict[str, Any], replace: str = "") -> Any:
        item = self.make(form, "page")
        with _lock:
            rows = self._saved()
            taken = {i.name for i in self.configured} | {i.name for i in rows if i.name != replace}
            if item.name in taken:
                raise FolderError(f"已經有叫「{item.name}」的{self.noun}，請換一個名稱。")
            if replace and not any(i.name == replace for i in rows):
                raise FolderError(f"找不到這個{self.noun}，可能已經被移除。")
            if not replace and len(rows) >= self.limit:
                raise FolderError(f"最多開放{self.limit}個{self.noun}。")
            self._write([item if i.name == replace else i for i in rows] if replace else [*rows, item])
        return item

    def delete(self, name: str) -> None:
        with _lock:
            rows = self._saved()
            left = [item for item in rows if item.name != name]
            if len(left) == len(rows):
                raise FolderError(f"找不到這個{self.noun}；寫在xharness.toml裡的要到設定檔移除。")
            self._write(left)


class FolderStore(OpenedStore):
    pass


class Added:
    """What was added to one conversation. Read from the store on every use, so closing something
    or taking a person off its list counts at the next action."""

    def __init__(self, store: OpenedStore, user: str | None) -> None:
        self.store, self.user = store, user
        self.names: list[str] = []

    def items(self) -> list[Any]:
        return [item for item in self.store.list(self.user) if item.name in self.names and item.usable()]

    def set(self, names: Any) -> list[str]:
        wanted = [str(n) for n in names] if isinstance(names, list) else []
        known = {item.name for item in self.store.list(self.user)}
        if missing := [name for name in wanted if name not in known]:
            raise FolderError(f"沒有可以加入的{self.store.noun}「{missing[0]}」。")
        self.names = list(dict.fromkeys(wanted))
        return self.names


class ConversationFolders(Added):
    def roots(self) -> dict[str, str]:
        return {folder.name: folder.path for folder in self.items()}

    def writable(self) -> list[str]:
        return [folder.path for folder in self.items() if folder.write]

    def brief(self) -> str:
        rows = [f"- {f.name}: {f.path} ({'read and write' if f.write else 'read only'})" for f in self.items()]
        if not rows:
            return ""
        return ("## Other folders in this conversation\n\nBesides the working directory you may use these. Give their files "
                "by absolute path:\n" + "\n".join(rows))

    def refuse(self, tool: str, args: dict[str, Any], cwd: str) -> str:
        """Why a file tool may not touch the paths it was given; empty when it may."""
        if tool == "apply_patch":
            try:
                paths = [p for op in parse_patch(str(args.get("input") or "")) for p in (op.path, op.move_to) if p]
            except PatchError:
                return ""
        elif tool in PATH_TOOLS:
            paths = [str(args.get("path") or ".")]
            if tool in OUTPUT_TOOLS and args.get("output"):
                paths.append(str(args["output"]))
        else:
            return ""
        here, added = os.path.realpath(cwd), set(self.roots())
        for path in paths:
            full = os.path.realpath(os.path.join(cwd, path))
            if within(here, full):
                continue
            holding = [f for f in self.store.list() if within(f.path, full)]
            if not holding:
                continue
            folder = max(holding, key=lambda f: len(f.path))
            if folder.name not in added:
                return f"the folder {folder.name} has not been added to this conversation; ask the person to add it under the message box"
            if (tool in WRITE_TOOLS or tool in OUTPUT_TOOLS and path == paths[-1]) and not folder.write:
                return f"the folder {folder.name} is read only"
        return ""


def folders_plugin(configured: list[dict[str, Any]] | None, user: str | None) -> Plugin:
    """Before the tools that run commands: they keep the sandbox they were given."""
    def apply(ctx: Context, _config: Any) -> None:
        added = ConversationFolders(FolderStore(configured), user)
        ctx.provide("folders", added)
        sandbox = ctx.optional("sandbox")
        if sandbox is not None:
            sandbox.also_writable = added.writable

    return Plugin("folders", apply)
