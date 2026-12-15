"""Lever read/write engine: generic get/set over every managed config surface."""

from __future__ import annotations

import json
import re
from typing import Any

from . import adapters as A
from . import config as C
from . import model as M

LSP_DISABLED_FILE = C.STATE_DIR / "lsp-disabled.json"


class LeverError(RuntimeError):
    pass


def _coerce(type_name: str, value: Any) -> Any:
    if type_name == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if type_name == "int":
        return int(str(value).strip())
    return str(value)


def _nested_get(data: Any, path: list[str]) -> Any:
    cur = data
    for p in path:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def _nested_set(data: dict[str, Any], path: list[str], value: Any) -> None:
    cur = data
    for p in path[:-1]:
        cur = cur.setdefault(p, {})
    cur[path[-1]] = value


# ------------------------------------------------------------------ manifest

def _manifest_cfg() -> dict[str, Any]:
    doc = A.read_json(C.MANIFEST_FILE, {})
    return doc.get("config", {}) if isinstance(doc, dict) else {}


def manifest_get(path: list[str]) -> Any:
    return _nested_get(_manifest_cfg(), path[1:])


def manifest_set(path: list[str], value: Any, apply_now: bool = True) -> tuple[Any, Any, list[str]]:
    doc = A.read_json(C.MANIFEST_FILE, {})
    if not doc:
        raise LeverError(f"manifest missing: {C.MANIFEST_FILE}")
    old = _nested_get(doc.get("config", {}), path[1:])
    _nested_set(doc, path, value)
    notes: list[str] = []
    C.ensure_state()
    A.backup([C.MANIFEST_FILE, C.OPENCODE_JSON], "manifest")
    A.write_json(C.MANIFEST_FILE, doc)
    if apply_now:
        ok, out = A.apply_manifest()
        notes.append("opencode-doctrine apply: " + ("ok" if ok else f"FAILED: {out[:200]}"))
    return old, value, notes


def _manifest_doc_set(path: list[str], value: Any, apply_now: bool = True) -> tuple[Any, Any, list[str]]:
    return manifest_set(["config", *path], value, apply_now)


# ------------------------------------------------------------------ dcp

def _dcp_resolve(spec: str | list[str]) -> list[str]:
    """Return the exact object path of a DCP lever inside dcp.jsonc."""
    if isinstance(spec, list):
        return spec
    doc = A.read_jsonc(C.DCP_FILE)
    if not isinstance(doc, dict):
        return ["compress", spec]
    compress = doc.get("compress")
    if isinstance(compress, dict) and spec in compress:
        return ["compress", spec]
    if spec in doc:
        return [spec]
    return ["compress", spec]


def _dcp_get(spec: str | list[str]) -> Any:
    path = spec if isinstance(spec, list) else _dcp_resolve(spec)
    return _nested_get(A.read_jsonc(C.DCP_FILE), path)


def _dcp_set(spec: str | list[str], value: Any) -> tuple[Any, Any, list[str]]:
    path = spec if isinstance(spec, list) else _dcp_resolve(spec)
    old = _dcp_get(path)
    if old == value and isinstance(old, bool) == isinstance(value, bool):
        return old, value, []
    A.backup([C.DCP_FILE], "dcp")
    if not A.set_jsonc_path(C.DCP_FILE, path, value):
        raise LeverError(f"dcp key not found: {'.'.join(path)}")
    if _dcp_get(path) != value:
        raise LeverError(f"dcp key write mismatch: {'.'.join(path)}")
    return old, value, []


def _dcp_limit_get(which: str) -> Any:
    doc = A.read_jsonc(C.DCP_FILE)
    return (((doc.get("compress") or {}).get(which) or {}).get(M.DCP_MODEL))


