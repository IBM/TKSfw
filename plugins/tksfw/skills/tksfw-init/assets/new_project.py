#!/usr/bin/env python3
"""Instantiate the TKS method in a project folder from template/ (works on Box-synced folders).

    python3 tools/new_project.py /path/to/project                 # full: method text + in-project tooling
    python3 tools/new_project.py /path/to/project --plugin-mode   # method text only; tooling comes from
                                                                  # the installed tksfw plugin
    python3 tools/new_project.py /path/to/project --update        # refresh unmodified framework files,
                                                                  # report locally edited ones, never overwrite them
    python3 tools/new_project.py /path/to/project --migrate [--dry-run]   # pre-4.0.0 project: .agents/ → .tksfw/
                                                                  # (--update does it too)
    python3 tools/new_project.py /path/to/project --drift         # report only: unchanged / outdated / edited / missing
    python3 tools/new_project.py /path/to/project --disable       # disarm: hooks/routing become inert here
    python3 tools/new_project.py /path/to/project --enable        # re-arm
    python3 tools/new_project.py --set-operator "Carlos Veira"    # write ~/.config/tksfw/user.toml (per user, once)
    python3 tools/new_project.py --show-operator                  # resolved operator name and its source

Full mode copies:   AGENTS.md, CLAUDE.local.md, .agents/{hooks,skills,agents}, .tksfw/, .codex/, .claude/settings.json
                    then runs .agents/hooks/sync_harness.py (generates .codex/hooks.json,
                    .claude/settings.json and the .claude/skills mirrors).
Plugin mode copies: AGENTS.md, CLAUDE.local.md, .tksfw/, .agents/agents/, .codex/config.toml,
                    .claude/settings.json (permission deny rules — the Claude Code twin of .codex/config.toml)
--update also removes files the template no longer ships when they are still byte-identical to what was
installed (pristine); an edited copy is kept and listed.
                    (no hooks, no skills, no harness mirrors — the plugin provides them).

A manifest `.tksfw/.tksfw.json` records the framework version, `enabled` (the ARMING switch every
hook checks first — false makes the framework inert in this project on both harnesses) and the
SHA-256 of every file installed, so --update can tell "unchanged since install" (safe to refresh)
from "edited locally" (kept, listed for manual merge). Standard library only; no git required.
"""
import sys
sys.dont_write_bytecode = True
import os
import json
import shutil
import hashlib
import re
import argparse
import subprocess
import glob
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# Two layouts: repository (tools/new_project.py + ../template + ../VERSION) and plugin skill assets
# (skills/tksfw-init/assets/{new_project.py,template/,VERSION}).
REPO = HERE if os.path.isdir(os.path.join(HERE, "template")) else os.path.normpath(os.path.join(HERE, ".."))
TEMPLATE = os.path.join(REPO, "template")
MANIFEST_REL = os.path.join(".tksfw", ".tksfw.json")
sys.path.insert(0, os.path.join(TEMPLATE, ".agents", "skills", "yaml-log-entry", "assets"))
import layout  # noqa: E402  (shared module: where a project keeps its TKSfw files)
SKIP_NAMES = {"__pycache__", ".DS_Store", ".hook-state", "STATE.md", ".mirror.json"}
PLUGIN_MODE_EXCLUDE_TOP = {os.path.join(".agents", "hooks"), os.path.join(".agents", "skills")}


def version():
    with open(os.path.join(REPO, "VERSION"), encoding="utf-8") as fh:
        return fh.read().strip()


def _norm_hash(rel, path):
    """Hash for classification. `.codex/config.toml` is compared without the top-level `model` /
    `model_reasoning_effort` lines that `ks` writes for the main session (3.2.0), so they never count as
    a local edit; the refresh keeps them (see the copy loop)."""
    if rel.replace(os.sep, "/") == ".codex/config.toml":
        with open(path, encoding="utf-8") as fh:
            body = "".join(l for l in fh if not re.match(r'^(model|model_reasoning_effort)\s*=', l))
        return hashlib.sha256(body.encode("utf-8")).hexdigest()
    return sha256(path)


