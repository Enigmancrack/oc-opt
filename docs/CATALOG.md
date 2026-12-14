# Lever catalog

Generated from `oc-opt catalog --json`. AI interface: use `id` with `oc-opt lever <id> <value>`.

| id | layer | what | balance | eco | turbo | saving | risk |
|---|---|---|---|---|---|---|---|
| `tool_output.max_lines` | context | Maximum lines of one tool result kept in the context. | `50` | `30` | `100` | fewer tokens per tool call | low |
| `tool_output.max_bytes` | context | Maximum bytes of one tool result kept in the context. | `1500` | `1000` | `3000` | fewer tokens per tool call | low |
| `compaction.keep_tokens` | context | Tokens of the most recent conversation kept verbatim across compaction. | `3000` | `2000` | `6000` | smaller summary prompt after compaction | low |
| `compaction.tail_turns` | context | Number of recent turns preserved outside the compaction summary. | `2` | `1` | `3` | smaller context after compaction | low |
| `compaction.buffer` | context | Compaction trigger floor as a percentage of the model window. | `70%` | `60%` | `80%` | compacts earlier, cheaper requests | medium |
| `dcp.enabled` | context | Dynamic Context Pruning plugin master switch. | `True` | `True` | `True` | DCP removes stale tool output | low |
| `dcp.min_tokens` | context | DCP starts compressing at this token count for the flash model. | `30000` | `25000` | `40000` | caps context growth | medium |
| `dcp.max_tokens` | context | DCP hard ceiling for the flash model. | `55000` | `45000` | `80000` | hard cap on context per request | medium |
| `dcp.nudge_iterations` | context | Iterations between two DCP compression nudges. | `4` | `3` | `6` | fewer repeated nudges | low |
| `dcp.turn_protection` | context | Recent turns DCP never touches. | `3` | `2` | `4` | protects only what is needed | low |
| `models.small_model` | models | Model used for cheap background tasks (titles, summaries). | `opencode-go/deepseek-v4.1-flash` | `opencode-go/deepseek-v4.1-flash` | `opencode-go/deepseek-v4.1-flash` | keeps background calls on the cheap flash model | low |
| `reasoning.variant` | reasoning | Reasoning effort variant for every configured agent. | `low` | `low` | `high` | reasoning tokens are ~40% of output cost | medium |
| `mcp.ttl_minutes` | mcp | Auto-stop an armed MCP server after this many idle minutes. | `2` | `1` | `5` | servers do not linger in RAM or context | low |
| `mcp.max_active` | mcp | Maximum simultaneously armed MCP servers per session. | `2` | `1` | `4` | bounds MCP tool schema tokens | low |
| `mcp.score_floor` | mcp | Minimum intent score before the activator arms a server. | `3` | `4` | `2` | fewer false-positive activations | low |
| `mcp.cooldown_minutes` | mcp | Wait before the same server can be armed again after a stop. | `10` | `15` | `5` | avoids thrashing a server on and off | low |
| `mcp.always` | mcp | MCP servers that stay available without activation. | `['enigma-memory']` | `['enigma-memory']` | `['enigma-memory']` | vault memory stays reachable at zero activation cost | low |
| `lsp.servers` | lsp | Language servers registered in ~/.config/oc-lsp/servers.json. | `None` | `None` | `None` | unused language servers cost RAM and cold-start time | medium |
| `rorch.archive_children` | rorch | Archive finished rorch worker sessions so they leave session lists. | `True` | `True` | `True` | clean session lists, transcripts kept on disk | low |
| `rorch.keep_children` | rorch | Keep worker transcripts on disk (false deletes the session). | `True` | `True` | `True` | no effect on tokens; retention policy | medium |
| `rorch.top_level` | rorch | Create worker sessions as top-level sessions instead of children. | `False` | `False` | `False` | children stay nested under the run, no root clutter | low |
| `rorch.task_timeout` | rorch | Seconds a worker task may run before it is cancelled. | `900` | `600` | `1800` | bounded runaway runs | low |
| `ops.cleanup_days` | ops | Delete archived sessions older than N days during clean. | `90` | `30` | `365` | keeps opencode.db small | medium |
| `tariff.offpeak_wrap` | tariff | Run heavy commands through oc-offpeak when the tariff is at peak. | `True` | `True` | `False` | up to 50% price on output and cache misses | low |
