# Project modules

A module is what a plugin brings to **one project**: an archetype, agents, files and settings. Installing the
plugin changes no project; adding the module changes one, and removing it takes everything back. Decision and
alternatives: `decisions/0019-plugin-only-and-project-modules.md`.

## Use

| Goal | Command |
|---|---|
| Add a module | install its plugin in the harness, close the project's sessions, `ks module add <plugin or id>` |
| See what is there | `ks module list` · `ks project status` · `ks doctor` |
| Switch it off and on | `ks module disable <id>` · `ks module enable <id>` |
| Take the new version of the plugin | `ks module update <id>` |
| Remove it | `ks module remove <id>` |

Changes apply from the next session. Every verb refuses while sessions are active (`--force` overrides).

| Action | Result |
|---|---|
| Install the plugin | No project changes |
| Add | Files, agents and settings are added; the archetype is pinned in `.tksfw/.tksfw.json` |
| Disable | Archetype, settings and agents stop applying; the module's files stay |
| Remove | Everything the module added is deleted, except what you edited, which is kept and listed. Ledgers and deliverables are never touched |
| Uninstall the plugin while a project uses it | Session start and `ks doctor` report it, the module's agents are refused, Core keeps working |

A module's skills live in its plugin, so the harness shows them in every project where the plugin is enabled.
Enable the plugin per project to hide them elsewhere.

## Agents of other plugins

The routing hook refuses an agent it does not know, so that every agent runs on a model you chose. An agent of
another plugin is allowed only while an enabled module lists it by its exact name with a tier. It then counts
towards the parallel limit and cannot start other agents, like any other.

## Write a module

Put it in `tksfw/` inside an ordinary plugin for Codex or Claude Code:

```
<plugin>/tksfw/module.toml
<plugin>/tksfw/ARCHETYPE.md
<plugin>/tksfw/agents/security-reviewer.toml
<plugin>/tksfw/tools/semgrep/module.toml       a tool this module recommends
```

```toml
id        = "sdlc"
version   = "0.1.0"
core      = ">=5.1,<6"                         # compatible TKSfw versions
title     = "TKSfw for SDLC"
archetype = "ARCHETYPE.md"

[agents]                                       # copied to .agents/agents/, define-agent rules apply
files = ["agents/security-reviewer.toml"]

[files]                                        # path in the project = file in the module
"docs/templates/adr.md" = "templates/adr.md"

[settings.".claude/settings.json"]             # restrictions only, added next to what is there
permissions = { deny = ["Read(./vault/**)"] }

[recommends]                                   # shown to the user, never installed
tools = ["semgrep"]
```

A third-party tool needs only what Core must know about it:

```toml
id      = "semgrep"
kind    = "tool"
version = "0.1.0"
core    = ">=5.1,<6"

[foreign_agents]                               # exact agent name = tier
"semgrep-plugin:semgrep-scanner" = "research"
```

| Rule | Reason |
|---|---|
| One archetype per project; `add` refuses a second one, `KS_PROJECT.md` included | Two would give conflicting rules |
| Settings may only restrict: `permissions.deny` and `permissions.ask` rules for Claude Code, `"deny"` rules under `permissions.hardened.filesystem` for Codex | Anything else in those files can run commands, start servers or loosen permissions for everyone who opens the project |
| No hooks | Two plugins' hooks cannot be ordered; Core's hooks do the checking |
| `[files]` is for documents and templates: no hidden file or folder (`.git`, `.claude`, `.mcp.json`, `.github` …), no `AGENTS.md` or `CLAUDE.md` in any folder, no `KS_*.md`, nothing outside the project | Tools read or run those files by themselves, or they belong to the project |
| A setting that already has another value blocks `add` | A module never overrules the project |
| `[gates]` and `[artifacts]` are refused for now | Their format is decided with the first module that needs them |

`module.toml` and `state.json` in `.tksfw/modules/<id>/` are written by `ks module`; do not edit them. To test a
module without installing its plugin, add it from its folder: `ks module add ./my-plugin`.
