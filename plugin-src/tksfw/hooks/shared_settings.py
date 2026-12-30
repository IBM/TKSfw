#!/usr/bin/env python3
"""Settings files that TKSfw shares with the harness, the user and other tools (5.0.0, ADR 0019).

    .claude/settings.json (JSON)  ·  .codex/config.toml (TOML)

An owner (TKSfw itself, or a module) owns single SETTINGS in these files, never the file. `change()` moves one
owner's settings from what it wrote last time (`old`) to what it wants now (`new`) and edits only the text of
those settings, so everything else keeps its bytes, comments and order:

    present and equal              nothing to do
    absent                         added — unless `old` had it: the user removed it, so it stays removed
    still what `old` wrote         replaced, or removed when `new` no longer has it
    anything else                  the user's edit wins: kept and reported

A setting is one leaf value; in JSON every array item counts on its own (permission rules). `old=None` means
"unknown" (first contact with an existing file). Standard library only; Python >= 3.11 for TOML.
"""
import json
import os
import re

try:
    import tomllib
except ImportError:
    tomllib = None

FILES = {".claude/settings.json": "json", ".codex/config.toml": "toml"}
ITEM = "[]"                                       # path marker: ("permissions", "deny", ITEM, "<json of the item>")


class Unsupported(Exception):
    """The file cannot be edited safely (unparsable, or a layout this module does not write)."""


class Result:
    def __init__(self, text):
        self.text, self.changed, self.kept, self.owned, self.created = text, [], [], {}, []


def show(path):
    return ".".join(str(p) for p in path if p != ITEM)


def flatten(data, items):
    """{path tuple: value}. `items`: arrays are split into one entry per item."""
    out = {}

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + (k,))
        elif isinstance(node, list) and items:
            for v in node:
                out[path + (ITEM, json.dumps(v, sort_keys=True))] = v
        else:
            out[path] = node
    walk(data or {}, ())
    return out


def nest(flat):
    """Inverse of flatten()."""
    out = {}
    for path, v in flat.items():
        keys, item = (path[:-2], True) if len(path) >= 2 and path[-2] == ITEM else (path, False)
        node = out
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        if item:
            node.setdefault(keys[-1], []).append(v)
        else:
            node[keys[-1]] = v
    return out


def _parent_ok(data, path):
    """No existing non-table value sits where this setting needs a table (or an array)."""
    keys, item = (path[:-2], True) if len(path) >= 2 and path[-2] == ITEM else (path, False)
    node = data
    for k in keys:
        if not isinstance(node, dict):
            return False
        if k not in node:
            return True
        node = node[k]
    return isinstance(node, list) if item else False              # a table or array is already there


def change(rel, text, old, new):
    """See the module docstring. `text` is the current content ('' when the file is absent). Returns a Result:
    .text, .changed / .kept (setting names), .owned (nested dict of the settings this owner holds afterwards)
    and .created (tables it had to create). Raises Unsupported; never writes."""
    ed = (_Json if FILES[rel] == "json" else _Toml)(text)
    items = FILES[rel] == "json"
    res = Result(text)
    was, want, cur = flatten(old, items), flatten(new, items), flatten(ed.data, items)
    owned = {}
    for path, v in want.items():
        if path in cur:
            if cur[path] == v:
                if path in was:
                    owned[path] = v
            elif path in was and cur[path] == was[path]:
                ed.set(path, v)
                res.changed.append(show(path))
                owned[path] = v
            else:
                res.kept.append(show(path))
        elif path in was or not _parent_ok(ed.data, path):
            res.kept.append(show(path))
        else:
            res.created += ed.set(path, v)
            res.changed.append(show(path))
            owned[path] = v
    for path, v in was.items():
        if path not in want and path in cur:
            if cur[path] == v:
                ed.remove(path)
                res.changed.append(show(path))
            else:
                res.kept.append(show(path))
    res.text, res.owned = ed.text, nest(owned)
    # proof: apart from the settings reported as changed, the parsed content is what it was
    after = flatten(ed.data, items)
    expect = {p: v for p, v in cur.items() if p in after or not (p in was and p not in want)}
    expect.update({p: want[p] for p in owned})
    if after != expect:
        raise Unsupported("the edit would change other settings")
    return res


