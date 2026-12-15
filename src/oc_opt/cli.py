"""oc-opt command line: one control plane for OpenCode optimization."""

from __future__ import annotations

import argparse
import base64
import json
import os
import signal
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import adapters as A
from . import advise as Adv
from . import config as C
from . import engine as E
from . import logs as L
from . import metrics as M
from . import model as MD
from . import train as TR


def _out(obj: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))
    else:
        print(obj)


def _parse_value(raw: str) -> Any:
    low = raw.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("on", "off"):
        return low == "on"
    if low in ("null", "none"):
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def cmd_status(args: argparse.Namespace) -> int:
    cfg = C.load()
    st = E.status(cfg)
    _out(st, args.json)
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    cfg = C.load()
    st = E.status(cfg)
    print("oc-opt — effective optimization state")
    print(f"  config:  {C.CFG_FILE}")
    print(f"  profile: {st.get('profile')}")
    b = st.get("budgets") or {}
    print(f"  budgets: context {b.get('context_tokens')} tok · reasoning ≤{float(b.get('reasoning_share', 0)):.0%}"
          f" · peak ≤{float(b.get('peak_share', 0)):.0%} · tool_output {b.get('tool_output_lines')}/{b.get('tool_output_bytes')}B"
          f" · mcp ≤{b.get('max_active_mcp')} @ {b.get('mcp_ttl_minutes')}m")
    peak, secs = C.next_peak_change(datetime.now(timezone.utc), cfg)
    tier = "PEAK" if peak else "off-peak"
    print(f"  tariff:  {tier} (next change in {secs // 60} min, {secs // 3600}h{(secs % 3600) // 60:02d})")
    print("  levers:")
    for lv in st.get("levers", []):
        print(f"    {lv['id']:34s} {lv['layer']:10s} {lv['value']!r}")
    return 0


def cmd_catalog(args: argparse.Namespace) -> int:
    cfg = C.load()
    levers = []
    for lv in E.all_levers():
        if args.layer and lv["layer"] not in args.layer.split(","):
            continue
        item = {k: lv.get(k) for k in ("id", "layer", "what", "profiles", "saving", "risk", "metrics", "rules", "kind", "type")}
        try:
            item["current"] = E.get_value(lv["id"], cfg)
        except Exception as exc:  # noqa: BLE001
            item["current"] = f"error: {exc}"
        if args.domain and lv.get("domain") not in (args.domain, None):
            continue
        levers.append(item)
    if args.json:
        print(json.dumps({"skill": "oc-opt", "version": "0.4.0", "config": str(C.CFG_FILE), "levers": levers}, indent=2, ensure_ascii=False))
    else:
        for it in levers:
            print(f"{it['id']:34s} [{it['layer']}] current={it['current']!r}  — {it['what']}")
            print(f"    save: {it['saving']} | risk: {it['risk']} | profiles: {it['profiles']}")
    return 0


def cmd_lever(args: argparse.Namespace) -> int:
    cfg = C.load()
    if args.value is None:
        val = E.get_value(args.id, cfg)
        lv = E.find_lever(args.id)
        if args.json:
            print(json.dumps({"id": args.id, "value": val, "schema": lv}, indent=2, ensure_ascii=False, default=str))
        else:
            print(f"{args.id} = {val!r}")
        return 0
    res = E.set_value(args.id, _parse_value(args.value), cfg, apply_now=not args.no_apply, dry=args.dry_run)
    _out(res, args.json)
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    cfg = C.load()
    layers = set(args.layers.split(",")) if args.layers else None
    res = E.profile_apply(args.name, cfg, apply_now=not args.no_apply, dry=args.dry_run, only_layers=layers)
    _out({"profile": args.name, "dry_run": args.dry_run, "changes": res}, args.json)
    return 0


