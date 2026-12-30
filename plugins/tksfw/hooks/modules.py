#!/usr/bin/env python3
"""Project modules: what a plugin brings to ONE project, added and removed without side effects (5.1.0, ADR 0019).

    .tksfw/modules/<id>/module.toml   declaration, copied from the plugin
    .tksfw/modules/<id>/state.json    enabled or not, and every file and setting the module added
    .tksfw/modules/<id>/ARCHETYPE.md  (or the declared name) the archetype, when it brings one
    .tksfw/modules/<id>/agents/       its agent definitions while the module is disabled

The folder is the only record. A module ships in an ordinary harness plugin, in `<plugin>/tksfw/` (module.toml and
the files it names); tools that a module recommends may ship their declarations in `<plugin>/tksfw/tools/<id>/`.

Declaration (module.toml); paths are relative to it, unknown keys are refused:
    id, version, core        required; core = compatible TKSfw versions, e.g. ">=5.1,<6"
    kind                     "module" (default) or "tool" (a third-party tool: no archetype)
    title, description       optional text
    archetype                .md file; at most one per project
    [agents] files           agent definitions for .agents/agents/ (define-agent rules)
    [foreign_agents]         agents of other plugins allowed here: "exact name" = "tier"
    [files]                  "path in the project" = "file in the module"
    [settings.<file>]        restrictions only: permissions.deny / permissions.ask rules in .claude/settings.json,
                             "deny" rules under permissions.hardened.filesystem in .codex/config.toml
    [recommends] tools       ids shown to the user; nothing is ever installed

    modules.py list | add <plugin, folder or id> | update <id> [folder] [--allow-downgrade] | enable <id> |
               disable <id> | remove <id>      [--core <version>] [--json]

`ks module` is the front door; it refuses while sessions are active. Whatever the user edited is kept and reported.
"""
import sys
sys.dont_write_bytecode = True
import hashlib
import json
import os
import re
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hooklib as H  # noqa: E402
import adapters  # noqa: E402
import shared_settings as SS  # noqa: E402

try:
    import tomllib
except ImportError:
    tomllib = None

DIR_REL = ".tksfw/modules"
DIR = os.path.join(H.PROJECT_ROOT, *DIR_REL.split("/"))
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?$")
TOP_KEYS = {"id", "kind", "version", "core", "title", "description", "archetype", "agents", "foreign_agents", "files", "settings", "recommends"}
RESERVED = {"gates", "artifacts"}                          # planned; refused until their format exists
INSTRUCTION_FILES = {"agents.md", "agents.override.md", "claude.md", "claude.local.md"}       # loaded from any folder


def setting_allowed(rel, path, value):
    """A module may only RESTRICT. Everything else in these files can run commands, start servers or loosen
    permissions, for everyone who opens the project — so this is a list of what is allowed, not of what is not."""
    if rel == ".claude/settings.json":
        return len(path) == 4 and path[:2] in (("permissions", "deny"), ("permissions", "ask")) and path[2] == SS.ITEM and isinstance(value, str)
    if rel == ".codex/config.toml":
        return len(path) == 5 and path[:3] == ("permissions", "hardened", "filesystem") and value == "deny"
    return False


def check_settings(wanted):
    for rel, vals in wanted.items():
        if rel not in SS.FILES or not isinstance(vals, dict):
            refuse(f"settings: {rel!r} is not one of {', '.join(SS.FILES)}")
        for path, value in SS.flatten(vals, SS.FILES[rel] == "json").items():
            if not setting_allowed(rel, path, value):
                refuse(f"settings: a module may only add restrictions, not {SS.show(path)} ({rel})")


def safe_rel(rel):
    """`rel` is a plain path inside the project and does not lead out of it through a link."""
    if not isinstance(rel, str) or not rel or os.path.isabs(rel) or os.path.normpath(rel).replace(os.sep, "/") != rel or rel.split("/")[0] == "..":
        return False
    parent = os.path.realpath(os.path.dirname(os.path.join(H.PROJECT_ROOT, rel)))
    return (parent + os.sep).startswith(os.path.realpath(H.PROJECT_ROOT) + os.sep)


