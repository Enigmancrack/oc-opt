"""Metrics store: SQLite mirror of opencode.db usage plus oc-usage snapshots."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config as C

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  parent_id TEXT,
  title TEXT,
  agent TEXT,
  model TEXT,
  created_ms INTEGER,
  updated_ms INTEGER,
  archived_ms INTEGER,
  tokens_input INTEGER,
  tokens_output INTEGER,
  tokens_reasoning INTEGER,
  tokens_cache_read INTEGER,
  tokens_cache_write INTEGER,
  cost_usd REAL,
  cost_peak_usd REAL,
  is_peak INTEGER,
  directory TEXT
);
CREATE TABLE IF NOT EXISTS tool_calls (
  session_id TEXT, tool TEXT, calls INTEGER NOT NULL,
  PRIMARY KEY (session_id, tool)
);
CREATE TABLE IF NOT EXISTS events (
  ts TEXT, kind TEXT, detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_ms);
CREATE INDEX IF NOT EXISTS idx_tool_calls_tool ON tool_calls(tool);
"""


def connect() -> sqlite3.Connection:
    C.ensure_state()
    conn = sqlite3.connect(C.DB_FILE)
    conn.executescript(SCHEMA)
    return conn


def _peak_for_ms(ms: int | None, cfg: C.Config) -> bool:
    if not ms:
        return False
    return C.is_peak(datetime.fromtimestamp(ms / 1000, timezone.utc), cfg)


def _model_id(raw: Any) -> str:
    if not raw:
        return ""
    try:
        obj = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return str(raw)
    if isinstance(obj, dict):
        return f"{obj.get('providerID', '')}/{obj.get('id', '')}".strip("/")
    return str(obj)


def ingest(cfg: C.Config) -> dict[str, Any]:
    if not C.OPENCODE_DB.exists():
        return {"ok": False, "error": f"missing {C.OPENCODE_DB}"}
    src = sqlite3.connect(f"file:{C.OPENCODE_DB}?mode=ro", uri=True)
    dst = connect()
    rows = src.execute(
        "SELECT id, parent_id, title, agent, model, time_created, time_updated, time_archived,"
        " tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, directory"
        " FROM session_v2"
    ).fetchall()
    sessions = []
    for r in rows:
        peak = _peak_for_ms(r[6], cfg)
        tok_in = (r[8] or 0) + (r[11] or 0)  # cache misses counted as input
        cache_hit = r[11] or 0
        # tokens_input in opencode already includes cached read; treat non-cached as miss
        cache_miss = max(0, (r[8] or 0) - cache_hit)
        output = (r[9] or 0) + (r[10] or 0)
        cost = C.cost_usd(cfg, cache_hit, cache_miss, output, peak)
        cost_peak = C.cost_usd(cfg, cache_hit, cache_miss, output, True)
        sessions.append((
            r[0], r[1], r[2], r[3], _model_id(r[4]), r[5], r[6], r[7],
            r[8] or 0, r[9] or 0, r[10] or 0, r[11] or 0, r[12] or 0,
            cost, cost_peak, int(peak), r[13],
        ))
    dst.executemany(
        "INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", sessions
    )
    # tool aggregation
    dst.execute("DELETE FROM tool_calls")
    tool_rows: dict[tuple[str, str], int] = {}
    for sid, data in src.execute("SELECT session_id, data FROM session_part WHERE type='tool'"):
        try:
            name = json.loads(data).get("name")
        except (json.JSONDecodeError, AttributeError):
            name = None
        if name:
            key = (sid, str(name))
            tool_rows[key] = tool_rows.get(key, 0) + 1
    dst.executemany("INSERT INTO tool_calls VALUES (?,?,?)", [(a, b, n) for (a, b), n in tool_rows.items()])
    src.close()
    meta = {
        "ingested_at": datetime.now(timezone.utc).isoformat(),
        "sessions": str(len(sessions)),
    }
    for k, v in meta.items():
        dst.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, v))
    if C.USAGE_LATEST.exists():
        try:
            latest = json.loads(C.USAGE_LATEST.read_text(encoding="utf-8"))
            dst.execute("INSERT OR REPLACE INTO meta VALUES ('usage_latest', ?)", (json.dumps(latest),))
        except json.JSONDecodeError:
            pass
    dst.commit()
    dst.close()
    return {"ok": True, **meta}


def log_event(kind: str, detail: str) -> None:
    conn = connect()
    conn.execute("INSERT INTO events VALUES (?,?,?)", (datetime.now(timezone.utc).isoformat(), kind, detail))
    conn.commit()
    conn.close()


