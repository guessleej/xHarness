"""Action plans: what a meeting decides, turned into steps people carry out.

A meeting ends with a draft plan. The program, not the model, checks it: every owner
must be on the roster, the steps must not depend on each other in a circle, a step
cannot be due before what it waits for, and every step needs a way to tell it is
done. The convener edits and issues it; owners then mark their steps done or stuck,
and a stuck plan can go back to the meeting with its progress.

Roster people are never named to a model: the moderator sees 成員1, 成員2 and their
roles, so names and contact details stay on this machine even with a cloud model.
"""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import Any, Callable

from .session import harness_home

TAIPEI = timezone(timedelta(hours=8))
UNASSIGNED = "待指派"
STATUS_NAMES = {"draft": "草稿，等召集人核准", "issued": "執行中", "closed": "已結案"}
MAX_STEPS = 40
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PLAN_ID_RE = re.compile(r"^[a-f0-9]{10}$")
MEETINGS_FILE = "meetings.json"
ALIAS_RE = re.compile(r"成員\d+")
CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}|[A-Za-z][A-Za-z0-9]{2,}")
#: Words every step shares; they say nothing about which step is meant.
COMMON = {"完成", "確認", "進行", "相關", "資料", "負責", "提供", "需要", "可以", "我們", "這個", "一個", "以及"}


def plans_dir() -> str:
    return os.path.join(harness_home(), "plans")


def today() -> date:
    return datetime.now(TAIPEI).date()


def _date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not DATE_RE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def text_list(value: Any, limit: int = 8, size: int = 300) -> list[str]:
    if isinstance(value, str):
        value = [part for part in re.split(r"[\n；;]", value)]
    if not isinstance(value, list):
        return []
    return [str(item).strip()[:size] for item in value if str(item).strip()][:limit]


# ---- shape -------------------------------------------------------------------------
def normalize_roster(items: Any) -> list[dict[str, str]]:
    roster: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items if isinstance(items, list) else []:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:40]
        if not name or name in seen or name == UNASSIGNED:
            continue
        seen.add(name)
        kind = "agent" if item.get("kind") == "agent" else "person"
        roster.append({"name": name, "role": str(item.get("role") or "").strip()[:60], "kind": kind,
                       "display": str(item.get("display") or name).strip()[:40]})
    return roster[:30]


def normalize_step(raw: dict[str, Any], index: int) -> dict[str, Any]:
    step_id = str(raw.get("id") or f"S{index + 1}").strip()[:8] or f"S{index + 1}"
    return {
        "id": step_id,
        "action": str(raw.get("action") or "").strip()[:300],
        "owner": str(raw.get("owner") or UNASSIGNED).strip()[:40] or UNASSIGNED,
        "after": [str(x).strip()[:8] for x in (raw.get("after") or []) if str(x).strip()][:10],
        "due": str(raw.get("due") or "").strip()[:10],
        "done_when": text_list(raw.get("done_when")),
        "needs": str(raw.get("needs") or "").strip()[:300],
        "proposed_by": str(raw.get("proposed_by") or "").strip()[:40],
        "round": int(raw.get("round") or 0) if str(raw.get("round") or "0").isdigit() else 0,
        "one_sided": bool(raw.get("one_sided")),
        "agent": bool(raw.get("agent")),
        "state": raw.get("state") if raw.get("state") in ("todo", "done", "stuck") else "todo",
        "result": str(raw.get("result") or "")[:4000],
        "checked": [bool(x) for x in (raw.get("checked") or [])][:8],
        "files": [f for f in (raw.get("files") or []) if isinstance(f, dict)][:10],
        "stuck_reason": str(raw.get("stuck_reason") or "")[:600],
        "done_at": str(raw.get("done_at") or ""),
        "done_by": str(raw.get("done_by") or ""),
        "task": raw.get("task") if isinstance(raw.get("task"), dict) else None,
        "sent": [str(x) for x in (raw.get("sent") or [])][:10],
    }


