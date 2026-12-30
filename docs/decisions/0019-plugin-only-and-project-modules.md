# ADR 0019 — One install mode, and modules that plug into a project

Date: 2026-12-29 · Status: accepted · Target: 5.0.0 (one mode, fixes) and 5.1.0 (modules) · Supersedes in part ADR 0001, 0002, 0004, 0005, 0009 and 0018 (everything they say about full mode)

## Context
TKSfw for SDLC, and the third-party tools it recommends, must be installable, removable, enabled and
disabled per project without side effects on other plugins, skills or sessions. Claude Code and Codex come
first; GitHub Copilot, OpenCode and Pi later. Tests on 4.0.0 found four obstacles:

| Obstacle | Evidence on 4.0.0 |
|---|---|
| Two install modes | Full mode copies the tooling into the project (about 50 files in the project instead of 8) and replaces other tools' hooks in `.codex/hooks.json` and `.claude/settings.json`. Every module feature would have to be built and tested twice |
| Agents from other plugins are refused | `route_model.py` denies any agent without a role and a definition in the project. They can be allowed by hand, with two entries per agent in `config.toml` |
| Shared files are tracked as a whole | One foreign setting in `.codex/config.toml` stops Core refreshing the file. Core does it to itself: `ks hil set` has the same effect on `.tksfw/config.toml` |
| No place for module data | `ks project update` rebuilds the manifest and drops entries it does not know |

In addition, `tksfw-tools` ignores the arming switch: it creates `.playwright/` in every folder opened.

## Decision

### A. One install mode (5.0.0)
| Choice | Rationale |
|---|---|
| Full mode is removed. Hooks and skills always run from the installed plugin; a project holds only its own method files | One scenario to build, test, document and support |
| The word "mode" goes too: no `--full`, no `--plugin-mode`, no `plugin_mode` in the manifest | With one way to install there is nothing to choose or name |
| `template/` holds only what a project receives. Hook and skill sources move to `plugin-src/tksfw/` | The plugin stops shipping a second copy of its own hooks and skills (41 files, 464 of 1,124 KB) |
| `sync_harness.py` is deleted. Its one job that is still needed, re-rendering agent definitions after a routing change, becomes `ks harness render` | `ks routing use` already calls the same renderer (`agentlib.sync`) |
| No conversion code, steps or transition period | No full-mode projects exist (confirmed by the framework owner, 2026-12-30) |
| The changelog, released packages and ADRs 0001–0018 are not rewritten | Same rule as ADR 0016 and 0018: history stays, this ADR is the pointer |

### B. Fixes that do not depend on modules (5.0.0)
| Choice | Rationale |
|---|---|
| In `.codex/config.toml` and `.claude/settings.json`, Core tracks and updates only the settings it owns | Other tools' settings survive, and Core can still refresh its own. Extends what 3.2.0 does for the `model` lines |
| If an owned setting was edited by hand, it is kept and reported | Same promise as today, per setting instead of per file |
| Defaults for `.tksfw/config.toml` are read from the plugin; the project file holds only the project's changes | `ks hil set` and `ks routing use` no longer freeze the file. Existing complete files stay valid: every value simply overrides its default |
| `AGENTS.md` stays tracked as a whole, and nothing but Core writes to it | It is prose, and at 18,997 bytes it has no room under its 19,000 limit |
| `ks project update` changes only Core's entries in the manifest and keeps all others | Safety net; also protects future data |
| `tksfw-tools`: the start-up check does nothing outside an armed project and no longer creates `.playwright/` | Same rule as ADR 0005 |
| `tksfw-tools`: the guides recommend enabling the plugin per project | The harness starts its MCP servers wherever the plugin is enabled; the arming switch cannot stop them |

