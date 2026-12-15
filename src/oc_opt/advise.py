"""Rule engine: turns measured state + budgets into concrete, lever-addressed advice."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from . import config as C
from . import engine as E
from . import train as TR
from . import metrics as M
from . import model as Mod


def _val(lever_id: str, cfg: C.Config) -> Any:
    try:
        return E.get_value(lever_id, cfg)
    except Exception:
        return None


def capabilities() -> dict[str, Any]:
    return {
        "name": "oc-opt",
        "version": "0.1.0",
        "summary": "Single control plane for OpenCode token/usage/cost optimization: budgets, levers, adapters, metrics, advice.",
        "config": str(C.CFG_FILE),
        "metrics_db": str(C.DB_FILE),
        "commands": {
            "catalog": "all levers with current value + schema (--json)",
            "advise": "ranked findings with lever/current/proposed/saving (--json, --apply)",
            "lever <id> [value]": "read or write one lever (backup + lock)",
            "profile <eco|balance|turbo>": "apply a profile across layers",
            "usage": "token/cost metrics from opencode.db (--by agent|model|day|tool|session)",
            "status": "effective profile, budgets, lever values",
            "doctor": "health checks of configs, binaries, db, stale managers",
            "audit": "hygiene: unused MCP/LSP servers, old rorch sessions, budget drift",
            "peak": "tariff window and time to off-peak",
            "logs": "ERROR/WARN aggregation from opencode.log with benign filter and delta (--full)",
            "lsp": "LSP activator/daemon hit-rate: armed vs warmed vs queried servers",
            "clean": "delete old archived rorch sessions via server API (needs --yes)",
            "backup": "list backups; restore <stamp|latest>",
            "watch": "daemon loop: ingest metrics, audit, write state.json",
            "mcp-serve": "stdio MCP server exposing oc_opt_status / oc_opt_advise / oc_opt_catalog",
        },
    }


def advise(cfg: C.Config) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    budgets = cfg.get("budgets") or {}

    def add(kind: str, severity: str, key: str, message: str, lever: str | None = None,
            current: Any = None, proposed: Any = None, saving: str = "", cmd: str | None = None) -> None:
        items.append({"kind": kind, "severity": severity, "key": key, "message": message,
                       "lever": lever, "current": current, "proposed": proposed, "saving": saving,
                       "command": cmd or (f"oc-opt lever {lever} {proposed}" if lever and proposed is not None else None)})

    summary = M.summary(cfg)
    avg_ctx = summary.get("avg_context_tokens") or 0
    target_ctx = int(budgets.get("context_tokens", 50_000))
    if avg_ctx > target_ctx * 1.15:
        cur_max = _val("dcp.max_tokens", cfg)
        want_max = int(target_ctx * 1.1)
        if isinstance(cur_max, int) and cur_max > want_max:
            add("budget", "high", "context", f"avg context {avg_ctx} > target {target_ctx}", "dcp.max_tokens",
                cur_max, want_max, "DCP hard cap at 1.1x target")
        cur_min = _val("dcp.min_tokens", cfg)
        want_min = int(target_ctx * 0.6)
        if isinstance(cur_min, int) and cur_min > want_min:
            add("budget", "medium", "context_min", f"DCP nudge starts at {cur_min}", "dcp.min_tokens",
                cur_min, want_min, "earlier compaction nudge")

    rshare = summary.get("reasoning_share") or 0
    rtarget = float(budgets.get("reasoning_share", 0.20))
    if rshare > rtarget:
        cur = _val("reasoning.variant", cfg)
        if cur != ["low"]:
            add("budget", "high", "reasoning", f"reasoning share {rshare:.0%} > target {rtarget:.0%}",
                "reasoning.variant", cur, "low", "reasoning is billed as output")

    pshare = summary.get("peak_share_est") or 0
    ptarget = float(budgets.get("peak_share", 0.05))
    offpeak = _val("tariff.offpeak_wrap", cfg)
    if pshare > ptarget and offpeak is not True:
        add("budget", "medium", "peak", f"peak share {pshare:.0%} > target {ptarget:.0%}",
            "tariff.offpeak_wrap", offpeak, True, "route heavy runs through oc-offpeak")

    max_active = _val("mcp.max_active", cfg)
    want_active = int(budgets.get("max_active_mcp", 2))
    if isinstance(max_active, int) and max_active > want_active:
        add("budget", "medium", "mcp_active", f"max_active MCP servers {max_active} > {want_active}",
            "mcp.max_active", max_active, want_active, "less context per request")

    ttl = _val("mcp.ttl_minutes", cfg)
    want_ttl = int(budgets.get("mcp_ttl_minutes", 2))
    if isinstance(ttl, (int, float)) and ttl > want_ttl:
        add("budget", "low", "mcp_ttl", f"MCP TTL {ttl}m > {want_ttl}m", "mcp.ttl_minutes", ttl, want_ttl,
            "reaper frees RAM/context sooner")

    # unused servers -> toggle off
    used = {str(k).lower() for k in M.tool_usage()}
    for lv in E.dynamic_levers():
        lid = lv["id"]
        if lid.startswith("lsp.server.") or lid.startswith("mcp.server."):
            name = lid.split("server.", 1)[1].lower()
            alive = any(name in t or t.startswith(name.replace("-", "_")) for t in used)
            cur = _val(lid, cfg)
            if not alive and cur not in (False, "off") and lid.startswith("mcp.server."):
                add("hygiene", "low", f"unused:{name}", f"MCP server '{name}' has no tool calls in recent sessions",
                    lid, cur, "off", "one less configured server")

    # old archived rorch sessions
    days = int(_val("ops.cleanup_days", cfg) or 30)
    old = M.old_archived_rorch(cfg, days)
    if old:
        add("hygiene", "low", "old_sessions", f"{old} archived rorch session(s) older than {days} days",
            None, None, None, f"oc-opt clean --days {days} --yes")

    # stale managers
    stale = C.stale_managers()
    for name, detail in stale.items():
        add("stale", "medium", f"stale:{name}", f"obsolete manager still present: {detail}", None, None, None,
            "disable it; oc-opt is the single control plane")

    # reliability: daemon heartbeat health
    try:
        hb = json.loads(C.HEARTBEAT_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        hb = {}
    interval = int((cfg.get("daemon") or {}).get("interval_seconds", 900))
    age = int(time.time()) - int(hb.get("ts", 0) or 0) if hb else None
    if not hb:
        add("reliability", "medium", "daemon:heartbeat", "oc-optd heartbeat missing (daemon not running?)",
            None, None, None, "daemon stale", cmd="systemctl --user restart oc-optd; oc-opt doctor --deep")
    elif not hb.get("ok") or (age is not None and age > max(interval * 2, 1800)):
        add("reliability", "high", "daemon:unhealthy",
            f"oc-optd last cycle failed or stale ({age}s): {hb.get('error', 'stale')}",
            None, None, None, "cycle failed", cmd="journalctl --user -u oc-optd -n 20; oc-opt doctor --deep")

    # actionable log entries from the last daemon/manual scan
    try:
        lstate = json.loads(C.LOG_STATE_FILE.read_text(encoding="utf-8"))
        counts = lstate.get("actionable_counts") or {}
        if counts:
            total = sum(int(v) for v in counts.values())
            top = ", ".join(f"{k[:40]}={v}" for k, v in list(counts.items())[:3])
            add("logs", "medium", "logs:actionable", f"{total} actionable log entries ({top})",
                None, None, None, "actionable log entries", cmd="oc-opt logs --full")
    except (OSError, json.JSONDecodeError):
        pass

    # peak tariff warning (advisory only; do not override an active profile choice)
    if C.is_peak(datetime.now(timezone.utc), cfg):
        add("budget", "medium", "peak:now", "currently in peak window (2x price) — defer heavy runs via oc-offpeak",
            None, None, None, "wait for off-peak", cmd="oc-offpeak <cmd>")

    # LSP servers armed but never queried
    try:
        from . import lsp as LSP
        lst = LSP.stats()
        if lst.get("unused"):
            add("hygiene", "low", "lsp:unused",
                "LSP armed but never queried: " + ", ".join(lst["unused"][:8]),
                None, None, None, "tune oc-lsp suggest", cmd="oc-opt lsp")
    except Exception:  # noqa: BLE001
        pass

    items.sort(key=lambda x: {"high": 0, "medium": 1, "low": 2}.get(x["severity"], 3))
    # Quantized policy model trained on usage + vector-system data.
    pol = TR.load_policy()
    if pol:
        for row in TR.top_risk_agents(pol, limit=3):
            items.append({
                "kind": "policy",
                "severity": "low",
                "key": f"policy:{row['agent']}",
                "message": f"agent '{row['agent']}' is high-risk in quantized policy (reasoning {row['reasoning_share']:.0%}, risk_q {row['risk_q']}/255)",
                "lever": "reasoning.variant",
                "current": "low",
                "proposed": "low",
                "saving": "keep reasoning low for this agent",
                "command": "oc-opt lever reasoning.variant low",
            })
    return items


def apply_advice(cfg: C.Config, items: list[dict[str, Any]]) -> list[str]:
    done: list[str] = []
    for it in items:
        lid = it.get("lever")
        if not lid or it.get("proposed") is None or it["kind"] == "stale":
            continue
        try:
            res = E.set_value(lid, it["proposed"], cfg, apply_now=True)
            done.append(f"{lid}: {res.get('old')} -> {res.get('new')}")
        except Exception as exc:  # noqa: BLE001
            done.append(f"{lid}: ERROR {exc}")
    return done

