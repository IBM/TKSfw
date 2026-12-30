#!/usr/bin/env python3
"""What differs between harnesses, one adapter each (5.1.0, ADR 0019): the shared settings file, where agent
definitions go, and which plugins are installed. A new harness is a new entry in HARNESSES.

(The hook payload differences are small and stay in hooklib.py / route_model.py.) Standard library only.
"""
import glob
import json
import os

try:
    import tomllib
except ImportError:
    tomllib = None


class Claude:
    id, label = "claude", "Claude Code"
    settings = ".claude/settings.json"
    agents_dir, agents_ext = ".claude/agents", ".md"

    @staticmethod
    def plugins():
        """{plugin name: [install folder, …]} of the installed plugins, or None when the registry cannot be read.
        The registry decides: the cache keeps the files of an uninstalled plugin for a while."""
        base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
        try:
            with open(os.path.join(base, "plugins", "installed_plugins.json"), encoding="utf-8") as fh:
                reg = json.load(fh)["plugins"]
            return {key.rsplit("@", 1)[0]: [e["installPath"] for e in entries if e.get("installPath")] for key, entries in reg.items()}
        except Exception:
            return None


class Codex:
    id, label = "codex", "Codex"
    settings = ".codex/config.toml"
    agents_dir, agents_ext = ".codex/agents", ".toml"

    @staticmethod
    def plugins():
        base = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
        try:
            with open(os.path.join(base, "config.toml"), "rb") as fh:
                reg = tomllib.load(fh).get("plugins") or {}
        except Exception:
            return None
        out = {}
        for key in reg:
            name, _sep, market = key.rpartition("@")
            if name:
                out[name] = sorted(glob.glob(os.path.join(base, "plugins", "cache", market, name, "*")))
        return out


HARNESSES = (Codex, Claude)


def plugin_installed(name):
    """True when a harness has the plugin, False when every readable registry lacks it, None when none can be read."""
    seen = [h.plugins() for h in HARNESSES]
    seen = [p for p in seen if p is not None]
    return any(name in p for p in seen) if seen else None


def plugin_folders():
    """[(plugin name, folder)] of every installed plugin, in harness order."""
    out = []
    for h in HARNESSES:
        for name, dirs in (h.plugins() or {}).items():
            out += [(name, d) for d in dirs if os.path.isdir(d)]
    return out
