# oc-opt — notes for agents

`oc-opt` is the single optimization manager for OpenCode: budgets live in
`~/.config/oc-opt/config.toml`, state in `~/.local/state/oc-opt/`.

- Never edit opencode.json / manifest.json / dcp.jsonc / oc-mcp config / oc-lsp
  servers / rorch config by hand — use `oc-opt lever <id> <value>` or `oc-opt profile <name>`.
- AI interface: `oc-opt capabilities --json`, `oc-opt catalog --json`,
  `oc-opt advise --json`, `oc-opt status --json`. Levers are the "table".
- Every change goes through backup + lock; rollback with `oc-opt backup --restore latest`.
- Destructive cleanup needs `--yes`; never call without explicit user approval.
- Gates: `python3 -m unittest discover -s tests`, `pyright src tests`, `lsp-diag <changed>`.
- Daemon: `oc-opt watch --once` for one cycle, `oc-opt doctor` for environment.
