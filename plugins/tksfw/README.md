# tksfw plugin

Source: `plugin-src/tksfw/` in the TKSfw repository; `tools/build_plugin.py` generates the installable copy in
`plugins/tksfw/` — do not edit that one.

| Component | Path | Notes |
|---|---|---|
| Codex manifest | `.codex-plugin/plugin.json` | required by Codex; `skills` + `hooks` are `./`-relative |
| Claude Code manifest | `.claude-plugin/plugin.json` | same layout; Claude Code namespaces skills as `tksfw:<skill>` |
| Skills | `skills/<name>/SKILL.md` | yaml-log-entry, register-deliverables, verify-integrity, verify-sources, define-agent, delegate-work, ks-start, ks-reload, tksfw-init |
| Hooks | `hooks/hooks.json` + `hooks/*.py` | commands use `"${CLAUDE_PLUGIN_ROOT}/hooks/…"` — exported by Claude Code and (for compatibility) by Codex |
| Defaults | `config.defaults.toml` | configuration values a project can change in its `.tksfw/config.toml` |

Runtime state (`.tksfw/workarea/.hook-state/`, `STATE.md`) is written to the **project**, which the
scripts locate from `$CLAUDE_PROJECT_DIR` or by walking up from the current directory to `AGENTS.md`.
The plugin directory itself is never written to (Claude Code replaces it on update).

Install: see `docs/distribution.md` in the TKSfw repository. Plugin hooks are not trusted
automatically in Codex — review and trust them in `/hooks` after installing or updating.