### C. Modules (5.1.0)
| Choice | Rationale |
|---|---|
| A **module** is one folder, `.tksfw/modules/<id>/`, with a declaration of what it brings (Annex B). Core reads it and never names a specific module | Core stays generic. The folder already survives `ks project update` |
| That folder is the only record of the module's version, state and files | One source of truth; nothing to keep in step with the manifest |
| Two kinds: `module` (may bring an archetype, agents, artifacts, gates) and `tool` (registers a third-party tool: its agents, files and settings) | TKSfw for SDLC is a module. OpenSpec, Semgrep and the others are tools: support capabilities, not layers |
| A module ships inside an ordinary harness plugin; its skills stay in that plugin | Installing the plugin changes no project |
| Verbs: `ks module add`, `update`, `enable`, `disable`, `remove`, `list`. All that change something refuse while sessions are active | Same safety rule as `ks project update` |
| Core records every file and setting a module adds. `remove` undoes only those, and keeps and reports anything edited since | Removal without side effects; deliverables and ledgers are never touched |
| One archetype per project. `add` refuses when another module or a `KS_PROJECT.md` already provides it | Two archetypes would give conflicting rules with no order between them |
| Tailoring results go in `KS_SPEC.md`, which already overrides the archetype | No new layer |
| Tool outputs such as OpenSpec changes are registered as deliverables and linked from `KS_SPEC.md`; they are never the spec itself | The spec overrides the archetype, so a change proposal could otherwise override a gate |
| Agents of other plugins are allowed when an enabled module or tool lists them **by exact name with a tier**. Everything else stays refused | Explicit, routed to a chosen model, and removed with the tool. `on_unknown_role = "inherit"` admits any unknown agent; allowing all plugin agents trusts whatever is installed |
| Listed agents still count towards the parallel limit and cannot start other agents | One delegation policy for all agents |
| Modules only recommend tools. Nothing is installed automatically or declared as a plugin dependency, and third-party tools are linked, not bundled | Claude Code installs and enables dependencies by itself; licences differ |
| Modules bring no hooks. Gates are data that Core's existing hooks check | Removes most of the interference risk. The gate format gets its own ADR, written with the first SDLC gate |
| Harness differences live in one adapter per harness (settings files, agent format, plugin switch) | Copilot, OpenCode and Pi become new adapters, not new branches in every script |

### Alternatives rejected
| Topic | Rejected | Why |
|---|---|---|
| Foreign agents | Entries by hand in `config.toml` | Works on 4.0.0 and is the interim answer, but nobody removes the entries with the tool |
| Foreign agents | Own agents that wrap each tool | Loses the tool's instructions and must be maintained. Still right where the result is gate evidence, such as independent review |
| Shared files | Marked blocks | Impossible in Claude Code's JSON settings, which have no comments |
| Shared files | Generated files, or a three-way merge | The first overwrites what harnesses write directly; the second leaves conflicts to solve by hand |
| Module data | A `modules` entry in the manifest | A second record that can disagree with the folder |
| Module data | Derived from the installed plugins | The same project would behave differently on each machine |

## Consequences
- **5.0.0 is a breaking release**, because it removes commands and options (`--full`, `--plugin-mode`, `ks harness sync`). Existing projects need only `ks project update`.
- **Everyone who runs the method needs the plugin**, including customer teams, CI and offline machines; offline machines install it from the release ZIP. Without it, `AGENTS.md` still loads and tells the model to report the missing session-start block.
- **A project can no longer freeze its tooling version.** The version check at session start remains the only guard.
- **Codex depends entirely on plugin hooks.** Checked on 2026-12-30 with codex-cli 0.154.0: the command line runs them once trusted and skips them until then, so the `/hooks` step is essential.
- `ks harness retrust` stays: Codex still asks to trust the plugin's hooks after an update.
- Tests that use a full-mode project as their fixture (routing, agent rendering) move to a plugin fixture; only the tests of full mode itself are deleted.
- **Known limits, not solved here:** `AGENTS.md` still loads in a disabled project. Core records an approval but cannot prove who gave it; a gate that needs proof relies on something external, such as pull request rules.

## Order of work
1. Confirm plugin hooks in the Codex command line — done.
2. 5.0.0: remove full mode (Annex A), then the fixes in part B, with coexistence tests beside other plugins.
3. 5.1.0: module contract and `ks module`, proven with an empty test module.
4. TKSfw for SDLC as a thin module: archetype, tailoring and one gate.
5. OpenSpec, then the other tools one at a time. New harnesses after that.

