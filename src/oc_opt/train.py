"""Training + quantization pipeline for oc-opt.

Sources:
  * ~/.local/state/oc-opt/metrics.sqlite  (session/token/tool usage mirror)
  * ~/.cache/enigma-vector-shadow/vectors.db (enigma vector system: vault chunks)
  * ~/.local/share/enigma/datasets/*.jsonl    (vector system eval / retrieval logs)

Output (deployed into oc-opt):
  * ~/.config/oc-opt/policy.json — int8-quantized logistic risk model + quantized
    per-agent risk table + quantile budgets, consumed by advise/status/daemon.
  * ~/.local/state/oc-opt/vault-int8.npz — int8 scalar-quantized vault embeddings
    (4x smaller than float32) for offline use.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import config as C

POLICY_FILE = C.CFG_DIR / "policy.json"
VAULT_DB = C.HOME / ".cache" / "enigma-vector-shadow" / "vectors.db"
VAULT_INT8 = C.STATE_DIR / "vault-int8.npz"
ENIGMA_DATASETS = C.HOME / ".local" / "share" / "enigma" / "datasets"
FEATURES = ["log_input", "log_output", "reasoning_ratio", "cache_read_ratio", "is_peak"]


def _sessions() -> list[dict[str, Any]]:
    conn = sqlite3.connect(C.DB_FILE)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, agent, model, tokens_input, tokens_output, tokens_reasoning,"
        " tokens_cache_read, cost_usd, is_peak FROM sessions"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _feature_row(s: dict[str, Any]) -> list[float]:
    inp = max(1, int(s.get("tokens_input") or 0))
    out = max(1, int(s.get("tokens_output") or 0))
    reas = max(0, int(s.get("tokens_reasoning") or 0))
    cache = max(0, int(s.get("tokens_cache_read") or 0))
    return [
        float(np.log1p(inp)),
        float(np.log1p(out)),
        float(min(1.0, reas / max(1, out))),
        float(cache / max(1, inp + cache)),
        float(int(s.get("is_peak") or 0)),
    ]


def _quantize_int8(w: np.ndarray) -> tuple[list[int], float, float]:
    """Symmetric per-tensor int8: q = round(w / scale) clipped to [-127, 127]."""
    scale = float(np.max(np.abs(w)) / 127.0) if w.size else 1.0
    if scale == 0:
        scale = 1.0
    q = np.clip(np.round(w / scale), -127, 127).astype(int)
    return [int(v) for v in q], scale, 0.0


def _dequantize_int8(q: list[int], scale: float, zero: float) -> np.ndarray:
    return (np.array(q, dtype=np.float32) - zero) * scale


def _train_logistic(x: np.ndarray, y: np.ndarray, epochs: int = 400, lr: float = 0.15) -> tuple[np.ndarray, float]:
    n, d = x.shape
    w = np.zeros(d, dtype=np.float64)
    b = 0.0
    for _ in range(epochs):
        z = x @ w + b
        p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
        err = p - y
        w -= lr * (x.T @ err) / n
        b -= lr * float(err.mean())
    return w.astype(np.float32), float(b)


def _vault_data() -> tuple[dict[str, Any], dict[str, Any]]:
    """Read vector system: chunk stats + int8-quantized embeddings."""
    info: dict[str, Any] = {"present": False}
    payload: dict[str, Any] = {}
    if not VAULT_DB.exists():
        return info, payload
    try:
        coll = sqlite3.connect(f"file:{VAULT_DB}?mode=ro", uri=True)
        meta_n = coll.execute("SELECT count(*) FROM meta").fetchone()[0]
        sources = dict(coll.execute("SELECT source, count(*) FROM meta GROUP BY source ORDER BY 2 DESC LIMIT 10").fetchall())
        titles = [r[0] for r in coll.execute("SELECT title FROM meta LIMIT 5000").fetchall()]
        blob = coll.execute("SELECT vectors FROM vec_chunks_vector_chunks00 LIMIT 1").fetchone()
        coll.close()
        dim = len(blob[0]) // 4 // 1024 if blob else 0
        dim = 384 if dim <= 0 else dim
        # Stream all float32 vectors from chunks, quantize scalar int8 symmetrically.
        conn = sqlite3.connect(f"file:{VAULT_DB}?mode=ro", uri=True)
        chunks = [r[0] for r in conn.execute("SELECT vectors FROM vec_chunks_vector_chunks00").fetchall()]
        conn.close()
        floats = np.frombuffer(b"".join(chunks), dtype=np.float32).reshape(-1, dim)
        scale = float(np.max(np.abs(floats)) / 127.0) or 1.0
        q = np.clip(np.round(floats / scale), -127, 127).astype(np.int8)
        payload = {"codes": q, "scale": np.array([scale], dtype=np.float32), "dim": np.array([dim], dtype=np.int32)}
        info = {
            "present": True,
            "chunks": len(chunks),
            "vectors": int(q.shape[0]),
            "dim": dim,
            "int8_bytes": int(q.nbytes),
            "float32_bytes": int(floats.nbytes),
            "compression": round(float(floats.nbytes) / max(1, q.nbytes), 2),
            "sources": sources,
            "sample_titles": titles[:20],
        }
    except Exception as exc:  # vector DB optional — never block training
        info = {"present": False, "error": str(exc)[:160]}
    return info, payload


def _eval_data() -> dict[str, Any]:
    out: dict[str, Any] = {"files": 0, "rows": 0}
    if not ENIGMA_DATASETS.exists():
        return out
    for p in sorted(ENIGMA_DATASETS.glob("*.jsonl")):
        try:
            with p.open(encoding="utf-8") as fh:
                n = sum(1 for _ in fh)
            out["files"] += 1
            out["rows"] += n
        except OSError:
            continue
    return out


def train(cfg: C.Config, quantize_vault: bool = True) -> dict[str, Any]:
    C.ensure_state()
    rows = _sessions()
    if len(rows) < 20:
        raise RuntimeError(f"not enough sessions to train ({len(rows)})")
    x = np.array([_feature_row(s) for s in rows], dtype=np.float64)
    mu = x.mean(axis=0)
    sd = x.std(axis=0)
    sd[sd == 0] = 1.0
    xn = (x - mu) / sd
    cost = np.array([float(s.get("cost_usd") or 0) for s in rows])
    reasoning_ratio = x[:, 2]
    expensive_cut = float(np.quantile(cost, 0.75))
    y = (cost >= expensive_cut).astype(np.float64)
    w, b = _train_logistic(xn, y)
    # Quantize: weights int8, normalization stats rounded to 3 decimals (quantized metadata).
    qw, wscale, wzero = _quantize_int8(w)
    board = _dequantize_int8(qw, wscale, wzero)
    b_norm = float(b)
    qb, bscale, bzero = _quantize_int8(np.array([b_norm], dtype=np.float32))
    z = xn @ board + (dequant := _dequantize_int8(qb, bscale, bzero))[0]
    p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
    pred = (p >= 0.5).astype(float)
    acc = float((pred == y).mean())
    pos = p[y == 1]
    neg = p[y == 0]
    auc = float((pos[:, None] > neg[None, :]).mean()) if len(pos) and len(neg) else 0.5

    agents: dict[str, dict[str, Any]] = {}
    by_agent: dict[str, list[dict[str, Any]]] = {}
    for s in rows:
        by_agent.setdefault(str(s.get("agent") or "unknown"), []).append(s)
    for agent, items in by_agent.items():
        n = len(items)
        rr = float(np.mean([_feature_row(s)[2] for s in items]))
        cc = float(np.mean([float(s.get("cost_usd") or 0) for s in items]))
        share = n / max(1, len(rows))
        risk = float(np.clip(0.5 * rr + 0.5 * share * 4, 0, 1))
        agents[agent] = {
            "sessions": n,
            "reasoning_share": round(rr, 4),
            "avg_cost_usd": round(cc, 4),
            "risk_q": int(round(risk * 255)),
        }

    vault_info, vault_payload = _vault_data() if quantize_vault else ({"present": False}, {})
    if vault_payload:
        np.savez_compressed(VAULT_INT8, **vault_payload)
    eval_info = _eval_data()

    policy = {
        "version": 1,
        "trained_at": int(time.time()),
        "model": {
            "type": "logistic_int8",
            "features": FEATURES,
            "mean": [round(float(v), 4) for v in mu],
            "std": [round(float(v), 4) for v in sd],
            "weights_q": qw,
            "weight_scale": wscale,
            "weight_zero": wzero,
            "bias_q": qb[0],
            "bias_scale": bscale,
            "bias_zero": bzero,
            "quantization": "int8 symmetric per-tensor, 8 bits",
        },
        "metrics": {
            "samples": len(rows),
            "positive_rate": round(float(y.mean()), 4),
            "train_accuracy": round(acc, 4),
            "train_auc": round(auc, 4),
            "expensive_cut_usd": round(expensive_cut, 4),
        },
        "budgets": {
            "reasoning_share_p50": round(float(np.quantile(reasoning_ratio, 0.5)), 4),
            "reasoning_share_p75": round(float(np.quantile(reasoning_ratio, 0.75)), 4),
            "cost_p50": round(float(np.quantile(cost, 0.5)), 4),
            "cost_p75": round(expensive_cut, 4),
        },
        "agents": agents,
        "vault": vault_info,
        "eval": eval_info,
    }
    C.atomic_write(POLICY_FILE, json.dumps(policy, indent=2, ensure_ascii=False))
    return policy


def load_policy() -> dict[str, Any] | None:
    if not POLICY_FILE.exists():
        return None
    try:
        return json.loads(POLICY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def predict(policy: dict[str, Any], features: list[float]) -> float:
    m = policy["model"]
    mu = np.array(m["mean"], dtype=np.float32)
    sd = np.array(m["std"], dtype=np.float32)
    w = _dequantize_int8(m["weights_q"], m["weight_scale"], m["weight_zero"])
    b = _dequantize_int8([m["bias_q"]], m["bias_scale"], m["bias_zero"])[0]
    x = (np.array(features, dtype=np.float32) - mu) / np.where(sd == 0, 1, sd)
    z = float(x @ w + b)
    return 1.0 / (1.0 + float(np.exp(-max(-30.0, min(30.0, z)))))


def top_risk_agents(policy: dict[str, Any] | None, limit: int = 5) -> list[dict[str, Any]]:
    if not policy:
        return []
    items = []
    for name, info in (policy.get("agents") or {}).items():
        if name == "unknown":
            continue
        if int(info.get("risk_q", 0)) >= 128 and float(info.get("reasoning_share", 0)) > 0.2:
            items.append({"agent": name, **info})
    items.sort(key=lambda r: int(r["risk_q"]), reverse=True)
    return items[:limit]
