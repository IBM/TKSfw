#!/usr/bin/env python3
"""Single-setting edits in shared files — plugin-src/tksfw/hooks/shared_settings.py (5.0.0, ADR 0019).
Standard library only; also run by tests/run_tests.py. The random part is seeded, so a failure repeats."""
import sys
sys.dont_write_bytecode = True
import json
import os
import random
import tomllib

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(REPO, "plugin-src", "tksfw", "hooks"))
import shared_settings as S  # noqa: E402

J, T = ".claude/settings.json", ".codex/config.toml"
KEYS = ["a", "b c", 'x"y', "perm", "é"]
FAILS = []


def check(name, cond, detail=""):
    print(("[PASS] " if cond else "[FAIL] ") + name + (f"  — {str(detail)[-900:]}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def refused(*a):
    try:
        S.change(*a)
    except S.Unsupported:
        return True
    return False


def undo(rel, res):
    return S.drop_empty(rel, S.change(rel, res.text, res.owned, {}).text, res.created)


def value(depth):
    r = random.random()
    if depth and r < .45:
        return {k: value(depth - 1) for k in random.sample(KEYS, random.randint(0, 3))}
    if r < .65:
        return [random.choice(["p", "q", 1, '}]"', True]) for _ in range(random.randint(0, 3))]
    return random.choice([1, 2, "s", '{"', "[t]", "z", True])


def as_json(o):
    return json.dumps(o, indent=random.choice([None, 1, 2, 4, "\t"]), ensure_ascii=random.random() < .5,
                      separators=random.choice([(",", ":"), (", ", ": ")])) + random.choice(["", "\n"])


def as_toml(o, path=()):
    out = (f"[{'.'.join(map(S._key, path))}]\n" if path else "") + "".join(f"{S._key(k)} = {S._value(v)}\n" for k, v in o.items() if not isinstance(v, dict))
    for k, v in o.items():
        if isinstance(v, dict):
            out += "\n" + as_toml(v, path + (k,))
    return out


def main():
    base = {"permissions": {"deny": ["A", "B"]}, "x": 1}
    r = S.change(J, '{"permissions":{"deny":["B","mine"]},"x":5}', base, {"permissions": {"deny": ["A", "B", "C"]}, "x": 2})
    check("what the user removed or changed stays; new settings are added", json.loads(r.text) == {"permissions": {"deny": ["B", "mine", "C"]}, "x": 5} and len(r.kept) == 2, (r.text, r.kept))
    r = S.change(J, '{"permissions":{"deny":["A","B"]},"x":1}', base, {"permissions": {"deny": ["B"]}, "x": 2})
    check("retired settings go, unmodified ones are refreshed", json.loads(r.text) == {"permissions": {"deny": ["B"]}, "x": 2}, r.text)
    r = S.change(J, '{"a":{"b":1}}', {}, {"a": 5})
    r2 = S.change(J, '{"permissions":"text"}', None, {"permissions": {"deny": ["A"]}})
    check("a table and a value never replace each other", r.text == '{"a":{"b":1}}' and r.kept and r2.text == '{"permissions":"text"}' and r2.kept)
    r = S.change(J, '{"x": 1}', {}, {"x": 1})
    check("a setting that was already there is not claimed", r.owned == {} and not r.changed)
    check("unreadable files are refused", refused(J, "{oops", None, base) and refused(J, "[1]", None, base) and refused(T, "= 1", None, base))

    tpl = open(os.path.join(REPO, "template", ".codex", "config.toml"), encoding="utf-8").read()
    want = S.parse(T, tpl)
    check("the shipped file is stable under its own settings", S.change(T, tpl, want, want).text == tpl)
    check("TOML forms TKSfw does not write are refused, not mangled", refused(T, 'permissions = { hardened = { description = "mine" } }\n', None, want))
    for s in ("", 'model = "x" # c\n', '# top\n[mcp_servers.z]\nargs = [\n  "[not a table]",\n]\n', 'x = """\n[fake]\n"""\n[[arr]]\nk=1\n[[arr]]\nk=2\n'):
        r = S.change(T, s, None, want)
        check(f"TOML beside {s[:12]!r}: added and undone byte for byte", tomllib.loads(r.text)["default_permissions"] == "hardened" and undo(T, r) == s, r.text)

    random.seed(5)
    for rel, n, dump, load in ((J, 2500, as_json, json.loads), (T, 600, as_toml, tomllib.loads)):
        worst = ""
        for _ in range(n):
            cur = {k: value(2) for k in random.sample(KEYS, random.randint(0, 4))}
            new = {k: value(2) for k in random.sample(KEYS, random.randint(1, 3))}
            text = dump(cur)
            r = S.change(rel, text, {}, new)
            back = undo(rel, r)
            if back != text or load(back) != cur:
                worst = (text, new, back)
                break
        check(f"{rel}: {n} random files, every edit undone byte for byte", not worst, worst)

    print(f"\n{len(FAILS)} FAILED: " + ", ".join(FAILS) if FAILS else "\nALL PASSED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
