"""Configuration, paths, tariff model and peak windows for oc-opt."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import tomlkit

HOME = Path.home()
CFG_DIR = HOME / ".config" / "oc-opt"
CFG_FILE = CFG_DIR / "config.toml"
STATE_DIR = HOME / ".local" / "state" / "oc-opt"
DB_FILE = STATE_DIR / "metrics.sqlite"
BACKUP_DIR = STATE_DIR / "backups"
LOCK_FILE = STATE_DIR / "lock"
EVENTS_LOG = STATE_DIR / "events.jsonl"

OPENCODE_CFG = HOME / ".config" / "opencode"
MANIFEST_FILE = OPENCODE_CFG / "doctrine" / "manifest.json"
DCP_FILE = OPENCODE_CFG / "dcp.jsonc"
OPENCODE_JSON = OPENCODE_CFG / "opencode.json"
MCP_DIR = HOME / ".config" / "oc-mcp"
MCP_CONFIG = MCP_DIR / "config.json"
MCP_SERVERS = MCP_DIR / "servers.json"
MCP_INTENTS = MCP_DIR / "intents.json"
LSP_DIR = HOME / ".config" / "oc-lsp"
LSP_SERVERS = LSP_DIR / "servers.json"
LSP_INTENTS = LSP_DIR / "intents.json"
RORCH_CFG = HOME / ".config" / "rorch" / "config.toml"
OPENCODE_DB = HOME / ".local" / "share" / "opencode" / "opencode.db"
OPENCODE_LOG = HOME / ".local" / "share" / "opencode" / "log" / "opencode.log"
LOG_STATE_FILE = STATE_DIR / "logs.json"
HEARTBEAT_FILE = STATE_DIR / "daemon.json"
USAGE_LATEST = HOME / ".local" / "state" / "oc-usage" / "latest.json"
PLUGINS_DIR = OPENCODE_CFG / "plugins"

DEFAULT_CONFIG: dict[str, Any] = {
    "profile": "balance",
    "auto_profile": True,
    "budgets": {
        "context_tokens": 50_000,
        "reasoning_share": 0.20,
        "peak_share": 0.05,
        "tool_output_lines": 50,
        "tool_output_bytes": 1500,
        "max_active_mcp": 2,
        "mcp_ttl_minutes": 2,
    },
    "tariff": {
        "peak_windows_utc": [[60, 240], [360, 600]],
        "peak_weekdays_only": True,
        "cache_hit_offpeak": 0.003,
        "cache_hit_peak": 0.006,
        "cache_miss_offpeak": 0.15,
        "cache_miss_peak": 0.30,
        "output_offpeak": 0.60,
        "output_peak": 1.20,
    },
    "mcp": {
        "always": ["enigma-memory"],
    },
    "lsp": {
        "servers": {},
    },
    "daemon": {
        "interval_seconds": 900,
        "phase": "0",
    },
    "levers": {},
}


@dataclass
class Config:
    doc: Any
    data: dict[str, Any] = field(default_factory=dict)

    def get(self, path: str, default: Any = None) -> Any:
        cur: Any = self.doc
        for part in path.split("."):
            if hasattr(cur, "get") and part in cur:
                cur = cur[part]
            else:
                return default
        return _plain(cur)

    def set(self, path: str, value: Any) -> None:
        parts = path.split(".")
        cur = self.doc
        for part in parts[:-1]:
            if part not in cur or not hasattr(cur[part], "get"):
                cur[part] = tomlkit.table()
            cur = cur[part]
        cur[parts[-1]] = value

    def save(self) -> None:
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        CFG_FILE.write_text(tomlkit.dumps(self.doc), encoding="utf-8")


def _plain(v: Any) -> Any:
    if hasattr(v, "unwrap"):
        return v.unwrap()
    return v


def merge_defaults(doc: Any, defaults: dict[str, Any]) -> None:
    for k, v in defaults.items():
        if k not in doc:
            doc[k] = tomlkit.item(v)
        elif isinstance(v, dict) and hasattr(doc[k], "get"):
            merge_defaults(doc[k], v)


def load() -> Config:
    if CFG_FILE.exists():
        doc = tomlkit.parse(CFG_FILE.read_text(encoding="utf-8"))
        changed = not doc  # type: ignore[truthy-bool]
        merge_defaults(doc, DEFAULT_CONFIG)
        if changed:
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            CFG_FILE.write_text(tomlkit.dumps(doc), encoding="utf-8")
    else:
        doc = tomlkit.parse(tomlkit.dumps(DEFAULT_CONFIG))
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        CFG_FILE.write_text(tomlkit.dumps(doc), encoding="utf-8")
    data = _plain(doc)
    return Config(doc=doc, data=data)


def is_peak(dt: datetime, cfg: Config) -> bool:
    dt = dt.astimezone(timezone.utc)
    if cfg.get("tariff.peak_weekdays_only", True) and dt.weekday() >= 5:
        return False
    minute = dt.hour * 60 + dt.minute
    for start, end in cfg.get("tariff.peak_windows_utc", [[60, 240], [360, 600]]):
        if start <= minute < end:
            return True
    return False


def price_per_million(kind: str, peak: bool, cfg: Config) -> float:
    """kind: cache_hit | cache_miss | output"""
    key = f"{kind}_{'peak' if peak else 'offpeak'}"
    return float(cfg.get(f"tariff.{key}", 0.0))


def cost_usd(
    cfg: Config,
    cache_hit: int,
    cache_miss: int,
    output: int,
    peak: bool,
) -> float:
    hit = cache_hit * price_per_million("cache_hit", peak, cfg)
    miss = cache_miss * price_per_million("cache_miss", peak, cfg)
    out = output * price_per_million("output", peak, cfg)
    return (hit + miss + out) / 1_000_000


def next_peak_change(now: datetime, cfg: Config) -> tuple[bool, int]:
    """Return (is_peak_now, seconds_until_boundary)."""
    now = now.astimezone(timezone.utc)
    peak = is_peak(now, cfg)
    for delta in range(1, 24 * 60 + 1):
        t = now.timestamp() + delta * 60
        if is_peak(datetime.fromtimestamp(t, timezone.utc), cfg) != peak:
            return peak, delta * 60
    return peak, 0


def ensure_state() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def stale_managers() -> dict[str, str]:
    """Detect obsolete managers that oc-opt replaces. Read-only."""
    import subprocess

    out: dict[str, str] = {}
    legacy_opt = HOME / ".config" / "opencode" / "opt.json"
    if legacy_opt.exists():
        out["opt.json"] = str(legacy_opt) + " (replaced by ~/.config/oc-opt/config.toml)"
    for unit in ("oc-autotune.timer", "oc-autotune.service"):
        try:
            rc = subprocess.run(["systemctl", "--user", "is-enabled", unit], capture_output=True, text=True, timeout=5)
            if rc.returncode == 0 and rc.stdout.strip() == "enabled":
                out[unit] = f"systemd user unit {unit} is enabled"
        except OSError:
            pass
    return out
