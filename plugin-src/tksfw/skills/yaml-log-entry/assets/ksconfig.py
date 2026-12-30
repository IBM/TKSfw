#!/usr/bin/env python3
"""Effective project configuration: the plugin's defaults overlaid with the project's own values (5.0.0, ADR 0019).

    <plugin>/config.defaults.toml   every value, maintained by TKSfw, replaced on upgrade
    <project>/.tksfw/config.toml    only what this project changes, never overwritten by TKSfw

Tables merge key by key; any other value in the project file replaces the default. A project file that still
holds a complete copy (before 5.0.0) stays valid: each of its values overrides its default. Inside a table the
project's keys come first, because the order of the [routing.*] tables decides which one wins a provider match.

Imported by the hooks, the skill scripts and ks. Standard library only; importing it has no side effects.
"""
import os

try:
    import tomllib
except ImportError:                                          # Python < 3.11: callers treat None as "no configuration"
    tomllib = None

DEFAULTS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "config.defaults.toml"))


def merge(base, over):
    """`over` on top of `base`, tables merged recursively, keys of `over` first."""
    out = {}
    for k, v in over.items():
        out[k] = merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    for k, v in base.items():
        out.setdefault(k, v)
    return out


def _read(path):
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def load(project_file=None):
    """The merged configuration, or None without tomllib. A missing project file means "no changes".
    Raises on TOML syntax errors: the caller decides whether that blocks."""
    if tomllib is None:
        return None
    over = _read(project_file) if project_file and os.path.isfile(project_file) else {}
    return merge(_read(DEFAULTS), over)