def normalize_steps(items: Any) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    used: set[str] = set()
    for index, raw in enumerate(items if isinstance(items, list) else []):
        if not isinstance(raw, dict):
            continue
        step = normalize_step(raw, index)
        while step["id"] in used:
            step["id"] = f"S{len(used) + 1}"
        used.add(step["id"])
        steps.append(step)
    return steps[:MAX_STEPS]


# ---- what the program checks ---------------------------------------------------------
def check(plan: dict[str, Any]) -> list[dict[str, str]]:
    """Problems that stop a plan from being issued. Each names the step and says what is wrong."""
    problems: list[dict[str, str]] = []
    steps = plan.get("steps") or []
    names = {p["name"] for p in plan.get("roster") or []}
    ids = {s["id"] for s in steps}
    by_id = {s["id"]: s for s in steps}
    number = {s["id"]: i + 1 for i, s in enumerate(steps)}
    window = plan.get("deadline") or {}
    start, end = _date(window.get("from")), _date(window.get("to"))

    def add(step: dict[str, Any], kind: str, text: str) -> None:
        problems.append({"step": step["id"], "kind": kind, "text": f"第{number[step['id']]}步：{text}"})

    if not steps:
        problems.append({"step": "", "kind": "empty", "text": "計畫裡沒有任何步驟。"})
    for step in steps:
        if not step["action"]:
            add(step, "action", "沒有寫要做什麼。")
        if step["owner"] == UNASSIGNED and step["state"] != "done":
            add(step, "unassigned", "還沒有負責人。" if names else "還沒有負責人；先到「修改計畫資訊」加上執行的人。")
        elif step["owner"] != UNASSIGNED and step["owner"] not in names:
            add(step, "owner", f"負責人「{step['owner']}」不在人員名單裡。")
        if not step["done_when"]:
            add(step, "done_when", "沒有寫完成標準（做到什麼程度算完成）。")
        for before in step["after"]:
            if before not in ids:
                add(step, "after", f"前置步驟「{before}」不存在。")
            elif before == step["id"]:
                add(step, "after", "把自己列成前置步驟。")
        due = _date(step["due"])
        if due is not None and plan.get("status", "draft") == "draft" and step["state"] != "done" and due < today():
            add(step, "due", f"期限{step['due']}已經過了（今天是{today().isoformat()}）。")
        if step["due"] and due is None:
            add(step, "due", f"期限「{step['due']}」不是日期（要寫成2027-01-15）。")
        if due is not None:
            if start and due < start:
                add(step, "due", f"期限{step['due']}早於計畫開始日{window.get('from')}。")
            if end and due > end:
                add(step, "due", f"期限{step['due']}晚於計畫期限{window.get('to')}。")
            for before in step["after"]:
                prior = _date(by_id[before]["due"]) if before in by_id else None
                if prior is not None and due < prior:
                    add(step, "due", f"期限{step['due']}早於前置步驟第{number[before]}步的期限{by_id[before]['due']}。")
    for cycle in _cycles(steps):
        first = by_id[cycle[0]]
        add(first, "cycle", "前置步驟繞成一圈：" + " → ".join(f"第{number[i]}步" for i in cycle + [cycle[0]]) + "。")
    return problems


def _cycles(steps: list[dict[str, Any]]) -> list[list[str]]:
    graph = {s["id"]: [a for a in s["after"] if a != s["id"]] for s in steps}
    state: dict[str, int] = {}
    found: list[list[str]] = []
    reported: set[frozenset[str]] = set()

    def visit(node: str, path: list[str]) -> None:
        state[node] = 1
        path.append(node)
        for nxt in graph.get(node, []):
            if nxt not in graph:
                continue
            if state.get(nxt) == 1:
                cycle = path[path.index(nxt):]
                key = frozenset(cycle)
                if key not in reported:
                    reported.add(key)
                    found.append(cycle[:])
            elif state.get(nxt) is None:
                visit(nxt, path)
        path.pop()
        state[node] = 2

    for node in graph:
        if state.get(node) is None:
            visit(node, [])
    return found


