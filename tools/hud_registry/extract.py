"""HUD registry S0: offline extraction of input-handler facts (no Godot, read-only).

Scope: every .gd/.cs script in the static scene closure (closure.py) of the Workbench and the
Gallery. For each script it parses

  * engine input virtuals: _input, _gui_input, _shortcut_input, _unhandled_key_input,
    _unhandled_input (GDScript) and their C# overrides (_Input, _GuiInput, ...);
  * Control.gui_input-connected callbacks (treated as GUI-phase entry points);
  * every function that polls Input (is_action_pressed / is_key_pressed / IsActionPressed ...),
    including _process / _physics_process / _PhysicsProcess;
  * GUI signal routes (pressed / toggled / item_selected / ... .connect, C# +=, .tscn [connection]).

GDScript bodies are parsed by indentation, C# bodies by braces, into a branch tree. Every branch
body that executes statements is a *decision leaf* with a path condition. For each input that a
leaf's path mentions (key, mouse button, mouse motion, action), the path is evaluated with the
event facts of that input substituted (boolexpr.py). The residual gives, per input:
press/release, echo, modifiers (required / forbidden / alters / ignored), state guards and the
consumption (propagation) of the leaf. Calls made by the leaf, and the early-return guards of
the functions they reach (same script, or a uniquely named function in another closure script
reached through call()/Call()), are recorded as effect gates.

Anything that cannot be reduced to literals is reported verbatim ("complex"), never guessed.

Usage: python extract.py <repo_root> <out_json>
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boolexpr as bx  # noqa: E402
import closure  # noqa: E402

SCHEMA = "xPRIMEray.HudHandlerFacts"
VERSION = "1.0"

GD_ENTRY = {"_input": "input", "_gui_input": "gui_input", "_shortcut_input": "shortcut_input",
            "_unhandled_key_input": "unhandled_key_input", "_unhandled_input": "unhandled_input"}
CS_ENTRY = {"_Input": "input", "_GuiInput": "gui_input", "_ShortcutInput": "shortcut_input",
            "_UnhandledKeyInput": "unhandled_key_input", "_UnhandledInput": "unhandled_input"}
# Godot 4 viewport dispatch order. Polls read device state and are not affected by consumption.
PHASE_ORDER = ["input", "gui_input", "gui_input(signal)", "shortcut_input", "unhandled_key_input", "unhandled_input"]
GUI_SIGNALS = ["pressed", "toggled", "item_selected", "id_pressed", "value_changed", "text_submitted",
               "text_changed", "button_down", "button_up"]
CS_FIELD = {"Pressed": "pressed", "Echo": "echo", "Keycode": "keycode", "PhysicalKeycode": "physical_keycode",
            "ShiftPressed": "shift_pressed", "CtrlPressed": "ctrl_pressed", "AltPressed": "alt_pressed",
            "MetaPressed": "meta_pressed", "ButtonIndex": "button_index", "IsPressed()": "is_pressed()",
            "IsEcho()": "is_echo()", "Relative": "relative"}
MODS = ["shift", "ctrl", "alt", "meta"]
CONSUME_RE = re.compile(r"\bset_input_as_handled\(\)|\baccept_event\(\)|\bSetInputAsHandled\(\)|\bAcceptEvent\(\)")
POLL_RE = re.compile(r"\bInput\.(?:is_action_pressed|is_action_just_pressed|is_action_just_released|is_key_pressed|"
                     r"is_physical_key_pressed|is_mouse_button_pressed|get_vector|get_axis|get_action_strength|"
                     r"IsActionPressed|IsActionJustPressed|IsActionJustReleased|IsKeyPressed|IsPhysicalKeyPressed|"
                     r"IsMouseButtonPressed|GetVector|GetAxis|GetActionStrength)\(")
BUILTINS = {"int", "str", "bool", "float", "abs", "clamp", "clampf", "clampi", "min", "max", "len", "range", "Vector2",
            "Vector3", "Vector2i", "Color", "print", "push_warning", "push_error", "is_instance_valid", "get_viewport",
            "get_tree", "get_parent", "get_node", "get_node_or_null", "has_method", "set_input_as_handled",
            "accept_event", "move_toward", "lerp", "sign", "normalized", "length_squared", "Callable", "PackedInt32Array",
            "GetViewport", "SetInputAsHandled", "GetParent", "GetNodeOrNull", "HasMethod", "Print", "AcceptEvent",
            "Previous", "Next", "nameof", "typeof", "if", "elif", "while", "for", "match", "not", "and", "or", "return"}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def strip_comment_gd(line: str) -> str:
    out, in_str, q = [], False, ""
    for i, c in enumerate(line):
        if in_str:
            out.append(c)
            if c == q and line[i - 1] != "\\":
                in_str = False
        elif c in "\"'":
            in_str, q = True, c
            out.append(c)
        elif c == "#":
            break
        else:
            out.append(c)
    return "".join(out).rstrip()


def balance(text: str) -> int:
    d = 0
    in_str = False
    for c in text:
        if c == '"':
            in_str = not in_str
        elif not in_str:
            d += c in "([{"
            d -= c in ")]}"
    return d


# ---------------------------------------------------------------- GDScript parsing

def gd_logical_lines(text: str):
    """[(line_no, indent, code)] with comments stripped and bracket continuations joined."""
    raw = text.split("\n")
    out, i = [], 0
    while i < len(raw):
        line = raw[i]
        code = strip_comment_gd(line)
        if not code.strip():
            i += 1
            continue
        indent = len(line) - len(line.lstrip("\t"))
        start = i
        while (balance(code) > 0 or code.endswith("\\")) and i + 1 < len(raw):
            i += 1
            code = code.rstrip("\\") + " " + strip_comment_gd(raw[i]).strip()
        out.append((start + 1, indent, code.strip()))
        i += 1
    return out


def gd_functions(text: str):
    lines = gd_logical_lines(text)
    funcs = {}
    for idx, (ln, ind, code) in enumerate(lines):
        m = re.match(r"(?:static\s+)?func\s+(\w+)\s*\(([^)]*)\)", code)
        if m and ind == 0:
            body = []
            j = idx + 1
            while j < len(lines) and lines[j][1] > 0:
                body.append(lines[j])
                j += 1
            params = [p.split(":")[0].split("=")[0].strip() for p in m.group(2).split(",") if p.strip()]
            end = lines[j - 1][0] if j - 1 > idx else ln
            funcs[m.group(1)] = {"line": ln, "end": end, "params": params, "body": body}
    return funcs


def _header_split(code: str):
    """Split 'if x: stmt' into ('if x', 'stmt') at the first depth-0 colon."""
    d, in_str = 0, False
    for i, c in enumerate(code):
        if c == '"':
            in_str = not in_str
        elif not in_str:
            d += c in "([{"
            d -= c in ")]}"
            if c == ":" and d == 0:
                return code[:i].strip(), code[i + 1:].strip()
    return None, None


def gd_tree(body, in_match=False):
    """Convert [(ln, indent, code)] into nested nodes."""
    nodes, i = [], 0
    while i < len(body):
        ln, ind, code = body[i]
        j = i + 1
        while j < len(body) and body[j][1] > ind:
            j += 1
        children_lines = body[i + 1:j]
        head, rest = _header_split(code)
        node = None
        if head is not None:
            kw = head.split(" ", 1)[0]
            if kw in ("if", "elif", "while", "for", "match") or head == "else":
                cond = head[len(kw):].strip() if head != "else" else None
                kind = kw if head != "else" else "else"
                kids = gd_tree(children_lines, in_match=(kind == "match"))
                if rest:
                    kids = [{"kind": "stmt", "text": rest, "line": ln}] + kids
                node = {"kind": kind, "cond": cond, "line": ln, "children": kids}
            elif in_match:
                kids = gd_tree(children_lines)
                if rest:
                    kids = [{"kind": "stmt", "text": rest, "line": ln}] + kids
                node = {"kind": "arm", "cond": head, "line": ln, "children": kids}
            elif re.match(r"func\b|var\b|const\b", head) is None and not children_lines and rest == "":
                node = None
        if node is None:
            node = {"kind": "stmt", "text": code, "line": ln}
        nodes.append(node)
        i = j
    return nodes


# ---------------------------------------------------------------- C# parsing

def cs_strip_comments(text: str) -> str:
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i)
            seg = text[i:(n if j < 0 else j + 2)]
            out.append("\n" * seg.count("\n"))
            i = n if j < 0 else j + 2
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _match_close(text, i, open_c, close_c):
    depth, in_str = 0, False
    while i < len(text):
        c = text[i]
        if c == '"' and text[i - 1] != "\\":
            in_str = not in_str
        elif not in_str:
            if c == open_c:
                depth += 1
            elif c == close_c:
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return len(text) - 1


class CsParser:
    def __init__(self, text, base_line):
        self.t, self.base = text, base_line

    def line_at(self, i):
        return self.base + self.t.count("\n", 0, i)

    def ws(self, i):
        while i < len(self.t) and self.t[i] in " \t\r\n":
            i += 1
        return i

    def block(self, i, end):
        nodes = []
        while True:
            i = self.ws(i)
            if i >= end:
                return nodes, i
            node, i = self.stmt(i, end)
            if node is not None:
                if isinstance(node, list):
                    nodes.extend(node)
                else:
                    nodes.append(node)

    def body_of(self, i, end):
        """A brace block or a single statement following position i."""
        i = self.ws(i)
        if self.t[i] == "{":
            close = _match_close(self.t, i, "{", "}")
            kids, _ = self.block(i + 1, close)
            return kids, close + 1
        node, j = self.stmt(i, end)
        return ([node] if node is not None and not isinstance(node, list) else (node or [])), j

    def stmt(self, i, end):
        t = self.t
        m = re.match(r"(if|while|foreach|for|switch)\s*\(", t[i:end])
        if m:
            kw = m.group(1)
            p = i + m.end() - 1
            close = _match_close(t, p, "(", ")")
            cond = t[p + 1:close].strip()
            ln = self.line_at(i)
            if kw == "switch":
                b = self.ws(close + 1)
                bclose = _match_close(t, b, "{", "}")
                arms = self.switch_arms(b + 1, bclose)
                return {"kind": "match", "cond": cond, "line": ln, "children": arms}, bclose + 1
            kids, j = self.body_of(close + 1, end)
            node = {"kind": "if" if kw == "if" else "for", "cond": cond, "line": ln, "children": kids}
            if kw != "if":
                return node, j
            chain = [node]
            while True:
                k = self.ws(j)
                if t.startswith("else", k) and not (t[k + 4:k + 5].isalnum() or t[k + 4:k + 5] == "_"):
                    k2 = self.ws(k + 4)
                    if t.startswith("if", k2) and re.match(r"if\s*\(", t[k2:]):
                        p2 = t.index("(", k2)
                        c2 = _match_close(t, p2, "(", ")")
                        kids2, j = self.body_of(c2 + 1, end)
                        chain.append({"kind": "elif", "cond": t[p2 + 1:c2].strip(), "line": self.line_at(k2),
                                      "children": kids2})
                        continue
                    kids3, j = self.body_of(k2, end)
                    chain.append({"kind": "else", "cond": None, "line": self.line_at(k), "children": kids3})
                break
            return chain, j
        if t[i] == "{":
            close = _match_close(t, i, "{", "}")
            kids, _ = self.block(i + 1, close)
            return kids, close + 1
        # simple statement to ';' at depth 0
        j, depth, in_str = i, 0, False
        while j < end:
            c = t[j]
            if c == '"' and t[j - 1] != "\\":
                in_str = not in_str
            elif not in_str:
                if c in "({[":
                    depth += 1
                elif c in ")}]":
                    depth -= 1
                elif c == ";" and depth == 0:
                    break
            j += 1
        text = re.sub(r"\s+", " ", t[i:j]).strip()
        return ({"kind": "stmt", "text": text, "line": self.line_at(i)} if text else None), j + 1

    def switch_arms(self, i, end):
        t, arms = self.t, []
        labels = list(re.finditer(r"\b(case\s+([^:]+?)|default)\s*:", t[i:end]))
        for n, m in enumerate(labels):
            s = i + m.end()
            e = i + labels[n + 1].start() if n + 1 < len(labels) else end
            kids, _ = self.block(s, e)
            kids = [k for k in kids if not (k["kind"] == "stmt" and k["text"] == "break")]
            label = "_" if m.group(1) == "default" else m.group(2).strip()
            arms.append({"kind": "arm", "cond": label, "line": self.line_at(i + m.start()), "children": kids})
        # Merge fall-through labels (empty arms) into the next arm.
        merged, pending = [], []
        for a in arms:
            if not a["children"] and a["cond"] != "_":
                pending.append(a["cond"])
                continue
            if pending:
                a = dict(a, cond=", ".join(pending + [a["cond"]]))
                pending = []
            merged.append(a)
        return merged


def cs_methods(text: str):
    clean = cs_strip_comments(text)
    out = {}
    for m in re.finditer(r"(?:public|private|protected|internal)\s+(?:override\s+|static\s+|virtual\s+|async\s+)*"
                         r"[\w<>\[\],.? ]+?\s+(\w+)\s*\(([^)]*)\)\s*\{", clean):
        name = m.group(1)
        if name in ("if", "for", "while", "switch", "foreach", "catch", "using", "lock"):
            continue
        b = m.end() - 1
        close = _match_close(clean, b, "{", "}")
        line = clean.count("\n", 0, m.start()) + 1
        params = [p.strip().split()[-1].lstrip("@") for p in m.group(2).split(",") if p.strip()]
        parser = CsParser(clean, 1)
        kids, _ = parser.block(b + 1, close)
        out.setdefault(name, {"line": line, "end": clean.count("\n", 0, close) + 1, "params": params, "tree": kids,
                              "text": clean[b:close + 1]})
    return out, clean


def cs_key_consts(text: str):
    return {m.group(1): "KEY_" + m.group(2).upper() for m in re.finditer(r"const\s+Key\s+(\w+)\s*=\s*Key\.(\w+)\s*;", text)}


# ---------------------------------------------------------------- normalization

def normalize_cond(cond: str, aliases, lang: str, consts=None) -> str:
    c = cond
    if lang == "cs":
        c = c.replace("?.", ".").replace("@", "")
        for name, key in (consts or {}).items():
            c = re.sub(r"\b" + name + r"\b", key, c)
        c = re.sub(r"\bKey\.(\w+)", lambda m: "KEY_" + m.group(1).upper(), c)
        c = re.sub(r"\bMouseButton\.(\w+)", lambda m: "MOUSE_BUTTON_" + m.group(1).upper(), c)
        # "x is not T name" / "x is T name" pattern variables
        c = re.sub(r"\b(\w+)\s+is\s+not\s+(\w+)(?:\s+\w+)?", r"not (\1 is \2)", c)
        c = re.sub(r"\b(\w+)\s+is\s+(\w+)\s+\w+\b(?=\s*(?:&&|\|\||\)|$))", r"\1 is \2", c)
        c = c.replace("&&", " and ").replace("||", " or ")
        c = re.sub(r"!(?!=)", " not ", c)
        c = re.sub(r"\btrue\b", "true", c)
    for a in aliases:
        c = re.sub(r"(?<![\w.])" + re.escape(a) + r"\b", "ev", c)
    if lang == "cs":
        for cs, gd in CS_FIELD.items():
            c = re.sub(r"\bev\." + re.escape(cs).replace(r"\(\)", r"\(\)") + (r"" if cs.endswith(")") else r"\b"), "ev." + gd, c)
        c = re.sub(r"\bev\.IsActionPressed\(", "ev.is_action_pressed(", c)
        c = re.sub(r"\bInput\.IsActionPressed\(", "Input.is_action_pressed(", c)
        c = re.sub(r"\bInput\.IsKeyPressed\(", "Input.is_key_pressed(", c)
        c = re.sub(r"\bInput\.MouseMode\b", "Input.mouse_mode", c)
        c = re.sub(r"\bInput\.MouseModeEnum\.Captured\b", "Input.MOUSE_MODE_CAPTURED", c)
    # "x != KEY" / "x != MOUSE_BUTTON" are the negation of the equality atom the evaluator understands.
    c = re.sub(r"\b(ev\.(?:keycode|physical_keycode|button_index))\s*!=\s*((?:KEY|MOUSE_BUTTON)_\w+)", r"not (\1 == \2)", c)
    c = re.sub(r"\bev\.is_pressed\(\)", "ev.pressed", c)
    c = re.sub(r"\bev\.is_echo\(\)", "ev.echo", c)
    c = re.sub(r"\s+", " ", c).strip()
    return c


def aliases_for(params, body_texts, lang):
    al = set(p for p in params[:1])
    for t in body_texts:
        for m in re.finditer(r"\bvar\s+(\w+)\s*(?::\s*\w+)?\s*:?=\s*(\w+)\s+as\s+InputEvent\w*", t):
            if m.group(2) in al:
                al.add(m.group(1))
        if lang == "cs":
            for m in re.finditer(r"\b(\w+)\s+is\s+(?:not\s+)?InputEvent\w+\s+(\w+)", t):
                if m.group(1).lstrip("@") in al or m.group(1) in al:
                    al.add(m.group(2))
    return sorted(al, key=len, reverse=True)


# ---------------------------------------------------------------- leaves

def cond_ast(kind, cond, match_subject=None, prior_arms=()):
    if kind == "arm":
        if cond.strip() == "_":
            return bx.conj([bx.negate(a) for a in prior_arms]) if prior_arms else bx.TRUE
        pats = [p.strip() for p in cond.split(",")]
        return bx.simplify(("or", [("atom", f"{match_subject} == {p}") for p in pats]))
    return bx.parse(cond)


def flatten_loops(nodes):
    """Loop bodies are treated as executed statements (no branching on the loop condition)."""
    out = []
    for n in nodes:
        if n["kind"] in ("for", "while"):
            out += [{"kind": "stmt", "text": t.strip(), "line": n["line"]} for t in stmt_texts(n["children"])
                    if not t.strip().endswith(":")]
        elif n["kind"] == "stmt":
            out.append(n)
        else:
            out.append(dict(n, children=flatten_loops(n["children"])))
    return out


def walk(nodes, path, out, depth=0, match_subject=None):
    """Branch-local leaves (used for poll functions): {path, stmts, children, line, implicit}."""
    chain, arm_asts, guards = [], [], []
    for i, n in enumerate(nodes):
        k = n["kind"]
        if k == "stmt":
            continue
        if k == "if":
            chain = []
        if k == "match":
            walk(n["children"], path + guards, out, depth + 1, match_subject=n["cond"])
            continue
        if k == "arm":
            a = cond_ast("arm", n["cond"], match_subject, arm_asts)
            if n["cond"].strip() != "_":
                arm_asts.append(a)
            bpath = path + guards + [a]
        elif k == "else":
            bpath = path + guards + chain
        else:
            a = bx.parse(n["cond"])
            bpath = path + guards + chain + [a]
        simple = [c for c in n["children"] if c["kind"] == "stmt"]
        if simple:
            out.append({"path": bpath, "stmts": simple, "children": n["children"], "line": n["line"], "implicit": False})
        walk(n["children"], bpath, out, depth + 1)
        nxt = nodes[i + 1]["kind"] if i + 1 < len(nodes) else None
        if k in ("if", "elif"):
            chain = chain + [bx.negate(bx.parse(n["cond"]))]
            if nxt not in ("elif", "else"):
                if k == "if" and simple and simple[-1]["text"].startswith("return") and                         all(c["kind"] == "stmt" for c in n["children"]):
                    guards = guards + [bx.negate(bx.parse(n["cond"]))]
                chain = []
    return out


LOCAL_BOOL = re.compile(r"^(?:var\s+|bool\s+)?(\w+)\s*(?::\s*bool)?\s*:?=\s*(true|false)$")
LOCAL_ANY = re.compile(r"^(?:var\s+|[\w<>\[\].]+\s+)?(\w+)\s*(?::\s*[\w\[\]]+)?\s*:?=\s*(.+)$")
MAX_PATHS = 4000


def _resolve_locals(ast, loc):
    return bx.substitute(ast, lambda a: loc.get(a) if a in loc else (not loc[a[4:]] if a.startswith("not ") and a[4:] in loc else None))


def _update_locals(loc, text):
    m = LOCAL_BOOL.match(text)
    if m:
        loc = dict(loc)
        loc[m.group(1)] = m.group(2) == "true"
        return loc
    m = LOCAL_ANY.match(text)
    if m and m.group(1) in loc and "==" not in text:
        loc = dict(loc)
        del loc[m.group(1)]
    return loc


def exec_paths(nodes, i=0, conds=(), stmts=(), loc=None, budget=None):
    """Enumerate complete execution paths: [(conds tuple, stmts tuple, returned)]."""
    loc = {} if loc is None else loc
    budget = budget if budget is not None else [MAX_PATHS]
    while i < len(nodes):
        n = nodes[i]
        k = n["kind"]
        if k == "stmt":
            stmts = stmts + (n,)
            loc = _update_locals(loc, n["text"])
            if n["text"].startswith("return"):
                return [(conds, stmts, True)]
            i += 1
            continue
        if k == "match":
            results, prior, has_default = [], [], False
            for arm in n["children"]:
                a = cond_ast("arm", arm["cond"], n["cond"], prior)
                if arm["cond"].strip() == "_":
                    has_default = True
                else:
                    prior.append(a)
                a = _resolve_locals(a, loc)
                if a == bx.FALSE:
                    continue
                for c2, s2, ret in exec_paths(arm["children"], 0, conds + ((a, arm["line"]),), stmts, loc, budget):
                    loc2 = loc
                    for st in s2[len(stmts):]:
                        loc2 = _update_locals(loc2, st["text"])
                    results += [(c2, s2, True)] if ret else exec_paths(nodes, i + 1, c2, s2, loc2, budget)
            if not has_default:
                c = _resolve_locals(bx.conj([bx.negate(p) for p in prior]) if prior else bx.TRUE, loc)
                if c != bx.FALSE:
                    results += exec_paths(nodes, i + 1, conds + ((c, n["line"]),), stmts, loc, budget)
            return results
        if k == "if":
            j = i + 1
            while j < len(nodes) and nodes[j]["kind"] in ("elif", "else"):
                j += 1
            chain = nodes[i:j]
            results, negs = [], []
            for b in chain:
                if b["kind"] == "else":
                    c = bx.conj(negs) if negs else bx.TRUE
                else:
                    a = bx.parse(b["cond"])
                    c = bx.conj(negs + [a])
                    negs = negs + [bx.negate(a)]
                c = _resolve_locals(c, loc)
                if c == bx.FALSE:
                    continue
                budget[0] -= 1
                if budget[0] < 0:
                    raise RuntimeError("path budget exceeded")
                for c2, s2, ret in exec_paths(b["children"], 0, conds + ((c, b["line"]),), stmts, loc, budget):
                    loc2 = loc
                    for st in s2[len(stmts):]:
                        loc2 = _update_locals(loc2, st["text"])
                    results += [(c2, s2, True)] if ret else exec_paths(nodes, j, c2, s2, loc2, budget)
            if chain[-1]["kind"] != "else":
                c = _resolve_locals(bx.conj(negs), loc)
                if c != bx.FALSE:
                    results += exec_paths(nodes, j, conds + ((c, chain[-1]["line"]),), stmts, loc, budget)
            return results
        i += 1  # stray elif/else/arm cannot occur after normalization; skip defensively
    return [(conds, stmts, False)]


def stmt_texts(nodes):
    out = []
    for n in nodes:
        if n["kind"] == "stmt":
            out.append(n["text"])
        else:
            out.append((n["kind"] + " " + (n.get("cond") or "")).strip() + ":")
            out.extend("  " + t for t in stmt_texts(n["children"]))
    return out


def all_stmt_texts(nodes):
    return "\n".join(stmt_texts(nodes))


CALL_RE = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*\(")
METHOD_RE = re.compile(r"\b(\w+)\s*\.\s*([A-Za-z_]\w*)\s*\(")
DYN_RE = re.compile(r"\.\s*(?:call|Call|call_deferred|CallDeferred)\s*\(\s*\"(\w+)\"")
SET_RE = re.compile(r"\.\s*(?:set|Set)\s*\(\s*\"(\w+)\"")


def calls_in(text: str):
    """Free / same-script calls, method calls (obj.name), dynamic call("Name") and set("Prop")."""
    calls = []
    for m in CALL_RE.finditer(text):
        name = m.group(1)
        if name in BUILTINS or name.startswith(("KEY_", "MOUSE_", "Vector", "Color")):
            continue
        calls.append(name)
    for m in METHOD_RE.finditer(text):
        if m.group(2) not in BUILTINS and m.group(1) not in ("Input", "GD", "Mathf", "Math", "JSON", "str", "String", "ev"):
            calls.append(m.group(1) + "." + m.group(2))
    calls += ["dyn:" + d for d in DYN_RE.findall(text)]
    calls += ["set:" + s for s in SET_RE.findall(text)]
    seen, out = set(), []
    for c in calls:
        if c not in seen and not c.endswith((".set", ".Set", ".call", ".Call")) and c not in ("set", "call", "Call", "Set"):
            seen.add(c)
            out.append(c)
    return out


# ---------------------------------------------------------------- inputs and event evaluation

KEY_EQ = re.compile(r"^ev\.(?:keycode|physical_keycode) == (KEY_\w+)$|^(KEY_\w+) == ev\.(?:keycode|physical_keycode)$")
KEY_IN = re.compile(r"^ev\.(?:keycode|physical_keycode) in \[([^\]]*)\]$")
BTN_EQ = re.compile(r"^ev\.button_index == (MOUSE_BUTTON_\w+)$")
IS_TYPE = re.compile(r"^ev is (InputEvent\w*)$")
EV_ACTION = re.compile(r'^ev\.is_action(?:_pressed)?\("(\w+)"\)$')
POLL_ACTION = re.compile(r'^Input\.(?:is_action_pressed|is_action_just_pressed|get_action_strength)\("(\w+)"\)$')
POLL_KEY = re.compile(r"^Input\.(?:is_key_pressed|is_physical_key_pressed)\((KEY_\w+)\)$")
EVENT_FIELD = re.compile(r"^ev\.(pressed|echo|shift_pressed|ctrl_pressed|alt_pressed|meta_pressed)$")


def inputs_in(atom_list):
    found = []
    for a in atom_list:
        m = KEY_EQ.match(a)
        if m:
            found.append(("key", m.group(1) or m.group(2)))
        m = KEY_IN.match(a)
        if m:
            found += [("key", k.strip()) for k in m.group(1).split(",") if k.strip().startswith("KEY_")]
        m = BTN_EQ.match(a)
        if m:
            found.append(("mouse_button", m.group(1)))
        m = IS_TYPE.match(a)
        if m and m.group(1) == "InputEventMouseMotion":
            found.append(("mouse_motion", "motion"))
        m = EV_ACTION.match(a)
        if m:
            found.append(("action_event", m.group(1)))
        m = POLL_ACTION.match(a)
        if m:
            found.append(("action_poll", m.group(1)))
        m = POLL_KEY.match(a)
        if m:
            found.append(("key_poll", m.group(1)))
    out = []
    for f in found:
        if f not in out:
            out.append(f)
    return out


def event_resolver(inp):
    kind, code = inp

    def res(a):
        m = KEY_EQ.match(a)
        if m:
            return kind == "key" and code == (m.group(1) or m.group(2))
        m = KEY_IN.match(a)
        if m:
            return kind == "key" and code in [k.strip() for k in m.group(1).split(",")]
        m = BTN_EQ.match(a)
        if m:
            return kind == "mouse_button" and code == m.group(1)
        m = IS_TYPE.match(a)
        if m:
            t = m.group(1)
            if kind in ("key", "action_event"):
                # An action event's concrete type is decided by its bindings; ui_cancel is a key by default.
                return t in ("InputEventKey", "InputEventWithModifiers", "InputEvent")
            if kind == "mouse_button":
                return t in ("InputEventMouseButton", "InputEventMouse", "InputEventWithModifiers", "InputEvent")
            if kind == "mouse_motion":
                return t in ("InputEventMouseMotion", "InputEventMouse", "InputEventWithModifiers", "InputEvent")
            return None
        m = EV_ACTION.match(a)
        if m:
            return kind == "action_event" and code == m.group(1)
        m = POLL_ACTION.match(a)
        if m:
            return True if (kind == "action_poll" and code == m.group(1)) else None
        m = POLL_KEY.match(a)
        if m:
            return True if (kind == "key_poll" and code == m.group(1)) else None
        if kind == "mouse_motion" and EVENT_FIELD.match(a) and a in ("ev.pressed", "ev.echo"):
            return False
        return None
    return res


def classify_residual(res_ast, leaf_text):
    lits = bx.literals(res_ast)
    info = {"press": "press_and_release", "echo": "n/a", "modifiers": {}, "state": [], "complex": None}
    if lits is None:
        info["complex"] = bx.to_text(res_ast)
        lits = []
    ev_l, st_l = [], []
    for a, pol in lits:
        (ev_l if EVENT_FIELD.match(a) else st_l).append((a, pol))
    for a, pol in ev_l:
        f = EVENT_FIELD.match(a).group(1)
        if f == "pressed":
            info["press"] = "press" if pol else "release"
        elif f == "echo":
            info["echo"] = "only" if pol else "rejected"
        else:
            info["modifiers"][f.split("_")[0]] = "required" if pol else "forbidden"
    info["state"] = [{"atom": a, "polarity": pol} for a, pol in st_l]
    return info


# ---------------------------------------------------------------- per-script scanning

def normalize_tree(nodes, aliases, lang, consts):
    out = []
    for n in nodes:
        m = dict(n)
        if n.get("cond") is not None and n["kind"] != "arm":
            m["cond"] = normalize_cond(n["cond"], aliases, lang, consts)
        elif n["kind"] == "arm":
            m["cond"] = ", ".join(normalize_cond(p.strip(), aliases, lang, consts) for p in n["cond"].split(","))
        if n["kind"] == "stmt":
            m["text"] = normalize_cond(n["text"], aliases, lang, consts)
        if "children" in n:
            m["children"] = normalize_tree(n["children"], aliases, lang, consts)
        out.append(m)
    return out


def _fact(script, func_name, phase, line, inp, info, full, res, stmts_text, implicit, calls, prop):
    anchor_src = "\n".join([script, func_name, inp[0] + ":" + inp[1], bx.to_text(full), bx.to_text(res), stmts_text])
    return {
        "script": script, "function": func_name, "phase": phase, "line": line,
        "input": {"kind": inp[0], "code": inp[1]},
        "press": info["press"], "echo": info["echo"], "modifiers": info["modifiers"],
        "state_conditions": info["state"], "complex_condition": info["complex"],
        "path_condition": bx.to_text(full), "dispatch_condition": bx.to_text(res),
        "statements": [t for t in stmts_text.split("\n") if t], "implicit_noop": implicit,
        "calls": calls, "propagation": prop, "anchor_sha256": sha256_text(anchor_src),
    }


def _event_info(inp, res, executed_text):
    info = classify_residual(res, executed_text)
    if inp[0] == "action_event":
        info["press"] = "press"
        if info["echo"] == "n/a":
            info["echo"] = "rejected"  # InputEvent.is_action_pressed(allow_echo = false)
    elif inp[0] == "key" and info["echo"] == "n/a":
        info["echo"] = "accepted"
    if inp[0] in ("action_poll", "key_poll"):
        info["press"], info["echo"] = "held(poll)", "n/a"
    if inp[0] == "mouse_motion":
        info["press"] = "motion"
    for m in MODS:
        if m not in info["modifiers"]:
            used = re.search(r"\bev\." + m + r"_pressed\b", executed_text)
            info["modifiers"][m] = "alters" if used else ("ignored" if inp[0] in ("key", "mouse_button", "action_event") else "n/a")
    return info


def leaf_facts(script, lang, func_name, phase, tree, aliases, consts):
    tree = normalize_tree(flatten_loops(tree), aliases, lang, consts)
    facts = []
    if phase.startswith("poll:"):
        for lf in walk(tree, [], []):
            full = bx.conj(lf["path"])
            body_text = all_stmt_texts(lf["stmts"])
            for inp in inputs_in(bx.atoms(full)):
                if inp[0] not in ("action_poll", "key_poll"):
                    continue
                res = bx.substitute(full, event_resolver(inp))
                if res == bx.FALSE:
                    continue
                info = _event_info(inp, res, body_text)
                calls = calls_in(body_text)
                facts.append(_fact(script, func_name, phase, lf["line"], inp, info, full, res, body_text, False, calls, "n/a(poll)"))
        return facts
    for conds, stmts, _ret in exec_paths(tree):
        full = bx.conj([c for c, _ in conds])
        if full == bx.FALSE:
            continue
        executed = "\n".join(s["text"] for s in stmts)
        effective = [s for s in stmts if not s["text"].startswith("return") and not LOCAL_BOOL.match(s["text"])]
        line = max((ln for _, ln in conds), default=stmts[0]["line"] if stmts else 0)
        for inp in inputs_in(bx.atoms(full)):
            res = bx.substitute(full, event_resolver(inp))
            if res == bx.FALSE:
                continue
            # A residual that is not a conjunction of literals is split into its DNF terms, one fact each.
            terms = [res] if bx.literals(res) is not None else \
                [bx.from_literals(t) for t in (bx.dnf(res) or [])] or [res]
            for term in terms:
                info = _event_info(inp, term, executed)
                prop = "consumed" if CONSUME_RE.search(executed) else "not_consumed"
                calls = calls_in(executed + "\n" + bx.to_text(full))
                facts.append(_fact(script, func_name, phase, line, inp, info, full, term, executed, not effective, calls, prop))
    return facts


def gd_early_guards(func):
    """Top-level 'if C: ... return' blocks of a GDScript function, in order."""
    tree = gd_tree(func["body"])
    out = []
    for n in tree:
        if n["kind"] == "if" and n["children"] and n["children"][-1]["kind"] == "stmt" and \
                n["children"][-1]["text"].startswith("return"):
            out.append({"line": n["line"], "condition": n["cond"], "returns": n["children"][-1]["text"]})
    return out, tree


def cs_early_guards(m):
    out = []
    for n in m["tree"]:
        if n["kind"] == "if" and n["children"] and n["children"][-1]["kind"] == "stmt" and \
                n["children"][-1]["text"].startswith("return"):
            out.append({"line": n["line"], "condition": n["cond"], "returns": n["children"][-1]["text"]})
    return out


class Project:
    def __init__(self, root, scripts):
        self.root = root
        self.scripts = scripts
        self.text, self.gd, self.cs = {}, {}, {}
        for s in scripts:
            t = closure.read(root, s)
            self.text[s] = t
            if s.endswith(".gd"):
                self.gd[s] = gd_functions(t)
            else:
                self.cs[s] = cs_methods(t)[0]

    def find_function(self, name, prefer=None):
        hits = []
        for s in self.scripts:
            if s.endswith(".gd") and name in self.gd[s]:
                hits.append(s)
            elif s.endswith(".cs") and name in self.cs[s]:
                hits.append(s)
        if prefer in hits:
            return [prefer]
        return hits

    def guards_of(self, script, name):
        if script.endswith(".gd"):
            f = self.gd[script].get(name)
            if not f:
                return [], []
            g, tree = gd_early_guards(f)
            return g, calls_in(all_stmt_texts([n for n in tree if n["kind"] == "stmt"]))
        m = self.cs[script].get(name)
        if not m:
            return [], []
        return cs_early_guards(m), calls_in(all_stmt_texts([n for n in m["tree"] if n["kind"] == "stmt"]))

    def effect_gates(self, script, calls, depth=0, seen=None):
        """Early-return guards of the functions a leaf reaches (same script first, then unique dyn targets)."""
        seen = set() if seen is None else seen
        out = []
        for c in calls:
            if c.startswith("set:"):
                continue
            name = c[4:] if c.startswith("dyn:") else c.split(".")[-1]
            local = "." not in c and not c.startswith("dyn:")
            targets = [script] if local and self.find_function(name, script) == [script] else \
                (self.find_function(name) if c.startswith("dyn:") else [])
            if len(targets) != 1:
                if c.startswith("dyn:"):
                    out.append({"call": c, "resolved": None, "candidates": targets})
                continue
            key = (targets[0], name)
            if key in seen:
                continue
            seen.add(key)
            guards, inner = self.guards_of(targets[0], name)
            out.append({"call": c, "resolved": f"{targets[0]}::{name}", "guards": guards})
            if depth < 2:
                out += self.effect_gates(targets[0], [x for x in inner if "." not in x and not x.startswith(("dyn:", "set:"))],
                                         depth + 1, seen)
        return out


def scan_gd(proj, script):
    text = proj.text[script]
    funcs = proj.gd[script]
    code = "\n".join(strip_comment_gd(l) for l in text.split("\n"))
    facts, routes = [], []
    connected = {}
    for m in re.finditer(r"(\w+)\.gui_input\.connect\((\w+)", code):
        connected[m.group(2)] = m.group(1)
    for name, f in funcs.items():
        body_texts = [c for _, _, c in f["body"]]
        joined = "\n".join(body_texts)
        if name in GD_ENTRY:
            phase = GD_ENTRY[name]
        elif name in connected:
            phase = "gui_input(signal)"
        elif POLL_RE.search(joined):
            phase = "poll:" + name
        else:
            continue
        tree = gd_tree(f["body"])
        aliases = aliases_for(f["params"], body_texts, "gd")
        handled_var = bool(re.search(r"\bvar handled\s*:?=\s*true", joined)) and \
            bool(re.search(r"\bif handled\s*:\s*$", joined, re.M) or "if handled:" in joined)
        lf = leaf_facts(script, "gd", name, phase, tree, aliases, {})
        for x in lf:
            x["effect_gates"] = proj.effect_gates(script, x["calls"])
            x["entry_guards"] = gd_early_guards(f)[0]
            if name in connected:
                x["gui_source"] = connected[name]
        facts += lf
    for m in re.finditer(r"(\w+)\.(" + "|".join(GUI_SIGNALS) + r")\.connect\((.+)\)\s*$", code, re.M):
        src, sig, arg = m.group(1), m.group(2), m.group(3).strip()
        cb = re.match(r"(\w+)", arg)
        lam = arg.startswith("func")
        cb_name = None if lam else (cb.group(1) if cb else None)
        body = ""
        if cb_name and cb_name in funcs:
            body = "\n".join(c for _, _, c in funcs[cb_name]["body"])
        elif lam:
            body = re.sub(r"^func\s*\([^)]*\)\s*(?:->\s*\w+)?\s*:", "", arg)
        calls = calls_in(body)
        line = code[:m.start()].count("\n") + 1
        routes.append({"script": script, "line": line, "source": src, "signal": sig,
                       "callback": cb_name or "<lambda>", "bound_args": re.findall(r"\.bind\(([^)]*)\)", arg),
                       "calls": calls, "effect_gates": proj.effect_gates(script, calls),
                       "anchor_sha256": sha256_text("\n".join([script, src, sig, arg, body]))})
    return facts, routes


def scan_cs(proj, script):
    text = proj.text[script]
    methods, clean = cs_methods(text)
    consts = cs_key_consts(clean)
    facts, routes = [], []
    for name, m in methods.items():
        if name in CS_ENTRY:
            phase = CS_ENTRY[name]
        elif POLL_RE.search(m["text"]):
            phase = "poll:" + name
        else:
            continue
        body_texts = stmt_texts(m["tree"]) + [m["text"]]
        aliases = aliases_for(m["params"], body_texts, "cs")
        lf = leaf_facts(script, "cs", name, phase, m["tree"], aliases, consts)
        for x in lf:
            x["effect_gates"] = proj.effect_gates(script, x["calls"])
            x["entry_guards"] = cs_early_guards(m)
        facts += lf
    for mm in re.finditer(r"(\w+)\.(Pressed|Toggled|ItemSelected|IdPressed|ValueChanged|TextSubmitted)\s*\+=\s*(\w+)", clean):
        calls = [mm.group(3)]
        routes.append({"script": script, "line": clean[:mm.start()].count("\n") + 1, "source": mm.group(1),
                       "signal": mm.group(2), "callback": mm.group(3), "bound_args": [], "calls": calls,
                       "effect_gates": proj.effect_gates(script, calls),
                       "anchor_sha256": sha256_text("\n".join([script, mm.group(0)]))})
    return facts, routes


def scan_tscn_connections(root, scene_files):
    routes = []
    for rel in scene_files:
        t = closure.read(root, rel)
        for m in re.finditer(r'^\[connection signal="(\w+)" from="([^"]*)" to="([^"]*)" method="(\w+)"', t, re.M):
            routes.append({"script": rel, "line": t[:m.start()].count("\n") + 1, "source": m.group(2), "signal": m.group(1),
                           "callback": m.group(4), "target": m.group(3), "bound_args": [], "calls": [m.group(4)],
                           "effect_gates": [], "anchor_sha256": sha256_text(m.group(0))})
    return routes


def input_map(root):
    """[input] actions from project.godot: action -> [{keycode, physical_keycode, modifiers}]."""
    t = closure.read(root, "project.godot")
    sec = re.search(r"^\[input\]\s*$(.*?)(?=^\[|\Z)", t, re.M | re.S)
    out = {}
    if not sec:
        return out
    for m in re.finditer(r'^(\w+)=\{(.*?)^\}', sec.group(1), re.M | re.S):
        evs = []
        for e in re.finditer(r"Object\(InputEventKey,(.*?)\)", m.group(2)):
            props = dict(re.findall(r'"(\w+)":([^,]+)', e.group(1)))
            evs.append({k: props.get(k) for k in ("keycode", "physical_keycode", "shift_pressed", "ctrl_pressed",
                                                  "alt_pressed", "meta_pressed")})
        out[m.group(1)] = evs
    return out


def extract(root):
    cl = closure.compute(root)
    scripts = sorted({k for sc in cl["closure"].values() for k in sc if k.endswith((".gd", ".cs"))})
    scenes = sorted({k for sc in cl["closure"].values() for k in sc if k.endswith(".tscn")})
    proj = Project(root, scripts)
    facts, routes = [], []
    for s in scripts:
        f, r = (scan_gd if s.endswith(".gd") else scan_cs)(proj, s)
        facts += f
        routes += r
    routes += scan_tscn_connections(root, scenes)
    for i, f in enumerate(facts):
        f["fact_id"] = "F%03d" % (i + 1)
    for i, r in enumerate(routes):
        r["route_id"] = "G%03d" % (i + 1)
    sources = {}
    for s in sorted(set(scripts) | set(scenes) | {"project.godot"}):
        with open(os.path.join(root, s), "rb") as fh:
            data = fh.read().replace(b"\r\n", b"\n")
        sources[s] = {"sha256": hashlib.sha256(data).hexdigest(), "git_blob_sha1": git_blob_sha1(data), "bytes": len(data)}
    return {
        "schema": SCHEMA, "version": VERSION,
        "phase_order": PHASE_ORDER,
        "closure": cl["closure"], "navigates": cl["navigates"],
        "scripts_scanned": scripts, "sources": sources,
        "input_map": input_map(root),
        "facts": facts, "gui_routes": routes,
        "summary": {
            "scripts": len(scripts),
            "facts": len(facts),
            "gui_routes": len(routes),
            "complex_conditions": sum(1 for f in facts if f["complex_condition"]),
            "unresolved_dynamic_calls": sorted({g["call"] for f in facts for g in f["effect_gates"] if g.get("resolved") is None}),
        },
    }


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    doc = extract(argv[1])
    with open(argv[2], "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True, ensure_ascii=False)
        fh.write("\n")
    for f in doc["facts"]:
        mods = ",".join(f"{k}:{v}" for k, v in sorted(f["modifiers"].items()) if v not in ("ignored", "n/a"))
        st = " & ".join(("" if s["polarity"] else "!") + s["atom"] for s in f["state_conditions"])
        print(f"{f['fact_id']} {f['script']}:{f['line']} {f['phase']:<20} {f['input']['kind']}:{f['input']['code']:<18} "
              f"{f['press']:<17} echo={f['echo']:<8} {f['propagation']:<20} mods[{mods}] state[{st}]"
              f"{' COMPLEX[' + f['complex_condition'] + ']' if f['complex_condition'] else ''}{' NOOP' if f['implicit_noop'] else ''}")
    for r in doc["gui_routes"]:
        print(f"{r['route_id']} {r['script']}:{r['line']} {r['source']}.{r['signal']} -> {r['callback']} calls={r['calls'][:4]}")
    print("SUMMARY " + json.dumps(doc["summary"], sort_keys=True))


if __name__ == "__main__":
    main(sys.argv)