def cmd_advise(args: argparse.Namespace) -> int:
    cfg = C.load()
    if not args.no_ingest:
        try:
            M.ingest(cfg)
        except Exception:  # noqa: BLE001
            pass
    items = Adv.advise(cfg)
    if args.apply:
        applied = Adv.apply_advice(cfg, items)
        _out({"applied": applied, "findings": items}, args.json)
        return 0
    if args.json:
        print(json.dumps({"findings": items}, indent=2, ensure_ascii=False, default=str))
    elif not items:
        print("no findings — everything within budgets")
    else:
        for f in items:
            print(f"[{f['severity']}] {f['key']}: {f['message']}")
            if f.get("lever"):
                print(f"    lever: {f['lever']}  {f['current']!r} -> {f['proposed']!r}  ({f.get('saving','')})")
            if f.get("command"):
                print(f"    run:   {f['command']}")
    return 0


def cmd_capabilities(args: argparse.Namespace) -> int:
    _out(Adv.capabilities(), args.json)
    return 0


def cmd_usage(args: argparse.Namespace) -> int:
    cfg = C.load()
    if not args.no_ingest:
        ing = M.ingest(cfg)
    else:
        ing = {}
    if args.by:
        rows = M.by(args.by, args.limit)
        if args.json:
            print(json.dumps({"by": args.by, "rows": rows}, indent=2, default=str))
        else:
            for r in rows:
                print("  ".join(f"{k}={v}" for k, v in r.items() if v is not None))
        return 0
    s = M.summary(cfg)
    if args.json:
        print(json.dumps({"ingest": ing, "summary": s}, indent=2, default=str))
    else:
        print(f"sessions {s.get('sessions_total', 0)} (archived {s.get('sessions_archived', 0)}, visible rorch {s.get('visible_rorch_sessions', 0)})")
        print(f"tool calls {s.get('tool_calls', 0)} · est. cost ${s.get('est_cost_usd', 0):.2f} · peak share {s.get('peak_share_est', 0):.0%}")
        print(f"tokens in {s.get('tokens_input', 0)} · out {s.get('tokens_output', 0)} · reasoning {s.get('tokens_reasoning', 0)} ({float(s.get('reasoning_share', 0)):.1%})")
        print(f"avg context {s.get('avg_context_tokens', 0)} · target {cfg.get('budgets', {}).get('context_tokens')}")
        print('tools: ' + ', '.join(f'{k}={v}' for k, v in list(M.tool_usage().items())[:10]))
    return 0


def cmd_peak(args: argparse.Namespace) -> int:
    cfg = C.load()
    now = datetime.now(timezone.utc)
    peak, secs = C.next_peak_change(now, cfg)
    res = {"now_utc": now.isoformat(timespec="seconds"), "peak": peak, "tier": "peak" if peak else "offpeak",
           "next_change_seconds": secs, "multiplier": 2 if peak else 1,
           "hint": "wait for off-peak (half price)" if peak else "off-peak now"}
    _out(res, True)
    return 0


