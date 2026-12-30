#!/usr/bin/env python3
"""Assemble the TKSfw plugins (one directory each, two manifests each) and package them.

tksfw (method tooling)
  VERSION                               version injected into both manifests
  plugin-src/tksfw/**                    plugins/tksfw/**                  manifests, README, hooks/, skills/ (tests/ dropped),
                                                                           config.defaults.toml, bootstrap/ stanzas
  tools/ks, tools/ks-completion.sh      plugins/tksfw/bin/                 the ks command line (self-locating)
  template/** + tools/new_project.py    plugins/tksfw/skills/tksfw-init/assets/{template,new_project.py,VERSION}
                                                                           what a project receives, and the installer

tksfw-tools (MCP servers — copied verbatim from plugin-src/tksfw-tools, version injected)
  plugin-src/tksfw-tools/**              plugins/tksfw-tools/**            manifests, mcp/*.json, hooks/

Why ${CLAUDE_PLUGIN_ROOT} in a shared hooks.json: Claude Code exports it to hook processes, and
Codex sets both PLUGIN_ROOT and (for compatibility) CLAUDE_PLUGIN_ROOT, so one file serves both.

Packages written to dist/ (all reproducible from the repo):
  <plugin>-plugin-<v>.zip     each plugin directory alone (top-level folder `<plugin>/`)
  tksfw-<v>.zip               the framework bundle (unzips to tksfw/): both catalogs + plugins/* + docs, README, CHANGELOG, CREDITS, VERSION
A SHA256SUMS file accompanies the ZIPs (Claude Code `archive` sources can pin `sha256`).

Usage:  python3 tools/build_plugin.py [--no-zip] [--check]
  --check   build into a temp dir and compare with plugins/tksfw/ (exit 1 on drift) — for CI/tests
"""
import sys
sys.dont_write_bytecode = True
import os
import re
import json
import shutil
import hashlib
import zipfile
import tempfile
import argparse
import filecmp

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
TEMPLATE = os.path.join(REPO, "template")
PLUGIN_SRC = os.path.join(REPO, "plugin-src", "tksfw")
PLUGINS_OUT = os.path.join(REPO, "plugins")
PLUGIN_OUT = os.path.join(PLUGINS_OUT, "tksfw")
DIST = os.path.join(REPO, "dist")
NAME = "tksfw"
STATIC_PLUGINS = ("tksfw-tools",)          # copied verbatim from plugin-src/<name>, version injected
IGNORE = shutil.ignore_patterns("__pycache__", ".DS_Store", "._*", ".mirror.json", "*.pyc")
SKILL_DROP_DIRS = {"tests"}
HOOK_SCRIPT = re.compile(r'/hooks/([A-Za-z0-9_]+\.py)"')


def version():
    with open(os.path.join(REPO, "VERSION"), encoding="utf-8") as fh:
        v = fh.read().strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?", v):
        sys.exit(f"VERSION must be semver, got {v!r}")
    return v


def copy_method(out):
    """plugin-src/tksfw/{skills,hooks,bootstrap,config.defaults.toml} → the plugin, skill tests dropped. Returns the skill names."""
    for sub in ("skills", "hooks", "bootstrap"):
        shutil.copytree(os.path.join(PLUGIN_SRC, sub), os.path.join(out, sub), ignore=IGNORE)
    shutil.copy2(os.path.join(PLUGIN_SRC, "config.defaults.toml"), os.path.join(out, "config.defaults.toml"))
    names = sorted(os.listdir(os.path.join(out, "skills")))
    for name in names:
        if not os.path.isfile(os.path.join(out, "skills", name, "SKILL.md")):
            sys.exit(f"plugin-src/tksfw/skills/{name} has no SKILL.md")
        for d in SKILL_DROP_DIRS:
            shutil.rmtree(os.path.join(out, "skills", name, d), ignore_errors=True)
    return names