def derive(plan: dict[str, Any], on: date | None = None) -> dict[str, dict[str, Any]]:
    """Each step's status as people see it, worked out from the steps themselves."""
    on = on or today()
    steps = plan.get("steps") or []
    by_id = {s["id"]: s for s in steps}
    number = {s["id"]: i + 1 for i, s in enumerate(steps)}
    out: dict[str, dict[str, Any]] = {}
    for step in steps:
        due = _date(step["due"])
        overdue = bool(due and due < on and step["state"] != "done")
        if step["state"] == "done":
            status, label = "done", "已完成"
        elif step["state"] == "stuck":
            status, label = "stuck", "卡住了"
        else:
            waiting = next((a for a in step["after"] if a in by_id and by_id[a]["state"] != "done"), None)
            if waiting:
                status, label = "blocked", f"還不能做：要先完成第{number[waiting]}步"
            else:
                status, label = "now", "現在做這步"
        if overdue:
            label += "・已逾期"
        out[step["id"]] = {"status": status, "label": label, "overdue": overdue, "n": number[step["id"]]}
    return out


def progress(plan: dict[str, Any]) -> dict[str, int]:
    steps = plan.get("steps") or []
    view = derive(plan)
    return {"total": len(steps), "done": sum(1 for s in steps if s["state"] == "done"),
            "stuck": sum(1 for s in steps if s["state"] == "stuck"),
            "overdue": sum(1 for v in view.values() if v["overdue"])}