def _model_lines(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return [l for l in fh if re.match(r'^(model|model_reasoning_effort)\s*=', l)]
    except OSError:
        return []


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def template_files(plugin_mode):
    for dirpath, dirnames, filenames in os.walk(TEMPLATE):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES)
        rel_dir = os.path.relpath(dirpath, TEMPLATE)
        rel_dir = "" if rel_dir == "." else rel_dir
        if plugin_mode and any(rel_dir == x or rel_dir.startswith(x + os.sep) for x in PLUGIN_MODE_EXCLUDE_TOP):
            continue
        for f in sorted(filenames):
            if f in SKIP_NAMES or f.startswith("._") or f.endswith(".pyc"):
                continue
            yield os.path.join(rel_dir, f) if rel_dir else f


def _operator_name():
    """Operator from the hooks' resolution (user.toml / TKSFW_USER / git), or None — best effort."""
    try:
        sys.path.insert(0, os.path.join(TEMPLATE, ".agents", "hooks"))
        import hooklib as H
        return H.operator_source()[0] or None
    except Exception:
        return None


def load_manifest(target):
    p = layout.resolve(target).manifest                   # .tksfw/, or .agents/ before the 4.0.0 migration
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    return None


# ----------------------------------------------------------------------------- layout migration (4.0.0, ADR 0018)
MOVED_RE = re.compile(r"(?<![\w~-])(?<!~/)(?<!\w/)\.agents/(workarea|worktrees|history|config\.toml|\.tksfw\.json)(?![\w-])")
OLD_PATH_CODE_RE = re.compile(r"""\.agents(/|["'], ["'])(workarea|worktrees|history|config\.toml|\.tksfw\.json)(?![\w-])""")
REGENERATED = ("STATE.md", ".keep")                        # on a collision the copy already in .tksfw/ wins


def _rewrite(text):
    return MOVED_RE.sub(r".tksfw/\1", text)


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _files_under(top):
    for d, dirs, files in os.walk(top):
        for f in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
            yield os.path.relpath(os.path.join(d, f), top)


def _active_sessions(workarea, within=1800):
    out = []
    for p in glob.glob(os.path.join(workarea, ".hook-state", "sessions", "*.json")):
        try:
            rec = json.loads(_read(p) or "{}")
            if not rec.get("ended") and time.time() - float(rec.get("last_seen", 0)) <= within:
                out.append(str(rec.get("token") or os.path.basename(p)[:-5]))
        except Exception:
            continue
    return out


