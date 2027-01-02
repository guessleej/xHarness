"""Service usage report: what an IT office, a dean or a customer's management
asks at the end of the month, computed from what the harness already wrote
down rather than from a separate analytics store.

Six blocks, every one of them answerable:
  1. how many people used it        4. whether the hardware was used
  2. what it cost                   5. whether outbound integrations are safe
  3. self-hosted vs bought-in       6. system health and governance

Everything is derived from the session transcripts on disk, the access
audit log and the resolved configuration. Estimates carry their assumption
with them, and a figure nobody collected is reported as not collected
rather than as zero. Block six deliberately reports the system's own
problems: unattributed usage, unreachable nodes, failed sign-ins.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from . import __version__
from .identity import UserStore
from .rules import RuleStore
from .sandbox import resolve_sandbox
from .session import session_owners
from .usage import parse_since, task_records

TOP_N = 10
GOVERNANCE_RULE = (
    "帳號一律停用不刪除（離職、畢業、轉單位都是）：帳號刪掉後，歷史用量就歸不了戶，稽核也查不回是誰做的。"
)


def _session_meta(directory: str, session_id: str) -> dict[str, Any]:
    """First line of a transcript, which the session plugin writes as type=meta."""
    path = os.path.join(directory, f"{session_id}.jsonl")
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                record = json.loads(line)
                if record.get("type") == "meta":
                    return record
                break  # meta is always first; anything else means an older transcript
    except (OSError, json.JSONDecodeError):
        return {}
    return {}


def _ratings(directory: str, session_id: str) -> dict[str, Any]:
    """Thumbs on replies in one transcript; a later rating of the same reply replaces the earlier."""
    latest: dict[Any, dict[str, Any]] = {}
    try:
        with open(os.path.join(directory, f"{session_id}.jsonl"), encoding="utf-8") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("type") == "feedback" and record.get("rating") in ("up", "down"):
                    latest[record.get("turn")] = record
    except OSError:
        pass
    ratings = list(latest.values())
    return {
        "up": sum(1 for r in ratings if r["rating"] == "up"),
        "down": sum(1 for r in ratings if r["rating"] == "down"),
        # Only what people wrote about poor answers: that is what someone acts on.
        "notes": [{"ts": str(r.get("ts", "")), "note": str(r["note"])[:200]} for r in ratings
                  if r["rating"] == "down" and r.get("note")],
    }


def _count_events(directory: str, session_id: str, kinds: tuple[str, ...]) -> dict[str, int]:
    path = os.path.join(directory, f"{session_id}.jsonl")
    counts = {kind: 0 for kind in kinds}
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    kind = json.loads(line).get("type")
                except json.JSONDecodeError:
                    continue
                if kind in counts:
                    counts[kind] += 1
    except OSError:
        return counts
    return counts


AGENT_EVENT_TYPES = ("agent-run", "discussion-end", "workspace", "judgement", "rules-applied")


def _agent_events(directory: str, session_id: str, start: datetime) -> list[dict[str, Any]]:
    """agent-run, discussion-end, workspace, judgement and rules-applied records logged since `start`."""
    path = os.path.join(directory, f"{session_id}.jsonl")
    found: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if not any(f'"{kind}"' in line for kind in AGENT_EVENT_TYPES):
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                try:
                    stamp = datetime.fromisoformat(str(event.get("ts")))
                except ValueError:
                    continue
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                if stamp >= start and event.get("type") in AGENT_EVENT_TYPES:
                    found.append(event)
    except OSError:
        return found
    return found


def _route_events(directory: str, session_id: str, start: datetime) -> list[dict[str, Any]]:
    """route, route-fallback records logged since `start` (see router.py)."""
    path = os.path.join(directory, f"{session_id}.jsonl")
    found: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if '"route' not in line:
                    continue
                try:
                    event = json.loads(line)
                    stamp = datetime.fromisoformat(str(event.get("ts")))
                except ValueError:
                    continue
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                if event.get("type") in ("route", "route-fallback") and stamp >= start:
                    found.append(event)
    except OSError:
        return found
    return found


def collect(
    config: Any,
    since: str = "30d",
    users: UserStore | None = None,
    nodes: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the six blocks. Pure reading; safe to call from a request handler."""
    now = now or datetime.now(timezone.utc)
    start = now - parse_since(since)

    per_user: dict[str, dict[str, Any]] = {}
    hosting: dict[str, dict[str, int]] = {}
    models: dict[str, int] = {}
    errors = 0
    budget_stops = 0
    unattributed = {"tokens": 0, "tasks": 0}
    feedback: dict[str, Any] = {"up": 0, "down": 0, "notes": []}
    roles: dict[str, dict[str, Any]] = {}
    discussions = {"count": 0, "turns": 0, "tokens": 0}
    workspaces: dict[str, int] = {}    # separate worktrees by outcome: integrated, check-failed, conflict, ...
    judgements = {"asked": 0, "answered": 0, "waited": 0, "rules_applied": 0}
    routing: dict[str, Any] = {"decisions": 0, "by_model": {}, "by_where": {}, "kept_off_external": 0,
                               "fallbacks": 0, "refused": 0}

    for user, directory in session_owners():
        label = user or "(未歸戶)"
        records = task_records(directory, start)
        if not records:
            continue
        bucket = per_user.setdefault(
            label, {"user": label, "attributed": user is not None, "tasks": 0, "tokens": 0, "calls": 0, "tool_calls": 0, "sessions": 0}
        )
        seen: set[str] = set()
        metas: dict[str, dict[str, Any]] = {}
        used: set[tuple[str, str]] = set()   # (session, model) and (session, hosting) pairs counted
        for record in records:
            bucket["tasks"] += 1
            tokens = int(record.get("total_tokens") or 0)
            bucket["tokens"] += tokens
            bucket["calls"] += int(record.get("calls") or 0)
            bucket["tool_calls"] += int(record.get("tool_calls") or 0)
            session_id = str(record.get("session") or "")
            if session_id not in metas:
                metas[session_id] = _session_meta(directory, session_id)
            meta = metas[session_id]
            # Each task carries the model that ran it (1.10+); older transcripts
            # only name the model the session started with.
            kind = str(record.get("hosting") or meta.get("hosting") or "unknown")
            model = str(record.get("model") or meta.get("model") or "unknown")
            slot = hosting.setdefault(kind, {"tokens": 0, "sessions": 0})
            slot["tokens"] += tokens
            if (session_id, "h:" + kind) not in used:
                used.add((session_id, "h:" + kind))
                slot["sessions"] += 1
            if (session_id, "m:" + model) not in used:
                used.add((session_id, "m:" + model))
                models[model] = models.get(model, 0) + 1
            if session_id in seen:
                continue
            seen.add(session_id)
            counts = _count_events(directory, session_id, ("error", "budget-stop"))
            errors += counts["error"]
            budget_stops += counts["budget-stop"]
            ratings = _ratings(directory, session_id)
            feedback["up"] += ratings["up"]
            feedback["down"] += ratings["down"]
            feedback["notes"].extend(ratings["notes"])
            for event in _route_events(directory, session_id, start):
                if event["type"] == "route-fallback":
                    routing["fallbacks"] += 1
                    continue
                if event.get("provider") is None:
                    routing["refused"] += 1
                    continue
                if event.get("fresh"):
                    routing["decisions"] += 1
                    routing["by_model"][event["provider"]] = routing["by_model"].get(event["provider"], 0) + 1
                    routing["by_where"][event.get("where") or "?"] = routing["by_where"].get(event.get("where") or "?", 0) + 1
                if any(item.get("why") in ("sensitive", "files") for item in event.get("excluded") or []):
                    routing["kept_off_external"] += 1
            for event in _agent_events(directory, session_id, start):
                if event.get("type") == "workspace":
                    status = str(event.get("status") or "error")
                    if status == "integrated" and event.get("check_exit") is None:
                        status = "integrated-unchecked"     # applied, but nothing was run first
                    workspaces[status] = workspaces.get(status, 0) + 1
                    continue
                if event.get("type") == "judgement":
                    judgements["asked"] += 1
                    if event.get("answered"):
                        judgements["answered"] += 1
                        judgements["waited"] += int(event.get("waited") or 0)
                    continue
                if event.get("type") == "rules-applied":
                    judgements["rules_applied"] += len(event.get("ids") or [])
                    continue
                if event.get("type") == "discussion-end":
                    discussions["count"] += 1
                    discussions["turns"] += int(event.get("turns") or 0)
                    discussions["tokens"] += int(event.get("tokens") or 0)
                    continue
                key = str(event.get("role") or "") or f"（未指定角色的{AGENT_KINDS.get(str(event.get('kind')), '代理')}）"
                slot = roles.setdefault(key, {"role": key, "runs": 0, "tokens": 0, "calls": 0, "failed": 0, "stopped": 0})
                slot["runs"] += 1
                slot["tokens"] += int(event.get("tokens") or 0)
                slot["calls"] += int(event.get("calls") or 0)
                slot["failed"] += 1 if event.get("status") == "failed" else 0
                slot["stopped"] += 1 if event.get("status") == "stopped" else 0
        bucket["sessions"] = len(seen)
        if user is None:
            unattributed = {"tokens": bucket["tokens"], "tasks": bucket["tasks"]}

    people = sorted(per_user.values(), key=lambda item: item["tokens"], reverse=True)
    totals = {
        "tokens": sum(item["tokens"] for item in people),
        "tasks": sum(item["tasks"] for item in people),
        "calls": sum(item["calls"] for item in people),
        "tool_calls": sum(item["tool_calls"] for item in people),
        "sessions": sum(item["sessions"] for item in people),
    }

    accounts = users.accounts() if users and users.enabled else []
    audit = users.audit_tail(500) if users and users.enabled else []
    window_audit = [row for row in audit if str(row.get("ts", "")) >= start.isoformat()]
    failed_signins = sum(1 for row in window_audit if row.get("action") == "sign-in" and not row.get("ok"))
    lockouts = sum(1 for row in window_audit if "locked out" in str(row.get("detail", "")))

    rate = (getattr(config, "telemetry", {}) or {}).get("cost_per_1k_tokens")
    cost = {
        "collected": rate is not None,
        "rate_per_1k_tokens": rate,
        "estimate": round(totals["tokens"] / 1000 * float(rate), 2) if rate else None,
        "assumption": (
            f"以設定值cost_per_1k_tokens = {rate}換算，地端自建推論不另計電力與折舊"
            if rate
            else "本期未收集：設定檔未設[telemetry] cost_per_1k_tokens，故不估算金額"
        ),
    }

    outbound = _outbound_posture(config, users)
    machines = _machines(config, nodes, totals)
    rules = RuleStore().load()
    answered = judgements.pop("answered")
    waited = judgements.pop("waited")
    decisions = {**judgements, "answered": answered,
                 "average_wait_minutes": round(waited / answered / 60, 1) if answered else None,
                 "rules": len(rules), "rules_off": sum(1 for r in rules if r.get("active") is False),
                 "rules_new": sum(1 for r in rules if float(r.get("created") or 0) >= start.timestamp())}

    return {
        "generated": now.isoformat(),
        "since": since,
        "from": start.isoformat(),
        "to": now.isoformat(),
        "version": __version__,
        "people": {
            "active": len(people),
            "accounts": len(accounts),
            "disabled_accounts": sum(1 for row in accounts if row.get("disabled")),
            "identity": "on" if (users and users.enabled) else "off",
            "top": people[:TOP_N],
        },
        "spend": {**totals, "cost": cost, "models": sorted(models.items(), key=lambda kv: -kv[1])[:TOP_N]},
        "hosting": {
            "self_hosted": hosting.get("self-hosted", {"tokens": 0, "sessions": 0}),
            "external": hosting.get("external", {"tokens": 0, "sessions": 0}),
            "unknown": hosting.get("unknown", {"tokens": 0, "sessions": 0}),
        },
        "machines": machines,
        "routing": routing,
        "agents": {
            "runs": sum(item["runs"] for item in roles.values()),
            "tokens": sum(item["tokens"] for item in roles.values()),
            "by_role": sorted(roles.values(), key=lambda item: item["tokens"], reverse=True)[:TOP_N],
            "discussions": discussions,
            "workspaces": workspaces,
            "decisions": decisions,
        },
        "outbound": outbound,
        "plans": _plans(start),
        "health": {
            "errors": errors,
            "budget_stops": budget_stops,
            "failed_signins": failed_signins,
            "lockouts": lockouts,
            "unattributed": unattributed,
            # What people thought of the answers: latest rating per reply.
            "feedback": {"up": feedback["up"], "down": feedback["down"],
                         "notes": sorted(feedback["notes"], key=lambda n: n["ts"], reverse=True)[:TOP_N]},
            "issues": _issues(users, unattributed, outbound, machines, errors, failed_signins),
            "governance": GOVERNANCE_RULE,
        },
    }