def ready_owners(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Steps whose turn it is (nothing left to wait for) and that have not been announced yet."""
    view = derive(plan)
    return [s for s in plan.get("steps") or [] if view[s["id"]]["status"] == "now" and "turn" not in s["sent"]]


def reminders(plan: dict[str, Any], on: date | None = None) -> list[tuple[dict[str, Any], str]]:
    """(step, kind) for steps due tomorrow or already overdue that have not been reminded."""
    if plan.get("status") != "issued":
        return []
    on = on or today()
    due_list: list[tuple[dict[str, Any], str]] = []
    for step in plan.get("steps") or []:
        due = _date(step["due"])
        if step["state"] == "done" or due is None:
            continue
        if due < on and "overdue" not in step["sent"]:
            due_list.append((step, "overdue"))
        elif due == on + timedelta(days=1) and "soon" not in step["sent"]:
            due_list.append((step, "soon"))
    return due_list


def one_sided(steps: list[dict[str, Any]], transcript: list[dict[str, Any]]) -> None:
    """Mark steps only their proposer ever talked about. A prompt asking for agreement does not hold."""
    speakers = {e.get("speaker") for e in transcript if e.get("speaker")}
    for step in steps:
        # The moderator's proposed_by is free text ("正方 round1；成員1"): keep only real speakers.
        named = {name for name in speakers if name in step["proposed_by"]}
        step["proposed_by"] = "、".join(sorted(named))
        terms = [t for t in CJK_RE.findall(step["action"]) if t not in COMMON]
        grams = {t[i:i + 2] for t in terms for i in range(len(t) - 1)} - COMMON
        if len(grams) < 2:
            continue
        backers = set(named)
        for entry in transcript:
            text = entry.get("text") or ""
            if sum(1 for g in grams if g in text) >= max(2, len(grams) // 2):
                backers.add(entry.get("speaker"))
        step["one_sided"] = len(backers) <= 1
        if step["one_sided"] and not step["proposed_by"] and backers:
            step["proposed_by"] = next(iter(backers))


# ---- from a meeting to a draft ---------------------------------------------------------
PLAN_SHAPE = ('{"goal": "...", "steps": [{"id": "S1", "action": "動詞開頭的動作", "owner": "成員1 或 待指派", '
              '"after": ["前置步驟id"], "due": "YYYY-MM-DD", "done_when": ["可以檢查的完成標準"], '
              '"needs": "需要的資料", "proposed_by": "提出這一步的發言者", "round": 1}], '
              '"risks": ["..."], "open": ["待確認的事"], "dissent": [{"who": "發言者", "step": "S2", "why": "..."}]}')


def _aliases(roster: list[dict[str, str]]) -> dict[str, str]:
    return {f"成員{i + 1}": p["name"] for i, p in enumerate(roster)}


def _parse(raw: str) -> dict[str, Any]:
    text = re.sub(r"^```(?:json)?|```$", "", (raw or "").strip(), flags=re.M)
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {}
    try:
        data = json.loads(match.group())
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def hide_names(text: str, roster: list[dict[str, str]]) -> str:
    """Put 成員N back wherever someone on the roster is named, before the text goes to a model."""
    codes: dict[str, str] = {}
    for i, person in enumerate(roster):
        codes[person["name"]] = codes[person.get("display") or person["name"]] = f"成員{i + 1}"
    for name in sorted(codes, key=len, reverse=True):
        text = text.replace(name, codes[name])
    return text


def progress_brief(plan: dict[str, Any]) -> str:
    """The plan so far, for a reopened meeting: roster people appear only as 成員N."""
    return hide_names(_progress(plan), plan.get("roster") or [])


def _progress(plan: dict[str, Any]) -> str:
    back = {name: code for code, name in _aliases(plan.get("roster") or []).items()}
    view = derive(plan)
    lines = [f"目標：{plan.get('goal') or ''}"]
    for step in plan.get("steps") or []:
        lines.append(f"- {step['id']}（{view[step['id']]['label']}）{step['action']}｜負責：{back.get(step['owner'], step['owner'])}"
                     f"｜期限：{step['due'] or '未定'}｜完成標準：{'；'.join(step['done_when'])}"
                     + (f"｜卡住原因：{step['stuck_reason']}" if step["state"] == "stuck" and step["stuck_reason"] else ""))
    return "\n".join(lines)


def draft_from_meeting(setup: dict[str, Any], transcript: list[dict[str, Any]], summary: str,
                       moderator: Callable[[str, str], str], unsourced: Callable[[str], list[str]],
                       line: Callable[[dict[str, Any]], str], current: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ask the moderator for a plan in a fixed shape, check it, and ask once more if it fails.
    With `current`, the meeting revised a running plan: done steps keep their ids and stay as they are."""
    roster = normalize_roster(setup.get("roster"))
    aliases = _aliases(roster)
    back = {name: code for code, name in aliases.items()}
    window = setup.get("deadline") or {}
    people = "\n".join(f"- {code}：{roster[i]['role'] or '（未寫角色）'}" for i, code in enumerate(aliases)) \
        or "（沒有人員名單：每一步的負責人一律寫「待指派」，不要自己編負責人）"
    base = (f"今天是{today().isoformat()}（星期{'一二三四五六日'[today().weekday()]}，台北時間），"
            "期限一律寫今天以後的日期，不要排在星期六、星期日。\n"
            f"會議主題：{setup.get('topic') or ''}\n這份計畫要達成的目標：{setup.get('goal') or '（未寫）'}\n"
            f"期限範圍：{window.get('from') or '不限'} 到 {window.get('to') or '不限'}\n"
            f"可用的資源與限制：{setup.get('constraints') or '（未寫）'}\n"
            f"執行人員名單（只能從這裡挑負責人，用代號）：\n{people}\n\n"
            + (f"目前的計畫（這次會議是因為有步驟卡住而重開；已完成的步驟保留原id、不要改，"
               f"沒做完的步驟可以改、拆、刪或新增，沿用原id表示同一步）：\n{progress_brief(current)}\n\n" if current else "")
            + f"會議結論：\n{summary}\n\n逐字紀錄：\n" + "\n".join(line(e) for e in transcript))
    ask = (base + "\n\n把這場會議的結論寫成一份給人執行的行動計畫。只回JSON，格式：\n" + PLAN_SHAPE +
           "\n規則：每一步的動作動詞開頭；" + ("每一步都要照角色從名單挑一位負責人，只能寫名單上的代號；" if roster else "負責人一律寫「待指派」；") + "期限在期限範圍內，"
           "而且不早於前置步驟；完成標準要能檢查；proposed_by寫逐字紀錄裡實際提出這一步的發言者與輪次。"
           "不要加入會議裡沒有人提過的步驟或數字；查不到出處的數字放進open。")
    system = "You turn a meeting into an action plan. Reply with JSON only. Be faithful to the transcript."
    def assemble(found: dict[str, Any]) -> dict[str, Any]:
        draft = _assemble(setup, roster, aliases, found)
        if current is not None:
            draft["steps"], draft["changed"] = merge_revision(current, draft)
        return draft

    data = _parse(moderator(system, ask))
    plan = assemble(data)
    problems = check(plan)
    # With no roster the moderator cannot name anyone: that one is for the convener, not a rewrite.
    if data and any(roster or p["kind"] != "unassigned" for p in problems):
        retry = (ask + "\n\n你上一版有這些問題，請修正後重寫整份JSON：\n" +
                 "\n".join(f"- {p['text']}" for p in problems) +
                 "\n\n上一版：\n" + json.dumps(_encode(data, back), ensure_ascii=False))
        again = _parse(moderator(system, retry))
        if again:
            plan = assemble(again)
            problems = check(plan)
    one_sided([s for s in plan["steps"] if s["state"] != "done"], transcript)
    loose = unsourced(" ".join(s["action"] + " " + " ".join(s["done_when"]) for s in plan["steps"]))
    if loose:
        plan["open"].append("這些數字在會議查到的資料裡找不到原文，使用前請查證：" + "、".join(loose))
    plan["problems"] = problems
    return plan


def _encode(data: dict[str, Any], back: dict[str, str]) -> dict[str, Any]:
    """Keep names out of the retry prompt as well: a draft may have repeated one."""
    out = json.loads(json.dumps(data))
    for step in out.get("steps") or []:
        if isinstance(step, dict) and step.get("owner") in back:
            step["owner"] = back[step["owner"]]
    return out


def _assemble(setup: dict[str, Any], roster: list[dict[str, str]], aliases: dict[str, str],
              data: dict[str, Any]) -> dict[str, Any]:
    steps = normalize_steps(data.get("steps"))
    shown = {code: roster[i]["display"] for i, code in enumerate(aliases)}

    def named(text: str) -> str:
        """The moderator knows people only as 成員N; what people read says who."""
        return ALIAS_RE.sub(lambda m: shown.get(m.group(), m.group()), text)

    for step in steps:
        # A name the moderator made up stays, so the check names it; with no roster nobody can be assigned.
        step["owner"] = aliases.get(step["owner"], step["owner"] if roster else UNASSIGNED)
        step["action"], step["needs"] = named(step["action"]), named(step["needs"])
        step["done_when"] = [named(item) for item in step["done_when"]]
    dissent = []
    for item in data.get("dissent") or []:
        if isinstance(item, dict) and str(item.get("why") or "").strip():
            dissent.append({"who": str(item.get("who") or "")[:40], "step": str(item.get("step") or "")[:8],
                            "why": str(item.get("why") or "")[:300]})
    return {
        "title": str(setup.get("title") or setup.get("topic") or "行動計畫")[:80],
        "topic": str(setup.get("topic") or "")[:500],
        "goal": str(data.get("goal") or setup.get("goal") or "")[:500],
        "roster": roster,
        "deadline": {"from": str((setup.get("deadline") or {}).get("from") or "")[:10],
                     "to": str((setup.get("deadline") or {}).get("to") or "")[:10]},
        "constraints": str(setup.get("constraints") or "")[:1000],
        "steps": steps,
        "risks": [named(item) for item in text_list(data.get("risks"), 12)],
        "open": [named(item) for item in text_list(data.get("open"), 12)],
        "dissent": [{**item, "why": named(item["why"])} for item in dissent[:12]],
    }


def merge_revision(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """A reopened meeting may change only what is not done. Done steps stay exactly as they were."""
    kept = [s for s in old["steps"] if s["state"] == "done"]
    done_ids = {s["id"] for s in kept}
    old_by = {s["id"]: s for s in old["steps"]}
    fresh: list[dict[str, Any]] = []
    for step in new["steps"]:
        if step["id"] in done_ids:
            continue
        before = old_by.get(step["id"])
        step["state"] = "todo"
        step["sent"] = before["sent"] if before is not None and not moved(before, step) else []
        fresh.append(step)
    merged = kept + fresh
    changed = [s["id"] for s in fresh if s["id"] not in old_by or moved(old_by[s["id"]], s)]
    changed += [i for i in old_by if i not in {s["id"] for s in merged}]
    return merged, changed


def moved(a: dict[str, Any], b: dict[str, Any]) -> bool:
    keys = ("action", "owner", "after", "due", "done_when", "needs")
    return any(a.get(k) != b.get(k) for k in keys)


# ---- storage -------------------------------------------------------------------------------
class PlanStore:
    """One JSON file per plan; every earlier version is kept next to it."""

    def __init__(self, root: str | None = None) -> None:
        self._root = root
        self.lock = threading.RLock()

    @property
    def root(self) -> str:
        return self._root or plans_dir()

    def _path(self, plan_id: str) -> str:
        if not PLAN_ID_RE.match(plan_id or ""):
            raise KeyError(plan_id)
        return os.path.join(self.root, f"{plan_id}.json")

    def _write(self, path: str, data: dict[str, Any]) -> None:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        temporary = f"{path}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
        os.replace(temporary, path)

    def get(self, plan_id: str) -> dict[str, Any] | None:
        try:
            with open(self._path(plan_id), encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError, KeyError):
            return None

    def all(self) -> list[dict[str, Any]]:
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            return []
        plans = []
        for name in names:
            if name.endswith(".json") and PLAN_ID_RE.match(name[:-5]):
                plan = self.get(name[:-5])
                if plan:
                    plans.append(plan)
        return plans

    def create(self, draft: dict[str, Any], convener: str, origin: dict[str, Any] | None = None) -> dict[str, Any]:
        now = time.time()
        plan = {**draft, "id": secrets.token_hex(5), "version": 1, "status": "draft", "convener": convener,
                "created": now, "updated": now, "origin": origin or {},
                "history": [{"version": 1, "at": now, "by": convener or "會議", "why": "會議產出草稿", "changed": []}]}
        plan["steps"] = normalize_steps(plan.get("steps"))
        plan["roster"] = normalize_roster(plan.get("roster"))
        with self.lock:
            self._write(self._path(plan["id"]), plan)
        return plan

    def save(self, plan: dict[str, Any], by: str, why: str, changed: list[str] | None = None,
             new_version: bool = False) -> dict[str, Any]:
        """Progress updates overwrite in place; edits to the plan itself start a new version."""
        with self.lock:
            current = self.get(plan["id"])
            if new_version and current is not None:
                self._write(os.path.join(self.root, plan["id"], f"v{current['version']}.json"), current)
                plan["version"] = int(current["version"]) + 1
                plan["history"] = (plan.get("history") or []) + [
                    {"version": plan["version"], "at": time.time(), "by": by, "why": why[:300], "changed": changed or []}]
            plan["updated"] = time.time()
            self._write(self._path(plan["id"]), plan)
        return plan

    def versions(self, plan_id: str) -> list[dict[str, Any]]:
        folder = os.path.join(self.root, plan_id)
        try:
            names = sorted(os.listdir(folder), key=lambda n: int(n[1:-5]) if n[1:-5].isdigit() else 0)
        except (OSError, KeyError):
            return []
        out = []
        for name in names:
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    out.append(json.load(handle))
            except (OSError, ValueError):
                continue
        return out

    def meetings(self) -> dict[str, dict[str, Any]]:
        """Meetings that have not produced their draft yet, by conversation id."""
        try:
            with open(os.path.join(self.root, MEETINGS_FILE), encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save_meetings(self, data: dict[str, dict[str, Any]]) -> None:
        self._write(os.path.join(self.root, MEETINGS_FILE), data)

    def delete(self, plan_id: str) -> None:
        """The plan, its earlier versions and its attachments."""
        with self.lock:
            os.remove(self._path(plan_id))
            shutil.rmtree(os.path.join(self.root, plan_id), ignore_errors=True)

    def attach(self, plan_id: str, step_id: str, filename: str, data: bytes) -> dict[str, Any]:
        safe = re.sub(r"[^\w.\-\u4e00-\u9fff]", "_", os.path.basename(filename))[:80] or "file"
        stamp = secrets.token_hex(3)
        folder = os.path.join(self.root, plan_id, "files")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        name = f"{step_id}-{stamp}-{safe}"
        descriptor = os.open(os.path.join(folder, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        return {"name": safe, "stored": name, "size": len(data)}

    def file_path(self, plan_id: str, stored: str) -> str | None:
        if os.path.basename(stored) != stored or not PLAN_ID_RE.match(plan_id or ""):
            return None
        path = os.path.join(self.root, plan_id, "files", stored)
        return path if os.path.isfile(path) else None


def can_see(plan: dict[str, Any], user: str | None) -> bool:
    """The convener and the people on the roster; without accounts everyone is the operator."""
    if user is None:
        return True
    return user == plan.get("convener") or any(p["name"] == user for p in plan.get("roster") or [])


def is_convener(plan: dict[str, Any], user: str | None) -> bool:
    return user is None or user == plan.get("convener")


def owner_of(plan: dict[str, Any], step: dict[str, Any], user: str | None) -> bool:
    return user is None or step["owner"] == user or is_convener(plan, user)


def public(plan: dict[str, Any], user: str | None) -> dict[str, Any]:
    """What one person may see: roster members see every step's title and state, but the
    results and files only of their own steps and of the steps theirs wait for."""
    view = derive(plan)
    convener = is_convener(plan, user)
    mine = {s["id"] for s in plan["steps"] if user is None or s["owner"] == user}
    feeds = {a for s in plan["steps"] if s["id"] in mine for a in s["after"]}
    steps = []
    for step in plan["steps"]:
        item = {**step, **view[step["id"]], "mine": step["id"] in mine}
        item.pop("sent", None)
        if not (convener or step["id"] in mine or step["id"] in feeds):
            item["result"], item["files"] = "", []
        steps.append(item)
    return {**{k: v for k, v in plan.items() if k not in ("steps",)}, "steps": steps,
            "progress": progress(plan), "convener_view": convener, "problems": check(plan),
            "status_label": STATUS_NAMES.get(plan.get("status", ""), "")}


def summary_row(plan: dict[str, Any], user: str | None) -> dict[str, Any]:
    view = derive(plan)
    mine = [s for s in plan["steps"] if user is not None and s["owner"] == user]
    return {"id": plan["id"], "title": plan.get("title") or "行動計畫", "status": plan.get("status"),
            "status_label": STATUS_NAMES.get(plan.get("status", ""), ""), "version": plan.get("version", 1),
            "convener": plan.get("convener") or "", "updated": plan.get("updated", 0),
            "progress": progress(plan), "is_convener": is_convener(plan, user),
            "my_now": sum(1 for s in mine if view[s["id"]]["status"] == "now") if plan.get("status") == "issued" else 0,
            "my_total": len(mine)}


# ---- export ---------------------------------------------------------------------------
def _people(plan: dict[str, Any]) -> dict[str, str]:
    return {p["name"]: p.get("display") or p["name"] for p in plan.get("roster") or []}


def markdown(plan: dict[str, Any]) -> str:
    who = _people(plan)
    view = derive(plan)
    lines = [f"# {plan.get('title') or '行動計畫'}", "",
             f"第{plan.get('version', 1)}版・{STATUS_NAMES.get(plan.get('status', ''), '')}", ""]
    if plan.get("goal"):
        lines += ["## 目標", "", plan["goal"], ""]
    window = plan.get("deadline") or {}
    if window.get("from") or window.get("to"):
        lines += [f"期限：{window.get('from') or '不限'} 到 {window.get('to') or '不限'}", ""]
    if plan.get("roster"):
        lines += ["## 人員", ""] + [f"- {p.get('display') or p['name']}：{p.get('role') or ''}" for p in plan["roster"]] + [""]
    lines += ["## 步驟", ""]
    number = {s["id"]: i + 1 for i, s in enumerate(plan["steps"])}
    for step in plan["steps"]:
        n = number[step["id"]]
        lines.append(f"### 第{n}步　{step['action']}")
        lines.append("")
        lines.append(f"- 負責人：{who.get(step['owner'], step['owner'])}")
        if step["after"]:
            lines.append("- 前置步驟：" + "、".join(f"第{number[a]}步" for a in step["after"] if a in number))
        if step["due"]:
            lines.append(f"- 期限：{step['due']}")
        if step["done_when"]:
            lines.append("- 完成標準：" + "；".join(step["done_when"]))
        if step["needs"]:
            lines.append(f"- 需要的資料：{step['needs']}")
        lines.append(f"- 狀態：{view[step['id']]['label']}")
        if step["one_sided"] and step["proposed_by"]:
            lines.append(f"- 僅{step['proposed_by']}提出")
        if step["result"]:
            lines.append(f"- 結果：{step['result']}")
        lines.append("")
    for head, key in (("風險", "risks"), ("待確認", "open")):
        if plan.get(key):
            lines += [f"## {head}", ""] + [f"- {x}" for x in plan[key]] + [""]
    if plan.get("dissent"):
        lines += ["## 不同意見", ""] + [f"- {d['who']}（{d['step']}）：{d['why']}" for d in plan["dissent"]] + [""]
    if plan.get("history"):
        lines += ["## 改版紀錄", ""]
        for item in plan["history"]:
            when = datetime.fromtimestamp(float(item.get("at") or 0), TAIPEI).strftime("%Y-%m-%d %H:%M")
            changed = "、".join(item.get("changed") or [])
            lines.append(f"- 第{item['version']}版，{when}（台北時間），{item.get('by') or ''}：{item.get('why') or ''}"
                         + (f"（改了{changed}）" if changed else ""))
        lines.append("")
    return "\n".join(lines)


def docx(plan: dict[str, Any], author: str = "xHarness") -> bytes:
    """A plain Word file built from the Markdown, with nothing but the standard library."""
    font = '<w:rFonts w:ascii="Microsoft JhengHei" w:hAnsi="Microsoft JhengHei" w:eastAsia="Microsoft JhengHei"/>'

    def para(text: str, size: int = 24, bold: bool = False, color: str = "16202A") -> str:
        props = f"{font}<w:sz w:val=\"{size}\"/><w:szCs w:val=\"{size}\"/><w:color w:val=\"{color}\"/>" + ("<w:b/>" if bold else "")
        return (f'<w:p><w:pPr><w:spacing w:after="120"/></w:pPr><w:r><w:rPr>{props}</w:rPr>'
                f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')

    body = []
    for raw in markdown(plan).split("\n"):
        if raw.startswith("# "):
            body.append(para(raw[2:], 40, True))
        elif raw.startswith("## "):
            body.append(para(raw[3:], 30, True, "BF181F"))
        elif raw.startswith("### "):
            body.append(para(raw[4:], 26, True))
        elif raw.strip():
            body.append(para(raw[2:] if raw.startswith("- ") else raw))
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                + "".join(body) +
                '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1300" w:bottom="1440" '
                'w:left="1300" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>')
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{escape(plan.get("title") or "行動計畫")}</dc:title><dc:creator>{escape(author)}</dc:creator>'
            f'<cp:lastModifiedBy>{escape(author)}</cp:lastModifiedBy>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{stamp}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{stamp}</dcterms:modified></cp:coreProperties>')
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/docProps/core.xml" '
             'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/'
            'core-properties" Target="docProps/core.xml"/></Relationships>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document)
        archive.writestr("docProps/core.xml", core)
    return buffer.getvalue()


def usage(plans: list[dict[str, Any]], since: float) -> dict[str, Any]:
    """The service usage report's meetings-and-plans block."""
    recent = [p for p in plans if float(p.get("created") or 0) >= since]
    steps = [s for p in recent for s in p.get("steps") or []]
    done = sum(1 for s in steps if s["state"] == "done")
    overdue = sum(progress(p)["overdue"] for p in recent)
    meetings = sum(1 for p in recent for h in p.get("history") or [] if "會議" in str(h.get("why") or ""))
    return {"meetings": meetings, "plans": len(recent), "issued": sum(1 for p in recent if p.get("status") != "draft"),
            "steps": len(steps), "done": done, "completion": round(done / len(steps), 3) if steps else 0.0,
            "overdue": overdue, "stuck": sum(1 for s in steps if s["state"] == "stuck")}
