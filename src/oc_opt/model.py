"""LEVERS catalog: every tunable oc-opt knows how to read, explain and set."""

from __future__ import annotations

from typing import Any

from . import config as C

DCP_MODEL = "opencode-go/deepseek-v4.1-flash"

# Common fields: id, layer, kind, what, profiles {profile: value}, saving, risk,
# metrics [..], rules [..], plus kind-specific target fields.
LEVERS: list[dict[str, Any]] = [
    # ---------------------------------------------------------------- context
    {
        "id": "tool_output.max_lines", "layer": "context", "kind": "manifest",
        "path": ["config", "tool_output", "max_lines"], "type": "int",
        "what": "Maximum lines of one tool result kept in the context.",
        "profiles": {"eco": 30, "balance": 50, "turbo": 100},
        "saving": "fewer tokens per tool call", "risk": "low",
        "metrics": ["context_tokens"], "rules": ["tool results are cut to N lines"],
    },
    {
        "id": "tool_output.max_bytes", "layer": "context", "kind": "manifest",
        "path": ["config", "tool_output", "max_bytes"], "type": "int",
        "what": "Maximum bytes of one tool result kept in the context.",
        "profiles": {"eco": 1000, "balance": 1500, "turbo": 3000},
        "saving": "fewer tokens per tool call", "risk": "low",
        "metrics": ["context_tokens"], "rules": ["tool results are cut to N bytes"],
    },
    {
        "id": "compaction.keep_tokens", "layer": "context", "kind": "manifest",
        "path": ["config", "compaction", "keep", "tokens"], "type": "int",
        "what": "Tokens of the most recent conversation kept verbatim across compaction.",
        "profiles": {"eco": 2000, "balance": 3000, "turbo": 6000},
        "saving": "smaller summary prompt after compaction", "risk": "low",
        "metrics": ["context_tokens"], "rules": ["compaction keeps <= N recent tokens"],
    },
    {
        "id": "compaction.tail_turns", "layer": "context", "kind": "manifest",
        "path": ["config", "compaction", "tail_turns"], "type": "int",
        "what": "Number of recent turns preserved outside the compaction summary.",
        "profiles": {"eco": 1, "balance": 2, "turbo": 3},
        "saving": "smaller context after compaction", "risk": "low",
        "metrics": ["context_tokens"], "rules": ["N recent turns stay raw"],
    },
    {
        "id": "compaction.buffer", "layer": "context", "kind": "manifest",
        "path": ["config", "compaction", "buffer"], "type": "str",
        "what": "Compaction trigger floor as a percentage of the model window.",
        "profiles": {"eco": "60%", "balance": "70%", "turbo": "80%"},
        "saving": "compacts earlier, cheaper requests", "risk": "medium",
        "metrics": ["context_tokens", "compactions"], "rules": ["compaction starts at N% of window"],
    },
    {
        "id": "dcp.enabled", "layer": "context", "kind": "dcp", "key": "enabled",
        "path": ["enabled"], "type": "bool",
        "what": "Dynamic Context Pruning plugin master switch.",
        "profiles": {"eco": True, "balance": True, "turbo": True},
        "saving": "DCP removes stale tool output", "risk": "low",
        "metrics": ["context_tokens"], "rules": ["DCP on/off"],
    },
    {
        "id": "dcp.min_tokens", "layer": "context", "kind": "dcp_model_limit",
        "which": "modelMinLimits", "type": "int",
        "what": "DCP starts compressing at this token count for the flash model.",
        "profiles": {"eco": 25000, "balance": 30000, "turbo": 40000},
        "saving": "caps context growth", "risk": "medium",
        "metrics": ["context_tokens"], "rules": ["DCP nudges from N tokens"],
    },
    {
        "id": "dcp.max_tokens", "layer": "context", "kind": "dcp_model_limit",
        "which": "modelMaxLimits", "type": "int",
        "what": "DCP hard ceiling for the flash model.",
        "profiles": {"eco": 45000, "balance": 55000, "turbo": 80000},
        "saving": "hard cap on context per request", "risk": "medium",
        "metrics": ["context_tokens"], "rules": ["DCP never exceeds N tokens"],
    },
    {
        "id": "dcp.nudge_iterations", "layer": "context", "kind": "dcp",
        "key": "iterationNudgeThreshold", "path": ["compress", "iterationNudgeThreshold"], "type": "int",
        "what": "Iterations between two DCP compression nudges.",
        "profiles": {"eco": 3, "balance": 4, "turbo": 6},
        "saving": "fewer repeated nudges", "risk": "low",
        "metrics": ["context_tokens"], "rules": ["nudge every N iterations"],
    },
    {
        "id": "dcp.turn_protection", "layer": "context", "kind": "dcp",
        "key": "turnProtection", "path": ["turnProtection", "turns"], "type": "int",
        "what": "Recent turns DCP never touches.",
        "profiles": {"eco": 2, "balance": 3, "turbo": 4},
        "saving": "protects only what is needed", "risk": "low",
        "metrics": ["context_tokens"], "rules": ["last N turns protected"],
    },
    # ---------------------------------------------------------------- models
    {
        "id": "models.small_model", "layer": "models", "kind": "manifest",
        "path": ["config", "small_model"], "type": "str",
        "what": "Model used for cheap background tasks (titles, summaries).",
        "profiles": {"eco": DCP_MODEL, "balance": DCP_MODEL, "turbo": DCP_MODEL},
        "saving": "keeps background calls on the cheap flash model", "risk": "low",
        "metrics": ["cost_usd"], "rules": ["small tasks use the flash model"],
    },
    {
        "id": "models.block_iceman_contributor", "layer": "models", "kind": "manifest", "type": "bool",
        "path": ["config", "providers", "opencode-go", "models", "iceman-contributor-free", "disabled"],
        "what": "Disable opencode-go/iceman-contributor-free (requires training opt-in, drains fail).",
        "profiles": {"eco": True, "balance": True, "turbo": True},
        "saving": "no failed subagent runs on a blocked free model", "risk": "low",
        "metrics": ["failed_steps"], "rules": ["training-on-data models stay disabled"],
    },
    {
        "id": "models.block_beam_contributor", "layer": "models", "kind": "manifest", "type": "bool",
        "path": ["config", "providers", "opencode-go", "models", "beam-contributor", "disabled"],
        "what": "Disable opencode-go/beam-contributor (requires training opt-in, drains fail).",
        "profiles": {"eco": True, "balance": True, "turbo": True},
        "saving": "no failed subagent runs on a blocked free model", "risk": "low",
        "metrics": ["failed_steps"], "rules": ["training-on-data models stay disabled"],
    },
    {
        "id": "reasoning.variant", "layer": "reasoning", "kind": "agent_variants",
        "what": "Reasoning effort variant for every configured agent.",
        "profiles": {"eco": "low", "balance": "low", "turbo": "high"},
        "saving": "reasoning tokens are ~40% of output cost", "risk": "medium",
        "metrics": ["reasoning_share"], "rules": ["all agents use variant N"],
    },
    # ---------------------------------------------------------------- mcp
    {
        "id": "mcp.ttl_minutes", "layer": "mcp", "kind": "mcp_config",
        "key": "ttl_minutes", "type": "int",
        "what": "Auto-stop an armed MCP server after this many idle minutes.",
        "profiles": {"eco": 1, "balance": 2, "turbo": 5},
        "saving": "servers do not linger in RAM or context", "risk": "low",
        "metrics": ["mcp_active"], "rules": ["MCP stops after N min"],
    },
    {
        "id": "mcp.max_active", "layer": "mcp", "kind": "mcp_config",
        "key": "max_active", "type": "int",
        "what": "Maximum simultaneously armed MCP servers per session.",
        "profiles": {"eco": 1, "balance": 2, "turbo": 4},
        "saving": "bounds MCP tool schema tokens", "risk": "low",
        "metrics": ["mcp_active"], "rules": ["at most N MCP servers active"],
    },
    {
        "id": "mcp.score_floor", "layer": "mcp", "kind": "mcp_config",
        "key": "score_floor", "type": "int",
        "what": "Minimum intent score before the activator arms a server.",
        "profiles": {"eco": 4, "balance": 3, "turbo": 2},
        "saving": "fewer false-positive activations", "risk": "low",
        "metrics": ["mcp_active"], "rules": ["arm only when intent score >= N"],
    },
    {
        "id": "mcp.cooldown_minutes", "layer": "mcp", "kind": "mcp_config",
        "key": "cooldown_minutes", "type": "int",
        "what": "Wait before the same server can be armed again after a stop.",
        "profiles": {"eco": 15, "balance": 10, "turbo": 5},
        "saving": "avoids thrashing a server on and off", "risk": "low",
        "metrics": ["mcp_active"], "rules": ["cooldown N min"],
    },
    {
        "id": "mcp.always", "layer": "mcp", "kind": "config_list", "path": "mcp.always",
        "what": "MCP servers that stay available without activation.",
        "profiles": {"eco": ["enigma-memory"], "balance": ["enigma-memory"], "turbo": ["enigma-memory"]},
        "saving": "vault memory stays reachable at zero activation cost", "risk": "low",
        "metrics": ["mcp_active"], "rules": ["always-on list is synced to oc-mcp config"],
    },
    # ---------------------------------------------------------------- lsp
    {
        "id": "lsp.servers", "layer": "lsp", "kind": "lsp_servers",
        "what": "Language servers registered in ~/.config/oc-lsp/servers.json.",
        "profiles": {"eco": None, "balance": None, "turbo": None},
        "saving": "unused language servers cost RAM and cold-start time", "risk": "medium",
        "metrics": ["lsp_used", "lsp_registered"], "rules": ["disabled servers are parked in oc-opt state"],
    },
    # ---------------------------------------------------------------- rorch
    {
        "id": "rorch.archive_children", "layer": "rorch", "kind": "rorch",
        "path": "run.archive_children", "type": "bool",
        "what": "Archive finished rorch worker sessions so they leave session lists.",
        "profiles": {"eco": True, "balance": True, "turbo": True},
        "saving": "clean session lists, transcripts kept on disk", "risk": "low",
        "metrics": ["visible_rorch_sessions"], "rules": ["worker sessions archived after finish"],
    },
    {
        "id": "rorch.keep_children", "layer": "rorch", "kind": "rorch",
        "path": "run.keep_children", "type": "bool",
        "what": "Keep worker transcripts on disk (false deletes the session).",
        "profiles": {"eco": True, "balance": True, "turbo": True},
        "saving": "no effect on tokens; retention policy", "risk": "medium",
        "metrics": ["sessions_total"], "rules": ["transcripts kept"],
    },
    {
        "id": "rorch.top_level", "layer": "rorch", "kind": "rorch",
        "path": "run.top_level", "type": "bool",
        "what": "Create worker sessions as top-level sessions instead of children.",
        "profiles": {"eco": False, "balance": False, "turbo": False},
        "saving": "children stay nested under the run, no root clutter", "risk": "low",
        "metrics": ["visible_rorch_sessions"], "rules": ["workers are children"],
    },
    {
        "id": "rorch.task_timeout", "layer": "rorch", "kind": "rorch",
        "path": "run.task_timeout", "type": "int",
        "what": "Seconds a worker task may run before it is cancelled.",
        "profiles": {"eco": 600, "balance": 900, "turbo": 1800},
        "saving": "bounded runaway runs", "risk": "low",
        "metrics": ["rorch_cost"], "rules": ["worker timeout N s"],
    },
    # ---------------------------------------------------------------- ops
    {
        "id": "ops.cleanup_days", "layer": "ops", "kind": "config_int",
        "path": "levers.cleanup_days",
        "what": "Delete archived sessions older than N days during clean.",
        "profiles": {"eco": 30, "balance": 90, "turbo": 365},
        "saving": "keeps opencode.db small", "risk": "medium",
        "metrics": ["sessions_archived"], "rules": ["archived older than N days removed"],
    },
    {
        "id": "tariff.offpeak_wrap", "layer": "tariff", "kind": "config_bool",
        "path": "levers.offpeak_wrap",
        "what": "Run heavy commands through oc-offpeak when the tariff is at peak.",
        "profiles": {"eco": True, "balance": True, "turbo": False},
        "saving": "up to 50% price on output and cache misses", "risk": "low",
        "metrics": ["peak_share"], "rules": ["heavy jobs wait for off-peak"],
    },
]

# Defaults for own-config levers not yet written.
DEFAULTS: dict[str, Any] = {
    "levers.cleanup_days": 90,
    "levers.offpeak_wrap": True,
}


def lever_schema() -> dict[str, dict[str, Any]]:
    return {lv["id"]: lv for lv in LEVERS}


def lever_doc(lv: dict[str, Any]) -> dict[str, Any]:
    """Public, AI-friendly view of a lever."""
    out = {k: lv[k] for k in ("id", "layer", "what", "saving", "risk", "metrics", "rules", "profiles") if k in lv}
    out["settable"] = lv["kind"] not in ("lsp_servers",)
    return out


def profile_names() -> list[str]:
    return ["eco", "balance", "turbo"]