def _plans(start: datetime) -> dict[str, Any]:
    from .plans import PlanStore, usage

    return usage(PlanStore().all(), start.timestamp())


AGENT_KINDS = {"subagent": "子代理", "workflow": "工作流程步驟", "discussion": "討論參與者"}


def _outbound_posture(config: Any, users: UserStore | None) -> dict[str, Any]:
    """Block five: every way this install can reach something other than its model."""
    mode = str((getattr(config, "sandbox", {}) or {}).get("mode", "auto"))
    # `auto` is a promise only where a backend actually probes clean. Asking the
    # configuration is not enough: bwrap is often installed but unusable (Ubuntu
    # 24.04 restricts unprivileged user namespaces), and a report that called
    # that "safe" would be telling the customer the opposite of the truth.
    try:
        resolved = resolve_sandbox(getattr(config, "sandbox", None))
        active = resolved.name if resolved else None
    except (RuntimeError, ValueError):
        active = None
    sandbox_detail = {
        "require": f"沒有後端就拒絕啟動，目前生效的是{active}。",
        "auto": (f"目前生效的是{active}。" if active
                 else "這台機器沒有可用的沙箱後端（常見原因：未裝bwrap，或Ubuntu 24.04停用了未授權的user namespaces），bash工具的指令並未被圈住。"),
        "off": "沙箱關閉，bash工具可以寫到工作目錄以外的任何地方。",
    }.get(mode, "設定值無法辨識。")
    items = [
        {
            "name": "模型端點",
            "state": "on",
            "detail": str((getattr(config, "provider", {}) or {}).get("base_url", "")).split("/v1")[0],
            "safe": True,
        },
        {"name": "webfetch對外抓取", "state": "on" if getattr(config, "webfetch", False) else "off",
         "detail": "每次抓取都走審批", "safe": True},
        {"name": "真瀏覽器搜尋", "state": "on" if getattr(config, "browser", None) else "off",
         "detail": "地端camofox，不經第三方搜尋API", "safe": True},
        {"name": "共享任務板", "state": "on" if (getattr(config, "board", None) or {}).get("enabled") else "off",
         "detail": "只在這台機器上，標明哪些驗證是系統實際跑過的", "safe": True},
        {"name": "操作桌面", "state": "on" if getattr(config, "desktop_control", False) else "off",
         "detail": "每次看畫面與操作都要人核准" if getattr(config, "desktop_approval", True) else "走一般審批策略",
         "safe": bool(getattr(config, "desktop_approval", True))},
        _mcp_row(config),
        _channels_row(config),
        {"name": "沙箱", "state": f"{mode}（{active}）" if active else f"{mode}（無後端）",
         "detail": sandbox_detail, "safe": bool(active)},
        {"name": "使用者身分", "state": "on" if (users and users.enabled) else "off",
         "detail": "關閉時用量與稽核歸不到人", "safe": bool(users and users.enabled)},
        {"name": "遙測外傳", "state": "off", "detail": "xHarness不對外回傳任何使用資料", "safe": True},
    ]
    return {"items": items, "unsafe": [item["name"] for item in items if not item["safe"]]}