def migration_plan(target, prev):
    """What moving `.agents/` → `.tksfw/` means for this project, or None when there is nothing to move.
    {"moves": [[from, to]], "blockers": [str], "mentions": [str], "sessions": [token]}. Writes nothing."""
    old, new = os.path.join(target, layout.LEGACY_DIR), os.path.join(target, layout.DIR)
    moves, blockers = [], []
    if layout.leftovers(target):
        for name in ("workarea", "history"):
            if os.path.isdir(os.path.join(old, name)):
                moves.append([f".agents/{name}", f".tksfw/{name}"])
        for name in ("config.toml", "models.toml"):
            body = _read(os.path.join(old, name))
            if body is None:
                continue
            ours = f".agents/{name}" in ((prev or {}).get("files") or {}) or re.search(r"^\[(tiers|roles|routing\.)", body, re.M)
            if ours:                                       # another tool's .agents/config.toml stays where it is
                moves.append([f".agents/{name}", ".tksfw/config.toml"])
                break
        if os.path.isfile(os.path.join(old, layout.MANIFEST_NAME)):
            moves.append([f".agents/{layout.MANIFEST_NAME}", f".tksfw/{layout.MANIFEST_NAME}"])   # LAST: until it moves the project is legacy
    if not moves:
        return None
    if os.path.exists(new) and not os.path.isdir(new):
        blockers.append(".tksfw exists and is not a folder")
    for src, dst in moves:
        s, d = os.path.join(target, src), os.path.join(target, dst)
        if not os.path.lexists(d):
            continue
        pairs = [(s, d, dst)] if os.path.isfile(s) else [(os.path.join(s, r), os.path.join(d, r), f"{dst}/{r}") for r in _files_under(s)]
        for a, b, rel in pairs:
            if os.path.lexists(b) and not (".hook-state/" in rel or os.path.basename(rel) in REGENERATED) \
                    and not (os.path.isfile(a) and os.path.isfile(b) and sha256(a) == sha256(b)):
                blockers.append(f"{rel} exists in both layouts with different content — merge by hand, keep one")
    wt = os.path.join(old, "worktrees")
    live = sorted(d for d in os.listdir(wt) if os.path.isdir(os.path.join(wt, d))) if os.path.isdir(wt) else []
    if live:
        blockers.append(f"{len(live)} agent worktree(s) in .agents/worktrees ({', '.join(live[:4])}) — merge and prune them first (delegate-work: workarea.py prune)")
    mentions, hard = [], []
    recorded = (prev or {}).get("files") or {}
    full = not (prev or {}).get("plugin_mode", False)
    for top in (".agents/hooks", ".agents/skills"):
        for r in sorted(_files_under(os.path.join(target, top))):
            rel, p = f"{top}/{r}", os.path.join(target, top, r)
            if "__pycache__" in rel or not OLD_PATH_CODE_RE.search(_read(p) or ""):
                continue
            if full and (rel in recorded or os.path.isfile(os.path.join(TEMPLATE, rel))):
                if rel.endswith(".py") and recorded.get(rel) != sha256(p):
                    hard.append(rel)                       # the refresh would keep it, and it would go on using the old paths
            else:
                mentions.append(f"{rel} (your own skill or script) uses the old paths")
    if hard:
        blockers.append(f"{len(hard)} framework script(s) edited locally still hard-code the old paths — restore them and re-apply your change on the new version: " + ", ".join(hard[:8]))
    lay = (prev or {}).get("layers") if isinstance((prev or {}).get("layers"), dict) else {}
    for rel in dict.fromkeys(["KS_PROJECT.md", "KS_SPEC.md", "CLAUDE.md", "README.md", ".claude/settings.json", ".claude/settings.local.json",
                              ".codex/config.toml", ".agents/workarea/deliverables.yaml", ".agents/workarea/tasks.md"]
                             + [v for v in lay.values() if isinstance(v, str)]):
        if OLD_PATH_CODE_RE.search(_read(os.path.join(target, rel)) or ""):
            mentions.append(_rewrite(rel) + " mentions the old paths")
    gi = (_read(os.path.join(target, ".gitignore")) or "").splitlines()
    if any(l.strip().strip("/") in (".agents", ".agents/*", ".agents/**") for l in gi) and not any(l.strip().strip("/") == ".tksfw" for l in gi):
        mentions.append(".gitignore ignores .agents/ as a whole but not .tksfw/ — add it if the ledgers must stay out of git")
    return {"moves": moves, "blockers": blockers, "mentions": mentions, "sessions": _active_sessions(os.path.join(old, "workarea"))}


def _move(src, dst):
    """Move a file or folder; into an existing folder, merge file by file (collisions were vetted by the plan)."""
    if not os.path.lexists(src):
        return
    if not os.path.lexists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(src, dst)
        return
    if os.path.isdir(src) and not os.path.islink(src):
        for name in os.listdir(src):
            _move(os.path.join(src, name), os.path.join(dst, name))
        os.rmdir(src)
    else:
        os.remove(src)                                     # identical, or regenerated: the copy in .tksfw/ stays


