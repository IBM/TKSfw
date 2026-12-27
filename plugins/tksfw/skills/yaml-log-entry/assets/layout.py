#!/usr/bin/env python3
"""Where TKSfw keeps its files inside a project — the ONE place that knows (4.0.0, ADR 0018).

    .tksfw/                 owned by TKSfw: configuration and state
      .tksfw.json           arming manifest
      config.toml           project configuration (routing, hil, state, delegation)
      workarea/             ledgers, tasks.md, STATE.md, archive/, exports/, .hook-state/
      worktrees/            subagent git worktrees
      history/              previous generations (ks project reset --archive)
    .agents/                shared with the harnesses: agents/, skills/, hooks/ (full mode)

Before 4.0.0 all of the above lived in `.agents/`. Such a project keeps working where it is until it is
migrated (`ks project migrate`, or any `ks project update`): `resolve()` returns the legacy paths for it.
A project is in exactly one layout at a time; nothing ever reads or writes both.

Imported by the hooks, the skill scripts, new_project.py and ks. It lives in yaml-log-entry/assets because
that folder travels with every copy of the skills (plugin, project, .claude/skills mirror). Standard library only; importing it has no side effects.
"""
import os

DIR = ".tksfw"
LEGACY_DIR = ".agents"
MANIFEST_NAME = ".tksfw.json"
MOVED_DIRS = ("workarea", "worktrees", "history")           # config.toml and the manifest move as files


class Layout:
    """Absolute paths plus project-relative `*_rel` twins ('/'-separated)."""

    def __init__(self, root, base):
        self.root, self.base, self.legacy = root, base, base == LEGACY_DIR
        for attr, name in (("manifest", MANIFEST_NAME), ("workarea", "workarea"),
                           ("worktrees", "worktrees"), ("history", "history"), ("config", "config.toml")):
            if attr == "config" and self.legacy and not os.path.isfile(os.path.join(root, base, name)) \
                    and os.path.isfile(os.path.join(root, base, "models.toml")):
                name = "models.toml"                         # pre-3.0.0 name
            setattr(self, attr, os.path.join(root, base, name))
            setattr(self, attr + "_rel", f"{base}/{name}")


def resolve(root):
    """The layout of the project at `root`. The manifest decides; without one, the work area does (projects
    older than the manifest, test fixtures). Nothing found → the current layout."""
    for name, exists in ((MANIFEST_NAME, os.path.isfile), ("workarea", os.path.isdir)):
        for base in (DIR, LEGACY_DIR):
            if exists(os.path.join(root, base, name)):
                return Layout(root, base)
    return Layout(root, DIR)


def has_manifest(path):
    return any(os.path.isfile(os.path.join(path, b, MANIFEST_NAME)) for b in (DIR, LEGACY_DIR))


def has_workarea(path):
    return any(os.path.isdir(os.path.join(path, b, "workarea")) for b in (DIR, LEGACY_DIR))


def leftovers(root):
    """TKSfw files still in `.agents/`: a legacy project, or remains next to an already migrated one."""
    return os.path.isfile(os.path.join(root, LEGACY_DIR, MANIFEST_NAME)) or os.path.isdir(os.path.join(root, LEGACY_DIR, "workarea"))


def looks_like_project(path):
    return os.path.exists(os.path.join(path, "AGENTS.md")) or has_workarea(path)


def find_up(start, predicate):
    """Nearest ancestor of `start` (itself included) satisfying `predicate`, or None."""
    cur = os.path.abspath(start)
    while True:
        if predicate(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def project_root(required=True):
    """$TKSFW_PROJECT_ROOT, else the nearest ancestor of cwd with a work area (skill scripts)."""
    p = os.environ.get("TKSFW_PROJECT_ROOT")
    if p:
        return os.path.abspath(p)
    root = find_up(os.getcwd(), has_workarea)
    if root is None and required:
        raise SystemExit(f"no {DIR}/workarea found upward from cwd (set TKSFW_PROJECT_ROOT)")
    return root


def newer(a, b):
    """True when version string `a` is newer than `b`; False when either is unreadable."""
    try:
        def key(v):
            return tuple(int(x) for x in v.split("-")[0].split("+")[0].split(".")[:3])
        return key(a) > key(b)
    except Exception:
        return False