def _mcp_row(config: Any) -> dict[str, Any]:
    from .mcpstore import McpStore, McpStoreError

    try:
        rows = [row for row in McpStore(getattr(config, "mcp_servers", None) or {}).list(None) if row["enabled"]]
    except McpStoreError as error:
        return {"name": "MCP外部工具", "state": "設定檔損壞", "detail": str(error), "safe": False}
    outside = sum(row["external"] for row in rows)
    return {"name": "MCP外部工具", "state": "on" if rows else "off",
            "detail": f"{len(rows)}台伺服器，其中{outside}台在外部；未標唯讀的工具一律走審批", "safe": True}


def _channels_row(config: Any) -> dict[str, Any]:
    from .channels import TYPES, load_saved

    saved = [c for c in load_saved() if c.get("enabled", True)]
    config_bot = bool((getattr(config, "channels", {}) or {}).get("telegram")) and not any(
        c.get("type") == "telegram" for c in load_saved())
    kinds = "、".join(sorted({TYPES.get(str(c.get("type")), str(c.get("type"))) for c in saved}))
    outside = [str(c.get("name")) for c in saved if c.get("include_text") and c.get("type") != "telegram"]
    count = len(saved) + (1 if config_bot else 0)
    detail = (f"{count}個（{kinds or 'Telegram'}）；Telegram只服務已授權的對象，金鑰加密保存"
              + (f"；{'、'.join(outside)}會把回覆內容送到外部服務" if outside else "") if count else "未設定")
    return {"name": "通知頻道", "state": "on" if count else "off", "detail": detail, "safe": not outside}