def file_allowed(target):
    """[files] brings documents and templates. Refused: anything with a hidden folder or file in its path (.git,
    .claude, .codex, .mcp.json, .github, .envrc … — tools read or run those by themselves), instruction files in
    any folder, and the project's own layers. Names are compared without case, as macOS and Windows do, and the
    path is checked again after following links that are already in the project."""
    if not safe_rel(target):
        return False
    base = os.path.realpath(H.PROJECT_ROOT)
    parent = os.path.realpath(os.path.dirname(os.path.join(H.PROJECT_ROOT, target)))
    resolved = os.path.normpath(os.path.join(os.path.relpath(parent, base), os.path.basename(target))).replace(os.sep, "/")
    own = {n.casefold() for n in (*H.ROOT_INSTRUCTION_FILES, *H.LAYER_CONVENTION.values())}
    for rel in (target, resolved):
        parts = unicodedata.normalize("NFKC", rel).casefold().split("/")
        if any(p.startswith(".") or p != p.strip() or not p.isprintable() for p in parts) or parts[-1] in INSTRUCTION_FILES or "/".join(parts) in own:
            return False
    return True


class Refused(SystemExit):
    pass


def refuse(msg):
    raise Refused(msg)


# ----------------------------------------------------------------------------- small helpers
def root(*p):
    return os.path.join(H.PROJECT_ROOT, *p)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except (FileNotFoundError, NotADirectoryError):
        return None


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def prune(path):
    """Remove `path`'s folder and its parents while they are empty, inside the project."""
    d = os.path.dirname(path)
    while d.startswith(H.PROJECT_ROOT + os.sep) and os.path.isdir(d) and not os.listdir(d):
        os.rmdir(d)
        d = os.path.dirname(d)


def compatible(spec, version):
    """`version` satisfies every comma-separated condition of `spec` (>=, <=, >, <, ==)."""
    def key(v):
        parts = [int(x) for x in re.split(r"[-+]", v)[0].split(".")]
        return tuple(parts + [0] * (3 - len(parts)))
    have = key(version)
    for cond in str(spec).split(","):
        m = re.fullmatch(r"\s*(>=|<=|==|>|<)\s*(\d+(?:\.\d+){0,2})\s*", cond)
        if not m:
            raise ValueError(f"unreadable version condition {cond.strip()!r}")
        want = key(m.group(2))
        if not {">=": have >= want, "<=": have <= want, "==": have == want, ">": have > want, "<": have < want}[m.group(1)]:
            return False
    return True


# ----------------------------------------------------------------------------- installed modules
def load(mid):
    """{'id', 'decl', 'state', 'dir'} of an installed module; None when absent; 'problem' when unreadable."""
    d = os.path.join(DIR, mid)
    if not os.path.isfile(os.path.join(d, "state.json")):
        return None
    out = {"id": mid, "dir": d, "decl": {}, "state": {}}
    try:
        out["state"] = json.loads(read(os.path.join(d, "state.json")))
        if not isinstance(out["state"], dict) or not isinstance(out["state"].get("files", {}), dict) \
                or not all(safe_rel(r) and isinstance(h, str) for r, h in out["state"].get("files", {}).items()):
            out["state"] = {}                              # it travels with the repository: never follow it outside
            raise ValueError("state.json names a path outside the project")
        out["decl"] = tomllib.loads(read(os.path.join(d, "module.toml")).decode("utf-8"))
        if out["decl"].get("id") != mid or os.path.basename(str(out["decl"].get("archetype") or "x")) in ("", ".", ".."):
            raise ValueError("module.toml does not belong to this folder")
    except Exception as e:
        out["problem"] = f"{DIR_REL}/{mid} is unreadable: {type(e).__name__}: {e}"
    return out


