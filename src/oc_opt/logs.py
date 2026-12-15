"""OpenCode log health: aggregate ERROR/WARN lines, filter known-benign noise, track deltas."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config as C

LINE_RE = re.compile(r'^timestamp=(\S+) level=(\w+).*?(?:message|msg)="([^"]*)"')

# Known noise: network blips, MCP TTL churn, stale hooks. Kept visible in --full, not actionable.
BENIGN = {
    "Failed to fetch models.dev",
    "failed to load shared value",
    "background compaction failed",
    "mcp transport error",
    "mcp connection dropped",
    "mcp reconnect failed",
    "failed to list MCP resource templates",
    "session websocket connect failed; using http",
    "update check failed",
    "Azure deployments of models outside the catalog",
    "location still held after shutdown",
}


def _parse(text: str) -> dict[tuple[str, str], dict[str, Any]]:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if not m:
            continue
        ts, level, msg = m.groups()
        if level not in ("ERROR", "WARN"):
            continue
        key = (level, msg)
        row = out.get(key)
        if row is None:
            benign = any(msg == b or msg.startswith(b) for b in BENIGN)
            row = {"level": level, "message": msg, "count": 0, "last": ts, "benign": benign}
            out[key] = row
        row["count"] += 1
        if ts > row["last"]:
            row["last"] = ts
    return out


def _rows(groups: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(groups.values(), key=lambda r: (r["benign"], -r["count"], r["message"]))


def load_state() -> dict[str, Any]:
    try:
        return json.loads(C.LOG_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: dict[str, Any]) -> None:
    C.ensure_state()
    C.atomic_write(C.LOG_STATE_FILE, json.dumps(state, indent=2))


def scan(update: bool = True, full: bool = False) -> dict[str, Any]:
    """Aggregate ERROR/WARN messages from opencode.log.

    Default: only lines after the stored byte offset (delta), then advance the offset.
    full=True: scan the whole file and do not touch the stored offset.
    """
    path: Path = C.OPENCODE_LOG
    if not path.exists():
        return {"file": str(path), "missing": True, "new": [], "total": {"ERROR": 0, "WARN": 0},
                "actionable": 0, "benign": 0}

    state = load_state()
    size = path.stat().st_size
    offset = 0 if full else int(state.get("offset", 0) or 0)
    if not full and offset > size:
        offset = 0  # rotated or truncated
    with open(path, "rb") as fh:
        fh.seek(offset)
        chunk = fh.read()
        end = fh.tell()
    groups = _parse(chunk.decode("utf-8", errors="ignore"))
    rows = _rows(groups)
    actionable = [r for r in rows if not r["benign"]]
    benign = [r for r in rows if r["benign"]]
    result: dict[str, Any] = {
        "file": str(path),
        "full": full,
        "since_offset": offset,
        "bytes_read": len(chunk),
        "scanned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "new": rows,
        "total": {
            "ERROR": sum(r["count"] for r in rows if r["level"] == "ERROR"),
            "WARN": sum(r["count"] for r in rows if r["level"] == "WARN"),
        },
        "actionable": len(actionable),
        "benign_messages": len(benign),
        "actionable_counts": {r["message"]: r["count"] for r in actionable},
    }
    if update and not full:
        _save_state({
            "offset": end,
            "size": size,
            "updated": int(time.time()),
            "last_scan": result["scanned_at"],
            "actionable_counts": result["actionable_counts"],
        })
    return result