def _machines(config: Any, nodes: list[dict[str, Any]] | None, totals: dict[str, int]) -> dict[str, Any]:
    """Block four: is the hardware anyone bought actually being used?"""
    configured = list((getattr(config, "fleet", {}) or {}).get("nodes", {}) or {})
    reported = nodes or []
    rows = [{"node": "本機", "reachable": True, "tokens": totals["tokens"], "conversations": None}]
    for item in reported:
        rows.append(
            {
                "node": str(item.get("node") or item.get("name") or "?"),
                "reachable": not item.get("error"),
                "tokens": ((item.get("summary") or {}).get("total_tokens")
                           if isinstance(item.get("summary"), dict) else None),
                "conversations": ((item.get("summary") or {}).get("conversations")
                                  if isinstance(item.get("summary"), dict) else None),
            }
        )
    return {
        "configured_nodes": len(configured),
        "rows": rows,
        "unreachable": [row["node"] for row in rows if not row["reachable"]],
        "idle": [row["node"] for row in rows if row["tokens"] == 0],
    }


def _issues(
    users: UserStore | None,
    unattributed: dict[str, int],
    outbound: dict[str, Any],
    machines: dict[str, Any],
    errors: int,
    failed_signins: int,
) -> list[dict[str, str]]:
    """The 'we are not only reporting good news' list."""
    issues: list[dict[str, str]] = []
    if not (users and users.enabled):
        issues.append({
            "item": "用量歸不到人",
            "detail": "尚未啟用[auth]，本期所有用量都記在共用帳上，無法回答「誰用掉的」。",
            "action": "在設定檔加入[auth]並建立帳號（xharness users add）。",
        })
    elif unattributed["tokens"]:
        issues.append({
            "item": "仍有未歸戶用量",
            "detail": f"本期有{unattributed['tokens']} tokens／{unattributed['tasks']}個任務落在共用目錄，多半來自直接執行CLI的人。",
            "action": "請這些使用者改由Web UI登入後操作，或為排程任務建立專用帳號。",
        })
    for item in outbound["items"]:
        if item["safe"]:
            continue
        issues.append({
            "item": f"{item['name']}未達建議設定",
            "detail": item["detail"],
            "action": ("裝上bwrap並確認user namespaces可用，或依機關政策改寫AppArmor profile；"
                       "見交付指南「沙箱」一節。" if item["name"] == "沙箱"
                       else "見「對外串接」一節的說明欄。"),
        })
    for node in machines["unreachable"]:
        issues.append({
            "item": f"節點無法連線：{node}",
            "detail": "hub這次彙整時連不上這個節點，它的用量沒有計入。",
            "action": "確認該機器的xharness-node服務是否在跑。",
        })
    for node in machines["idle"]:
        if node != "本機":
            issues.append({
                "item": f"節點本期零用量：{node}",
                "detail": "設備在線但整個期間沒有任何任務，可能是沒人知道它可以用。",
                "action": "確認該節點的用途，或回收算力給其他單位。",
            })
    if errors:
        issues.append({
            "item": f"本期有{errors}次任務失敗",
            "detail": "任務在執行中丟出例外而中止。",
            "action": "查對應session記錄的error事件。",
        })
    if failed_signins:
        issues.append({
            "item": f"本期有{failed_signins}次登入失敗",
            "detail": "少量屬正常打錯密碼；短時間大量失敗要視為嘗試入侵。",
            "action": "查access-audit.jsonl，必要時封鎖來源。",
        })
    return issues


