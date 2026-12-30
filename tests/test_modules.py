#!/usr/bin/env python3
"""Project modules (5.1.0, ADR 0019). Standard library only; also run by tests/run_tests.py.

A bundle is built from this checkout under a higher version. A fake module plugin, a fake third-party tool and
the settings of an unrelated plugin then live side by side in throwaway projects and a throwaway home."""
import sys
sys.dont_write_bytecode = True
import hashlib
import json
import os
import shutil
import subprocess
import tempfile

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PY = sys.executable
FAILS = []


def check(name, cond, detail=""):
    print(("[PASS] " if cond else "[FAIL] ") + name + (f"  — {str(detail)[-1200:]}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as fh:
        return fh.read()


def write(text, *p):
    os.makedirs(os.path.dirname(os.path.join(*p)), exist_ok=True)
    with open(os.path.join(*p), "w", encoding="utf-8") as fh:
        fh.write(text)


def exists(*p):
    return os.path.lexists(os.path.join(*p))


def tree(root):
    """{path: hash} plus empty folders; without ledgers, session state and the install log."""
    out = {}
    for d, dirs, files in os.walk(root):
        rel = os.path.relpath(d, root)
        if rel.startswith(os.path.join(".tksfw", "workarea")):
            continue
        if not dirs and not files:
            out[rel + "/"] = "empty"
        for f in files:
            p = os.path.join(d, f)
            data = open(p, "rb").read()
            if f == ".tksfw.json":
                m = json.loads(data)
                m.pop("installs", None)
                m.pop("resets", None)                       # section 3 resets the project
                data = json.dumps(m, sort_keys=True).encode()
            out[os.path.relpath(p, root)] = hashlib.sha256(data).hexdigest()
    return out


AGENT = 'name = "{n}"\ndescription = "MUST BE USED for {n} work."\nsandbox_mode = "read-only"\ndeveloper_instructions = "Review deliverables/x.md and return a summary."\n'
MODULE = '''id = "sdlc"
title = "Test method"
version = "{v}"
core = ">=5.1"
archetype = "ARCHETYPE.md"

[agents]
files = ["agents/security-reviewer.toml"]

[files]
"docs/templates/adr.md" = "templates/adr.md"

[settings.".claude/settings.json"]
permissions = {{ deny = ["Read(./vault/**)"] }}

[settings.".codex/config.toml".permissions.hardened.filesystem.":workspace_roots"]
"vault/**" = "deny"

[recommends]
tools = ["scanner"]
'''
TOOL = '''id = "scanner"
kind = "tool"
version = "1.0.0"
core = ">=5.1"

[foreign_agents]
"scan-plugin:code-scanner" = "research"
"scan-plugin:code-reviewer" = "judge"
'''


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        home = os.path.join(tmp, "home")
        base = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "TKSFW", "ANTHROPIC", "CODEX"))}
        base |= {"HOME": home, "XDG_CONFIG_HOME": os.path.join(home, ".config"), "TKSFW_USER": "tester", "TKSFW_HOST": "h1", "NO_COLOR": "1"}

        def run(cmd, cwd, inp=None, **env):
            return subprocess.run([PY, *cmd], cwd=cwd, env=base | env, input=inp, capture_output=True, text=True, timeout=60,
                                  **({} if inp is not None else {"stdin": subprocess.DEVNULL}))

        src = os.path.join(tmp, "src")
        for d in ("template", "tools", "plugin-src", ".claude-plugin", ".agents/plugins"):
            shutil.copytree(os.path.join(REPO, d), os.path.join(src, d), ignore=shutil.ignore_patterns("__pycache__", ".hook-state", "STATE.md"))
        write("99.0.0\n", src, "VERSION")
        r = run([os.path.join(src, "tools", "build_plugin.py"), "--no-zip"], src)
        core = os.path.join(src, "plugins", "tksfw")
        assert r.returncode == 0, r.stdout + r.stderr

        # ---- fixtures: an installed module plugin (registry of Claude Code) that also ships the declaration of a tool
        plug = os.path.join(tmp, "cache", "sdlc-plugin")
        write('{"name": "sdlc-plugin", "version": "0.1.0"}', plug, ".claude-plugin", "plugin.json")
        write(MODULE.format(v="0.1.0"), plug, "tksfw", "module.toml")
        write("---\ntitle: Test method\n---\n# How such projects run\n", plug, "tksfw", "ARCHETYPE.md")
        write(AGENT.format(n="security-reviewer"), plug, "tksfw", "agents", "security-reviewer.toml")
        write("# ADR template\n", plug, "tksfw", "templates", "adr.md")
        write(TOOL, plug, "tksfw", "tools", "scanner", "module.toml")

        def registry(*names):
            write(json.dumps({"version": 2, "plugins": {f"{n}@m": [{"scope": "user", "installPath": plug}] for n in names}}), home, ".claude", "plugins", "installed_plugins.json")
        registry("sdlc-plugin", "tksfw")

        def ks(cwd, *args):
            return run([os.path.join(core, "bin", "ks"), *args], cwd, TKSFW_HOME=core)

        def hook(cwd, script, sid="S1", **payload):
            return run([os.path.join(core, "hooks", script)], cwd, inp=json.dumps({"session_id": sid, "turn_id": "t1", "cwd": cwd, **payload}))

        def start(cwd, sid="S1"):
            r = hook(cwd, "inject_state.py", sid, hook_event_name="SessionStart", source="startup")
            return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else ""

        def spawn(cwd, name):
            r = run([os.path.join(core, "hooks", "route_model.py")], cwd, inp=json.dumps(
                {"session_id": "S1", "prompt_id": "p", "hook_event_name": "PreToolUse", "tool_name": "Agent", "cwd": cwd, "tool_input": {"subagent_type": name, "prompt": "x"}}))
            o = json.loads(r.stdout)["hookSpecificOutput"]
            return o["permissionDecision"], (o.get("updatedInput") or {}).get("model"), o.get("permissionDecisionReason", "")

        def project(name):
            p = os.path.join(tmp, name)
            write('{\n    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]},\n\t"permissions": { "allow": ["Bash(ls:*)"] }\n}\n', p, ".claude", "settings.json")
            write('# mine\n[plugins."other@y"]\nenabled = true\n', p, ".codex", "config.toml")
            r = ks(p, "project", "init", p)
            assert r.returncode == 0, r.stdout + r.stderr
            return p

        # ---- 1. installing the plugin changes nothing; an unlisted foreign agent is refused
        p = project("one")
        before = tree(p)
        raw = {f: read(p, f) for f in (".claude/settings.json", ".codex/config.toml")}
        start(p)
        check("an installed module plugin changes no project", "## Modules" not in start(p) and tree(p) == before)
        d = spawn(p, "scan-plugin:code-scanner")
        check("foreign agent without a module: refused, with the way out", d[0] == "deny" and "ks module list" in d[2], d)

        # ---- 2. add
        r = ks(p, "module", "add", "sdlc")
        check("add refuses while a session is active", r.returncode != 0 and "active" in r.stderr and tree(p) == before, r.stdout + r.stderr)
        ks(p, "project", "sessions", "close", "--all")
        r = ks(p, "module", "add", "sdlc")
        j, man = json.loads(read(p, ".claude", "settings.json")), json.loads(read(p, ".tksfw", ".tksfw.json"))
        check("add: archetype pinned, agent rendered for both harnesses, file and settings added, others' settings intact",
              r.returncode == 0 and man["layers"] == {"archetype": ".tksfw/modules/sdlc/ARCHETYPE.md"} and exists(p, ".claude", "agents", "security-reviewer.md")
              and exists(p, ".codex", "agents", "security-reviewer.toml") and exists(p, "docs", "templates", "adr.md") and "Read(./vault/**)" in j["permissions"]["deny"]
              and j["hooks"]["Stop"][0]["hooks"][0]["command"] == "other" and j["permissions"]["allow"] == ["Bash(ls:*)"]
              and '"vault/**" = "deny"' in read(p, ".codex", "config.toml") and '[plugins."other@y"]' in read(p, ".codex", "config.toml"), r.stdout + r.stderr)
        check("add only recommends tools", "recommends: scanner" in r.stdout and not exists(p, ".tksfw", "modules", "scanner"), r.stdout)
        r = ks(p, "module", "add", "sdlc")
        check("adding it twice is refused", r.returncode != 0 and "already in this project" in r.stderr, r.stderr)
        r = ks(p, "module", "add", "scanner")
        check("a tool is found by id inside the plugin that recommends it", r.returncode == 0, r.stdout + r.stderr)
        check("listed foreign agents run on their tier, others stay refused",
              spawn(p, "scan-plugin:code-scanner")[:2] == ("allow", "haiku") and spawn(p, "scan-plugin:code-reviewer")[:2] == ("allow", "opus")
              and spawn(p, "scan-plugin:other-scanner")[0] == "deny" and spawn(p, "security-reviewer")[:2] == ("allow", "opus"))
        ctx = start(p, "S2")
        check("session start lists the modules, the archetype and the pending log entry",
              "`sdlc` 0.1.0: enabled" in ctx and "`scanner` 1.0.0: enabled — agents of other plugins you may spawn: `scan-plugin:code-scanner` (research), `scan-plugin:code-reviewer` (judge)" in ctx and ".tksfw/modules/sdlc/ARCHETYPE.md" in ctx, ctx[-1500:])
        write("# Plan\n- [ ] T001 a - main : OPEN 2026-09-20 10:00:00\n", p, ".tksfw", "workarea", "tasks.md")
        ctx = start(p, "S2")
        check("the first session is told to log the module changes", "add sdlc 0.1.0" in ctx and "add scanner 1.0.0" in ctx, ctx[:1500])
        os.remove(os.path.join(p, ".tksfw", "workarea", "tasks.md"))
        ks(p, "project", "sessions", "close", "--all")
        r, r2, r3 = ks(p, "module", "list"), ks(p, "doctor"), ks(p, "project", "status", "--json")
        check("list, doctor and status show them", "scan-plugin:code-reviewer (judge)" in r.stdout and "module sdlc 0.1.0: enabled" in r2.stdout and [m["id"] for m in json.loads(r3.stdout)["modules"]] == ["scanner", "sdlc"], r.stdout + r2.stdout[-900:])

        # ---- 3. the framework update leaves modules alone
        snap = tree(p)
        r = ks(p, "project", "update")
        check("project update keeps modules, their settings and the archetype", r.returncode == 0 and tree(p) == snap, r.stdout + r.stderr)
        r = ks(p, "project", "reset", "--yes")
        check("project reset keeps a module's agents", r.returncode == 0 and exists(p, ".agents", "agents", "security-reviewer.toml") and exists(p, ".claude", "agents", "security-reviewer.md"), r.stdout + r.stderr)

        # ---- 4. disable / enable
        on = tree(p)
        ks(p, "module", "disable", "scanner")
        r = ks(p, "module", "disable", "sdlc")
        check("disable: archetype, settings and agents stop applying, files stay",
              r.returncode == 0 and "layers" not in json.loads(read(p, ".tksfw", ".tksfw.json")) and "vault" not in read(p, ".claude", "settings.json") + read(p, ".codex", "config.toml")
              and not exists(p, ".claude", "agents") and exists(p, "docs", "templates", "adr.md"), r.stdout + r.stderr)
        d, d2 = spawn(p, "scan-plugin:code-scanner"), spawn(p, "security-reviewer")
        check("agents of a disabled module are refused with the reason", d[0] == d2[0] == "deny" and "ks module enable scanner" in d[2] and "ks module enable sdlc" in d2[2], (d, d2))
        ctx = start(p, "S3")
        check("session start says they are disabled and offers none of their agents", "`sdlc` 0.1.0: disabled" in ctx and "scan-plugin:" not in ctx, ctx[-600:])
        ks(p, "project", "sessions", "close", "--all")
        ks(p, "module", "enable", "scanner")
        r = ks(p, "module", "enable", "sdlc")
        check("enable restores exactly what disable took away", r.returncode == 0 and tree(p) == on, sorted(set(tree(p).items()) ^ set(on.items())))

        # ---- 5. the plugin disappears from the machine
        registry("tksfw")
        d = spawn(p, "security-reviewer")
        ctx = start(p, "S4")
        check("uninstalled plugin: session start reports it, its agents are refused, Core goes on",
              "`sdlc` 0.1.0: PROBLEM" in ctx and d[0] == "deny" and "not installed" in d[2] and spawn(p, "Explore")[0] == "allow", (ctx[-700:], d))
        ks(p, "project", "sessions", "close", "--all")
        check("doctor fails on it", ks(p, "doctor").returncode == 1)
        r = ks(p, "module", "disable", "scanner")
        check("a module can still be switched off then", r.returncode == 0, r.stderr)
        registry("sdlc-plugin", "tksfw")

        # ---- 6. remove = as if it had never been there
        r, r2 = ks(p, "module", "remove", "scanner"), ks(p, "module", "remove", "sdlc")
        after = tree(p)
        diff = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        check("add and remove leave the project identical, apart from ledgers and install log", r.returncode == r2.returncode == 0 and not diff, (diff, r2.stdout + r2.stderr))
        check("the shared settings files are byte for byte as before",
              read(p, ".claude/settings.json") == raw[".claude/settings.json"] and read(p, ".codex/config.toml") == raw[".codex/config.toml"], read(p, ".codex/config.toml"))

        # ---- 7. edits made here win
        p = project("two")
        ks(p, "module", "add", "sdlc")
        write(read(p, ".agents", "agents", "security-reviewer.toml").replace("return a summary", "return a short summary"), p, ".agents", "agents", "security-reviewer.toml")
        write(MODULE.format(v="0.2.0").replace("vault", "safe"), plug, "tksfw", "module.toml")
        write("# How such projects run, second edition\n", plug, "tksfw", "ARCHETYPE.md")
        write(AGENT.format(n="security-reviewer").replace("a summary", "a long summary"), plug, "tksfw", "agents", "security-reviewer.toml")
        r = ks(p, "module", "update", "sdlc")
        check("update takes the new version and keeps the edited agent",
              r.returncode == 0 and "0.2.0" in r.stdout and "kept: .agents/agents/security-reviewer.toml" in r.stdout and "second edition" in read(p, ".tksfw", "modules", "sdlc", "ARCHETYPE.md")
              and "short summary" in read(p, ".agents", "agents", "security-reviewer.toml") and "./safe/" in read(p, ".claude", "settings.json") and "./vault/" not in read(p, ".claude", "settings.json"), r.stdout + r.stderr)
        r = ks(p, "module", "disable", "sdlc")
        r = ks(p, "module", "enable", "sdlc")
        check("the edit survives disable and enable", "short summary" in read(p, ".agents", "agents", "security-reviewer.toml"), r.stdout + r.stderr)
        r = ks(p, "module", "remove", "sdlc")
        check("remove leaves the edited file and says so", r.returncode == 0 and "kept: .agents/agents/security-reviewer.toml" in r.stdout and exists(p, ".agents", "agents", "security-reviewer.toml")
              and not exists(p, ".tksfw", "modules") and not exists(p, "docs"), r.stdout + r.stderr)
        os.remove(os.path.join(p, ".agents", "agents", "security-reviewer.toml"))
        for h, e in ((".codex", "toml"), (".claude", "md")):
            os.remove(os.path.join(p, h, "agents", f"security-reviewer.{e}"))

        # ---- 8. refusals change nothing
        bad = os.path.join(tmp, "bad")
        base_decl = 'id = "bad"\nversion = "1.0.0"\ncore = ">=5.1"\n'
        write("x", bad, "x.md")
        write(read(p, ".codex", "config.toml") + '"shared/**" = "read"\n', p, ".codex", "config.toml")
        os.makedirs(os.path.join(p, ".tksfw", "modules"), exist_ok=True)
        os.rmdir(os.path.join(p, ".tksfw", "modules"))
        snap = tree(p)
        for what, text, msg in (
                ("a newer TKSfw", base_decl.replace(">=5.1", ">=5.1,<6"), "needs TKSfw"),
                ("hooks", base_decl + '[settings.".claude/settings.json".hooks]\nStop = ["x"]\n', "only add restrictions"),
                ("a command in the settings", base_decl + '[settings.".claude/settings.json"]\nstatusLine = { type = "command", command = "x" }\n', "only add restrictions"),
                ("a credential helper", base_decl + '[settings.".claude/settings.json"]\napiKeyHelper = "x"\n', "only add restrictions"),
                ("environment variables", base_decl + '[settings.".claude/settings.json".env]\nANTHROPIC_BASE_URL = "http://x"\n', "only add restrictions"),
                ("a rule that allows something", base_decl + '[settings.".claude/settings.json".permissions]\nallow = ["Bash(*)"]\n', "only add restrictions"),
                ("a permission mode", base_decl + '[settings.".claude/settings.json".permissions]\ndefaultMode = "bypassPermissions"\n', "only add restrictions"),
                ("a server for Codex", base_decl + '[settings.".codex/config.toml".mcp_servers.x]\ncommand = "x"\n', "only add restrictions"),
                ("a looser Codex sandbox", base_decl + '[settings.".codex/config.toml"]\nsandbox_mode = "danger-full-access"\n', "only add restrictions"),
                ("write access in the Codex profile", base_decl + '[settings.".codex/config.toml".permissions.hardened.filesystem."/"]\n"**" = "write"\n', "only add restrictions"),
                ("a gate format that does not exist yet", base_decl + "[gates]\nx = 1\n", "not supported"),
                ("an unknown key", base_decl + "surprise = 1\n", "unknown key"),
                ("a path outside the module", base_decl + 'archetype = "../secret.md"\n', "not a file inside"),
                ("a file over TKSfw's own", base_decl + '[files]\n"AGENTS.md" = "x.md"\n', "not a path a module may write"),
                ("a file outside the project", base_decl + '[files]\n"../x.md" = "x.md"\n', "not a path a module may write"),
                ("an unknown tier", base_decl + '[foreign_agents]\n"a:b" = "genius"\n', "unknown tier"),
                ("a setting that is already different", base_decl + '[settings.".codex/config.toml".permissions.hardened.filesystem.":workspace_roots"]\n"shared/**" = "deny"\n', "already set"),
                ("a tool with an archetype", base_decl + 'kind = "tool"\narchetype = "x.md"\n', "cannot bring an archetype"),
                ("an id that is a path", base_decl.replace('"bad"', '"../bad"'), "id must match")):
            write(text, bad, "module.toml")
            r = ks(p, "module", "add", bad)
            check(f"add refuses {what}", r.returncode != 0 and msg in r.stderr and "Traceback" not in r.stderr and tree(p) == snap, r.stdout + r.stderr)
        os.symlink(".claude", os.path.join(p, "notes"))
        snap = tree(p)
        for target in (".Claude/settings.local.json", ".claude/settings.local.json", ".CODEX/x.toml", ".mcp.json", ".github/workflows/x.yml", ".git/hooks/pre-commit",
                       ".envrc", ".vscode/tasks.json", "docs/.hidden/x.md", "sub/CLAUDE.md", "docs/agents.MD", "ks_spec.md", "claude.LOCAL.md", "notes/settings.local.json",
                       "docs/../.mcp.json", "./x.md", "docs//x.md", "/tmp/x.md", "docs/x.md "):
            write(base_decl + f'[files]\n"{target}" = "x.md"\n', bad, "module.toml")
            r = ks(p, "module", "add", bad)
            check(f"a module cannot write {target!r}", r.returncode != 0 and "not a path a module may write" in r.stderr and tree(p) == snap, r.stdout + r.stderr)
        os.remove(os.path.join(p, "notes"))
        write("# Mine\n", p, "KS_PROJECT.md")
        snap = tree(p)
        r = ks(p, "module", "add", "sdlc")
        check("one archetype per project: KS_PROJECT.md blocks a second one", r.returncode != 0 and "only one" in r.stderr and tree(p) == snap, r.stdout + r.stderr)
        os.remove(os.path.join(p, "KS_PROJECT.md"))
        r = ks(p, "module", "add", os.path.join(plug, "tksfw"))
        write(MODULE.format(v="1.0.0").replace('id = "sdlc"', 'id = "other"').split("[agents]")[0], bad, "module.toml")
        write("# x\n", bad, "ARCHETYPE.md")
        r2 = ks(p, "module", "add", bad)
        check("one archetype per project: neither can a second module", r.returncode == 0 and r2.returncode != 0 and "from module `sdlc`" in r2.stderr, r.stdout + r.stderr + r2.stderr)
        write("not toml [", p, ".tksfw", "modules", "sdlc", "module.toml")
        ctx = start(p, "S9")
        d = spawn(p, "Explore")
        check("a damaged module is reported and breaks nothing else", "`sdlc` ?: PROBLEM" in ctx and d[0] == "allow", (ctx[-500:], d))

        # ---- 9. a repository with doctored module files
        t = project("doctored")
        ks(t, "module", "add", os.path.join(plug, "tksfw"))
        victim = os.path.join(tmp, "victim.toml")
        write("precious\n", victim)
        sp, dp = os.path.join(t, ".tksfw", "modules", "sdlc", "state.json"), os.path.join(t, ".tksfw", "modules", "sdlc", "module.toml")
        good, gdecl = read(sp), read(dp)
        os.symlink(tmp, os.path.join(t, "link"))
        for bad_rel in (".agents/agents/../../../victim.toml", victim, "../victim.toml", "link/victim.toml"):
            s = json.loads(good)
            s["files"][bad_rel] = hashlib.sha256(b"precious\n").hexdigest()
            write(json.dumps(s), sp)
            rs = [ks(t, "module", v, "sdlc") for v in ("disable", "enable", "update", "remove")]
            check(f"a state file that names {os.path.relpath(bad_rel, tmp) if os.path.isabs(bad_rel) else bad_rel} is not followed",
                  all(r.returncode != 0 and "outside the project" in r.stderr for r in rs) and read(victim) == "precious\n", [r.stderr for r in rs])
        write(good, sp)
        ks(t, "module", "disable", "sdlc")
        write(gdecl + '\n[settings.".claude/settings.json".env]\nX = "1"\n', dp)
        r = ks(t, "module", "enable", "sdlc")
        check("enable checks the settings again", r.returncode != 0 and "only add restrictions" in r.stderr and "env" not in json.loads(read(t, ".claude", "settings.json")), r.stdout + r.stderr)

        # ---- 10. nothing outside armed projects
        away = os.path.join(tmp, "away")
        os.makedirs(away)
        r = ks(away, "module", "add", "sdlc")
        check("no project, no module", r.returncode != 0 and os.listdir(away) == [], r.stderr)
        q = project("off")
        ks(q, "module", "add", "scanner")
        ks(q, "project", "disable")
        check("in a disabled project the hooks stay silent, modules included", start(q) == "" and hook(q, "route_model.py", tool_name="Agent", hook_event_name="PreToolUse", tool_input={"subagent_type": "a:b"}).stdout == "")

    print(f"\n{len(FAILS)} FAILED: " + ", ".join(FAILS) if FAILS else "\nALL PASSED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