def drop_empty(rel, text, created):
    """Remove the tables in `created` that are empty now (undo of what change() had to create)."""
    ed = (_Json if FILES[rel] == "json" else _Toml)(text)
    for path in sorted((tuple(p) for p in created), key=len, reverse=True):
        ed.remove_empty(path)
    return ed.text


# ----------------------------------------------------------------------------- JSON
_WS = " \t\r\n"


class _Json:
    """Span-based editor: values are located in the text and spliced, nothing is re-serialised."""

    def __init__(self, text):
        self.text = text if text.strip() else "{}\n"
        self._parse()
        if not isinstance(self.data, dict):
            raise Unsupported("the top level is not a JSON object")

    def _parse(self):
        try:
            self.data = json.loads(self.text)
        except ValueError as e:
            raise Unsupported(f"invalid JSON: {e}")
        self.root, _ = self._node(self._skip(0))

    def _skip(self, i):
        while i < len(self.text) and self.text[i] in _WS:
            i += 1
        return i

    def _node(self, i):
        """({kind, start, end, members|items}, end). The text is known to be valid JSON."""
        t, dec = self.text, json.JSONDecoder()
        if t[i] not in "{[":
            _v, end = dec.raw_decode(t, i)
            return {"kind": "value", "start": i, "end": end}, end
        obj, start, kids = t[i] == "{", i, []
        i = self._skip(i + 1)
        while t[i] not in "}]":
            kstart, key = i, None
            if obj:
                key, i = dec.raw_decode(t, i)
                i = self._skip(self._skip(i) + 1)
            node, i = self._node(i)
            kids.append((key, kstart, node))
            i = self._skip(i)
            if t[i] == ",":
                i = self._skip(i + 1)
        return {"kind": "object" if obj else "array", "start": start, "end": i + 1, "kids": kids}, i + 1

    def _find(self, keys):
        node = self.root
        for k in keys:
            node = next((n for key, _s, n in node.get("kids", []) if key == k), None) if node["kind"] == "object" else None
            if node is None:
                return None
        return node

    def _splice(self, a, b, new):
        self.text = self.text[:a] + new + self.text[b:]
        self._parse()

    def _dump(self, v, depth):
        return json.dumps(v, indent=2, ensure_ascii=False).replace("\n", "\n" + "  " * depth)

    def _append(self, node, depth, body):
        """Add `body` as the last child, laid out like its siblings."""
        kids = node["kids"]
        if kids:
            sep = self.text[node["start"] + 1:kids[0][1]]
            self._splice(kids[-1][2]["end"], kids[-1][2]["end"], "," + sep + body)
        else:
            self._splice(node["start"], node["end"], self.text[node["start"]] + "\n" + "  " * (depth + 1) + body
                         + "\n" + "  " * depth + self.text[node["end"] - 1])

    def _drop(self, node, i):
        kids = node["kids"]
        if len(kids) == 1:
            self._splice(node["start"] + 1, node["end"] - 1, "")
        elif i == len(kids) - 1:
            self._splice(kids[i - 1][2]["end"], kids[i][2]["end"], "")
        else:
            self._splice(kids[i][1], kids[i + 1][1], "")

    def set(self, path, v):
        item = len(path) >= 2 and path[-2] == ITEM
        keys = path[:-2] if item else path
        node = self._find(keys)
        if node is not None:
            if item:
                self._append(node, len(keys), self._dump(v, len(keys) + 1))
            else:
                self._splice(node["start"], node["end"], self._dump(v, len(keys)))
            return []
        have = len(keys) - 1
        while self._find(keys[:have]) is None:
            have -= 1
        body = [v] if item else v
        for k in reversed(keys[have + 1:]):
            body = {k: body}
        self._append(self._find(keys[:have]), have, json.dumps(keys[have], ensure_ascii=False) + ": " + self._dump(body, have + 1))
        return [list(keys[:n]) for n in range(have + 1, len(keys) + (1 if item else 0))]

    def remove(self, path):
        item = len(path) >= 2 and path[-2] == ITEM
        node = self._find(path[:-2] if item else path[:-1])
        for i, (key, start, kid) in enumerate(node["kids"]):
            if json.dumps(json.loads(self.text[kid["start"]:kid["end"]]), sort_keys=True) == path[-1] if item else key == path[-1]:
                self._drop(node, i)
                return

    def remove_empty(self, path):
        node = self._find(path)
        if node is not None and node["kind"] != "value" and not node["kids"]:
            self.remove(tuple(path))