def _rekey(o):
    """Old project-relative paths → new, in the hook state (dict keys and string values)."""
    if isinstance(o, dict):
        return {(_rewrite(k) if isinstance(k, str) else k): _rekey(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_rekey(x) for x in o]
    return _rewrite(o) if isinstance(o, str) else o


def _write(path, text):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def migrate_layout(target, plan):
    """Execute a blocker-free plan. Re-runnable: the manifest moves last, so an interrupted run is still a
    legacy project and the next run finishes the job. Ledger entries are never rewritten."""
    new = os.path.join(target, layout.DIR)
    manifest_mv = [m for m in plan["moves"] if m[0].endswith(layout.MANIFEST_NAME)]
    for src, dst in [m for m in plan["moves"] if m not in manifest_mv]:
        _move(os.path.join(target, src), os.path.join(target, dst))
    # hook state is keyed by path: without this every moved ledger would look like deleted entries
    for p in glob.glob(os.path.join(new, "workarea", ".hook-state", "**", "*.json*"), recursive=True):
        body = _read(p)
        if not body or ".agents/" not in body:
            continue
        try:
            if p.endswith(".jsonl"):
                out = "".join(json.dumps(_rekey(json.loads(l)), ensure_ascii=False) + "\n" for l in body.splitlines() if l.strip())
            elif p.endswith(".json"):
                out = json.dumps(_rekey(json.loads(body)), indent=0)
            else:
                continue
        except ValueError:
            continue                                       # a torn line/file: the hooks tolerate it as it is
        _write(p, out)
    wt = os.path.join(target, layout.LEGACY_DIR, "worktrees")
    if os.path.isdir(wt) and not os.listdir(wt):
        os.rmdir(wt)
    for src, dst in manifest_mv:
        _move(os.path.join(target, src), os.path.join(target, dst))


def migrated_manifest(prev):
    """The previous manifest with its recorded paths translated (hash keys, history and layer paths)."""
    prev = dict(prev or {})
    files = {k.replace(os.sep, "/"): v for k, v in (prev.get("files") or {}).items()}
    if ".agents/models.toml" in files:
        files[".agents/config.toml"] = files.pop(".agents/models.toml")
    prev["files"] = {_rewrite(k): v for k, v in files.items()}
    for key in ("resets", "layers"):
        if prev.get(key):
            prev[key] = _rekey(prev[key])
    return prev


def rewrite_references(target, kept):
    """After the refresh: point the instruction files the refresh could not replace at the new paths —
    locally edited framework text, agent definitions, .gitignore. Returns the files changed."""
    rels = [r for r in kept if r.endswith((".md", ".toml"))]
    rels += [os.path.relpath(p, target) for p in sorted(glob.glob(os.path.join(target, ".agents", "agents", "*.toml")))]
    changed = []
    for rel in dict.fromkeys(rels + ([".gitignore"])):
        p = os.path.join(target, rel)
        body = _read(p)
        if body is None:
            continue
        text = re.sub(r"(?m)^(!?/?)\.agents/(workarea|worktrees|history|config\.toml|\.tksfw\.json)(?![\w-])", r"\1.tksfw/\2", body) \
            if rel == ".gitignore" else _rewrite(body)
        if text != body:
            _write(p, text)
            changed.append(rel)
    if any(r.replace(os.sep, "/").startswith(".agents/agents/") for r in changed):          # their harness mirrors carry a copy of the text
        subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import agentlib; agentlib.sync(check=False)",
                        os.path.join(TEMPLATE, ".agents", "hooks")], cwd=target, env={**os.environ, "TKSFW_PROJECT_ROOT": target}, capture_output=True)
    return changed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?")
    ap.add_argument("--plugin-mode", action="store_true")
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--migrate", action="store_true", help="move a pre-4.0.0 project from .agents/ to .tksfw/ (what --update also does); nothing to do on a current one")
    ap.add_argument("--dry-run", action="store_true", help="with --migrate: print the plan, write nothing")
    ap.add_argument("--force", action="store_true", help="migrate although sessions look active")
    ap.add_argument("--allow-downgrade", action="store_true", help="let --update replace a project written by a NEWER framework version")
    ap.add_argument("--no-sync", action="store_true", help="skip sync_harness.py after copying")
    ap.add_argument("--disable", action="store_true", help="set enabled=false in .tksfw/.tksfw.json (disarm)")
    ap.add_argument("--enable", action="store_true", help="set enabled=true in .tksfw/.tksfw.json (re-arm)")
    ap.add_argument("--drift", action="store_true", help="report the project's framework files against this version; exit 1 on drift; writes nothing")
    ap.add_argument("--json", action="store_true", help="machine-readable output (drift report, or the init/update/enable/disable result) — `ks` renders it")
    ap.add_argument("--set-operator", metavar="NAME", help="write the per-user config ~/.config/tksfw/user.toml (OwnerSessionUserName)")
    ap.add_argument("--show-operator", action="store_true", help="print the resolved operator name and its source; exit 1 when unset")
    a = ap.parse_args()
    if a.set_operator is not None or a.show_operator:
        sys.path.insert(0, os.path.join(TEMPLATE, ".agents", "hooks"))
        os.environ.setdefault("TKSFW_PROJECT_ROOT", os.getcwd())
        import hooklib as H
        if a.set_operator is not None:
            path = H.write_operator(a.set_operator)
            print(f"operator set: {a.set_operator.strip()!r} → {path}")
        name, src = H.operator_source()
        if not name:
            sys.exit(f"operator UNKNOWN — run --set-operator \"<name>\" (writes {H.USER_CONFIG}) or export TKSFW_USER")
        print(f"operator: {name}  (source: {src}{'' if src != 'git' else ' — fallback; set it with --set-operator'})")
        return
    if not a.target:
        ap.error("target is required")
    target = os.path.abspath(a.target)
    os.makedirs(target, exist_ok=True)
    prev = load_manifest(target)
    if a.disable or a.enable:
        if prev is None:
            sys.exit(f"{target} has no .tksfw/.tksfw.json — initialise it first (or --update an existing project)")
        prev["enabled"] = bool(a.enable) and not a.disable
        with open(layout.resolve(target).manifest, "w", encoding="utf-8") as fh:
            json.dump(prev, fh, indent=2, sort_keys=True)
            fh.write("\n")
        if a.json:
            print(json.dumps({"action": "enable" if prev["enabled"] else "disable", "root": target, "enabled": prev["enabled"], "version": prev.get("version")}))
            return
        print(f"TKSfw {'ARMED' if prev['enabled'] else 'DISARMED'} in {target} (.tksfw/.tksfw.json enabled={str(prev['enabled']).lower()})")
        return
    if (a.update or a.migrate) and prev and layout.newer(str(prev.get("version")), version()) and not a.allow_downgrade:
        sys.exit(f"refusing: {target} was upgraded to TKSfw {prev.get('version')}, this installation is OLDER ({version()}) — upgrade the "
                 "framework on this machine first (docs/getting-started.md, 'Upgrade the framework'); --allow-downgrade overrides")
    plan = None
    if a.migrate or a.update:
        plan = migration_plan(target, prev)
        if a.migrate and plan is None:
            if prev is None:
                sys.exit(f"{target} carries no TKSfw manifest — nothing to migrate")
            print(json.dumps({"action": "migrate", "root": target, "version": prev.get("version"), "needed": False}) if a.json
                  else f"{target} already uses .tksfw/ — nothing to migrate")
            return
        if a.migrate and a.dry_run:
            if a.json:
                print(json.dumps({"action": "migrate", "root": target, "version": version(), "previous": (prev or {}).get("version"), "needed": True, "dry_run": True, **plan}, indent=2))
            else:
                for s_, d_ in plan["moves"]:
                    print(f"  move  {s_} → {d_}")
                for label in ("blockers", "sessions", "mentions"):
                    for x in plan[label]:
                        print(f"  {label[:-1]}: {x}")
                print("dry run — nothing changed")
            return
        if plan and plan["blockers"]:
            sys.exit("cannot move this project from .agents/ to .tksfw/ yet (nothing changed):\n" + "\n".join("  - " + b for b in plan["blockers"]))
        if plan and plan["sessions"] and not a.force:
            sys.exit(f"cannot move this project from .agents/ to .tksfw/ while sessions are active ({', '.join(plan['sessions'])}) — close them and run "
                     "`ks project migrate`; --force if they are known to be closed")
    if a.dry_run:
        ap.error("--dry-run goes with --migrate")
    a.update = a.update or a.migrate
    if a.drift:
        if prev is None:
            sys.exit(f"{target} carries no .tksfw/.tksfw.json — not a TKSfw project")
        pm = prev.get("plugin_mode", False)
        rep = {"version_project": prev.get("version"), "version_installed": version(), "plugin_mode": pm,
               "enabled": prev.get("enabled", True) is not False, "unchanged": [], "outdated": [], "edited": [], "missing": []}
        rep["legacy_layout"] = layout.resolve(target).legacy
        ph = migrated_manifest(prev)["files"]
        for rel in template_files(pm):
            dst = os.path.join(target, rel)
            if rep["legacy_layout"] and rel.startswith(layout.DIR + os.sep):       # not migrated yet: compare in place
                dst = layout.resolve(target).config if rel.endswith("config.toml") else os.path.join(target, layout.LEGACY_DIR, rel[len(layout.DIR) + 1:])
            h = sha256(os.path.join(TEMPLATE, rel))
            if not os.path.exists(dst):
                rep["missing"].append(rel)
            elif _norm_hash(rel, dst) == h:
                rep["unchanged"].append(rel)
            elif ph.get(rel) == _norm_hash(rel, dst):
                rep["outdated"].append(rel)            # untouched locally, newer in this version
            else:
                rep["edited"].append(rel)              # edited locally (merge by hand)
        drift = bool(rep["outdated"] or rep["edited"] or rep["missing"] or rep["legacy_layout"]) or rep["version_project"] != rep["version_installed"]
        rep["drift"] = drift
        if a.json:
            print(json.dumps(rep, indent=2))
        else:
            print(f"project v{rep['version_project']} · installed v{rep['version_installed']} · "
                  f"{'plugin' if pm else 'full'} mode · {'armed' if rep['enabled'] else 'DISARMED'}")
            for k in ("outdated", "edited", "missing"):
                if rep[k]:
                    print(f"  {k}: {len(rep[k])}")
                    for r in rep[k][:40]:
                        print(f"    {r}")
            print(f"  unchanged: {len(rep['unchanged'])}")
            print("no drift" if not drift else "DRIFT — `--update` refreshes outdated files; edited ones need a manual merge")
        sys.exit(1 if drift else 0)
    if prev and not a.update:
        sys.exit(f"{target} already carries TKSfw v{prev.get('version')} — use --update to refresh it")
    if not a.update and layout.leftovers(target):          # no manifest, but an old work area: a fresh install would start a second one
        sys.exit(f"{target} has a TKSfw work area in .agents/workarea (pre-4.0.0) — `ks project migrate {target}` (or --migrate) moves and arms it")
    if a.update and prev:
        plugin_mode = prev.get("plugin_mode", False) if not a.plugin_mode else True
    else:
        plugin_mode = a.plugin_mode
    migrated_cfg = bool(plan) and any(m[0].endswith("models.toml") for m in plan["moves"])     # pre-3.0.0 name
    if plan:
        migrate_layout(target, plan)
        prev = migrated_manifest(prev) if prev else prev
    prev_hashes = (prev or {}).get("files", {})

    installed, refreshed, kept, unchanged = [], [], [], []
    new_hashes = {}
    for rel in template_files(plugin_mode):
        src = os.path.join(TEMPLATE, rel)
        dst = os.path.join(target, rel)
        h = sha256(src)
        new_hashes[rel] = h
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            installed.append(rel)
            continue
        cur = _norm_hash(rel, dst)
        if cur == h:
            unchanged.append(rel)
        elif rel in prev_hashes and prev_hashes[rel] == cur:
            keep_lines = _model_lines(dst) if rel.replace(os.sep, "/") == ".codex/config.toml" else []
            shutil.copy2(src, dst)                     # untouched since install: safe to refresh
            if keep_lines:                             # re-insert the ks-written main-session model lines
                body = open(dst, encoding="utf-8").read().splitlines(keepends=True)
                idx = next((i for i, l in enumerate(body) if l.startswith("[")), len(body))
                body[idx:idx] = keep_lines
                open(dst, "w", encoding="utf-8").write("".join(body))
            refreshed.append(rel)
        else:
            kept.append(rel)                           # locally edited (or pre-existing): never overwrite

    removed, retired_kept = [], []
    for rel, h in prev_hashes.items():                 # files the template no longer ships (2.7.0)
        if rel in new_hashes:
            continue
        dst = os.path.join(target, rel)
        if not os.path.exists(dst):
            continue
        if sha256(dst) == h:
            os.remove(dst)
            removed.append(rel)
            d = os.path.dirname(dst)
            while d != target and os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
                d = os.path.dirname(d)
        else:
            retired_kept.append(rel)

    rewritten = rewrite_references(target, kept) if plan else []

    manifest = {"framework": "TKSfw", "version": version(), "plugin_mode": plugin_mode,
                "enabled": (prev or {}).get("enabled", True) is not False, "files": new_hashes}
    for keep in ("resets", "layers", "installs"):          # generation history (ks project reset); layer paths (ks layers pin); install log
        if (prev or {}).get(keep):
            manifest[keep] = prev[keep]
    # install log (2.5.0): every init/update is recorded here; the first session afterwards is told to log
    # it in changes.yaml (Layer CORE) — the operator has nothing to write by hand
    import datetime as _dt
    manifest.setdefault("installs", []).append({"ts": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "version": version(),
                                                "action": "update" if prev else "init", "mode": "plugin" if plugin_mode else "full",
                                                "operator": _operator_name(),
                                                **({"migrated": ".agents → .tksfw"} if plan else {})})
    manifest["installs"] = manifest["installs"][-20:]
    mp = os.path.join(target, MANIFEST_REL)
    os.makedirs(os.path.dirname(mp), exist_ok=True)
    with open(mp, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")

    if a.json:
        print(json.dumps({"action": "update" if prev else "init", "version": manifest["version"], "previous": (prev or {}).get("version"),
                          "root": target, "mode": "plugin" if plugin_mode else "full", "migrated_config": bool(migrated_cfg),
                          "migrated": {"moves": plan["moves"], "rewritten": rewritten, "mentions": plan["mentions"]} if plan else None,
                          "installed": installed, "refreshed": refreshed, "kept": kept, "removed": removed, "retired_kept": retired_kept,
                          "unchanged": len(unchanged)}, indent=2))
        if not plugin_mode and not a.no_sync:
            sync = os.path.join(target, ".agents", "hooks", "sync_harness.py")
            if os.path.isfile(sync):
                subprocess.run([sys.executable, sync], cwd=target, check=False, capture_output=True)
        return
    print(f"TKSfw v{manifest['version']} → {target}  ({'plugin' if plugin_mode else 'full'} mode)")
    if plan:
        for s_, d_ in plan["moves"]:
            print(f"  moved: {s_} → {d_}")
        for r in rewritten:
            print(f"  paths updated in: {r}")
        for m in plan["mentions"]:
            print(f"  check by hand: {m}")
    if migrated_cfg:
        print("  renamed: .agents/models.toml → .tksfw/config.toml (content kept; routing pin, HIL and limits survive)")
    for label, items in (("installed", installed), ("refreshed", refreshed), ("kept (edited locally)", kept),
                         ("removed (retired by the template, pristine)", removed), ("retired but edited locally — delete by hand", retired_kept)):
        if items:
            print(f"  {label}: {len(items)}")
            for r in items[:40]:
                print(f"    {r}")
    print(f"  unchanged: {len(unchanged)}")

    if not plugin_mode and not a.no_sync:
        sync = os.path.join(target, ".agents", "hooks", "sync_harness.py")
        if os.path.isfile(sync):
            print("running sync_harness.py …")
            subprocess.run([sys.executable, sync], cwd=target, check=False)
    action = "update" if prev else "install"
    print(f"\nRecorded: {action} of v{manifest['version']} in .tksfw/.tksfw.json — the first session logs it in "
          "changes.yaml (Layer CORE); nothing to write by hand.")
    print("\nNext steps")
    if plugin_mode:
        print("  1. Launch Codex (or Claude Code) in this folder. Codex asks once to trust the project's .codex layer — accept.")
        print("  2. `ks doctor` here: 0 FAIL means the project is ready. Hooks run from the installed plugin, so there is")
        print("     nothing to re-trust for this project unless the framework itself was upgraded (doctor says so).")
    else:
        print("  1. Launch Codex (or Claude Code) in this folder. Codex asks to trust the project's .codex layer — accept —")
        print("     and lists the project's hooks: type /hooks and trust them (full mode ships its own hooks).")
        print("  2. `ks harness retrust --ack` to record that trust, then `ks doctor` — 0 FAIL means ready.")
    print("  3. Optional: describe the project in KS_PROJECT.md (archetype) / KS_SPEC.md (project spec).")
    print("  4. Start the run with the ks-start skill: Codex `$ks-start` (or /skills → ks-start); Claude Code `/tksfw:ks-start` (`/ks-start` when unambiguous).")
    if kept:
        print(f"\nReview the {len(kept)} locally edited file(s) against template/ and merge by hand.")


if __name__ == "__main__":
    main()