def installed():
    try:
        names = sorted(os.listdir(DIR))
    except OSError:
        return []
    return [m for m in (load(n) for n in names if ID_RE.match(n)) if m]


def enabled(m):
    return m["state"].get("enabled") is True and "problem" not in m


def problem(m, core=None):
    """Why an enabled module does not work here, or ''."""
    if m.get("problem"):
        return m["problem"]
    plugin = m["state"].get("plugin")
    if plugin and adapters.plugin_installed(plugin) is False:
        return f"its plugin `{plugin}` is not installed on this machine: its skills are missing and its agents are refused"
    core = core or H.plugin_version()
    try:
        if core and not compatible(m["decl"].get("core", ""), core):
            return f"it needs TKSfw {m['decl'].get('core')}, installed is {core}"
    except ValueError as e:
        return str(e)
    return ""


def agent_names(m):
    return [os.path.splitext(os.path.basename(f))[0] for f in (m["decl"].get("agents") or {}).get("files") or []]


def route(name):
    """What the modules say about spawning agent `name` (route_model.py): None = nothing, else
    {'module', 'tier'} for an allowed foreign agent or {'module', 'reason'} for a refusal."""
    for m in installed():
        tier = (m["decl"].get("foreign_agents") or {}).get(name)
        if tier is None and name not in agent_names(m):
            continue
        if "problem" not in m and not enabled(m):
            return {"module": m["id"], "reason": f"it belongs to the disabled module `{m['id']}` (`ks module enable {m['id']}`)"}
        why = problem(m)
        if why:
            return {"module": m["id"], "reason": f"module `{m['id']}`: {why}"}
        if tier is not None:
            return {"module": m["id"], "tier": tier}
    return None


def section():
    """SessionStart block: one line per module with the foreign agents it allows, '' without modules."""
    lines = []
    for m in installed():
        why = problem(m) if m["state"].get("enabled") or m.get("problem") else ""
        allows = list((m["decl"].get("foreign_agents") or {}).items())
        more = "" if not allows else (" — agents of other plugins you may spawn: " + ", ".join(f"`{a}` ({t})" for a, t in allows[:6])
                                      + (f", {len(allows) - 6} more (`ks module list`)" if len(allows) > 6 else ""))
        lines.append(f"- `{m['id']}` {m['decl'].get('version', '?')}: " + (f"PROBLEM — {why}. Tell the operator." if why else
                     "enabled" + more if enabled(m) else "disabled — do not use its skills or agents here"))
    if not lines:
        return ""
    shown = lines[:8] + ([f"- … {len(lines) - 8} more (`ks module list`)"] if len(lines) > 8 else [])
    return "## Modules\n" + "\n".join(shown)


# ----------------------------------------------------------------------------- declarations
def inside(base, rel, what):
    """Absolute path of `rel` in the module folder `base`; refuses anything that leads elsewhere."""
    p = os.path.realpath(os.path.join(base, rel))
    if not isinstance(rel, str) or os.path.isabs(rel) or not p.startswith(os.path.realpath(base) + os.sep) or not os.path.isfile(p):
        refuse(f"{what}: {rel!r} is not a file inside the module")
    return p


