---
name: tksfw-init
description: >
  Initialise, update, arm or disarm the TKS method in the CURRENT project folder from the installed tksfw
  plugin (no repository checkout needed): writes AGENTS.md, CLAUDE.local.md, .tksfw/workarea/,
  .tksfw/config.toml, .agents/agents/, .codex/config.toml and the arming manifest .tksfw/.tksfw.json.
  Use when the user asks to apply/initialise/set up the TKS framework or method in a project, to update a
  project to the installed framework version (SessionStart reports "version skew"), to disable/enable the
  framework for this project, or to add, update or remove a project module (an archetype or a third-party
  tool). Never run it unasked: a folder without .tksfw/.tksfw.json is
  deliberately outside the method.
---

# tksfw-init — instantiate the method in a project

The plugin carries the method template (`assets/template/`) and the installer (`assets/new_project.py`).
Everything it writes is plain files inside the project; the plugin directory itself is never written to.

## Procedure

1. Confirm the target is the project root the user means (the folder that should own `AGENTS.md`).
   If `.tksfw/.tksfw.json` (or, before 4.0.0, `.agents/.tksfw.json`) already exists there, use `--update`, `--disable` or `--enable` — never a
   fresh install.
2. Run, from the plugin (replace `<PLUGIN>` with this skill's parent plugin root — in hooks it is
   `$CLAUDE_PLUGIN_ROOT`; from a skill, use the absolute path of this SKILL.md's `../..`):

   | Goal | Command |
   |---|---|
   | New project | `python3 <PLUGIN>/skills/tksfw-init/assets/new_project.py <project>` |
   | Update to the installed version (keeps locally edited files, lists them) | `… <project> --update` |
   | Move a pre-4.0.0 project from `.agents/` to `.tksfw/` (`--update` does it too) | `… <project> --migrate --dry-run`, show the plan, then `… <project> --migrate` |
   | Disarm / re-arm the framework here | `… <project> --disable` / `--enable` |
   | Set / show the operator name (per user, once; `~/.config/tksfw/user.toml`) | `… --set-operator "<name>"` / `… --show-operator` |
3. Report what was installed / refreshed / kept. Locally edited framework files must be merged by hand —
   show the user the list. The project layers (`KS_PROJECT.md` archetype, `KS_SPEC.md` project spec, or paths pinned under
   `layers` in `.tksfw/.tksfw.json`) are the user's content: `--update` never touches them and preserves
   the `layers` stanza. On a new project, suggest writing `KS_SPEC.md` (and `KS_PROJECT.md` when an archetype
   applies); the first session then lists them at start and the `ks-start` skill (`$ks-start` in Codex, `/tksfw:ks-start` in Claude Code) begins execution.
4. Log the initialisation or update in `.tksfw/workarea/changes.yaml` (Layer CORE) via the
   `yaml-log-entry` skill once the project is armed.

## Project modules

A module is what a plugin brings to one project: an archetype, agents, settings (`docs/modules.md` in the TKSfw
repository). The user runs `ks module` in a terminal with every session of the project closed, this one included,
because it refuses while sessions are active. Do not run it with `--force` unless the user says so.

| The user wants to | Tell them to run, in the project |
|---|---|
| Add a module (its plugin is installed in the harness first) | `ks module add <plugin or id>` |
| See the modules and what they allow — you may run this one | `ks module list` |
| Switch one off or on, update it, remove it | `ks module disable`, `enable`, `update` or `remove <id>` |

Never create or edit files in `.tksfw/modules/` by hand. The next session shows the result in its Modules block.

## Notes

- Migration refuses while sessions are active, this one included: ask the user to close the session and run
  `ks project migrate` in a terminal. Never pass `--force` or `--allow-downgrade` unless the user says so.
- Every machine that opens the project needs TKSfw 4.0.0 or newer BEFORE it is migrated; older versions
  stay inert in a migrated project.
- A project contains no hooks or skills of the framework; the installed plugin serves them.
- `.claude/settings.json` and `.codex/config.toml` are shared with other tools: only TKSfw's own settings in
  them are added or refreshed. `.tksfw/config.toml` holds the project's changes to the plugin's defaults and
  is never overwritten.
- A disarmed project (`"enabled": false`) keeps all its files; the hooks and model routing simply
  stop acting there until `--enable`.
- Operator name: ledger entries record `OwnerSessionUserName`. If the SessionStart line shows
  "UNKNOWN" or "(from git config — set it)", run `… --set-operator "<name>"` once on this machine
  (writes `~/.config/tksfw/user.toml`); `TKSFW_USER` overrides it.
- Provider routing: check it after the first install (`ks routing list`): one `[routing.<provider>]` table must
  match the provider this machine uses; the project's own tables go in `.tksfw/config.toml`.
