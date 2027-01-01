"""What the web server does with action plans: meetings that end in one, issuing,
progress from the people on it, reminders, handing steps to a group, export."""

from __future__ import annotations

import functools
import sys
import threading
import time
from datetime import datetime
from typing import Any

from . import plans
from .plans import PlanStore, UNASSIGNED
from .tools import ToolContext

PLAN_TICK_SECONDS = 600
RESULT_CHARS = 4000
#: What a meeting was opened with, kept so one that produced no plan can be held again.
MEET_KEYS = ("topic", "title", "goal", "roster", "deadline", "constraints", "mode", "rounds", "participants",
             "context", "note")
RUNTIME = ("state", "result", "checked", "files", "stuck_reason", "done_at", "done_by", "task", "sent")


def _now() -> str:
    return datetime.now(plans.TAIPEI).strftime("%Y-%m-%d %H:%M")


def meeting_minutes(report: str) -> str:
    """The discussion tool's report as the meeting's conversation shows it: its first line is for a model."""
    body = report.partition("\n\n")[2] or report
    return body.replace("## Summary", "## 會議結論", 1).replace("## Transcript", "## 發言紀錄", 1)


def _changes(method: Any) -> Any:
    """Load, change and save as one step: two people reporting at once must not overwrite each other."""
    @functools.wraps(method)
    def run(self: Any, *args: Any, **kwargs: Any) -> Any:
        with self.store.lock:
            return method(self, *args, **kwargs)
    return run


class PlanError(ValueError):
    """Something the person can fix; the text is shown as it is."""


class Download:
    def __init__(self, name: str, kind: str, data: bytes) -> None:
        self.name, self.kind, self.data = name, kind, data