def declaration(folder, core):
    """The validated declaration in `folder`, with the content of every file it brings."""
    raw = read(os.path.join(folder, "module.toml"))
    if raw is None:
        refuse(f"no module.toml in {folder}")
    if tomllib is None:
        refuse("Python 3.11 or newer is required")
    try:
        d = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        refuse(f"module.toml: {e}")
    reserved, unknown = sorted(RESERVED & set(d)), sorted(set(d) - TOP_KEYS - RESERVED)
    if reserved:
        refuse(f"module.toml: {', '.join(reserved)} not supported by this TKSfw version yet")
    if unknown:
        refuse(f"module.toml: unknown key(s) {', '.join(unknown)}")
    if not ID_RE.match(str(d.get("id") or "")):
        refuse(f"module.toml: id must match {ID_RE.pattern}")
    if not VERSION_RE.match(str(d.get("version") or "")):
        refuse("module.toml: version must be x.y.z")
    kind = d.setdefault("kind", "module")
    if kind not in ("module", "tool"):
        refuse('module.toml: kind must be "module" or "tool"')
    if kind == "tool" and d.get("archetype"):
        refuse("module.toml: a tool cannot bring an archetype")
    for key, sub in (("agents", {"files"}), ("recommends", {"tools"})):
        t = d.get(key, {})
        if not isinstance(t, dict) or set(t) - sub or not all(isinstance(x, str) for v in t.values() for x in (v if isinstance(v, list) else [None])):
            refuse(f"module.toml: [{key}] takes only {', '.join(sub)} = [\"…\"]")
    for key in ("foreign_agents", "files", "settings"):
        if not isinstance(d.get(key, {}), dict):
            refuse(f"module.toml: [{key}] must be a table")
    try:
        ok = compatible(d.get("core") or "", core)
    except ValueError as e:
        refuse(f"module.toml: core: {e}")
    if not ok:
        refuse(f"{d['id']} {d['version']} needs TKSfw {d['core']}, installed is {core}")
    mod = f"{DIR_REL}/{d['id']}"
    files = {f"{mod}/module.toml": raw}                    # project path → content
    if d.get("archetype"):
        p = inside(folder, d["archetype"], "archetype")
        if not p.lower().endswith(".md"):
            refuse("archetype must be a .md file")
        files[archetype_rel(d)] = read(p)
    for f in (d.get("agents") or {}).get("files") or []:
        p = inside(folder, f, "agents")
        rel = f".agents/agents/{os.path.basename(f)}"
        if not f.endswith(".toml") or rel in files:
            refuse(f"agents: {f!r} must be a .toml file with a name of its own")
        files[rel] = read(p)
    for target, src in (d.get("files") or {}).items():
        if not file_allowed(target):
            refuse(f"files: {target!r} is not a path a module may write")
        files[target] = read(inside(folder, src, "files"))
    bad = [r for r in files if not safe_rel(r)]
    if bad:
        refuse(f"files: {bad[0]!r} leads outside the project")
    check_settings(d.get("settings") or {})
    return d, files


def archetype_rel(decl):
    return f"{DIR_REL}/{decl['id']}/{os.path.basename(decl['archetype'])}" if decl.get("archetype") else None


def plugin_of(folder):
    """Name of the harness plugin that contains `folder`, or None."""
    cur = os.path.abspath(folder)
    for _ in range(5):
        for sub in (".claude-plugin", ".codex-plugin"):
            try:
                return str(json.loads(read(os.path.join(cur, sub, "plugin.json")))["name"])
            except Exception:
                continue
        cur = os.path.dirname(cur)
    return None


def locate(what):
    """Folder with the module.toml that `what` names: a folder, a plugin (folder or name) or a module id."""
    if os.path.isdir(what):
        for d in (what, os.path.join(what, "tksfw")):
            if os.path.isfile(os.path.join(d, "module.toml")):
                return os.path.abspath(d)
        refuse(f"no module.toml in {what} or {os.path.join(what, 'tksfw')}")
    hits = []
    for name, folder in adapters.plugin_folders():
        base = os.path.join(folder, "tksfw")
        tools = os.path.join(base, "tools")
        for d in [base] + [os.path.join(tools, t) for t in (sorted(os.listdir(tools)) if os.path.isdir(tools) else [])]:
            try:
                decl = tomllib.loads(read(os.path.join(d, "module.toml")).decode("utf-8"))
            except Exception:
                continue
            if decl.get("id") == what or (name == what and d == base):
                hits.append((str(decl.get("version") or "0"), d))
    if not hits:
        refuse(f"no installed plugin brings a module called {what!r} — install the plugin first, or give a folder")
    best = hits[0]
    for h in hits[1:]:
        if H.layout.newer(h[0], best[0]):
            best = h
    return best[1]