def _dcp_limit_set(which: str, value: int) -> tuple[Any, Any, list[str]]:
    old = _dcp_limit_get(which)
    raw = C.DCP_FILE.read_text(encoding="utf-8")
    m = re.search(r'"%s"\s*:\s*\{([^}]*)\}' % re.escape(which), raw)
    if not m:
        raise LeverError(f"dcp block not found: {which}")
    body = m.group(1)
    pat = re.compile(r'("%s"\s*:\s*)(\d+)' % re.escape(M.DCP_MODEL))
    m2 = pat.search(body)
    if not m2:
        raise LeverError(f"dcp model not found in {which}: {M.DCP_MODEL}")
    new_body = body[: m2.start(2)] + str(int(value)) + body[m2.end(2):]
    if new_body != body:
        A.backup([C.DCP_FILE], "dcp")
        raw = raw[: m.start(1)] + new_body + raw[m.end(1):]
        C.atomic_write(C.DCP_FILE, raw)
    return old, int(value), []


# ------------------------------------------------------------------ other files

def _mcp_get(key: str) -> Any:
    return A.read_json(C.MCP_CONFIG, {}).get(key)


def _mcp_set(key: str, value: Any) -> tuple[Any, Any, list[str]]:
    doc = A.read_json(C.MCP_CONFIG, {})
    old = doc.get(key)
    if old != value:
        A.backup([C.MCP_CONFIG], "mcp")
        doc[key] = value
        A.write_json(C.MCP_CONFIG, doc)
    return old, value, []


def _rorch_get(path: str) -> Any:
    doc = A.read_toml(C.RORCH_CFG)
    cur: Any = doc
    for p in path.split("."):
        if hasattr(cur, "get") and p in cur:
            cur = cur[p]
        else:
            return None
    return cur.unwrap() if hasattr(cur, "unwrap") else cur


def _rorch_set(path: str, value: Any) -> tuple[Any, Any, list[str]]:
    doc = A.read_toml(C.RORCH_CFG)
    old = _rorch_get(path)
    parts = path.split(".")
    cur = doc
    for p in parts[:-1]:
        if p not in cur:
            import tomlkit
            cur[p] = tomlkit.table()
        cur = cur[p]
    if old != value:
        A.backup([C.RORCH_CFG], "rorch")
        cur[parts[-1]] = value
        A.write_toml(C.RORCH_CFG, doc)
    return old, value, []


def _lsp_parked() -> dict[str, Any]:
    return A.read_json(LSP_DISABLED_FILE, {})


def _lsp_servers() -> dict[str, Any]:
    return A.read_json(C.LSP_SERVERS, {})


def _sync_mcp_always(cfg: C.Config) -> None:
    always = cfg.get("mcp.always", ["enigma-memory"])
    doc = A.read_json(C.MCP_CONFIG, {})
    if doc.get("always") != always:
        A.backup([C.MCP_CONFIG], "mcp-always")
        doc["always"] = always
        A.write_json(C.MCP_CONFIG, doc)


def _cfg_path_get(cfg: C.Config, path: str, default: Any = None) -> Any:
    val = cfg.get(path, None)
    if val is None:
        default = M.DEFAULTS.get(path, default)
        return default
    return val


# ------------------------------------------------------------------ public

def dynamic_levers() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    servers = list(_lsp_servers().keys())
    parked = list(_lsp_parked().keys())
    for name in sorted(set(servers) | set(parked)):
        out.append({
            "id": f"lsp.server.{name}", "layer": "lsp", "kind": "lsp_toggle",
            "server": name,
            "what": f"Enable or disable the {name} language server.",
            "profiles": {"eco": None, "balance": None, "turbo": None},
            "saving": "disabled servers cost nothing", "risk": "medium",
            "metrics": ["lsp_used"], "rules": ["parked servers live in lsp-disabled.json"],
        })
    mcp_servers = A.read_json(C.MCP_SERVERS, {})
    blocked = set(A.read_json(C.MCP_CONFIG, {}).get("blocked", []) or [])
    for name in sorted(mcp_servers.keys()):
        if name in ("enigma-memory",):
            continue
        out.append({
            "id": f"mcp.server.{name}", "layer": "mcp", "kind": "mcp_toggle",
            "server": name, "enabled": name not in blocked,
            "what": f"Allow the {name} MCP server to be activated by intent.",
            "profiles": {"eco": None, "balance": None, "turbo": None},
            "saving": "blocked servers never add tool schemas", "risk": "low",
            "metrics": ["mcp_active"], "rules": ["blocked list in oc-mcp config"],
        })
    return out