def _query(conn: sqlite3.Connection, sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute(sql, args).fetchall()


def summary(cfg: C.Config) -> dict[str, Any]:
    conn = connect()
    row = conn.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(cost_usd),0) cost, COALESCE(SUM(cost_peak_usd),0) peak,"
        " COALESCE(SUM(tokens_cache_read),0) cache_hit, COALESCE(SUM(tokens_input)-tokens_cache_read,0) dummy"
        " FROM sessions"
    ).fetchone()
    n, cost, peak = row[0], row[1], row[2]
    tools = conn.execute("SELECT COALESCE(SUM(calls),0) FROM tool_calls").fetchone()[0]
    archived = conn.execute("SELECT COUNT(*) FROM sessions WHERE archived_ms IS NOT NULL").fetchone()[0]
    visible_rorch = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE archived_ms IS NULL AND (title LIKE 'rorch:%' OR title LIKE '[rorch] %')"
    ).fetchone()[0]
    avg_ctx = None
    try:
        latest = json.loads(conn.execute("SELECT value FROM meta WHERE key='usage_latest'").fetchone()[0])
        for key in ("avg_ctx", "avg_context", "avgContext"):
            if isinstance(latest, dict) and isinstance(latest.get(key), (int, float)):
                avg_ctx = latest[key]
                break
        if avg_ctx is None and isinstance(latest, dict):
            for k, v in latest.items():
                if "avg" in k and "ctx" in k and isinstance(v, (int, float)):
                    avg_ctx = v
                    break
    except (TypeError, json.JSONDecodeError):
        pass
    sums = conn.execute("SELECT COALESCE(SUM(tokens_input),0) ti, COALESCE(SUM(tokens_output),0) to_, COALESCE(SUM(tokens_reasoning),0) tr, COALESCE(SUM(tokens_cache_read),0) tc FROM sessions").fetchone()
    ti, to_, tr, tc = (int(x or 0) for x in sums)
    out = {
        "sessions_total": n,
        "sessions_archived": archived,
        "visible_rorch_sessions": visible_rorch,
        "tool_calls": tools,
        "est_cost_usd": round(cost, 4),
        "est_cost_if_peak_usd": round(peak, 4),
        "peak_share_est": round((peak - cost) / peak, 4) if peak > 0 else 0.0,
        "avg_context_tokens": avg_ctx,
        "tokens_input": ti,
        "tokens_output": to_,
        "tokens_reasoning": tr,
        "tokens_cache_read": tc,
        "reasoning_share": round(tr / to_, 4) if to_ > 0 else 0.0,
        "budgets": cfg.get("budgets"),
    }
    conn.close()
    return out


def by(dimension: str, limit: int = 20) -> list[dict[str, Any]]:
    conn = connect()
    if dimension in ("agent", "model", "day"):
        expr = {
            "agent": "COALESCE(agent,'?')",
            "model": "COALESCE(model,'?')",
            "day": "strftime('%Y-%m-%d', updated_ms/1000, 'unixepoch')",
        }[dimension]
        rows = _query(
            conn,
            f"SELECT {expr} k, COUNT(*) sessions, SUM(tokens_input) input, SUM(tokens_output) output,"
            " SUM(tokens_reasoning) reasoning, SUM(tokens_cache_read) cache_read,"
            " SUM(cost_usd) cost FROM sessions GROUP BY k ORDER BY cost DESC LIMIT ?",
            (limit,),
        )
    elif dimension == "tool":
        rows = _query(
            conn,
            "SELECT tool k, SUM(calls) calls, COUNT(DISTINCT session_id) sessions"
            " FROM tool_calls GROUP BY tool ORDER BY calls DESC LIMIT ?",
            (limit,),
        )
    elif dimension == "session":
        rows = _query(
            conn,
            "SELECT id k, title, agent, model, tokens_input input, tokens_output output,"
            " tokens_reasoning reasoning, cost_usd cost, updated_ms FROM sessions"
            " ORDER BY cost_usd DESC LIMIT ?",
            (limit,),
        )
    else:
        conn.close()
        raise ValueError(f"unknown dimension: {dimension} (agent|model|day|tool|session)")
    out = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in dict(r).items()} for r in rows]
    conn.close()
    return out


def tool_usage() -> dict[str, int]:
    conn = connect()
    rows = conn.execute("SELECT tool, SUM(calls) FROM tool_calls GROUP BY tool").fetchall()
    conn.close()
    return {r[0]: int(r[1]) for r in rows}


def old_archived_rorch(cfg: "C.Config", days: int) -> int:
    cutoff_ms = int(__import__("time").time() * 1000) - days * 86400 * 1000
    conn = connect()
    row = conn.execute(
        "SELECT COUNT(*) c FROM sessions WHERE archived_ms IS NOT NULL AND updated_ms < ?"
        " AND (title LIKE 'rorch:%' OR title LIKE '[rorch] %')",
        (cutoff_ms,),
    ).fetchone()
    conn.close()
    return int(row[0]) if row else 0