# ----------------------------------------------------------------------------- checks before writing
def check_archetype(decl):
    if not decl.get("archetype"):
        return
    for m in installed():
        if m["id"] != decl["id"] and m["decl"].get("archetype"):
            refuse(f"the project already has an archetype, from module `{m['id']}`; there can be only one")
    mine = archetype_rel(decl)
    lay = (H.read_manifest() or {}).get("layers")
    pinned = H.layer_stanza_value(lay, "archetype")
    if pinned and pinned != mine:
        refuse(f"the project already pins an archetype ({pinned}); `ks layers pin --clear` first")
    if os.path.isfile(root(H.LAYER_CONVENTION["archetype"])):
        refuse(f"the project already has an archetype ({H.LAYER_CONVENTION['archetype']}); there can be only one")


def check_foreign(decl):
    import route_model as RM
    table = RM.load_table() or {}
    tiers, roles = table.get("tiers") or {}, table.get("roles") or {}
    own = {os.path.splitext(f)[0] for f in (os.listdir(H.AGENTS_SRC) if os.path.isdir(H.AGENTS_SRC) else [])}
    for name, tier in (decl.get("foreign_agents") or {}).items():
        if tier not in tiers:
            refuse(f"foreign_agents: {name!r}: unknown tier {tier!r} (known: {', '.join(tiers)})")
        if name in roles or name in own:
            refuse(f"foreign_agents: {name!r} is already an agent or role of this project")
        for m in installed():
            other = (m["decl"].get("foreign_agents") or {}).get(name)
            if m["id"] != decl["id"] and other not in (None, tier):
                refuse(f"foreign_agents: module `{m['id']}` gives {name!r} the tier {other!r}, this one {tier!r}")


def check_agents(files):
    """The module's agent definitions follow the define-agent rules."""
    import agentlib
    import route_model as RM
    v = agentlib.load_validator()
    models = RM.load_table()
    for rel, data in files.items():
        if rel.startswith(".agents/agents/"):
            errs, _w, _d = v.validate_text(data.decode("utf-8"), root(rel), models, ())
            if errs:
                refuse(f"agents: {os.path.basename(rel)}: " + "; ".join(errs))
            name = os.path.splitext(os.path.basename(rel))[0]
            for h in adapters.HARNESSES:
                p = root(h.agents_dir, name + h.agents_ext)
                if os.path.exists(p) and not agentlib.is_managed(p) and not os.path.exists(root(rel)):
                    refuse(f"agents: {h.agents_dir}/{name}{h.agents_ext} already exists and is not TKSfw's")


# ----------------------------------------------------------------------------- applying
class Report(dict):
    def __init__(self, action, decl):
        super().__init__(action=action, id=decl.get("id"), version=decl.get("version"), kind=decl.get("kind", "module"),
                         changed=[], kept=[], notes=[])


def save_state(mid, state):
    write(os.path.join(DIR, mid, "state.json"), (json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))


def edit_manifest(fn):
    m = H.read_manifest()
    fn(m)
    H.atomic_write(H.MANIFEST, json.dumps(m, indent=2, sort_keys=True) + "\n")


def pin(decl, on):
    rel = archetype_rel(decl)
    if not rel:
        return

    def fn(m):
        lay = dict(m.get("layers") or {})
        if on:
            lay["archetype"] = rel
        elif lay.get("archetype") == rel:
            del lay["archetype"]
        m["layers"] = lay
        if not lay:
            del m["layers"]
    edit_manifest(fn)


def record(action, decl):
    def fn(m):
        m.setdefault("installs", []).append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "action": "module-" + action, "module": decl["id"],
                                             "version": decl.get("version"), "operator": H.operator_source()[0] or None})
        m["installs"] = m["installs"][-20:]
    edit_manifest(fn)