## Acceptance tests
| Test | Expected |
|---|---|
| Search code, guides and comments for full-mode terms | None, except in the changelog, ADRs and released packages |
| Install the plugin of a module | No project changes |
| `add` then `remove` a module | Project identical to before, except ledgers and install log |
| The same with other plugins' hooks and settings present | Theirs unchanged, byte for byte |
| `ks hil set`, or a plugin enabled in `.codex/config.toml`, then `ks project update` | Both changes kept, Core's settings refreshed |
| Spawn a listed and an unlisted foreign agent | First allowed on its tier; second refused |
| Disable a module, or uninstall its plugin | Its agents are refused; session start reports it; Core works as before |
| Open a folder without a manifest with every plugin enabled | Nothing created, nothing injected by TKSfw |

---

## Annex A — What the removal of full mode touches
About 130 lines in code and guides at commit 3699bb0, plus tests.

| Where | Change |
|---|---|
| `tools/ks`, `tools/ks-completion.sh` | Drop `project init --full`, `harness sync`, the preference for in-project hooks and skills, the mode and mirror lines of `doctor`, `status` and `drift`, and the related help. Add `harness render` |
| `tools/new_project.py` | Drop `--plugin-mode` and `--no-sync`, the exclusion list, the calls to `sync_harness.py`, the `plugin_mode` entry, the full-mode checks in the migration and the second set of next steps |
| `tools/build_plugin.py` | Read hooks and skills from `plugin-src/tksfw/`; drop the exclusion of `sync_harness.py` and the rewriting of hook commands |
| `template/.agents/hooks/`, `template/.agents/skills/` | Move to `plugin-src/tksfw/hooks/` and `skills/`. `template/.agents/` keeps `agents/` |
| `sync_harness.py` | Delete |
| `hooklib.py` | Drop `PLUGIN_MODE`, `PROJECT_HOOKS`, the yield rule, the rule that arms a project without manifest, the root lookup from `.agents/hooks` and the in-project validator path |
| `check_ledgers_on_stop.py`, `workarea.py`, `layout.py`, `agentlib.py`, `route_model.py`, `track_edits.py`, `validate_agent.py`, `hooks.json` | Drop in-project paths, comments and messages |
| Skills `define-agent`, `delegate-work`, `ks-start`, `yaml-log-entry` | Replace commands that point at `.agents/hooks/` or `.agents/skills/`. **These paths do not exist in plugin-mode projects, so the instructions are already wrong today** |
| Skill `tksfw-init`, `template/.tksfw/config.toml` | Drop the self-contained option, the re-trust step for it and the comments that name `sync_harness.py` |
| `template/AGENTS.md`, `schemas.md` | Remove `.agents/hooks/**` from the definition of the CORE layer |
| Guides: `README.md`, `getting-started.md`, `distribution.md`, `ks.md`, `user-level.md`, `model-routing.md`, `operations.md`, hooks `README.md` | Drop "Choice 2", every full-mode row, step and command, and the uninstall and re-trust variants |
| `tests/run_tests.py`, `tests/test_layout.py` | Move shared fixtures to the plugin; delete the full-mode, yield and no-manifest cases |

A project's own skills in `.agents/skills/` are not affected: Codex keeps reading them. For Claude Code, they must be placed in `.claude/skills/` by hand, as in plugin-mode projects today.

## Annex B — Sketch of a module declaration
Illustrative; the names are not final.

```toml
# .tksfw/modules/sdlc/module.toml — written by `ks module add`, never edited by hand
id        = "sdlc"
kind      = "module"                 # module | tool
version   = "0.1.0"
core      = ">=5.1,<6"               # compatible Core versions
archetype = "ARCHETYPE.md"           # at most one per project

[agents]                             # copied to .agents/agents/, normal naming rules
files = ["agents/security-reviewer.toml"]

[recommends]                         # shown to the user, never installed
tools = ["openspec", "semgrep"]
```

```toml
# .tksfw/modules/semgrep/module.toml
id      = "semgrep"
kind    = "tool"
version = "0.1.0"
core    = ">=5.1,<6"

[foreign_agents]                     # exact name = tier
"semgrep-plugin:semgrep-scanner" = "research"
```

`state.json` in the same folder records whether the module is enabled and which files and settings it added, with their hashes.