def all_levers() -> list[dict[str, Any]]:
    return [*M.LEVERS, *dynamic_levers()]


def find_lever(lever_id: str) -> dict[str, Any]:
    for lv in all_levers():
        if lv["id"] == lever_id:
            return lv
    raise LeverError(f"unknown lever: {lever_id}")


def get_value(lever_id: str, cfg: C.Config) -> Any:
    lv = find_lever(lever_id)
    kind = lv["kind"]
    if kind == "manifest":
        return manifest_get(lv["path"])
    if kind == "dcp":
        return _dcp_get(lv.get("path") or lv["key"])
    if kind == "dcp_model_limit":
        return _dcp_limit_get(lv["which"])
    if kind == "agent_variants":
        tun = _manifest_cfg().get("agent_tunables", {}) or {}
        vals = sorted({str(v.get("variant")) for v in tun.values() if isinstance(v, dict) and v.get("variant")})
        if not vals:
            return None
        return vals[0] if len(vals) == 1 else "mixed:" + ",".join(vals)
    if kind == "mcp_config":
        return _mcp_get(lv["key"])
    if kind == "config_list":
        return _cfg_path_get(cfg, lv["path"], [])
    if kind == "config_int":
        return _cfg_path_get(cfg, lv["path"], 0)
    if kind == "config_bool":
        return bool(_cfg_path_get(cfg, lv["path"], False))
    if kind == "rorch":
        return _rorch_get(lv["path"])
    if kind == "lsp_servers":
        parked = _lsp_parked()
        return [s for s in _lsp_servers() if s not in parked]
    if kind == "lsp_toggle":
        return lv["server"] in _lsp_servers() and lv["server"] not in _lsp_parked()
    if kind == "mcp_toggle":
        return lv["server"] not in set(A.read_json(C.MCP_CONFIG, {}).get("blocked", []) or [])
    raise LeverError(f"unsupported kind: {kind}")