def settings(state, want, rep, strict=False):
    """Move the module's settings from state['settings'] to `want`. strict: refuse instead of keeping a conflict."""
    check_settings(want)                                   # again: module.toml may have been changed since `add`
    have, created = state.get("settings") or {}, state.get("created") or {}
    plans = []
    for rel in SS.FILES:
        old, new = have.get(rel) or {}, want.get(rel) or {}
        if not old and not new:
            continue
        text = SS.read(H.PROJECT_ROOT, rel)
        try:
            res = SS.change(rel, text, old, new)
            tables = (created.get(rel) or []) + res.created
            if not new:
                res.text = SS.drop_empty(rel, res.text, tables)
        except SS.Unsupported as e:
            refuse(f"{rel}: {e}")
        if strict and res.kept:
            refuse(f"{rel}: already set to something else here: {', '.join(res.kept)}")
        plans.append((rel, text, res, tables if new else []))

    def apply():
        for rel, text, res, tables in plans:
            if res.text != text:
                if not text and res.text.strip() in ("", "{}"):
                    continue
                if (state.get("made") or {}).get(rel) and res.text.strip() in ("", "{}"):
                    os.remove(root(rel))
                    prune(root(rel))
                else:
                    if not text:
                        state.setdefault("made", {})[rel] = True
                    SS.write(H.PROJECT_ROOT, rel, res.text)
                rep["changed"].append(f"{rel} ({', '.join(res.changed)})")
            rep["kept"] += [f"{rel}: {k}" for k in res.kept]
            state.setdefault("settings", {})[rel], state.setdefault("created", {})[rel] = res.owned, tables
    return apply


def render(files, rep):
    paths = [root(r) for r in files if r.startswith(".agents/agents/")]
    if paths:
        import agentlib
        rep["notes"] += [f"{r[1]}: {r[2]}" for r in agentlib.sync(only=paths) if r[0] == "conflict"]


def unrender(rel):
    import agentlib
    for h in adapters.HARNESSES:
        p = root(h.agents_dir, os.path.splitext(os.path.basename(rel))[0] + h.agents_ext)
        if os.path.isfile(p) and agentlib.is_managed(p):
            os.remove(p)
            prune(p)


def stash(mid, rel):
    """Where an agent definition waits while its module is disabled."""
    return os.path.join(DIR, mid, "agents", os.path.basename(rel))


def add(what, core):
    folder = locate(what)
    decl, files = declaration(folder, core)
    mid = decl["id"]
    if load(mid):
        refuse(f"module `{mid}` is already in this project (`ks module update {mid}`)")
    if os.path.isdir(os.path.join(DIR, mid)) and os.listdir(os.path.join(DIR, mid)):
        refuse(f"{DIR_REL}/{mid} holds files of an earlier installation — move them away first")
    check_archetype(decl)
    check_foreign(decl)
    check_agents(files)
    taken = [r for r in files if os.path.lexists(root(r))]
    if taken:
        refuse("already in the project: " + ", ".join(taken))
    rep = Report("add", decl)
    plugin = plugin_of(folder)
    if plugin and not adapters.plugin_installed(plugin):
        rep["notes"].append(f"plugin `{plugin}` is not installed: the module was added from a folder, its skills are not available")
        plugin = None
    state = {"schema": 1, "enabled": True, "plugin": plugin, "added": time.strftime("%Y-%m-%d %H:%M:%S"), "files": {r: sha(b) for r, b in files.items()}}
    apply = settings(state, decl.get("settings") or {}, rep, strict=True)
    # every check passed: write
    save_state(mid, state)
    for rel, data in files.items():
        write(root(rel), data)
        rep["changed"].append(rel)
    apply()
    save_state(mid, state)
    pin(decl, True)
    render(files, rep)
    record("add", decl)
    tools = [t for t in (decl.get("recommends") or {}).get("tools") or [] if not load(t)]
    if tools:
        rep["notes"].append("recommends: " + ", ".join(tools) + " (nothing was installed)")
    return rep