def cmd_lsp(args: argparse.Namespace) -> int:
    from . import lsp as LSP
    res = LSP.stats()
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False, default=str))
        return 0
    print(f"lsp — prompts pick={res['prompts_with_pick']} none={res['prompts_no_pick']} "
          f"armed_sessions={len(res['armed_now'])} active={len(res['active'])}")
    print(f"  {'server':<16} {'picks':>5} {'act':>4} {'warm':>4} {'diag':>5} {'used':>5} {'stops':>5}")
    for r in res["servers"][: int(args.top or 20)]:
        rate = "-" if r["used_rate"] is None else f"{r['used_rate']:.0%}"
        print(f"  {r['server']:<16} {r['picks']:>5} {r['activations']:>4} {r['warms']:>4} "
              f"{r['diags']:>5} {rate:>5} {r['stops']:>5}")
    if res["unused"]:
        print("  armed but never queried: " + ", ".join(res["unused"]))
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    from . import logs as L
    res = L.scan(update=not args.full, full=args.full)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False, default=str))
        return 0
    if res.get("missing"):
        print(f"log not found: {res['file']}")
        return 1
    scope = "whole file" if res["full"] else f"since offset {res['since_offset']}"
    print(f"opencode.log — {scope}: ERROR={res['total']['ERROR']} WARN={res['total']['WARN']} actionable={res['actionable']}")
    shown = res["new"][: int(args.top or 15)]
    for r in shown:
        tag = "benign" if r["benign"] else r["level"].lower()
        print(f"  [{tag:6}] {r['count']:4}x  {r['message'][:70]}  (last {r['last'][:19]})")
    if len(res["new"]) > len(shown):
        print(f"  … {len(res['new']) - len(shown)} more message types (use --top)")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    cfg = C.load()
    M.ingest(cfg)
    items = Adv.advise(cfg)
    stale = C.stale_managers()
    res = {"stale_managers": stale, "findings": items}
    _out(res, args.json)
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    cfg = C.load()
    days = args.days or int(cfg.get("ops", "cleanup_days") or 30)
    cutoff = time.time() - days * 86400
    svc_path = C.HOME / ".local" / "state" / "opencode" / "service.json"
    svc = A.read_json(svc_path, {}) or {}
    if not svc.get("url"):
        print("opencode service.json not found — is the server running?", file=sys.stderr)
        return 2
    url = str(svc["url"]).rstrip("/")
    auth = "Basic " + base64.b64encode(("opencode:" + str(svc.get("password", ""))).encode()).decode()

    def req(method: str, path: str) -> Any:
        r = urllib.request.Request(url + path, method=method, headers={"Authorization": auth})
        with urllib.request.urlopen(r, timeout=20) as resp:  # noqa: S310
            body = resp.read()
        return json.loads(body) if body else None

    items = req("GET", "/api/session?archived=true&limit=500") or []
    if isinstance(items, dict):
        items = items.get("data") or []
    victims = []
    for s in items:
        title = str(s.get("title") or "")
        updated = float((s.get("time") or {}).get("updated") or s.get("updated") or 0) / 1000
        if title.startswith("rorch:") or title.startswith("[rorch] "):
            if updated and updated < cutoff:
                victims.append(s)
    if not args.yes:
        print(f"dry-run: would delete {len(victims)} archived rorch session(s) older than {days}d (add --yes)")
        for v in victims[:10]:
            print("  ", v.get("id"), str(v.get("title"))[:60])
        return 0
    n = 0
    for v in victims:
        req("DELETE", "/api/session/" + str(v["id"]))
        n += 1
    print(f"deleted {n} archived rorch session(s) older than {days}d")
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    if args.restore:
        path = A.restore(None if args.restore == "latest" else args.restore)
        print(f"restored from {path}")
        return 0
    for p in reversed(A.list_backups()):
        print(p)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    checks: list[dict[str, Any]] = []

    def chk(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    cfg = C.load()
    chk("config", C.CFG_FILE.exists(), str(C.CFG_FILE))
    try:
        C.ensure_state()
        chk("state dir", C.STATE_DIR.exists(), str(C.DB_FILE))
    except OSError as exc:
        chk("state dir", False, str(exc))
    chk("opencode.db", C.OPENCODE_DB.exists(), str(C.OPENCODE_DB))
    for name, path in (("doctrine manifest", C.MANIFEST_FILE), ("dcp.jsonc", C.DCP_FILE),
                       ("mcp config", C.MCP_CONFIG), ("mcp servers", C.MCP_SERVERS),
                       ("lsp servers", C.LSP_SERVERS), ("rorch config", C.RORCH_CFG)):
        chk(name, Path(path).exists(), str(path))
    for binary in ("opencode", "opencode-doctrine", "oc-mcp", "oc-lsp", "rorch", "lsp-diag", "pyright"):
        chk(f"bin:{binary}", A.which(binary) is not None, str(A.which(binary) or "missing"))
    stale = C.stale_managers()
    chk("stale managers", not stale, ", ".join(stale) if stale else "none")
    try:
        s = M.summary(cfg)
        chk("metrics", True, f"sessions={s.get('sessions_total', 0)}")
    except Exception as exc:  # noqa: BLE001
        chk("metrics", False, str(exc))
    if getattr(args, "deep", False):
        _doctor_deep(chk, cfg)
    if args.json:
        print(json.dumps({"ok": all(c["ok"] for c in checks), "checks": checks}, indent=2))
    else:
        for c in checks:
            print(f"[{'ok' if c['ok'] else 'FAIL'}] {c['check']}: {c['detail']}")
    return 0 if all(c["ok"] for c in checks) else 1


def _doctor_deep(chk: Any, cfg: C.Config) -> None:
    """Reliability checks: daemon heartbeat, DCP levers, LSP layer, fresh actionable log entries."""
    # 1. daemon heartbeat
    hb: dict[str, Any] = {}
    try:
        hb = json.loads(C.HEARTBEAT_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    interval = int((cfg.get("daemon") or {}).get("interval_seconds", 900))
    age = int(time.time()) - int(hb.get("ts", 0) or 0) if hb else None
    fresh = age is not None and age <= max(interval * 2, 1800)
    chk("daemon heartbeat", bool(hb.get("ok")) and fresh,
        f"ok={hb.get('ok')} age={age}s pid={hb.get('pid')} error={hb.get('error', '-')}" if hb else "missing")
    code, out = A.run(["systemctl", "--user", "is-active", "oc-optd"], timeout=5)
    chk("systemd oc-optd", code == 0 and out.strip() == "active", out.strip() or "inactive")

    # 2. every DCP lever must resolve to a concrete value
    broken: list[str] = []
    for lv in MD.LEVERS:
        if lv["kind"] not in ("dcp", "dcp_model_limit"):
            continue
        try:
            if E.get_value(lv["id"], cfg) is None:
                broken.append(lv["id"])
        except Exception as exc:  # noqa: BLE001
            broken.append(f"{lv['id']} ({exc})")
    chk("dcp levers", not broken, ", ".join(broken) if broken else "all readable")

    # 3. LSP layer: CLI responds and activator state is valid JSON
    code, out = A.run(["oc-lsp", "list", "--json"], timeout=10)
    chk("lsp control", code == 0, out.splitlines()[0][:80] if out else "ok")
    act = C.HOME / ".local" / "state" / "oc-lsp" / "activator.json"
    try:
        json.loads(act.read_text(encoding="utf-8")) if act.exists() else {}
        act_ok, act_detail = True, str(act)
    except (OSError, json.JSONDecodeError) as exc:
        act_ok, act_detail = False, str(exc)
    chk("lsp activator state", act_ok, act_detail)

    # 4. actionable log entries since the last scan (no offset advance here)
    logres = L.scan(update=False)
    if logres.get("missing"):
        chk("logs", True, "opencode.log not found")
    else:
        counts = logres.get("actionable_counts") or {}
        detail = ", ".join(f"{k[:40]}={v}" for k, v in list(counts.items())[:4]) or "none"
        chk("logs actionable", logres.get("actionable", 0) == 0, detail)


def _daemon_once(cfg: C.Config, apply: bool) -> dict[str, Any]:
    C.ensure_state()
    pol = TR.load_policy()
    if len(M.connect().execute("SELECT 1 FROM sessions LIMIT 1").fetchall()) and (pol is None or int(time.time()) - int(pol.get("trained_at", 0)) > 7 * 86400):
        try:
            TR.train(cfg, quantize_vault=False)
        except Exception as exc:  # noqa: BLE001
            print(f"train skipped: {exc}", file=sys.stderr)
    ing = M.ingest(cfg)
    items = Adv.advise(cfg)
    logres = L.scan(update=True)
    applied: list[str] = []
    auto_res: dict[str, Any] = {"changed": False}
    if apply:
        budget_items = [i for i in items if i["kind"] == "budget"]
        applied = Adv.apply_advice(cfg, budget_items)
        if bool(cfg.get("auto_profile", True)):
            auto_res = E.auto_profile(cfg)
            if auto_res.get("changed"):
                applied.append(f"auto_profile:{auto_res.get('target')}")
    now = datetime.now(timezone.utc)
    peak, secs = C.next_peak_change(now, cfg)
    state = {
        "ts": int(now.timestamp()),
        "profile": cfg.get("profile"),
        "peak": peak,
        "tier": "peak" if peak else "offpeak",
        "next_change_seconds": secs,
        "summary": M.summary(cfg),
        "advice": items,
        "applied": applied,
        "ingested": ing,
        "auto_profile": auto_res,
        "logs": {"actionable": logres.get("actionable", 0), "counts": logres.get("actionable_counts", {})},
    }
    C.atomic_write(C.STATE_DIR / "state.json", json.dumps(state, indent=2, default=str))
    hb = {
        "ts": int(time.time()),
        "iso": now.isoformat(timespec="seconds"),
        "pid": os.getpid(),
        "ok": True,
        "tier": state["tier"],
        "profile": state["profile"],
        "advice": len(items),
        "applied": len(applied),
        "log_actionable": logres.get("actionable", 0),
    }
    C.atomic_write(C.HEARTBEAT_FILE, json.dumps(hb, indent=2))
    M.log_event("daemon_cycle", json.dumps({"peak": peak, "advice": len(items), "applied": len(applied)}))
    return state


def cmd_watch(args: argparse.Namespace) -> int:
    cfg = C.load()
    interval = args.interval or int((cfg.get("daemon") or {}).get("interval_seconds", 900))
    once = args.once
    stop = False

    def handler(_sig: int, _f: Any) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)
    while not stop:
        try:
            cfg = C.load()  # pick up config edits without restarting the daemon
            if not args.interval:
                interval = int((cfg.get("daemon") or {}).get("interval_seconds", 900))
            st = _daemon_once(cfg, apply=not args.no_apply)
            if not args.quiet:
                print(f"{datetime.now().isoformat(timespec='seconds')} {st['tier']} advice={len(st['advice'])} applied={len(st['applied'])}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"cycle error: {exc}", file=sys.stderr, flush=True)
            try:
                C.atomic_write(C.HEARTBEAT_FILE, json.dumps({
                    "ts": int(time.time()),
                    "iso": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "pid": os.getpid(),
                    "ok": False,
                    "error": str(exc),
                }, indent=2))
            except OSError:
                pass
        if once:
            break
        for _ in range(interval):
            if stop:
                break
            time.sleep(1)
    return 0



def cmd_train(args: argparse.Namespace) -> int:
    cfg = C.load()
    pol = TR.train(cfg, quantize_vault=not getattr(args, "no_vault", False))
    M.log_event("train", json.dumps({"samples": pol["metrics"]["samples"], "auc": pol["metrics"]["train_auc"]}))
    _out(pol if args.json else {
        "trained_at": pol["trained_at"],
        "samples": pol["metrics"]["samples"],
        "accuracy": pol["metrics"]["train_accuracy"],
        "auc": pol["metrics"]["train_auc"],
        "vault": {k: pol["vault"].get(k) for k in ("present", "vectors", "dim", "compression")},
        "top_risk": TR.top_risk_agents(pol),
        "policy_file": str(TR.POLICY_FILE),
    }, args.json)
    return 0


def cmd_policy(args: argparse.Namespace) -> int:
    pol = TR.load_policy()
    if pol is None:
        raise RuntimeError("no policy trained yet — run: oc-opt train")
    _out(pol, args.json)
    return 0


def cmd_graph(args: argparse.Namespace) -> int:
    data = {
        "nodes": [
            "config: ~/.config/oc-opt/config.toml (budgets, tariff, policy)",
            "sources: opencode.db | metrics.sqlite | enigma vectors.db + datasets",
            "train: logistic_int8 policy + vault-int8 embeddings",
            "engine: 24 levers -> manifest/DCP/MCP/LSP/rorch adapters",
            "daemon: oc-optd watch (ingest, budget apply, weekly retrain, state.json)",
            "advise: rules + quantized policy findings",
            "plugin: ~/.config/opencode/plugins/oc-opt.ts (tier + budget hint)",
            "cli: status | catalog | advise | lever | profile | usage | train | policy | audit | clean | doctor",
        ],
        "edges": [
            ["sources", "train"], ["sources", "daemon"], ["train", "advise"],
            ["config", "engine"], ["config", "daemon"], ["daemon", "advise"],
            ["advise", "engine"], ["engine", "plugin"], ["daemon", "plugin"], ["cli", "engine"],
        ],
    }
    if args.json:
        _out(data, True)
        return 0
    print("```mermaid")
    print("flowchart TD")
    ident = {n.split(":")[0]: n.split(":")[0].upper() for n in data["nodes"]}
    label = {n.split(":")[0]: n.split(":")[0] + " — " + n.split(": ", 1)[1][:70] for n in data["nodes"]}
    for k in ident:
        print(f'  {ident[k]}["{label[k]}"]')
    for a, b in data["edges"]:
        print(f"  {ident[a]} --> {ident[b]}")
    print("```")
    return 0


def cmd_auto(args: argparse.Namespace) -> int:
    cfg = C.load()
    res = E.auto_profile(cfg, dry=args.dry_run)
    _out(res, args.json)
    return 0


def cmd_mcp_serve() -> int:
    """Minimal stdio MCP server (newline-delimited JSON-RPC)."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if method == "initialize":
            res: Any = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                        "serverInfo": {"name": "oc-opt", "version": "0.4.0"}}
        elif method == "tools/list":
            res = {"tools": [
                {"name": "oc_opt_status", "description": "Effective oc-opt status", "inputSchema": {"type": "object"}},
                {"name": "oc_opt_catalog", "description": "All optimization levers with current values", "inputSchema": {"type": "object"}},
                {"name": "oc_opt_advise", "description": "Ranked optimization findings", "inputSchema": {"type": "object"}},
            ]}
        elif method == "tools/call":
            name = (msg.get("params") or {}).get("name")
            cfg = C.load()
            if name == "oc_opt_status":
                data: Any = E.status(cfg)
            elif name == "oc_opt_catalog":
                data = [{k: lv.get(k) for k in ("id", "layer", "what", "saving", "risk")} for lv in E.all_levers()]
            elif name == "oc_opt_advise":
                data = Adv.advise(cfg)
            else:
                data = {"error": f"unknown tool {name}"}
            res = {"content": [{"type": "text", "text": json.dumps(data, default=str)}]}
        elif method in ("shutdown", "exit"):
            if mid is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {}}), flush=True)
            break
        else:
            if mid is None:
                continue
            res = {}
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}), flush=True)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="oc-opt", description="OpenCode optimization control plane (tokens, usage, cost, MCP, LSP, rorch, memory)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name: str, fn: Any) -> argparse.ArgumentParser:
        sp = sub.add_parser(name)
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        sp.set_defaults(fn=fn)
        return sp

    add("status", cmd_status)
    add("explain", cmd_explain)
    sp = add("catalog", cmd_catalog)
    sp.add_argument("--layer")
    sp.add_argument("--domain")
    sp = add("lever", cmd_lever)
    sp.add_argument("id")
    sp.add_argument("value", nargs="?")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--no-apply", action="store_true")
    sp = add("profile", cmd_profile)
    sp.add_argument("name")
    sp.add_argument("--layers")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--no-apply", action="store_true")
    sp = add("advise", cmd_advise)
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--no-ingest", action="store_true")
    add("capabilities", cmd_capabilities)
    sp = add("usage", cmd_usage)
    sp.add_argument("--by", choices=["agent", "model", "day", "tool", "session"])
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--no-ingest", action="store_true")
    add("peak", cmd_peak)
    sp = add("lsp", cmd_lsp)
    sp.add_argument("--top", type=int, default=20)
    sp = add("logs", cmd_logs)
    sp.add_argument("--full", action="store_true", help="scan the whole file and do not advance the offset")
    sp.add_argument("--top", type=int, default=15)
    add("audit", cmd_audit)
    sp = add("clean", cmd_clean)
    sp.add_argument("--days", type=int)
    sp.add_argument("--yes", action="store_true")
    sp = add("backup", cmd_backup)
    sp.add_argument("--restore", nargs="?", const="latest")
    sp = add("doctor", cmd_doctor)
    sp.add_argument("--deep", action="store_true", help="heartbeat, DCP levers, LSP, fresh log errors")
    sp = add("train", cmd_train)
    sp.add_argument("--no-vault", action="store_true")
    add("policy", cmd_policy)
    add("graph", cmd_graph)
    sp = add("auto", cmd_auto)
    sp.add_argument("--dry-run", action="store_true")
    sp = add("watch", cmd_watch)
    sp.add_argument("--interval", type=int)
    sp.add_argument("--once", action="store_true")
    sp.add_argument("--no-apply", action="store_true")
    sp.add_argument("--quiet", action="store_true")
    sp = sub.add_parser("mcp-serve")
    sp.set_defaults(fn=lambda _a: cmd_mcp_serve(), json=False)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.fn(args))
    except Exception as exc:  # noqa: BLE001
        if getattr(args, "json", False):
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