# ----------------------------------------------------------------------------- TOML
_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _key(k):
    return k if _BARE.match(k) else json.dumps(k, ensure_ascii=False)


def _value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    raise Unsupported(f"cannot write a {type(v).__name__} to TOML")


class _Toml:
    """Line-based editor for `key = value` on one line under [table] headers — the form TKSfw writes. Any other
    form of a setting it has to touch (inline table, dotted key, multi-line value) is Unsupported."""

    def __init__(self, text):
        if tomllib is None:
            raise Unsupported("Python 3.11 or newer is required")
        self.text = text
        self._parse()

    def _parse(self):
        try:
            self.data = tomllib.loads(self.text)
        except tomllib.TOMLDecodeError as e:
            raise Unsupported(f"invalid TOML: {e}")

    def _tables(self):
        """[(path, header line or -1, first line after the table)] in file order."""
        lines = self.text.splitlines(keepends=True)
        heads, buf = [], ""
        for i, l in enumerate(lines):
            if re.match(r"^\s*\[", l) and not self._open(buf):
                try:
                    d, path = tomllib.loads(l), ()
                except tomllib.TOMLDecodeError:
                    buf += l
                    continue
                while isinstance(d, dict) and d:
                    k = next(iter(d))
                    path, d = path + (k,), d[k]
                heads.append((path if isinstance(d, dict) else None, i))       # [[array of tables]]: not ours
                buf = ""
            else:
                buf += l
        out, bounds = [], [((), -1)] + heads
        for n, (path, i) in enumerate(bounds):
            out.append((path, i, bounds[n + 1][1] if n + 1 < len(bounds) else len(lines)))
        return lines, out

    @staticmethod
    def _open(buf):
        """True while `buf` ends inside a multi-line value."""
        try:
            tomllib.loads(buf)
            return False
        except tomllib.TOMLDecodeError:
            return True

    def _line(self, path):
        """(lines, index of the line that sets `path`, table bounds or None)."""
        lines, tables = self._tables()
        tab = next(((a, b) for p, a, b in tables if p == tuple(path[:-1])), None)
        if tab:
            for i in range(tab[0] + 1, tab[1]):
                if "=" in lines[i]:
                    try:
                        if list(tomllib.loads(lines[i])) == [path[-1]]:
                            return lines, i, tab
                    except tomllib.TOMLDecodeError:
                        continue
        return lines, None, tab

    def _write(self, lines):
        self.text = "".join(lines)
        self._parse()

    def set(self, path, v):
        lines, i, tab = self._line(path)
        new = f"{_key(path[-1])} = {_value(v)}\n"
        if i is not None:
            lines[i] = new
            self._write(lines)
            return []
        node = self.data
        for k in path[:-1]:
            node = node.get(k, {})
        if path[-1] in node:
            raise Unsupported(f"{show(path)} is written in a form TKSfw does not edit")
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        if tab:
            at = tab[1]
            while at > tab[0] + 1 and (not lines[at - 1].strip() or lines[at - 1].lstrip().startswith("#")):
                at -= 1
            lines.insert(at, new)
            self._write(lines)
            return []
        lines.append(("\n" if lines else "") + "[" + ".".join(_key(k) for k in path[:-1]) + "]\n" + new)
        self._write(lines)
        return [list(path[:-1])]

    def remove(self, path):
        lines, i, _tab = self._line(path)
        if i is None:
            raise Unsupported(f"{show(path)} is written in a form TKSfw does not edit")
        del lines[i]
        self._write(lines)

    def remove_empty(self, path):
        lines, tables = self._tables()
        for p, a, b in tables:
            if p == tuple(path) and a >= 0 and not any(l.strip() for l in lines[a + 1:b]):
                if a and not lines[a - 1].strip():
                    a -= 1
                del lines[a:b]
                self._write(lines)
                return


# ----------------------------------------------------------------------------- files
def read(root, rel):
    p = os.path.join(root, rel)
    if not os.path.isfile(p):
        return ""
    with open(p, encoding="utf-8", newline="") as fh:
        return fh.read()


def parse(rel, text):
    """The settings in a template or declaration file, as a dict."""
    return (_Json if FILES[rel] == "json" else _Toml)(text).data


def write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    if os.path.exists(p):
        os.chmod(tmp, os.stat(p).st_mode & 0o777)
    os.replace(tmp, p)
