# ADR 0018 — `.tksfw/`: the framework's own folder in a project

Date: 2026-12-27 · Status: accepted · Version 4.0.0

## Context
`.agents/` is becoming a shared namespace: harnesses and plugins read and write it, and Codex's `:workspace`
permission profile (which our `hardened` profile extends) is documented as keeping it read-only. TKSfw kept
its ledgers, manifest and a file as generically named as `config.toml` there, so ownership was unclear and
collisions were possible.

## Decision
| Choice | Rationale |
|---|---|
| `.tksfw/` holds what TKSfw owns: `.tksfw.json`, `config.toml`, `workarea/`, `worktrees/`, `history/`; inner structure unchanged | One folder, one owner |
| `.agents/` keeps `agents/`, `skills/`, and `hooks/` in full mode | Tooling definitions; Codex reads `.agents/skills` natively |
| The manifest moves with the work area | Fail-safe: with the manifest left behind, hooks ≤ 3.7.1 stay armed and recreate `.agents/workarea` — two sets of ledgers. With it moved they are inert (plugin mode) |
| One resolver, `yaml-log-entry/assets/layout.py`, used by hooks, skill scripts, `new_project.py` and `ks` | It replaces about ten private path lookups. That folder is present in every copy of the skills, the `.claude/skills` mirror included |
| Unmigrated projects keep working in place through 4.x; SessionStart names their real paths | Upgrading the plugin must not disarm a project. A project is in one layout at a time; nothing reads or writes both |
| `ks project migrate [--dry-run]`; `ks project update` runs the same code; `ks doctor` only reports | `update` is the known upgrade path; doctor stays read-only |
| Migration refuses on active sessions, agent worktrees, diverging duplicates and edited framework scripts that hard-code the old paths; the manifest moves last | Nothing is overwritten; an interrupted run is completed by the next one |
| Hook state is re-keyed; edited `AGENTS.md`, agent definitions and `.gitignore` are repointed; user documents are listed; ledgers are never rewritten | The ID index is keyed by path, so moved ledgers would otherwise look deleted. Ledgers are append-only history |
| An installation older than the project says so and refuses `update` (`--allow-downgrade`) | Up to 3.7.1 the warning advised an update, which downgraded the project |

## Consequences
- Every machine that opens a project must run ≥ 4.0.0 before the project is migrated. Released versions cannot be fixed: ≤ 3.7.1 is silently inert there. `AGENTS.md`, which the harness loads without the plugin, tells the model to report a missing session-start block.
- The user-level bootstrap stanza names the manifest path; `ks self setup` now refreshes an outdated one in place.
- The manifest is no longer under a path Codex protects, so an agent with workspace write access can edit it.
- Older ADRs and changelog entries keep the old paths.