def _agent_lines(agents: dict[str, Any]) -> list[str]:
    if not agents.get("runs") and not (agents.get("discussions") or {}).get("count"):
        return []
    talk = agents.get("discussions") or {}
    lines = [f"      其中代理：{agents['runs']:,}次執行、{agents['tokens']:,} tokens；"
             f"討論{talk.get('count', 0)}場、{talk.get('turns', 0)}次發言、{talk.get('tokens', 0):,} tokens"]
    lines += [f"      {row['role']:<16} {row['runs']:>4}次{row['tokens']:>10,} tokens"
              + (f"  失敗{row['failed']}" if row["failed"] else "") + (f"  被停止{row['stopped']}" if row["stopped"] else "")
              for row in agents.get("by_role", [])[:5]]
    return lines


def _decision_lines(decisions: dict[str, Any]) -> list[str]:
    if not decisions.get("asked") and not decisions.get("rules"):
        return []
    wait = decisions.get("average_wait_minutes")
    return [f"      其中判斷與規則：組員送來判斷{decisions['asked']}次、回答{decisions['answered']}次"
            + (f"（平均等{wait}分鐘）" if wait is not None else "")
            + f"；照規則辦{decisions['rules_applied']}次；規則共{decisions['rules']}條"
            + f"（停用{decisions['rules_off']}條、本期新增{decisions['rules_new']}條）"]


