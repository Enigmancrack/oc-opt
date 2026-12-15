"""LSP layer statistics: activator picks/activations vs daemon warms and diagnostics."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import adapters as A
from . import config as C

ACT_LOG = C.HOME / ".local" / "share" / "oc-lsp" / "lsp-activator.log"
DAEMON_LOG = C.HOME / ".local" / "share" / "oc-lsp" / "lsp-daemon.log"
ACTIVATOR_STATE = C.HOME / ".local" / "state" / "oc-lsp" / "activator.json"

PICK_RE = re.compile(r"pick=(\S+)")
WARM_RE = re.compile(r"^\[lsp-daemon\] warm (\S+) root=")
DIAG_RE = re.compile(r"^\[lsp-daemon\] (\S+) .* \d+ ms (\w+) diags=(\d+)")
DEAD_RE = re.compile(r"^\[lsp-daemon\] entry (\S+) spadl")


def _tail_lines(path: Path, max_bytes: int = 2_000_000) -> list[str]:
    if not path.exists():
        return []
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - max_bytes))
        data = fh.read()
    return data.decode("utf-8", errors="ignore").splitlines()


def stats() -> dict[str, Any]:
    picks: dict[str, int] = {}
    activations: dict[str, int] = {}
    for line in _tail_lines(ACT_LOG):
        m = PICK_RE.search(line)
        if not m:
            continue
        pick = m.group(1)
        picks[pick] = picks.get(pick, 0) + 1
        if "action=activate:" in line and pick != "-":
            activations[pick] = activations.get(pick, 0) + 1

    warms: dict[str, int] = {}
    diags: dict[str, int] = {}
    diag_fail: dict[str, int] = {}
    stops: dict[str, int] = {}
    for line in _tail_lines(DAEMON_LOG):
        m = WARM_RE.match(line)
        if m:
            warms[m.group(1)] = warms.get(m.group(1), 0) + 1
            continue
        m = DIAG_RE.match(line)
        if m:
            server, status = m.group(1), m.group(2)
            if status == "ok":
                diags[server] = diags.get(server, 0) + 1
            else:
                diag_fail[server] = diag_fail.get(server, 0) + 1
            continue
        m = DEAD_RE.match(line)
        if m:
            stops[m.group(1)] = stops.get(m.group(1), 0) + 1

    armed_now: dict[str, list[str]] = {}
    try:
        state = A.read_json(ACTIVATOR_STATE, {}) or {}
        for sid, sess in (state.get("sessions") or {}).items():
            armed_now[sid] = list(sess.get("armed") or [])
    except Exception:  # noqa: BLE001
        pass

    active: list[dict[str, Any]] = []
    code, out = A.run(["oc-lsp", "list", "--json"], timeout=10)
    if code == 0 and out:
        try:
            for entry in (json.loads(out) or {}).get("entries", []):
                active.append({"server": entry.get("server"), "root": entry.get("root"),
                               "requests": entry.get("requests", 0), "docs": entry.get("docs", 0)})
        except json.JSONDecodeError:
            pass

    servers = sorted((set(picks) | set(activations) | set(warms) | set(diags) | set(stops)) - {"-"})
    rows: list[dict[str, Any]] = []
    for s in servers:
        if s == "-":
            continue
        act = activations.get(s, 0)
        dg = diags.get(s, 0)
        rows.append({
            "server": s,
            "picks": picks.get(s, 0),
            "activations": act,
            "warms": warms.get(s, 0),
            "diags": dg,
            "diag_fail": diag_fail.get(s, 0),
            "stops": stops.get(s, 0),
            "used_rate": round(dg / act, 2) if act else None,
        })
    rows.sort(key=lambda r: (-r["activations"], r["server"]))
    unused = [r["server"] for r in rows if r["activations"] >= 3 and r["diags"] == 0]
    return {
        "prompts_with_pick": sum(v for k, v in picks.items() if k != "-"),
        "prompts_no_pick": picks.get("-", 0),
        "armed_now": armed_now,
        "active": active,
        "servers": rows,
        "unused": unused,
    }