def need(mid):
    m = load(mid)
    if not m:
        refuse(f"no module `{mid}` in this project (`ks module list`)")
    if m.get("problem"):
        refuse(m["problem"])
    return m


def disable(mid, core=None):
    m = need(mid)
    decl, state, rep = m["decl"], m["state"], Report("disable", m["decl"])
    if not state.get("enabled"):
        rep["notes"].append("already disabled")
        return rep
    apply = settings(state, {}, rep)
    apply()
    state["enabled"] = False
    save_state(mid, state)
    pin(decl, False)
    for rel in state["files"]:
        if rel.startswith(".agents/agents/") and os.path.isfile(root(rel)):
            write(stash(mid, rel), read(root(rel)))
            os.remove(root(rel))
            unrender(rel)
    record("disable", decl)
    return rep


def enable(mid, core=None):
    m = need(mid)
    decl, state, rep = m["decl"], m["state"], Report("enable", m["decl"])
    if state.get("enabled"):
        rep["notes"].append("already enabled")
        return rep
    if core and not compatible(decl["core"], core):
        refuse(f"{mid} {decl['version']} needs TKSfw {decl['core']}, installed is {core} — `ks module update {mid}`")
    check_archetype(decl)
    check_foreign(decl)
    agents = [r for r in state["files"] if r.startswith(".agents/agents/")]
    taken = [r for r in agents if os.path.lexists(root(r)) and os.path.isfile(stash(mid, r))]
    if taken:
        refuse("already in the project: " + ", ".join(taken))
    apply = settings(state, decl.get("settings") or {}, rep)
    for rel in agents:
        if os.path.isfile(stash(mid, rel)):
            write(root(rel), read(stash(mid, rel)))
            os.remove(stash(mid, rel))
            prune(stash(mid, rel))
    apply()
    state["enabled"] = True
    save_state(mid, state)
    pin(decl, True)
    render(agents, rep)
    record("enable", decl)
    return rep


def update(mid, what, core, downgrade=False):
    m = need(mid)
    old, state = m["decl"], m["state"]
    decl, files = declaration(locate(what or mid), core)
    if decl["id"] != mid:
        refuse(f"that is module `{decl['id']}`, not `{mid}`")
    if H.layout.newer(old["version"], decl["version"]) and not downgrade:
        refuse(f"the project has {mid} {old['version']}, this is OLDER ({decl['version']}) — --allow-downgrade overrides")
    check_archetype(decl)
    check_foreign(decl)
    check_agents(files)
    on, was = state.get("enabled"), state["files"]

    def where(rel):
        return root(rel) if on or not rel.startswith(".agents/agents/") else stash(mid, rel)
    taken = [r for r in files if r not in was and os.path.lexists(where(r))]
    if taken:
        refuse("already in the project: " + ", ".join(taken))
    rep = Report("update", decl)
    rep["previous"] = old["version"]
    apply = settings(state, (decl.get("settings") or {}) if on else {}, rep)
    now = {}
    for rel, data in files.items():
        cur = read(where(rel))
        if rel in was and cur is not None and sha(cur) != was[rel] and cur != data and not rel.endswith("/module.toml"):
            rep["kept"].append(rel)                        # edited here: never overwritten
            now[rel] = was[rel]
            continue
        if cur != data:
            write(where(rel), data)
            rep["changed"].append(rel)
        now[rel] = sha(data)
    for rel, h in was.items():
        if rel not in files:
            drop(where(rel), rel, h, rep)
    pin(old, False)
    apply()
    state["files"] = now
    save_state(mid, state)
    if on:
        pin(decl, True)
        render(files, rep)
    record("update", decl)
    return rep


def drop(path, rel, h, rep):
    """Delete a file the module added, unless it was edited."""
    data = read(path)
    if data is None:
        return
    if sha(data) != h:
        rep["kept"].append(os.path.relpath(path, H.PROJECT_ROOT).replace(os.sep, "/"))
        return
    os.remove(path)
    prune(path)
    rep["changed"].append(rel)
    if rel.startswith(".agents/agents/"):
        unrender(rel)


