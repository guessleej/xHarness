"""Rules: a person's judgement on an exception, kept so a group's agents follow it next time.

A member that meets a case its instructions do not settle asks the person (ask_user). The person
may answer "do it this way from now on", and the answer becomes a rule. Every group's lead and
members are told the rules that apply to them, and say "依規則R3" when they follow one, which is
how a rule's use is counted.

Rules belong to the node, like shared colleagues: what one person decided is what the
organisation decided, and it stays when that person is away. Anyone signed in may read them and
add one; only its author or an administrator may change or delete it.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Iterable
from typing import Any

from .session import harness_home

RULES_FILE = "rules.json"
MAX_RULES = 500
MAX_TEXT_CHARS = 300
MAX_GROUPS = 20
MAX_GROUP_CHARS = 40
MAX_SOURCE_CHARS = 200
#: How many rules a prompt carries; the most used first, so the ones that matter survive the cut.
MAX_IN_PROMPT = 60
CITED_RE = re.compile(r"規則\s*(R\d{1,5})(?!\d)")


class RuleError(ValueError):
    """A rule that cannot be saved, said so the person can fix it."""


def clean_text(value: Any) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise RuleError("請寫下規則的內容")
    if len(text) > MAX_TEXT_CHARS:
        raise RuleError(f"規則請在{MAX_TEXT_CHARS}字以內")
    return text


def clean_groups(value: Any) -> list[str]:
    """The groups a rule is for; empty means every group."""
    if value in (None, ""):
        return []
    if not isinstance(value, list) or not all(isinstance(g, str) for g in value):
        raise RuleError("適用的群組格式不對")
    groups = list(dict.fromkeys(" ".join(g.split())[:MAX_GROUP_CHARS] for g in value if g.strip()))
    if len(groups) > MAX_GROUPS:
        raise RuleError(f"一條規則最多適用{MAX_GROUPS}個群組")
    return groups


def clean_source(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    keys = ("chat", "session", "about", "question", "answer")
    return {k: str(value[k])[:MAX_SOURCE_CHARS] for k in keys if value.get(k)}


def cited(text: str) -> list[str]:
    """Rule ids an answer says it followed, each once."""
    return list(dict.fromkeys(CITED_RE.findall(text or "")))


def brief(rules: list[dict[str, Any]]) -> str:
    """What a lead or a member is told about the rules that apply to it."""
    if not rules:
        return ("## 判斷例外\n\n遇到說明沒寫到、需要人決定的情況（金額對不上、資料缺漏、要不要例外處理），"
                "用 ask_user 交給使用者判斷，寫清楚是哪一件、什麼狀況、有哪些做法；不要自己猜。")
    picked = sorted(rules, key=lambda r: -int(r.get("hits") or 0))[:MAX_IN_PROMPT]
    lines = "\n".join(f"- {r['id']}：{r['text']}" for r in sorted(picked, key=lambda r: rule_number(r["id"])))
    return ("## 規則（同仁過去的判斷，照辦）\n\n"
            f"{lines}\n\n"
            "照某條規則處理時，在成果裡寫「依規則R編號」。規則沒寫到、需要人決定的情況，"
            "用 ask_user 交給使用者判斷，寫清楚是哪一件、什麼狀況、有哪些做法；不要自己猜。")


def rule_number(rule_id: str) -> int:
    return int(rule_id[1:]) if rule_id[1:].isdigit() else 0


class RuleStore:
    """The node's rules, in one JSON file written atomically."""

    _lock = threading.Lock()

    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(harness_home(), RULES_FILE)

    def load(self) -> list[dict[str, Any]]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return []
        items = data.get("rules") if isinstance(data, dict) else None
        return [r for r in items if isinstance(r, dict) and r.get("id") and r.get("text")] if isinstance(items, list) else []

    def _save(self, rules: list[dict[str, Any]]) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"rules": rules}, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def get(self, rule_id: str) -> dict[str, Any] | None:
        return next((r for r in self.load() if r["id"] == rule_id), None)

    def add(self, text: Any, author: str, groups: Any = None, source: Any = None) -> dict[str, Any]:
        text, groups, source = clean_text(text), clean_groups(groups), clean_source(source)
        with self._lock:
            rules = self.load()
            if len(rules) >= MAX_RULES:
                raise RuleError(f"規則已經有{MAX_RULES}條，先停用或刪掉用不到的")
            same = next((r for r in rules if r["text"] == text and r.get("groups", []) == groups), None)
            if same is not None:
                return same
            number = max((rule_number(r["id"]) for r in rules), default=0) + 1
            rule = {"id": f"R{number}", "text": text, "groups": groups, "active": True, "author": author,
                    "created": time.time(), "updated": time.time(), "source": source, "hits": 0, "last_used": None}
            rules.append(rule)
            self._save(rules)
            return rule

    def _editable(self, rule: dict[str, Any], editor: str, admin: bool) -> None:
        if not admin and rule.get("author") != editor:
            raise PermissionError("只有定這條規則的人或管理者可以修改")

    def update(self, rule_id: str, changes: dict[str, Any], editor: str, admin: bool) -> dict[str, Any]:
        with self._lock:
            rules = self.load()
            rule = next((r for r in rules if r["id"] == rule_id), None)
            if rule is None:
                raise KeyError(rule_id)
            self._editable(rule, editor, admin)
            if "text" in changes:
                rule["text"] = clean_text(changes["text"])
            if "groups" in changes:
                rule["groups"] = clean_groups(changes["groups"])
            if "active" in changes:
                rule["active"] = bool(changes["active"])
            rule["updated"] = time.time()
            rule["edited_by"] = editor
            self._save(rules)
            return rule

    def remove(self, rule_id: str, editor: str, admin: bool) -> bool:
        with self._lock:
            rules = self.load()
            rule = next((r for r in rules if r["id"] == rule_id), None)
            if rule is None:
                return False
            self._editable(rule, editor, admin)
            self._save([r for r in rules if r["id"] != rule_id])
            return True

    def applicable(self, group: str | None) -> list[dict[str, Any]]:
        """Active rules for a group: those for every group, and those naming it."""
        return [r for r in self.load() if r.get("active", True) and (not r.get("groups") or (group and group in r["groups"]))]

    def record_hits(self, ids: Iterable[str]) -> list[str]:
        """Count one use of each known rule; returns the ids that were counted."""
        wanted = set(ids)
        if not wanted:
            return []
        with self._lock:
            rules = self.load()
            counted = []
            for rule in rules:
                if rule["id"] in wanted:
                    rule["hits"] = int(rule.get("hits") or 0) + 1
                    rule["last_used"] = time.time()
                    counted.append(rule["id"])
            if counted:
                self._save(rules)
            return counted
