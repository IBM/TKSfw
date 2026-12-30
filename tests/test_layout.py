#!/usr/bin/env python3
"""Layout and migration tests (4.0.0, ADR 0018). Standard library only; also run by tests/run_tests.py.

Legacy projects are created with the REAL 3.7.1 release (dist/tksfw-plugin-3.7.1.zip), worked on with its
hooks, then opened, updated and migrated with a bundle built from this checkout under a higher version."""
import sys
sys.dont_write_bytecode = True
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PY = sys.executable
FAILS = []
OLD_ZIP = os.path.join(REPO, "dist", "tksfw-plugin-3.7.1.zip")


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


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        home = os.path.join(tmp, "home")
        os.makedirs(home)
        base = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "TKSFW", "ANTHROPIC", "CODEX"))}
        base |= {"HOME": home, "XDG_CONFIG_HOME": os.path.join(home, ".config"), "TKSFW_USER": "tester", "TKSFW_HOST": "h1", "NO_COLOR": "1"}

        def run(cmd, cwd, inp=None, **env):
            return subprocess.run([PY, *cmd], cwd=cwd, env=base | env, input=inp, capture_output=True, text=True, timeout=60,
                                  **({} if inp is not None else {"stdin": subprocess.DEVNULL}))

        with zipfile.ZipFile(OLD_ZIP) as z:
            z.extractall(os.path.join(tmp, "old"))
        old = os.path.join(tmp, "old", "tksfw")
        src = os.path.join(tmp, "src")
        for d in ("template", "tools", "plugin-src"):
            shutil.copytree(os.path.join(REPO, d), os.path.join(src, d), ignore=shutil.ignore_patterns("__pycache__", ".hook-state", "STATE.md"))
        for d in (".claude-plugin", ".agents/plugins"):
            shutil.copytree(os.path.join(REPO, d), os.path.join(src, d))
        write("99.0.0\n", src, "VERSION")
        r = run([os.path.join(src, "tools", "build_plugin.py"), "--no-zip"], src)
        new = os.path.join(src, "plugins", "tksfw")
        check("bundle builds and carries layout.py", r.returncode == 0 and exists(new, "skills", "yaml-log-entry", "assets", "layout.py"), r.stdout + r.stderr)

        def ks(bundle, cwd, *args):
            return run([os.path.join(bundle, "bin", "ks"), *args], cwd, TKSFW_HOME=bundle)

        def hook(bundle, cwd, script, sid="S1", args=(), **payload):
            hooks = bundle if bundle.endswith("hooks") else os.path.join(bundle, "hooks")
            return run([os.path.join(hooks, script), *args], cwd, inp=json.dumps({"session_id": sid, "turn_id": "t1", "cwd": cwd, **payload}))

        def start(bundle, cwd, sid="S1"):
            r = hook(bundle, cwd, "inject_state.py", sid, hook_event_name="SessionStart", source="startup")
            try:
                return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
            except Exception:
                return r.stdout + r.stderr

        def tool(bundle, cwd, rel, sid="S1"):
            return hook(bundle, cwd, "track_edits.py", sid, hook_event_name="PostToolUse", tool_name="Write", tool_use_id="u",
                        tool_input={"file_path": os.path.join(cwd, rel)})

        def entry(eid, tok, title="Change"):
            return (f"- {eid}:\n    AuthorAgent: main\n    Model: m\n    Layer: PROJECT\n    Title: {title}\n    StateBefore: see .agents/workarea/tasks.md\n    StateAfter: b\n    Remarks: r\n"
                    f"    Description: d\n    Timestamp: \"2026-09-20 10:00:00\"\n    OwnerSessionId: {tok}\n    OwnerSessionUserName: tester\n")

        def legacy(name, *init, close=True):
            """A 3.7.1 project with one session's worth of work in it."""
            p = os.path.join(tmp, name)
            os.makedirs(p)
            r = ks(old, p, "project", "init", p, *init)
            assert r.returncode == 0, r.stdout + r.stderr
            hk = old
            start(hk, p)
            sdir = os.path.join(p, ".agents", "workarea", ".hook-state", "sessions")
            tok = json.loads(read(sdir, os.listdir(sdir)[0]))["token"]
            write("# Plan\n- [ ] T001 first - main : OPEN 2026-09-20 10:00:00\n", p, ".agents", "workarea", "tasks.md")
            write(entry("Chng0001", tok), p, ".agents", "workarea", f"changes.{tok}.yaml")
            tool(hk, p, f".agents/workarea/changes.{tok}.yaml")
            if close:
                ks(old, p, "project", "sessions", "close", "--all")
            return p, tok

        # ---- 1. new projects
        n = os.path.join(tmp, "fresh")
        os.makedirs(n)
        r = ks(new, n, "project", "init", n)
        check("init writes .tksfw/ and keeps .agents/ for agent definitions only",
              r.returncode == 0 and sorted(os.listdir(os.path.join(n, ".tksfw"))) == [".tksfw.json", "config.toml", "workarea"]
              and os.listdir(os.path.join(n, ".agents")) == ["agents"], r.stdout + r.stderr)
        start(new, n)
        check("hook state goes to .tksfw/workarea, nothing to .agents/workarea", exists(n, ".tksfw", "workarea", ".hook-state") and not exists(n, ".agents", "workarea"))
        r = ks(new, n, "project", "migrate")
        check("migrate on a current project is a no-op (exit 0)", r.returncode == 0 and "nothing to migrate" in r.stdout, r.stdout + r.stderr)
        r = run([os.path.join(new, "skills", "yaml-log-entry", "assets", "cross_check.py")], n)
        r2 = run([os.path.join(new, "skills", "yaml-log-entry", "assets", "tasks_lint.py")], n)
        check("cross_check / tasks_lint default to the project's work area", r.returncode == 0 and "Traceback" not in r.stderr + r2.stderr and "/plugins/" not in r2.stdout + r2.stderr, r.stdout + r.stderr + r2.stdout + r2.stderr)

        # ---- 2. legacy project under the new version, not migrated
        p, tok = legacy("compat")
        cfg = os.path.join(p, ".agents", "config.toml")
        write(read(cfg).replace('impact = "HIGH"', 'impact = "VERY HIGH"'), cfg)
        ctx = start(new, p, "S2")
        check("legacy project stays armed and works in place", "T001" in ctx and not exists(p, ".tksfw"), ctx)
        check("SessionStart names the legacy paths and the migrate command", "ks project migrate" in ctx and "`.agents/workarea/`" in ctx, ctx[:900])
        r = ks(new, p, "ledger", "find", "Chng0001")
        check("ks reads a legacy project", r.returncode == 0 and "Chng0001" in r.stdout, r.stdout + r.stderr)
        r = ks(new, p, "doctor")
        check("doctor reports the legacy layout and points to migrate", "pre-4.0.0" in r.stdout and "ks project migrate" in r.stdout, r.stdout[-1500:])
        r = ks(new, p, "hil", "show")
        check("legacy HIL threshold honoured", "VERY HIGH" in r.stdout, r.stdout + r.stderr)

        # ---- 3. refusals change nothing
        r = ks(new, p, "project", "migrate")
        check("migrate refuses while a session is active", r.returncode != 0 and "active" in r.stderr + r.stdout and not exists(p, ".tksfw"), r.stdout + r.stderr)
        r = run([os.path.join(new, "skills", "tksfw-init", "assets", "new_project.py"), p, "--update"], p)
        check("new_project.py --update refuses too (the tksfw-init path)", r.returncode != 0 and "active" in r.stderr and not exists(p, ".tksfw"), r.stdout + r.stderr)
        ks(new, p, "project", "sessions", "close", "--all")
        os.makedirs(os.path.join(p, ".agents", "worktrees", "x-builder--AAAAAAAA.T1.0"))
        r = ks(new, p, "project", "update")
        check("migration refuses while agent worktrees exist", r.returncode != 0 and "worktree" in r.stderr and not exists(p, ".tksfw"), r.stdout + r.stderr)
        os.removedirs(os.path.join(p, ".agents", "worktrees", "x-builder--AAAAAAAA.T1.0"))

        # ---- 4. the migration
        write(read(p, "AGENTS.md") + "\nLocal rule: see .agents/workarea/notes.md, never ~/.agents/plugins.\n", p, "AGENTS.md")
        write('name = "x-builder"\ndescription = "MUST BE USED for x."\ndeveloper_instructions = "Write into .agents/workarea/x-builder/ and return a summary."\n', p, ".agents", "agents", "x-builder.toml")
        write(".agents/worktrees/\nnode_modules/\n", p, ".gitignore")
        write("# Spec\nPlan lives in .agents/workarea/tasks.md\n", p, "KS_SPEC.md")
        write("x: 1\n", p, ".agents", "history", "20260901-1000", "workarea", "tasks.md")
        man = json.loads(read(p, ".agents", ".tksfw.json"))
        man["resets"] = [{"ts": "2026-09-01 10:00:00", "mode": "archive", "history": ".agents/history/20260901-1000"}]
        write(json.dumps(man), p, ".agents", ".tksfw.json")
        shard = f"changes.{tok}.yaml"
        before = {f: read(p, ".agents", "workarea", f) for f in (shard, "tasks.md")}
        cfg_before = read(cfg)
        r = ks(new, p, "project", "migrate", "--dry-run")
        check("--dry-run shows the plan and changes nothing", r.returncode == 0 and ".agents/workarea → .tksfw/workarea" in r.stdout and "KS_SPEC.md" in r.stdout and not exists(p, ".tksfw"), r.stdout + r.stderr)
        r = ks(new, p, "project", "migrate")
        check("migrate succeeds and warns about older installations", r.returncode == 0 and "4.0.0 or newer" in r.stdout, r.stdout + r.stderr)
        check("nothing of ours is left in .agents/", sorted(os.listdir(os.path.join(p, ".agents"))) == ["agents"], os.listdir(os.path.join(p, ".agents")))
        check("ledgers and plan are byte-identical", all(read(p, ".tksfw", "workarea", f) == t for f, t in before.items()))
        check("edited config.toml keeps the operator's values", 'impact = "VERY HIGH"' in read(p, ".tksfw", "config.toml") and cfg_before.count("\n") == read(p, ".tksfw", "config.toml").count("\n"))
        ag = read(p, "AGENTS.md")
        check("edited AGENTS.md is repointed in place, other .agents paths untouched",
              ".tksfw/workarea/notes.md" in ag and "~/.agents/plugins" in ag and ".agents/agents/" in ag and not re.search(r"\.agents/(workarea|config\.toml|worktrees)", ag))
        check("agent definition, its mirrors and .gitignore are repointed",
              ".tksfw/workarea/x-builder" in read(p, ".agents", "agents", "x-builder.toml") and ".tksfw/worktrees/" in read(p, ".gitignore")
              and ".tksfw/workarea/x-builder" in read(p, ".claude", "agents", "x-builder.md"))
        check("the user's spec is reported, not rewritten", ".agents/workarea" in read(p, "KS_SPEC.md") and "KS_SPEC.md" in r.stdout)
        man = json.loads(read(p, ".tksfw", ".tksfw.json"))
        check("manifest: version, history pointer and install record", man["version"] == "99.0.0" and man["resets"][0]["history"] == ".tksfw/history/20260901-1000"
              and exists(p, man["resets"][0]["history"]) and man["installs"][-1].get("migrated") and not any(re.match(r"\.agents/(workarea|config)", k) for k in man["files"]))
        state = "".join(read(d, f) for d, _s, fs in os.walk(os.path.join(p, ".tksfw", "workarea", ".hook-state")) for f in fs)
        check("hook state no longer refers to the old paths", ".agents/workarea" not in state and f".tksfw/workarea/{shard}" in state)

        # ---- 5. work goes on after it
        ctx = start(new, p, "S3")
        check("next session resumes the plan without layout notices", "T001" in ctx and "ks project migrate" not in ctx and "version skew" not in ctx, ctx[:900])
        t3 = re.search(r"Session token: (\w{8})", ctx).group(1)
        write(entry("Chng0002", t3), p, ".tksfw", "workarea", f"changes.{t3}.yaml")
        r = tool(new, p, f".tksfw/workarea/changes.{t3}.yaml", "S3")
        check("own ledger write accepted, moved ledgers not reported as lost", r.returncode == 0 and "removed" not in (r.stdout + r.stderr).lower() and "lost" not in (r.stdout + r.stderr).lower(), r.stdout + r.stderr)
        write("", p, ".tksfw", "workarea", shard)
        r = tool(new, p, f".tksfw/workarea/{shard}", "S3")
        check("append-only protection survives the move", r.returncode == 2, f"rc={r.returncode} {r.stdout}{r.stderr}")
        write(before[shard], p, ".tksfw", "workarea", shard)
        tool(new, p, f".tksfw/workarea/{shard}", "S3")
        r = run(["-c", "import sys; sys.path.insert(0, sys.argv[1]); import validate_yaml_log as V; print(V.hil_policy('.tksfw/workarea/decisions.yaml'))",
                 os.path.join(new, "skills", "yaml-log-entry", "assets")], p)
        check("HIL threshold is read from .tksfw/config.toml, not the defaults", "VERY HIGH" in r.stdout, r.stdout + r.stderr)
        r = ks(new, p, "project", "migrate", "--force")
        check("a second migrate is a no-op", r.returncode == 0 and "nothing to migrate" in r.stdout, r.stdout + r.stderr)
        ks(new, p, "project", "sessions", "close", "--all")
        r = ks(new, p, "project", "drift")
        check("no missing or outdated files after the migration", "missing" not in r.stdout and "outdated" not in r.stdout, r.stdout)
        r = hook(old, p, "inject_state.py", "S9", hook_event_name="SessionStart", source="startup")
        check("3.7.1 is inert in a migrated project (no second set of ledgers)", r.stdout == "" and not exists(p, ".agents", "workarea"), r.stdout[:300])

        # ---- 6. leftovers from an older tool or a sync/merge
        write(entry("Chng0009", "ZZZZZZZZ"), p, ".agents", "workarea", "changes.ZZZZZZZZ.yaml")
        r = ks(new, p, "doctor")
        check("doctor FAILs on leftovers", "leftover" in r.stdout and r.returncode == 1, r.stdout[-900:])
        r = ks(new, p, "project", "migrate")
        check("migrate folds the leftover shard in", r.returncode == 0 and exists(p, ".tksfw", "workarea", "changes.ZZZZZZZZ.yaml") and not exists(p, ".agents", "workarea"), r.stdout + r.stderr)
        write("# other plan\n", p, ".agents", "workarea", "tasks.md")
        r = ks(new, p, "project", "migrate")
        check("conflicting leftover is refused, both copies kept", r.returncode != 0 and "different content" in r.stderr and read(p, ".agents", "workarea", "tasks.md") == "# other plan\n"
              and read(p, ".tksfw", "workarea", "tasks.md") == before["tasks.md"], r.stdout + r.stderr)

        # ---- 7. interrupted run: manifest still in .agents/, work area already moved
        p, tok = legacy("interrupted")
        os.makedirs(os.path.join(p, ".tksfw"))
        os.rename(os.path.join(p, ".agents", "workarea"), os.path.join(p, ".tksfw", "workarea"))
        r = ks(new, p, "project", "migrate")
        check("an interrupted migration is finished by the next run", r.returncode == 0 and exists(p, ".tksfw", ".tksfw.json") and exists(p, ".tksfw", "workarea", f"changes.{tok}.yaml")
              and os.listdir(os.path.join(p, ".agents")) == ["agents"], r.stdout + r.stderr)

        # ---- 8. foreign .agents/config.toml stays; `project update` migrates
        p, tok = legacy("viaupdate")
        man = json.loads(read(p, ".agents", ".tksfw.json"))
        man["files"].pop(".agents/config.toml")
        write(json.dumps(man), p, ".agents", ".tksfw.json")
        write("[other_tool]\nkey = 1\n", p, ".agents", "config.toml")
        r = ks(new, p, "project", "update")
        check("project update migrates; another tool's .agents/config.toml is left alone", r.returncode == 0 and exists(p, ".tksfw", "workarea", "tasks.md")
              and "[other_tool]" in read(p, ".agents", "config.toml") and "schema = 1" in read(p, ".tksfw", "config.toml"), r.stdout + r.stderr)

        p = os.path.join(tmp, "nomanifest")
        write("# Plan\n", p, ".agents", "workarea", "tasks.md")
        r = ks(new, p, "project", "init", p)
        check("init refuses to start a second work area next to an old one", r.returncode != 0 and "migrate" in r.stderr and not exists(p, ".tksfw"), r.stdout + r.stderr)

        # ---- 9. older framework on a newer project
        m = json.loads(read(n, ".tksfw", ".tksfw.json"))
        m["version"] = "100.1.0"
        write(json.dumps(m), n, ".tksfw", ".tksfw.json")
        write("# Plan\n- [ ] T001 a - main : OPEN 2026-09-20 10:00:00\n", n, ".tksfw", "workarea", "tasks.md")
        ctx = start(new, n, "S5")
        check("SessionStart: older plugin is told to upgrade itself, not to update the project", "is OLDER" in ctx and "do NOT run a project update" in ctx, ctx[:600])
        r = ks(new, n, "doctor")
        check("doctor gives the same direction", "installed framework is OLDER" in r.stdout and "version project 100.1.0 / installed 99.0.0 — `ks project update`" not in r.stdout, r.stdout[-900:])
        ks(new, n, "project", "sessions", "close", "--all")
        r = ks(new, n, "project", "update", "--force")
        check("project update refuses to downgrade, --force included", r.returncode != 0 and "OLDER" in r.stderr and json.loads(read(n, ".tksfw", ".tksfw.json"))["version"] == "100.1.0", r.stdout + r.stderr)
        r = ks(new, n, "project", "update", "--allow-downgrade")
        check("--allow-downgrade overrides", r.returncode == 0 and json.loads(read(n, ".tksfw", ".tksfw.json"))["version"] == "99.0.0", r.stdout + r.stderr)

        # ---- 10. a 4.0.0 project under the new version (5.0.0, ADR 0019)
        with zipfile.ZipFile(os.path.join(REPO, "dist", "tksfw-plugin-4.0.0.zip")) as z:
            z.extractall(os.path.join(tmp, "v4"))
        v4 = os.path.join(tmp, "v4", "tksfw")
        q = os.path.join(tmp, "from4")
        os.makedirs(q)
        ks(v4, q, "project", "init", q)
        assert "[tiers]" in read(q, ".tksfw", "config.toml") and "plugin_mode" in read(q, ".tksfw", ".tksfw.json")
        write(read(q, ".codex", "config.toml") + '\n[plugins."x@y"]\nenabled = true\n', q, ".codex", "config.toml")
        start(new, q, "S6")
        check("a 4.0.0 project works before its update", "[routing." in start(new, q, "S6") or exists(q, ".tksfw", "workarea", ".hook-state"))
        ks(new, q, "project", "sessions", "close", "--all")
        r = ks(new, q, "project", "update")
        man = json.loads(read(q, ".tksfw", ".tksfw.json"))
        check("update from 4.0.0: unmodified configuration becomes the short project file, nothing is reported as edited",
              r.returncode == 0 and "[tiers]" not in read(q, ".tksfw", "config.toml") and "kept" not in r.stdout and "plugin_mode" not in man
              and man["settings"][".codex/config.toml"]["default_permissions"] == "hardened" and '[plugins."x@y"]' in read(q, ".codex", "config.toml"), r.stdout + r.stderr)
        r = ks(new, q, "project", "drift")
        check("no drift afterwards, although another plugin is enabled in .codex/config.toml", r.returncode == 0, r.stdout)
        q = os.path.join(tmp, "from4hil")
        os.makedirs(q)
        ks(v4, q, "project", "init", q)
        ks(v4, q, "hil", "set", "--impact", "LOW")
        ks(v4, q, "routing", "use", "openrouter")
        full = read(q, ".tksfw", "config.toml")
        r = ks(new, q, "project", "update")
        r2 = ks(new, q, "hil", "show")
        r3 = ks(new, q, "routing", "show")
        check("update from 4.0.0: a changed configuration stays, still applies, and is explained",
              read(q, ".tksfw", "config.toml") == full and "complete copy" in r.stdout and "LOW" in r2.stdout and "openrouter" in r3.stdout, r.stdout + r2.stdout + r3.stdout)

        # ---- 11. user level
        for f, s in ((".codex/AGENTS.md", "AGENTS"), (".claude/CLAUDE.md", "CLAUDE")):
            write("mine before\n\n" + read(old, "bootstrap", s + ".global.md") + "\nmine after\n", home, f)
        r = ks(new, home, "doctor")
        check("doctor flags an outdated bootstrap stanza", "outdated, names the pre-4.0.0" in r.stdout, r.stdout[:1500])
        r = ks(new, home, "self", "setup")
        txt = read(home, ".claude", "CLAUDE.md")
        check("ks self setup refreshes the stanza in place, once, keeping the user's text", txt.startswith("mine before") and txt.rstrip().endswith("mine after")
              and ".tksfw/.tksfw.json" in txt and txt.count("TKSfw bootstrap stanza") == 1 and txt.count("Never initialise a project unasked") == 1, r.stdout + r.stderr + txt)
        r = run([os.path.join(new, "bin", "ks"), "version"], tmp, TKSFW_HOME=old)
        check("a recorded home older than 4.0.0 is skipped for the script's own", r.returncode == 0 and "99.0.0" in r.stdout, r.stdout + r.stderr)

    print(f"\n{len(FAILS)} FAILED: " + ", ".join(FAILS) if FAILS else "\nALL PASSED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