def remove(mid, core=None):
    m = load(mid)
    if not m:
        refuse(f"no module `{mid}` in this project (`ks module list`)")
    if "files" not in m["state"]:
        refuse(m.get("problem") or f"{DIR_REL}/{mid}/state.json is damaged")
    decl = m["decl"] if m["decl"].get("id") else {"id": mid, "version": "?"}
    state, rep = m["state"], Report("remove", decl)
    keep_dirs = {root(".agents", "agents")} if os.path.isdir(root(".agents", "agents")) else set()
    settings(state, {}, rep)()
    pin(decl, False)
    os.remove(os.path.join(m["dir"], "state.json"))
    for rel, h in state["files"].items():
        waiting = stash(mid, rel) if rel.startswith(".agents/agents/") else None
        drop(waiting if waiting and os.path.isfile(waiting) else root(rel), rel, h, rep)
    prune(os.path.join(m["dir"], "x"))
    for d in keep_dirs:
        os.makedirs(d, exist_ok=True)
    record("remove", decl)
    return rep


def listing(core=None):
    out = []
    for m in installed():
        edited = []
        for rel, h in (m["state"].get("files") or {}).items():
            p = root(rel)
            if rel.startswith(".agents/agents/") and not enabled(m):
                p = stash(m["id"], rel)
            data = read(p)
            if data is None or sha(data) != h:
                edited.append(rel + (" (missing)" if data is None else ""))
        out.append({"id": m["id"], "version": m["decl"].get("version"), "kind": m["decl"].get("kind", "module"), "title": m["decl"].get("title", ""),
                    "enabled": enabled(m), "plugin": m["state"].get("plugin"), "archetype": bool(m["decl"].get("archetype")),
                    "agents": agent_names(m), "foreign_agents": m["decl"].get("foreign_agents") or {}, "edited": edited,
                    "problem": problem(m, core) if m["state"].get("enabled") or m.get("problem") else ""})
    return out


# ----------------------------------------------------------------------------- CLI
def main(argv):
    as_json = "--json" in argv
    core = argv[argv.index("--core") + 1] if "--core" in argv else H.plugin_version()
    args = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--core")]
    sub = args[0] if args else ""
    if sub == "list" and len(args) == 1:
        rows = listing(core)
        print(json.dumps(rows, indent=2) if as_json else "\n".join(
            f"{r['id']} {r['version']} {'enabled' if r['enabled'] else 'disabled'}" + (f" — {r['problem']}" if r["problem"] else "") for r in rows) or "no modules")
        return 0
    n = {"add": (2, 2), "update": (2, 3), "enable": (2, 2), "disable": (2, 2), "remove": (2, 2)}.get(sub)
    if not n or not n[0] <= len(args) <= n[1]:
        refuse("usage: module list | add <plugin, folder or id> | update <id> [folder] [--allow-downgrade] | enable <id> | disable <id> | remove <id>")
    if H.read_manifest() is None:
        refuse("not a TKSfw project (no .tksfw/.tksfw.json) — `ks project init` first")
    if H.LAYOUT.legacy:
        refuse("this project still uses the pre-4.0.0 layout — `ks project migrate` first")
    if not core:
        refuse("the TKSfw version is unknown — run it through `ks module`")
    if sub == "add":
        rep = add(args[1], core)
    elif sub == "update":
        rep = update(args[1], args[2] if len(args) > 2 else None, core, "--allow-downgrade" in argv)
    else:
        rep = {"enable": enable, "disable": disable, "remove": remove}[sub](args[1], core)
    if as_json:
        print(json.dumps(rep, indent=2))
    else:
        print(f"{rep['action']} {rep['id']} {rep['version']}")
        for k in ("changed", "kept", "notes"):
            for x in rep[k]:
                print(f"  {k}: {x}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
