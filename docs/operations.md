# Operational procedures

Each procedure names the command, when it takes effect and what to log. "Restart" means the harness
re-reads instruction files and hook registrations only at session start; everything else is live.

## Effect timing (reference)

| Layer | Read by | Effect of a change |
|---|---|---|
| `.tksfw/config.toml` (the project's changes: routing, pin, limits) | `route_model.py` at every spawn | Next spawn; the model is told at its next prompt |
| Configuration defaults (`config.defaults.toml` in the plugin) | the same, overlaid with the project's changes | With the plugin update that carries them |
| Modules (`.tksfw/modules/`) | Routing at every spawn; archetype, agents and settings at session start | Next session (`ks module` refuses while one is active) |
| `.tksfw/.tksfw.json` `enabled` | `hooklib.guard()` at every hook run | Immediate |
| Operator (`user.toml`, `TKSFW_USER`) | SessionStart; `new_entry_id.py --stamp`; prompt notice | Next prompt (the model is told the new value) |
| Ledgers, `tasks.md`, archives | Hooks at their next run; STATE.md at turn end | Immediate; the model is told at its next prompt that files changed outside its tool calls |
| `AGENTS.md`, `CLAUDE.local.md`, skills, hooks, `.codex/config.toml` | Harness at startup | Next session; Codex re-trust when hook scripts changed |

The prompt notice is the UserPromptSubmit hook: it compares the configuration the model was shown with the
current one and injects one line per change, so `ks` can be used from another terminal — or by the model
itself through the shell tool — while a session is open.

## Procedures

| Procedure | Steps | Effect | Log |
|---|---|---|---|
| Switch model routing | `ks routing use <table>` (refuses while subagents run; `--force`) · `ks routing show` to verify | Next spawn | `changes.yaml`, Layer CORE |
| Return to automatic routing | `ks routing use --clear` | Next spawn | CORE |
| A closed session still shows as active (`update`/`reset` refuse) | `ks project sessions close <token>` or `--stale`; with the 3.5.0 plugin the harness's `SessionEnd` hook does this by itself | Immediate | CORE |
| Switch routing for one session only | `ks routing use <table> --session` (yours) or `--session <token>` (`ks project status` lists sessions and marks yours); `--clear --session` removes it; the override dies with the session | That session's next spawn | CORE (that session's shard) |
| Switch routing for the whole project while others work | `ks routing use <table> --force` — every active session is listed and switches at its next spawn; each is told at its next prompt | Next spawn, all sessions | CORE |
| Align the running main session to the routing table | after `ks routing use <table>` run the `/model <judge model>` it prints (Claude Code; `s` in the picker = this session only) or `/model` in Codex — harnesses do not re-read settings mid-session; the next launch picks it up from `.claude/settings.local.json` / `.codex/config.toml` | Immediate (by hand) | — |
| Change an operator name | `ks operator set "<name>"` | Next prompt | — |
| Disarm / re-arm a project | `ks project disable` / `enable` | Immediate (disarmed hooks cannot announce themselves) | CORE |
| Update a project to the installed framework | 1. finish sessions (`ks project status` shows active ones) 2. `ks project update` (refuses while sessions are active; `--force`) 3. merge the files it lists as edited 4. restart the harness 5. the first session logs the update in `changes.yaml` (Layer CORE) — SessionStart tells it to, until it does | Next session | CORE |
| Migrate a pre-4.0.0 project (`.agents/` → `.tksfw/`) | `ks project migrate --dry-run`, then `ks project migrate` with no session open; every machine on ≥ 4.0.0 first. Blockers are listed and nothing is changed until they are solved | — | — |
| `ks doctor` reports leftover TKSfw files in `.agents/` | An older TKSfw, a git merge or a sync service wrote them after the migration; they are not read. 1. Upgrade the machine that wrote them 2. `ks project migrate` with no session open folds them into `.tksfw/` 3. If a file exists in both places with different content it refuses and changes nothing: merge that file by hand into `.tksfw/`, delete the copy in `.agents/`, run it again | — | — |
| Upgrade the framework (user level) | 1. finish sessions 2. replace `<home>`: bundle `rm -rf ~/tksfw && unzip tksfw-<v>.zip -d ~` (replace, not overlay — files removed upstream would otherwise linger); checkout `git -C ~/tksfw pull` 3. `ks self version` → new version (the `ks` symlink and `user.toml` point into `~/tksfw`, nothing to reinstall) 4. restart Codex (it re-copies local plugins into its cache; if SessionStart still shows the old version: `/plugins` → update tksfw); Claude `claude plugin marketplace update tksfw && claude plugin update tksfw@tksfw` 5. `ks harness retrust` — if the hooks changed: Codex `/hooks` → trust, then `--ack` 6. `ks doctor` → 0 FAIL 7. projects run the new tooling at once; `ks project update` in each one refreshes its method files — "Update a project" above | Next session | — |
| Add or remove a module (an archetype such as TKSfw for SDLC, or a third-party tool) | 1. install its plugin 2. finish sessions 3. `ks module add <plugin or id>`, or `disable` / `enable` / `remove <id>` 4. restart the harness — `docs/modules.md` | Next session | CORE |
| Archive closed history | `ks ledger archive-plan` · `ks ledger archive <ledger\|all> --before YYYY-MM-DD [--dry-run]` — safe during a session: the guard recognises the archive-first move, the model is told files changed | Immediate | `changes.yaml`, Layer PROJECT |
| Start over (new generation) | 1. finish sessions 2. commit 3. `ks project reset --dry-run` 4. `ks project reset --archive --label <phase> --yes` (or without `--archive` to clear; `--keep-agents` to reuse agent definitions) 5. commit. The next session announces "Generation N" and starts with empty ledgers and a fresh token; the previous generation is under `.tksfw/history/` | Immediate | first `changes.yaml` entry of the new generation (Layer PROJECT) |
| Raise or lower the confirmation bar for decisions | `ks hil show`; `ks hil set --impact MEDIUM` (more confirmations), `--logic and` (fewer: both conditions) or `--mode advisory` (warn only). Default HIGH or HARD, enforce | `.tksfw/config.toml` `[hil]` | next decision entry; model told at next prompt |
| Before planning a phase or deciding | Read the "Ledger digest" in STATE.md (injected at start); `ks ledger digest` for the full view, `ks ledger digest --task <T>` for one task. To depart from an ACCEPTED decision: `events` entry `EventType: DECISION`, `DecisionID`, `Status: SUPERSEDED`, then the new decision | — | as described |
| Start executing the project as its archetype prescribes | the `ks-start` skill — Codex `$ks-start` (or `/skills`), Claude Code `/tksfw:ks-start`: resolves the layers, asks before proceeding on a *changed* layer, reads the archetype then the spec, journals the hashes, runs the archetype's start protocol | — | `events.yaml` kick-off, `tasks.md` first block |
| Use non-conventional archetype / spec file names or folders | `ks layers pin --archetype docs/archetype.md --spec docs/brief.md` (either alone; the pre-3.6.0 flags `--l3/--l4` and manifest keys `l3/l4` are still read) · `ks layers resolve` to verify · `ks layers pin --clear` to return to `KS_PROJECT.md` / `KS_SPEC.md` | Next prompt | `changes.yaml`, Layer CORE |
| A layer file conflicts with the method | Follow the method; `decisions.yaml` entry titled `Layer conflict: …`, Scope = layer, rule, resolution | — | as described |
| Find a cross-reference | `ks ledger find <ID> --refs` | — | — |
| Export the ledgers to Excel (audit, review) | `ks ledger export all --archive` (or `ks ledger export changes,events`) → `.tksfw/workarea/exports/ledgers-<stamp>.xlsx`; `--csv DIR` for CSV | — | `events.yaml` AUDIT/TASK entry when the file is handed outside the project |
| Second session on the same project (same or another machine) | Ledgers are partitioned: each session writes `<ledger>.<token>.yaml`, reads all. SessionStart warns; STATE.md lists sessions; the prompt notice reports other sessions' entries. `tasks.md` has one plan-writer session per phase; others propose via an `events` TASK entry | — | — |
| Project folder on Box / Dropbox / OneDrive | Supported by design since 1.7.0: one writer per ledger file, per-host hook state. If the service still leaves a conflict copy (`changes (1).yaml`, `tasks (1).md`): `ks ledger check` fails and SessionStart/`ks doctor` name it — merge into the canonical file by hand, delete the copy, run `ks ledger check` | — | PROJECT |
| Fold legacy unsuffixed ledgers (pre-1.7.0 projects) | `ks ledger archive all --before <today>` when no session is open; the legacy files become empty/absent and every future entry lives in a shard | Immediate | PROJECT |
| Change a decision's status | Append an `events` entry: `EventType: DECISION`, `DecisionID: <id>`, new `Status` (`ACCEPTED`, `SUPERSEDED`, `DEPRECATED`) in your shard — never edit the decision entry | Immediate | — |
| Hooks changed (after an update) | Codex: open the project, `/hooks`, review, trust; then `ks harness retrust --ack`. Claude Code: nothing to trust | — | — |
| Check integrity | `ks ledger check` (validators, plan lint, cross-check incl. archives) · `ks doctor` | — | — |
| Clean isolation spaces after a phase | `ks project status` (counts) · ask the model to run the `delegate-work` skill's `workarea.py prune --stale` | — | — |

## Running `ks` from inside a session

The model may run `ks` through the harness shell tool (for example `ks routing use openrouter` when the
operator asks to switch providers). `ks module add`, `update`, `enable`, `disable` and `remove` are the exception:
they refuse while a session is active, so the operator runs them in a terminal. The change is a CORE-layer change and must be logged; the hook
notice at the next prompt confirms what took effect.