class PlanDesk:
    def __init__(self, app: Any, store: PlanStore | None = None) -> None:
        self.app = app
        self.store = store or PlanStore()
        #: (conversation id, turn) -> (plan id, step ids, group name) for steps a group is working on.
        self.tasks: dict[tuple[str, int], tuple[str, list[str], str]] = {}
        #: Conversations holding a meeting whose draft has not arrived.
        self.live: set[str] = set()
        self._ticked = 0.0
        self._recovered = False

    @_changes
    def recover(self) -> None:
        """A step a group was working on when the server stopped has nobody working on it now."""
        if self._recovered:
            return
        self._recovered = True
        for key, held in self.store.meetings().items():
            if held.get("state") == "running" and key not in self.live:
                self._meeting_failed(key, held, "服務重新啟動，會議中斷了。")
        for plan in self.store.all():
            lost = [s for s in plan["steps"] if (s.get("task") or {}).get("state") == "running"
                    and (s["task"].get("conv"), s["task"].get("turn")) not in self.tasks]
            if not lost:
                continue
            for step in lost:
                step["task"] = {**step["task"], "state": "lost"}
            self.store.save(plan, "系統", "服務重新啟動，交給組員的步驟中斷")
            if plan.get("convener"):
                self.notify([plan["convener"]], "交給組員的步驟中斷",
                            f"「{plan.get('title')}」有步驟在服務重新啟動時中斷，請到「行動計畫」頁重新交辦。")

    def _group(self, principal: Any, body: dict[str, Any]) -> Any:
        """The group conversation to hand work to: the live one, or a saved one opened again."""
        user = getattr(principal, "name", None)
        conv = self.app.get(str(body.get("conv") or ""))
        session = str(body.get("session") or "")
        if conv is None and session:
            saved = next((c for c in self.app.chat_list(principal)["items"] if c.get("session") == session), None)
            if saved and (saved.get("chat") or {}).get("kind") == "group":
                conv = self.app.create(resume=session, user=principal)
        if conv is None or conv.user != user or conv.chat.get("kind") != "group":
            raise PlanError("找不到這個群組；先到「調度台」開一個群組再交辦。")
        return conv

    # ---- meetings under way -------------------------------------------------------------
    def _meeting(self, key: str, change: dict[str, Any] | None) -> None:
        """Remember a meeting until its draft arrives; None forgets it."""
        with self.store.lock:
            held = self.store.meetings()
            if change is None:
                self.live.discard(key)
                if held.pop(key, None) is None:
                    return
            else:
                held[key] = {**held.get(key, {}), **change}
            self.store.save_meetings(held)

    def _meeting_failed(self, key: str, held: dict[str, Any], why: str) -> None:
        self.live.discard(key)
        self._meeting(key, {"state": "failed", "why": why})
        if held.get("user"):
            self.notify([held["user"]], "會議沒有產出計畫",
                        f"「{held.get('title')}」{why}請到xHarness的「行動計畫」頁重新開會。")

    def meeting_rows(self, user: str | None) -> list[dict[str, Any]]:
        rows = [{"id": key, "title": m.get("title") or "會議", "state": m.get("state") or "running", "why": m.get("why") or "",
                 "started": float(m.get("started") or 0), "session": m.get("session") or "", "revise": bool(m.get("plan"))}
                for key, m in self.store.meetings().items() if user is None or m.get("user") == user]
        return sorted(rows, key=lambda r: -r["started"])

    def meeting_action(self, key: str, principal: Any, action: str) -> dict[str, Any]:
        """A meeting that ended without a plan: hold it again with the same settings, or put it away."""
        user = getattr(principal, "name", None)
        held = self.store.meetings().get(key)
        if not held or (user is not None and held.get("user") != user):
            raise KeyError(key)
        if held.get("state") == "running":
            raise PlanError("這場會議還在進行。")
        result: dict[str, Any] = {"ok": True}
        if action == "retry":
            current = self.load(held["plan"], user) if held.get("plan") else None
            result = self.meet(principal, held.get("body") or {}, current)
        self._meeting(key, None)
        return result

    # ---- reading ---------------------------------------------------------------------
    def load(self, plan_id: str, user: str | None) -> dict[str, Any]:
        plan = self.store.get(plan_id)
        if plan is None or not plans.can_see(plan, user):
            raise KeyError(plan_id)
        return plan

    def listing(self, user: str | None) -> dict[str, Any]:
        waiting: dict[str, int] = {}
        for item in self.waiting(user):
            waiting[item["plan"]] = waiting.get(item["plan"], 0) + 1
        rows = [{**plans.summary_row(p, user), "waiting": waiting.get(p["id"], 0)}
                for p in self.store.all() if plans.can_see(p, user)]
        rows.sort(key=lambda r: (r["status"] == "closed", -float(r["updated"] or 0)))
        return {"items": rows, "meetings": self.meeting_rows(user)}

    def detail(self, plan_id: str, user: str | None) -> dict[str, Any]:
        plan = self.load(plan_id, user)
        view = plans.public(plan, user)
        view["versions"] = [{"version": v["version"], "updated": v.get("updated", 0)} for v in self.store.versions(plan_id)]
        return view

    def people(self) -> list[dict[str, str]]:
        """Accounts that can be put on a roster; without accounts the roster is typed in."""
        users = self.app.users
        if not users.enabled:
            return []
        return [{"name": a["name"], "display": a.get("display") or a["name"]}
                for a in users.accounts() if not a.get("disabled")]

    def waiting(self, user: str | None) -> list[dict[str, Any]]:
        """Plan items for the desk: drafts to issue, steps whose turn it is, work back from a group, stuck steps."""
        items: list[dict[str, Any]] = [
            {"conv": m["id"], "plan": "", "id": m["id"], "kind": "meeting", "title": m["title"], "why": m["why"],
             "created": m["started"]} for m in self.meeting_rows(user) if m["state"] == "failed"]
        for plan in self.store.all():
            if not plans.can_see(plan, user) or plan.get("status") == "closed":
                continue
            base = {"conv": plan["id"], "plan": plan["id"], "title": plan.get("title") or "行動計畫",
                    "created": float(plan.get("updated") or 0)}
            convener = plans.is_convener(plan, user)
            if plan.get("status") == "draft":
                if convener:
                    items.append({**base, "kind": "plan", "id": plan["id"], "problems": len(plans.check(plan)),
                                  "steps": len(plan["steps"])})
                continue
            view = plans.derive(plan)
            for step in plan["steps"]:
                info = view[step["id"]]
                task = step.get("task") or {}
                if convener and task.get("state") == "returned":
                    items.append({**base, "kind": "returned", "id": step["id"], "n": info["n"], "text": step["action"]})
                elif convener and task.get("state") == "lost" and info["status"] == "now":
                    items.append({**base, "kind": "lost", "id": step["id"], "n": info["n"], "text": step["action"]})
                elif convener and step["state"] == "stuck":
                    items.append({**base, "kind": "stuck", "id": step["id"], "n": info["n"], "text": step["action"],
                                  "why": step["stuck_reason"]})
                elif user is not None and step["owner"] == user and info["status"] == "now" and not task:
                    items.append({**base, "kind": "step", "id": step["id"], "n": info["n"], "text": step["action"],
                                  "due": step["due"], "overdue": info["overdue"]})
        return items

    # ---- meetings --------------------------------------------------------------------
    def sink(self, conv: Any):
        return lambda draft, current: self.drafted(conv, draft, current)

    @_changes
    def drafted(self, conv: Any, draft: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
        changed = draft.pop("changed", [])
        draft.pop("problems", None)
        if current is not None:
            plan = self.store.get(current["id"]) or current
            for key in ("steps", "goal", "risks", "open", "dissent"):
                plan[key] = draft.get(key) or plan.get(key)
            plan["status"] = "draft"
            self.store.save(plan, "會議", "卡住後重開會議修訂，等召集人確認後重新發出", changed, new_version=True)
        else:
            plan = self.store.create(draft, conv.user or "", {"conv": conv.id, "session": conv.session_id,
                                                               "room": draft.get("room", "")})
        conv.push({"type": "action_plan", "id": plan["id"], "title": plan.get("title", ""), "steps": len(plan["steps"]),
                   "problems": len(plans.check(plan)), "revised": current is not None})
        self._meeting(conv.id, None)
        if conv.user:
            self.notify([conv.user], "行動計畫草稿待確認", f"會議產出「{plan.get('title')}」的草稿（{len(plan['steps'])}步），"
                        "請到xHarness的「行動計畫」頁確認後發出。")
        return plan

    def meet(self, principal: Any, body: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
        """Open a conversation that holds the meeting; the draft plan arrives when it ends."""
        participants = [str(p).strip() for p in body.get("participants") or [] if str(p).strip()]
        if len(participants) < 2:
            raise PlanError("至少選兩位與會的同事。")
        if current is not None:
            if any(m.get("plan") == current["id"] and m.get("state") == "running" for m in self.store.meetings().values()):
                raise PlanError("這份計畫已經有一場會議在進行，等它散會再說。")
            setup = {key: current.get(key) for key in ("title", "goal", "roster", "deadline", "constraints")}
            setup["revise"] = current
            topic = (current.get("topic") or current.get("title") or "")[:300]
            note = plans.hide_names(str(body.get("note") or "").strip()[:500], current.get("roster") or [])
            topic = f"{topic}（計畫執行中有步驟卡住，重開會議修訂沒做完的步驟{('：' + note) if note else ''}）"
        else:
            topic = str(body.get("topic") or "").strip()[:500]
            if not topic:
                raise PlanError("請寫會議要討論什麼。")
            setup = {"title": str(body.get("title") or topic)[:80], "goal": str(body.get("goal") or "")[:500],
                     "roster": plans.normalize_roster(body.get("roster")),
                     "deadline": {"from": str((body.get("deadline") or {}).get("from") or "")[:10],
                                  "to": str((body.get("deadline") or {}).get("to") or "")[:10]},
                     "constraints": str(body.get("constraints") or "")[:1000]}
        owner = principal if hasattr(principal, "name") else None
        conv = self.app.create(user=owner)
        tool = conv.harness.ctx.get("tools").get("discussion")
        if tool is None:
            raise PlanError("這台節點沒有開啟討論功能（[discussion]），無法開會。")
        conv.title = ("重開會議：" if current else "會議：") + (setup.get("title") or topic)[:40]
        args = {"topic": topic, "mode": body.get("mode") or "roundtable", "participants": participants,
                "rounds": body.get("rounds") or 3, "context": str(body.get("context") or "")[:6000], "plan": setup}
        options = conv.agent.options

        def approve(summary: str) -> bool:
            return options.approval_mode == "auto" or bool(options.prompt and options.prompt(summary))

        def work() -> str:
            tool_ctx = ToolContext(cwd=options.cwd or ".", approve=approve, agent="main", ask=options.ask)
            result = tool.execute(args, tool_ctx)
            if result.is_error:
                raise RuntimeError(result.output[:300])
            return meeting_minutes(result.output)

        shown = f"開會：{topic}\n與會：{'、'.join(participants)}" + (f"\n目標：{setup['goal']}" if setup.get("goal") else "")
        self.live.add(conv.id)
        self._meeting(conv.id, {"user": conv.user or "", "title": conv.title, "session": conv.session_id,
                                "started": time.time(), "state": "running", "why": "",
                                "plan": current["id"] if current else "", "body": {k: body.get(k) for k in MEET_KEYS}})
        self.app.send(conv, shown, work=work)
        return {"conv": conv.id, "session": conv.session_id}

    # ---- convener actions -----------------------------------------------------------------
    def _convener(self, plan: dict[str, Any], user: str | None) -> None:
        if not plans.is_convener(plan, user):
            raise PermissionError("只有召集人可以做這件事。")

    @_changes
    def edit(self, plan_id: str, user: str | None, body: dict[str, Any]) -> dict[str, Any]:
        plan = self.load(plan_id, user)
        self._convener(plan, user)
        if plan.get("status") == "closed":
            raise PlanError("計畫已結案，不能再改。")
        old = {s["id"]: s for s in plan["steps"]}
        if "steps" in body:
            steps = plans.normalize_steps(body.get("steps"))
            for step in steps:
                before = old.get(step["id"])
                if before is None:
                    continue
                if before["state"] == "done":
                    step.update(before)
                else:
                    step.update({k: before[k] for k in RUNTIME if k != "sent"})
                    step["sent"] = before["sent"] if not plans.moved(before, step) else []
            plan["steps"] = steps
        for key, size in (("title", 80), ("goal", 500), ("constraints", 1000)):
            if key in body:
                plan[key] = str(body.get(key) or "").strip()[:size]
        if "deadline" in body:
            window = body.get("deadline") or {}
            plan["deadline"] = {"from": str(window.get("from") or "")[:10], "to": str(window.get("to") or "")[:10]}
        if "roster" in body:
            plan["roster"] = plans.normalize_roster(body.get("roster"))
        for key in ("risks", "open"):
            if key in body:
                plan[key] = plans.text_list(body.get(key), 12)
        changed = [s["id"] for s in plan["steps"] if s["id"] not in old or plans.moved(old[s["id"]], s)]
        changed += [i for i in old if i not in {s["id"] for s in plan["steps"]}]
        why = str(body.get("why") or "召集人修改").strip()[:200]
        self.store.save(plan, user or "召集人", why, changed, new_version=plan.get("status") == "issued")
        return plans.public(plan, user)

    @_changes
    def issue(self, plan_id: str, user: str | None) -> dict[str, Any]:
        plan = self.load(plan_id, user)
        self._convener(plan, user)
        if plan.get("status") != "draft":
            raise PlanError("這份計畫不是草稿。")
        problems = plans.check(plan)
        if problems:
            raise PlanError(f"還有{len(problems)}個問題要先修正：{problems[0]['text']}")
        first = not plan.get("issued_at")
        plan["status"] = "issued"
        plan["issued_at"] = time.time()
        self.store.save(plan, user or "召集人", "發出")
        self.announce_issue(plan, first)
        return plans.public(plan, user)

    @_changes
    def close(self, plan_id: str, user: str | None) -> dict[str, Any]:
        plan = self.load(plan_id, user)
        self._convener(plan, user)
        plan["status"] = "closed"
        self.store.save(plan, user or "召集人", "結案")
        return plans.public(plan, user)

    @_changes
    def delete(self, plan_id: str, user: str | None) -> dict[str, Any]:
        plan = self.load(plan_id, user)
        self._convener(plan, user)
        if plan.get("status") == "issued":
            raise PlanError("執行中的計畫不能刪除；先結案，或重開會議修訂。")
        self.store.delete(plan_id)
        return {"deleted": plan_id}

    def reopen(self, plan_id: str, principal: Any, body: dict[str, Any]) -> dict[str, Any]:
        user = getattr(principal, "name", None)
        plan = self.load(plan_id, user)
        self._convener(plan, user)
        if plan.get("status") != "issued":
            raise PlanError("計畫發出之後，才能因為卡住而重開會議。")
        return self.meet(principal, body, current=plan)

    @_changes
    def delegate(self, plan_id: str, principal: Any, body: dict[str, Any]) -> dict[str, Any]:
        """Hand steps to a group conversation; what it answers comes back to the plan for the convener to accept."""
        user = getattr(principal, "name", None)
        plan = self.load(plan_id, user)
        self._convener(plan, user)
        if plan.get("status") != "issued":
            raise PlanError("計畫發出之後才能交給組員。")
        wanted = [str(x) for x in body.get("steps") or []]
        view = plans.derive(plan)
        steps = [s for s in plan["steps"] if s["id"] in wanted]
        if not steps:
            raise PlanError("請勾選要交給組員的步驟。")
        for step in steps:
            if view[step["id"]]["status"] != "now":
                raise PlanError(f"第{view[step['id']]['n']}步現在還不能做（{view[step['id']]['label']}）。")
            if (step.get("task") or {}).get("state") == "running":
                raise PlanError(f"第{view[step['id']]['n']}步已經交給組員在做。")
        conv = self._group(principal, body)
        by_id = {s["id"]: s for s in plan["steps"]}
        lines = [f"這是行動計畫「{plan.get('title')}」的工作。計畫目標：{plan.get('goal') or '（未寫）'}", ""]
        for step in steps:
            lines.append(f"第{view[step['id']]['n']}步：{step['action']}")
            if step["done_when"]:
                lines.append("完成標準：" + "；".join(step["done_when"]))
            if step["needs"]:
                lines.append(f"需要的資料：{step['needs']}")
            for before in step["after"]:
                prior = by_id.get(before)
                if prior and prior["result"]:
                    lines.append(f"前置步驟第{view[before]['n']}步的結果：{prior['result'][:1500]}")
            lines.append("")
        note = str(body.get("note") or "").strip()[:600]
        if note:
            lines.append(f"上一次交回的結果被召集人退回，原因：{note}")
        lines.append("請逐步完成，最後逐條說明每個完成標準做到了沒有。")
        if not self.app.send(conv, "\n".join(lines), resumable=False):
            raise PlanError("這個群組正在處理別的事，等它做完再交辦。")
        turn = conv.requests
        group = conv.chat.get("name") or conv.title or "群組"
        self.tasks[(conv.id, turn)] = (plan["id"], [s["id"] for s in steps], group)
        for step in steps:
            step["task"] = {"conv": conv.id, "session": conv.session_id, "turn": turn, "group": group, "state": "running"}
        self.store.save(plan, user or "召集人", "交給組員")
        return {"conv": conv.id, "session": conv.session_id}

    @_changes
    def task_finished(self, conv: Any, turn: int, answer: str, error: str = "") -> None:
        if conv.id in self.live:    # the meeting is over and no draft came out of it
            held = self.store.meetings().get(conv.id) or {}
            self._meeting_failed(conv.id, held, f"會議中斷：{error[:200]}。" if error else "會議開完了，但主持人沒有寫出計畫。")
        key = (conv.id, turn)
        if key not in self.tasks:
            return
        plan_id, step_ids, group = self.tasks.pop(key)
        plan = self.store.get(plan_id)
        if plan is None:
            return
        for step in plan["steps"]:
            if step["id"] not in step_ids:
                continue
            task = step.get("task") or {}
            if error:
                task["state"] = "failed"
                step["state"] = "stuck"
                step["stuck_reason"] = f"組員沒做完：{error[:300]}"
            else:
                task["state"] = "returned"
                step["result"] = answer[:RESULT_CHARS]
            step["task"] = task
        self.store.save(plan, group, "組員交回結果")
        if plan.get("convener"):
            self.notify([plan["convener"]], "組員交回計畫步驟",
                        f"「{plan.get('title')}」有步驟{'沒做完' if error else '交回結果'}，請到「行動計畫」頁確認。")

    # ---- progress from the people on the plan ---------------------------------------------
    @_changes
    def update_step(self, plan_id: str, step_id: str, user: str | None, body: dict[str, Any]) -> dict[str, Any]:
        plan = self.load(plan_id, user)
        step = next((s for s in plan["steps"] if s["id"] == step_id), None)
        if step is None:
            raise KeyError(step_id)
        if not plans.owner_of(plan, step, user):
            raise PermissionError("只有這一步的負責人或召集人可以更新。")
        if plan.get("status") != "issued":
            raise PlanError("計畫發出之後才能回報進度。")
        view = plans.derive(plan)
        action = str(body.get("action") or "save")
        if "result" in body:
            step["result"] = str(body.get("result") or "")[:RESULT_CHARS]
        if "checked" in body:
            step["checked"] = [bool(x) for x in (body.get("checked") or [])][:len(step["done_when"])]
        why = "更新進度"
        if action == "done":
            if view[step_id]["status"] == "blocked":
                raise PlanError(view[step_id]["label"])
            ticked = step["checked"] + [False] * (len(step["done_when"]) - len(step["checked"]))
            if not all(ticked):
                raise PlanError("完成標準還沒全部勾選。")
            step.update(state="done", done_at=_now(), done_by=user or "", stuck_reason="")
            if step.get("task"):
                step["task"]["state"] = "accepted"
            why = "完成"
        elif action == "stuck":
            reason = str(body.get("reason") or "").strip()[:600]
            if not reason:
                raise PlanError("請寫卡在哪裡，召集人才能決定怎麼處理。")
            step.update(state="stuck", stuck_reason=reason)
            why = "回報卡住"
        elif action == "reopen":
            step.update(state="todo", done_at="", done_by="")
            if step.get("task"):
                step["task"]["state"] = "reopened"
            why = "改回未完成"
        self.store.save(plan, user or "負責人", f"第{view[step_id]['n']}步{why}")
        if action == "done":
            self.announce_turns(plan)
            if all(s["state"] == "done" for s in plan["steps"]) and plan.get("convener"):
                self.notify([plan["convener"]], "行動計畫全部完成", f"「{plan.get('title')}」每一步都完成了，可以結案。")
        elif action == "stuck" and plan.get("convener") and plan["convener"] != user:
            self.notify([plan["convener"]], "計畫步驟卡住了",
                        f"「{plan.get('title')}」第{view[step_id]['n']}步卡住：{step['stuck_reason']}")
        return plans.public(plan, user)

    @_changes
    def attach(self, plan_id: str, step_id: str, user: str | None, filename: str, data: bytes) -> dict[str, Any]:
        plan = self.load(plan_id, user)
        step = next((s for s in plan["steps"] if s["id"] == step_id), None)
        if step is None:
            raise KeyError(step_id)
        if not plans.owner_of(plan, step, user):
            raise PermissionError("只有這一步的負責人或召集人可以附檔。")
        if len(step["files"]) >= 10:
            raise PlanError("一個步驟最多10個附件。")
        info = self.store.attach(plan_id, step_id, filename, data)
        step["files"].append({**info, "by": user or "", "at": _now()})
        self.store.save(plan, user or "負責人", "附加檔案")
        return plans.public(plan, user)

    def file(self, plan_id: str, stored: str, user: str | None) -> Download:
        plan = self.load(plan_id, user)
        visible = {f.get("stored"): f for s in plans.public(plan, user)["steps"] for f in s["files"]}
        path = self.store.file_path(plan_id, stored) if stored in visible else None
        if path is None:
            raise KeyError(stored)
        with open(path, "rb") as handle:
            return Download(visible[stored]["name"], "application/octet-stream", handle.read())

    def export(self, plan_id: str, user: str | None, fmt: str) -> Download:
        plan = self.load(plan_id, user)
        if not plans.is_convener(plan, user):
            plan = {**plan, "steps": plans.public(plan, user)["steps"]}
        name = f"{plan.get('title') or '行動計畫'}-第{plan.get('version', 1)}版"
        if fmt == "docx":
            return Download(f"{name}.docx",
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            plans.docx(plan, "云碩科技產品部"))
        return Download(f"{name}.md", "text/markdown; charset=utf-8", plans.markdown(plan).encode("utf-8"))

    # ---- telling people -----------------------------------------------------------------
    def notify(self, people: list[str], title: str, text: str) -> None:
        """Each person's own target when they have one; otherwise the channels that asked for plan events."""
        hub = self.app.channels

        def run() -> None:
            missed = []
            for person in dict.fromkeys(p for p in people if p and p != UNASSIGNED):
                try:
                    if not hub.send_to_person(person, title, text):
                        missed.append(person)
                except Exception as error:  # noqa: BLE001 - a reminder must never break the plan
                    print(f"[xharness] plan notice failed: {error}", file=sys.stderr)
                    missed.append(person)
            if missed:
                hub.dispatch("plan", title, f"（給{'、'.join(missed)}）{text}")

        threading.Thread(target=run, name="xharness-plan-notice", daemon=True).start()

    def announce_issue(self, plan: dict[str, Any], first: bool) -> None:
        view = plans.derive(plan)
        mine: dict[str, list[str]] = {}
        for step in plan["steps"]:
            if step["state"] != "done":
                mine.setdefault(step["owner"], []).append(f"第{view[step['id']]['n']}步 {step['action']}"
                                                          + (f"（期限{step['due']}）" if step["due"] else ""))
                if view[step["id"]]["status"] == "now":
                    step["sent"] = sorted(set(step["sent"]) | {"turn"})
        head = "已發出" if first else "修訂後重新發出"
        for owner, lines in mine.items():
            self.notify([owner], f"行動計畫{head}：{plan.get('title')}",
                        "你負責的步驟：\n" + "\n".join(lines) + "\n請到xHarness的「行動計畫」頁查看。")
        self.store.save(plan, "系統", "通知負責人")

    def announce_turns(self, plan: dict[str, Any]) -> None:
        view = plans.derive(plan)
        ready = plans.ready_owners(plan)
        for step in ready:
            step["sent"].append("turn")
            self.notify([step["owner"]], f"輪到你了：{plan.get('title')}",
                        f"第{view[step['id']]['n']}步「{step['action']}」的前置步驟都完成了，現在可以開始做。")
        if ready:
            self.store.save(plan, "系統", "通知輪到的人")

    @_changes
    def tick(self, force: bool = False) -> int:
        """Due-tomorrow and overdue reminders, once per step; runs on the reminder loop."""
        now = time.time()
        if not force and now - self._ticked < PLAN_TICK_SECONDS:
            return 0
        self._ticked = now
        sent = 0
        for plan in self.store.all():
            due = plans.reminders(plan)
            if not due:
                continue
            view = plans.derive(plan)
            for step, kind in due:
                n = view[step["id"]]["n"]
                if kind == "soon":
                    self.notify([step["owner"]], f"明天到期：{plan.get('title')}",
                                f"第{n}步「{step['action']}」明天（{step['due']}）到期。")
                else:
                    self.notify([step["owner"], plan.get("convener") or ""], f"已逾期：{plan.get('title')}",
                                f"第{n}步「{step['action']}」期限是{step['due']}，還沒完成。")
                step["sent"].append(kind)
                sent += 1
            self.store.save(plan, "系統", "到期提醒")
        return sent