def write_manifests(out, ver, src=PLUGIN_SRC, name=NAME):
    for sub in (".codex-plugin", ".claude-plugin"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
        with open(os.path.join(src, sub, "plugin.json"), encoding="utf-8") as fh:
            m = json.load(fh)
        m["version"] = ver
        if m.get("name") != name:
            sys.exit(f"{name}/{sub}/plugin.json: name must be {name!r}")
        for key in ("skills", "hooks", "mcpServers"):
            v = m.get(key)
            if isinstance(v, str) and not v.startswith("./"):
                sys.exit(f"{name}/{sub}/plugin.json: {key} must be a ./-relative path")
            if isinstance(v, str) and not os.path.exists(os.path.join(out, v)) and not os.path.exists(os.path.join(src, v)):
                sys.exit(f"{name}/{sub}/plugin.json: {key} → {v} does not exist in the bundle")
        with open(os.path.join(out, sub, "plugin.json"), "w", encoding="utf-8") as fh:
            json.dump(m, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    readme = os.path.join(src, "README.md")
    if os.path.isfile(readme):
        shutil.copy2(readme, os.path.join(out, "README.md"))


def build_static(name, out, ver):
    """plugin/<name> → plugins/<name>: verbatim copy, version injected, manifests validated,
    every hook script referenced by hooks/hooks.json present, mcp JSON parseable."""
    src = os.path.join(REPO, "plugin-src", name)
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(src, out, ignore=IGNORE)
    write_manifests(out, ver, src=src, name=name)
    if os.path.isfile(os.path.join(out, "hooks", "hooks.json")):
        check_hook_scripts(out, name)
    for dirpath, _d, files in os.walk(os.path.join(out, "mcp")):
        for f in files:
            if f.endswith(".json"):
                with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                    json.load(fh)


def copy_cli(out):
    """tools/ks + completion → <plugin>/bin/ (ks resolves the plugin root from its own location)."""
    bin_dir = os.path.join(out, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    for name in ("ks", "ks-completion.sh"):
        src = os.path.join(REPO, "tools", name)
        if os.path.isfile(src):
            dst = os.path.join(bin_dir, name)
            shutil.copy2(src, dst)
            os.chmod(dst, 0o755)


def copy_installer(out, ver):
    """tksfw-init gets the template + installer as assets, so projects are created from the plugin."""
    init_assets = os.path.join(out, "skills", "tksfw-init", "assets")
    os.makedirs(init_assets, exist_ok=True)
    shutil.copytree(TEMPLATE, os.path.join(init_assets, "template"),
                    ignore=shutil.ignore_patterns("__pycache__", ".DS_Store", "._*", ".hook-state", "STATE.md"))
    shutil.copy2(os.path.join(REPO, "tools", "new_project.py"), os.path.join(init_assets, "new_project.py"))
    with open(os.path.join(init_assets, "VERSION"), "w", encoding="utf-8") as fh:
        fh.write(ver + "\n")


def check_hook_scripts(out, name):
    """Every hook command references a script that ships in the bundle. Returns the number of commands."""
    n = 0
    with open(os.path.join(out, "hooks", "hooks.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    for groups in cfg["hooks"].values():
        for g in groups:
            for h in g["hooks"]:
                m = HOOK_SCRIPT.search(h["command"])
                if not m or not os.path.isfile(os.path.join(out, "hooks", m.group(1))):
                    sys.exit(f"{name}: hook command {h['command']!r} does not reference a bundled script")
                n += 1
    return n


def build(out, ver):
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    skills = copy_method(out)
    copy_installer(out, ver)
    copy_cli(out)
    write_manifests(out, ver)
    return skills, check_hook_scripts(out, NAME)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def zip_dir(zpath, pairs):
    """pairs: [(abs_src_dir_or_file, arcname_prefix)]"""
    if os.path.exists(zpath):
        os.remove(zpath)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for src, prefix in pairs:
            if os.path.isfile(src):
                z.write(src, os.path.join(prefix, os.path.basename(src)))
                continue
            for dirpath, dirnames, filenames in os.walk(src):
                dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".hook-state"))
                for f in sorted(filenames):
                    if f in (".DS_Store", "STATE.md") or f.startswith("._") or f.endswith(".pyc"):
                        continue
                    ap = os.path.join(dirpath, f)
                    z.write(ap, os.path.join(prefix, os.path.relpath(ap, src)))


def package(ver):
    os.makedirs(DIST, exist_ok=True)
    made = []
    names = (NAME,) + STATIC_PLUGINS
    for n in names:
        p = os.path.join(DIST, f"{n}-plugin-{ver}.zip")
        zip_dir(p, [(os.path.join(PLUGINS_OUT, n), n)])
        made.append(p)
    p = os.path.join(DIST, f"{NAME}-{ver}.zip")                      # the framework bundle → unzips to tksfw/
    zip_dir(p, [(os.path.join(REPO, ".claude-plugin"), f"{NAME}/.claude-plugin"),
                (os.path.join(REPO, ".agents", "plugins"), f"{NAME}/.agents/plugins")]
            + [(os.path.join(PLUGINS_OUT, n), f"{NAME}/plugins/{n}") for n in names]
            + [(os.path.join(REPO, "docs"), f"{NAME}/docs")]
            + [(os.path.join(REPO, f), NAME) for f in ("README.md", "CHANGELOG.md", "CREDITS.md", "VERSION") if os.path.isfile(os.path.join(REPO, f))])
    made.append(p)
    with open(os.path.join(DIST, "SHA256SUMS"), "w", encoding="utf-8") as fh:
        for m in made:
            fh.write(f"{sha256(m)}  {os.path.basename(m)}\n")
    return made


def tree_equal(a, b):
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__", ".DS_Store"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    return all(tree_equal(os.path.join(a, d), os.path.join(b, d)) for d in cmp.common_dirs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-zip", action="store_true", help="assemble plugins/tksfw only")
    ap.add_argument("--check", action="store_true", help="verify plugins/tksfw is up to date")
    a = ap.parse_args()
    ver = version()
    if a.check:
        stale = []
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, NAME)
            build(out, ver)
            if not (os.path.isdir(PLUGIN_OUT) and tree_equal(out, PLUGIN_OUT)):
                stale.append(NAME)
            for n in STATIC_PLUGINS:
                o = os.path.join(tmp, n)
                build_static(n, o, ver)
                if not (os.path.isdir(os.path.join(PLUGINS_OUT, n)) and tree_equal(o, os.path.join(PLUGINS_OUT, n))):
                    stale.append(n)
        print("plugins/ up to date" if not stale else f"STALE: {', '.join('plugins/' + x for x in stale)} — run tools/build_plugin.py")
        sys.exit(1 if stale else 0)
    skills, n = build(PLUGIN_OUT, ver)
    print(f"built {os.path.relpath(PLUGIN_OUT, REPO)}  v{ver}  skills={skills}  hook commands={n}")
    for sn in STATIC_PLUGINS:
        build_static(sn, os.path.join(PLUGINS_OUT, sn), ver)
        print(f"built plugins/{sn}  v{ver}")
    if not a.no_zip:
        for m in package(ver):
            print(f"  {os.path.relpath(m, REPO)}  {sha256(m)[:12]}…")
        print(f"  dist/SHA256SUMS")


if __name__ == "__main__":
    main()