def set_value(lever_id: str, value: Any, cfg: C.Config, apply_now: bool = True, dry: bool = False) -> dict[str, Any]:
    lv = find_lever(lever_id)
    kind = lv["kind"]
    old: Any = get_value(lever_id, cfg)
    if "type" in lv and not isinstance(value, bool) or kind.endswith(("config_int", "config_bool", "rorch")):
        if kind == "rorch":
            value = _coerce(lv["type"], value)
        elif kind == "config_int":
            value = int(value)
        elif kind == "config_bool":
            value = _coerce("bool", value)
        elif kind == "manifest" and lv["type"] in ("int", "bool"):
            value = _coerce(lv["type"], value)
    if kind == "mcp_config":
        value = int(value)
    if kind == "dcp_model_limit":
        value = int(value)
    if kind == "dcp":
        if lv.get("type") == "bool":
            value = _coerce("bool", value)
        elif lv.get("type") == "int":
            value = _coerce("int", value)
    res: dict[str, Any] = {"id": lever_id, "old": old, "new": value, "changed": old != value, "notes": []}
    if dry or old == value:
        return res
    notes: list[str] = []
    old2 = old
    if kind == "manifest":
        old2, _, notes = manifest_set(lv["path"], value, apply_now)
    elif kind == "dcp":
        old2, _, notes = _dcp_set(lv.get("path") or lv["key"], value)
    elif kind == "dcp_model_limit":
        old2, _, notes = _dcp_limit_set(lv["which"], value)
    elif kind == "agent_variants":
        doc = A.read_json(C.MANIFEST_FILE, {})
        tun = doc.setdefault("config", {}).setdefault("agent_tunables", {})
        for name in list(tun.keys()):
            if isinstance(tun[name], dict):
                tun[name]["variant"] = value
        for name in ("plan", "vault-researcher", "recon-researcher"):
            tun.setdefault(name, {})["variant"] = value if value != "high" else "low"
        C.ensure_state()
        A.backup([C.MANIFEST_FILE, C.OPENCODE_JSON], "reasoning")
        A.write_json(C.MANIFEST_FILE, doc)
        if apply_now:
            ok, out = A.apply_manifest()
            notes.append("opencode-doctrine apply: " + ("ok" if ok else f"FAILED: {out[:200]}"))
    elif kind == "mcp_config":
        _, _, notes = _mcp_set(lv["key"], value)
    elif kind == "config_list":
        cfg.set(lv["path"], value)
        cfg.save()
        _sync_mcp_always(cfg)
    elif kind == "config_int":
        cfg.set(lv["path"], int(value))
        cfg.save()
    elif kind == "config_bool":
        cfg.set(lv["path"], bool(value))
        cfg.save()
    elif kind == "rorch":
        _, _, notes = _rorch_set(lv["path"], value)
    elif kind == "lsp_servers":
        wanted = set(value if isinstance(value, list) else json.loads(str(value)))
        servers = _lsp_servers()
        parked = _lsp_parked()
        A.backup([C.LSP_SERVERS, LSP_DISABLED_FILE], "lsp")
        for name in list(servers.keys()):
            if name not in wanted and name not in parked:
                parked[name] = servers.pop(name)
        for name in list(parked.keys()):
            if name in wanted:
                servers[name] = parked.pop(name)
        A.write_json(C.LSP_SERVERS, servers)
        A.write_json(LSP_DISABLED_FILE, parked)
    elif kind == "lsp_toggle":
        name = lv["server"]
        servers = _lsp_servers()
        parked = _lsp_parked()
        on = _coerce("bool", value)
        A.backup([C.LSP_SERVERS, LSP_DISABLED_FILE], "lsp-toggle")
        if on and name in parked:
            servers[name] = parked.pop(name)
        elif not on and name in servers:
            parked[name] = servers.pop(name)
        A.write_json(C.LSP_SERVERS, servers)
        A.write_json(LSP_DISABLED_FILE, parked)
    elif kind == "mcp_toggle":
        doc = A.read_json(C.MCP_CONFIG, {})
        blocked = set(doc.get("blocked", []) or [])
        on = _coerce("bool", value)
        if on:
            blocked.discard(lv["server"])
        else:
            blocked.add(lv["server"])
        A.backup([C.MCP_CONFIG], "mcp-toggle")
        doc["blocked"] = sorted(blocked)
        A.write_json(C.MCP_CONFIG, doc)
    else:
        raise LeverError(f"unsupported kind: {kind}")
    res["old"] = old2
    res["notes"] = notes
    return res


def profile_apply(name: str, cfg: C.Config, apply_now: bool = True, dry: bool = False, only_layers: set[str] | None = None) -> list[dict[str, Any]]:
    if name not in M.profile_names():
        raise LeverError(f"unknown profile: {name} (choose {', '.join(M.profile_names())})")
    results: list[dict[str, Any]] = []
    for lv in M.LEVERS:
        target = (lv.get("profiles") or {}).get(name)
        if target is None:
            continue
        if only_layers and lv["layer"] not in only_layers:
            continue
        results.append(set_value(lv["id"], target, cfg, apply_now=apply_now, dry=dry))
    if not dry:
        cfg.set("profile", name)
        cfg.save()
    return results


def status(cfg: C.Config) -> dict[str, Any]:
    levers = []
    for lv in all_levers():
        try:
            val = get_value(lv["id"], cfg)
        except LeverError as exc:
            val = f"error: {exc}"
        levers.append({"id": lv["id"], "layer": lv["layer"], "value": val})
    return {"profile": cfg.get("profile"), "budgets": cfg.get("budgets"), "levers": levers}


def auto_profile(cfg: C.Config, now: Any = None, dry: bool = False) -> dict[str, Any]:
    """Choose profile from tariff tier + policy: peak -> eco, off-peak -> balance."""
    from datetime import datetime, timezone

    now = now or datetime.now(timezone.utc)
    peak = C.is_peak(now, cfg)
    target = "eco" if peak else "balance"
    current = cfg.get("profile")
    if current == target:
        return {"changed": False, "target": target, "peak": peak, "applied": []}
    applied = profile_apply(target, cfg, apply_now=True, dry=dry)
    return {"changed": any(a.get("changed") for a in applied) or current != target,
            "target": target, "peak": peak, "applied": [a for a in applied if a.get("changed")]}
