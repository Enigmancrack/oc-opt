# oc-opt

Unified optimization manager for OpenCode — one config, one daemon, one AI-readable lever table.

It replaces scattered one-off managers (`oc-autotune`, `opt.json`, hand-edited DCP/MCP/LSP/rorch limits)
with a single layer that measures usage from `opencode.db`, keeps budgets in
`~/.config/oc-opt/config.toml`, and applies levers to every managed config file with backup + lock + restore.

## Architecture

```mermaid
flowchart LR
  SRC["sources: opencode.db · metrics.sqlite · enigma vectors.db · eval datasets"] --> TR["train: logistic_int8 policy + vault-int8 embeddings"]
  CFG["config.toml: budgets · tariff · profiles"] --> ENG["engine: 24 levers → manifest / DCP / MCP / LSP / rorch adapters"]
  TR --> ADV["advise: rules + quantized policy"]
  CFG --> DAE["daemon oc-optd: ingest · budget apply · weekly retrain · state.json"]
  DAE --> ADV
  ADV --> ENG
  DAE --> PLG["plugin oc-opt.ts: tier + budget hint per model call"]
  CLI["oc-opt CLI: status · catalog · lever · profile · usage · train · policy · audit · clean · doctor"] --> ENG
  SRC --> DAE
```

## What it replaced / integrates

oc-opt is the single control plane; it superseded the old split managers and keeps the
GitHub runtime projects as backends:

| Project / piece | Status now | Link |
|---|---|---|
| `oc-autotune` (timer + script) | **disabled** — replaced by oc-optd + `oc-opt train`/`advise` | local `~/.local/bin/oc-autotune.py` |
| `~/.config/opencode/opt.json` + `OPTIMIZATION.md` | **removed** — replaced by `~/.config/oc-opt/config.toml` + `policy.json` | — |
| `oc-mcp` | runtime MCP activator kept; **config/limits/TTL/always managed by oc-opt** | https://github.com/Enigmancrack/oc-mcp |
| `oc-lsp` | runtime LSP warm-up kept; **servers + on/off parking managed by oc-opt** | https://github.com/Enigmancrack/oc-lsp |
| `oc-usage` | kept as usage data provider (`latest.json` snapshot into metrics) | local `~/.local/bin/oc-usage.py` |
| `rorch` | worker-session leaks fixed; config levers (`archive_children`, `keep_children`, `top_level`, `task_timeout`) managed by oc-opt | https://github.com/Enigmancrack/rorch |

## What it optimizes

| Domain | Levers (examples) |
|---|---|
| Tokens / context | `tool_output.max_lines`, `tool_output.max_bytes`, `compaction.*`, `dcp.*` |
| Reasoning / model | `reasoning.variant` (all agents low), `models.small_model` |
| Cost / tariff | `tariff.offpeak_wrap`, peak detection (`oc-opt peak`) |
| MCP | `mcp.ttl_minutes`, `mcp.max_active`, `mcp.score_floor`, `mcp.always`, `mcp.server.<name>` on/off |
| LSP | `lsp.servers` on/off (`lsp.server.<name>`), parked/disarmed via `state/lsp-disabled.json` |
| rorch | `rorch.archive_children`, `rorch.keep_children`, `rorch.top_level`, `rorch.task_timeout` |
| Hygiene | `oc-opt audit`, `oc-opt clean --days N --yes`, stale manager detection |
| Measurements | `oc-opt usage [--by agent|model|day|tool|session]`, `oc-opt status`, `oc-opt peak` |

## Commands

```
oc-opt status [--json]            effective levers + profile + budgets
oc-opt explain                    human summary
oc-opt catalog [--json] [--layer X]   the lever table (AI interface)
oc-opt capabilities [--json]      machine-readable command map
oc-opt advise [--json] [--apply]  findings: budget overruns, unused MCP, stale managers
oc-opt lever <id> [value] [--dry-run] [--no-apply]
oc-opt auto [--dry-run]          peak → eco profile, off-peak → balance (daemon does this each cycle)
oc-opt profile eco|balance|turbo [--layers X] [--dry-run]
oc-opt usage [--by agent|model|day|tool|session] [--limit N]
oc-opt peak                       current tier, next transition
oc-opt audit                      hygiene + unused things
oc-opt clean [--days N] [--yes]   delete old archived rorch sessions (dry-run without --yes)
oc-opt backup [--restore latest|<stamp>]
oc-opt doctor
oc-opt watch [--interval 900] [--once] [--quiet] [--no-apply]
oc-opt train [--json]             train + quantize policy from usage + vector system data
oc-opt policy [--json]            show int8-quantized policy (weights, metrics, risk table)
oc-opt mcp-serve                  MCP stdio server: oc_opt_status, oc_opt_catalog, oc_opt_advise
```

## Training + quantization

`oc-opt train` collects usage sessions from `metrics.sqlite`, the enigma vector system
(`~/.cache/enigma-vector-shadow/vectors.db`) and vector eval datasets
(`~/.local/share/enigma/datasets/*.jsonl`), then:

- trains a logistic risk model (`P(expensive session)`) with standardized features,
- quantizes weights and bias to **int8 symmetric per-tensor** (scale + zero point stored in
  `~/.config/oc-opt/policy.json`), plus per-agent risk scores quantized to uint8 (0..255),
- scalar-quantizes vault embeddings to int8 (`~/.local/state/oc-opt/vault-int8.npz`, 4× smaller),
- stores quantile budgets (reasoning share / cost p50/p75) used by `oc-opt advise`.

The daemon retrains automatically when the policy is older than 7 days; `oc-opt advise`
exposes high-risk agents from the quantized table.

## Profiles

| Profile | Context target | Tools | Reasoning | MCP | Compaction |
|---|---|---|---|---|---|
| `eco` | tightest | minimal | low | minimal | aggressive |
| `balance` (default) | 50k | 50/1500 | low | 2 @ 2m | moderate |
| `turbo` | relaxed | larger | low (only where useful) | more | relaxed |

`oc-opt lever <id> <value>` applies immediately, writes backups to
`~/.local/state/oc-opt/backups/`, locks the state dir and logs to `metrics.sqlite`.

## AI interface ("the table")

An agent gets the complete state with:

```
oc-opt capabilities --json
oc-opt catalog --json
oc-opt advise --json
oc-opt status --json
```

Each lever carries `id, layer, kind, what, read, write, domain, profiles, saving, risk, metrics, rules`,
so an agent can pick the right lever, see its price, and apply it with `oc-opt lever`.

## Install / release

```
./scripts_install.sh        # editable pip install, plugin, systemd unit oc-optd.service
oc-opt doctor
oc-opt watch --once
```

State: `~/.local/state/oc-opt/` (`metrics.sqlite`, `state.json`, `backups/`, `lsp-disabled.json`).
Config: `~/.config/oc-opt/config.toml`. Plugin: `~/.config/opencode/plugins/oc-opt.ts`.