WHERE_WORDS = {"local": "本機", "private": "私有雲", "public": "外部"}


def _routing_lines(routing: dict[str, Any]) -> list[str]:
    if not routing.get("decisions") and not routing.get("refused"):
        return []
    where = "、".join(f"{WHERE_WORDS.get(k, k)} {v}" for k, v in sorted(routing["by_where"].items(), key=lambda kv: -kv[1]))
    return [f"      其中自動路由：{routing['decisions']}次決定（{where or '—'}）；含個資或本機檔案而不送外部模型"
            f"{routing['kept_off_external']}次；備援切換{routing['fallbacks']}次；沒有模型能處理而拒絕{routing['refused']}次"]


def _plan_lines(plans: dict[str, Any]) -> list[str]:
    if not plans.get("plans"):
        return []
    return [f"      會議與行動計畫：產出{plans['plans']}份計畫（發出{plans['issued']}份），{plans['steps']}個步驟完成"
            f"{plans['done']}個（{plans['completion'] * 100:.0f}%），逾期{plans['overdue']}個、卡住{plans['stuck']}個"]


def format_report(report: dict[str, Any]) -> str:
    """Terminal rendering, same numbers as the Word version."""
    people, spend, hosting = report["people"], report["spend"], report["hosting"]
    health = report["health"]
    lines = [
        f"服務使用報告 — 近{report['since']}（產生於{report['generated'][:19].replace('T', ' ')} UTC）",
        "",
        f"一、多少人在用：{people['active']}人有實際用量，開通{people['accounts']}個帳號"
        f"（停用{people['disabled_accounts']}個），身分驗證{people['identity']}",
    ]
    for row in people["top"][:5]:
        lines.append(f"      {row['user']:<16} {row['tokens']:>10,} tokens  {row['tasks']:>4}任務")
    lines += [
        "",
        f"二、花多少：{spend['tokens']:,} tokens、{spend['calls']:,}次模型呼叫、{spend['tool_calls']:,}次工具呼叫",
        f"      {spend['cost']['assumption']}"
        + (f"，估算{spend['cost']['estimate']:,}" if spend["cost"]["estimate"] else ""),
        *_agent_lines(report.get("agents") or {}),
        *_decision_lines((report.get("agents") or {}).get("decisions") or {}),
        *_routing_lines(report.get("routing") or {}),
        *_plan_lines(report.get("plans") or {}),
        "",
        f"三、自建vs外購：地端自建{hosting['self_hosted']['tokens']:,} tokens／"
        f"外購API {hosting['external']['tokens']:,} tokens"
        + (f"／來源未記錄{hosting['unknown']['tokens']:,} tokens（1.4.0之前建立的工作階段沒有記端點）"
           if hosting["unknown"]["tokens"] else ""),
        "",
        f"四、設備用到沒：設定{report['machines']['configured_nodes']}個節點"
        + (f"，連不上{len(report['machines']['unreachable'])}個" if report["machines"]["unreachable"] else "，全部可連線"),
        "",
        "五、對外串接：" + "、".join(f"{item['name']}={item['state']}" for item in report["outbound"]["items"][:6]),
        "",
        f"六、健康與治理：{health['errors']}次任務失敗、{health['budget_stops']}次預算中斷、"
        f"{health['failed_signins']}次登入失敗；回覆評價{health.get('feedback', {}).get('up', 0)}讚、"
        f"{health.get('feedback', {}).get('down', 0)}倒讚",
    ]
    if health["issues"]:
        for issue in health["issues"]:
            lines.append(f"      待處理：{issue['item']} — {issue['action']}")
    else:
        lines.append("      本期無異常")
    lines.append(f"      治理：{health['governance']}")
    return "\n".join(lines)
