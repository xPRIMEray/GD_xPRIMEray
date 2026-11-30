"""HUD registry S0: tiny boolean-expression engine for handler conditions.

Conditions are first normalized to a GDScript-like surface syntax (``and`` / ``or`` / ``not``),
then parsed into an AST whose leaves are opaque atom strings. ``evaluate`` substitutes known
atom values (event facts such as the keycode under test) and folds constants; ``literals``
turns a residual conjunction into (atom, polarity) pairs when that is possible.

Only the subset of syntax that occurs in handler conditions is supported; anything else
stays an opaque atom, which is the conservative outcome (it is reported, never guessed).
"""
from __future__ import annotations

import re

TRUE, FALSE = ("const", True), ("const", False)


def _split_top(text: str, word: str):
    """Split on a keyword at paren/bracket depth 0."""
    parts, depth, i, start = [], 0, 0, 0
    n = len(text)
    pat = re.compile(r"\b" + word + r"\b")
    while i < n:
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == '"':
            j = text.find('"', i + 1)
            i = j if j > 0 else n
        elif depth == 0:
            m = pat.match(text, i)
            if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
                parts.append(text[start:i])
                i = m.end()
                start = i
                continue
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts]


def _strip_parens(text: str) -> str:
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        for i, c in enumerate(text):
            depth += c == "("
            depth -= c == ")"
            if depth == 0 and i < len(text) - 1:
                return text
        text = text[1:-1].strip()
    return text


def parse(text: str):
    text = _strip_parens(text)
    parts = _split_top(text, "or")
    if len(parts) > 1:
        return ("or", [parse(p) for p in parts])
    parts = _split_top(text, "and")
    if len(parts) > 1:
        return ("and", [parse(p) for p in parts])
    if re.match(r"not\b", text):
        return ("not", parse(text[3:]))
    if text in ("true", "True"):
        return TRUE
    if text in ("false", "False"):
        return FALSE
    return ("atom", re.sub(r"\s+", " ", text))


def to_text(node) -> str:
    kind = node[0]
    if kind == "const":
        return "true" if node[1] else "false"
    if kind == "atom":
        return node[1]
    if kind == "not":
        inner = to_text(node[1])
        return "not " + (inner if node[1][0] == "atom" and " " not in inner else "(" + inner + ")")
    joiner = " and " if kind == "and" else " or "
    return joiner.join(to_text(c) if c[0] in ("atom", "not", "const") else "(" + to_text(c) + ")" for c in node[1])


def negate(node):
    return simplify(("not", node))


def conj(nodes):
    return simplify(("and", list(nodes)))


def simplify(node):
    kind = node[0]
    if kind in ("const", "atom"):
        return node
    if kind == "not":
        inner = simplify(node[1])
        if inner[0] == "const":
            return ("const", not inner[1])
        if inner[0] == "not":
            return inner[1]
        if inner[0] == "or":  # De Morgan: keeps guard negations splittable into literals
            return simplify(("and", [("not", c) for c in inner[1]]))
        return ("not", inner)
    kids = []
    for c in node[1]:
        c = simplify(c)
        if c[0] == kind:
            kids.extend(c[1])
        else:
            kids.append(c)
    absorbing = kind == "or"  # True absorbs in 'or', False absorbs in 'and'
    out = []
    for c in kids:
        if c[0] == "const":
            if c[1] == absorbing:
                return ("const", absorbing)
            continue
        if c not in out:
            out.append(c)
    if not out:
        return ("const", not absorbing)
    if len(out) == 1:
        return out[0]
    return (kind, out)


def substitute(node, resolver):
    """resolver(atom_text) -> True/False/None; returns a simplified node."""
    kind = node[0]
    if kind == "const":
        return node
    if kind == "atom":
        v = resolver(node[1])
        return node if v is None else ("const", bool(v))
    if kind == "not":
        return simplify(("not", substitute(node[1], resolver)))
    return simplify((kind, [substitute(c, resolver) for c in node[1]]))


def literals(node):
    """(atom, polarity) list if node is a conjunction of literals, else None."""
    node = simplify(node)
    if node[0] == "const":
        return [] if node[1] else None
    items = node[1] if node[0] == "and" else [node]
    out = []
    for c in items:
        if c[0] == "atom":
            out.append((c[1], True))
        elif c[0] == "not" and c[1][0] == "atom":
            out.append((c[1][1], False))
        else:
            return None
    return out


def dnf(node, limit=32):
    """Disjunctive normal form as a list of literal lists [(atom, polarity)], or None past `limit` terms."""
    node = simplify(node)
    kind = node[0]
    if kind == "const":
        return [[]] if node[1] else []
    if kind == "atom":
        return [[(node[1], True)]]
    if kind == "not":
        inner = node[1]
        if inner[0] == "atom":
            return [[(inner[1], False)]]
        if inner[0] == "and":  # not (a and b) == not a or not b
            return dnf(("or", [("not", c) for c in inner[1]]), limit)
        return dnf(simplify(node), limit) if simplify(node) != node else None
    if kind == "or":
        out = []
        for c in node[1]:
            d = dnf(c, limit)
            if d is None:
                return None
            out += d
            if len(out) > limit:
                return None
        return out
    terms = [[]]
    for c in node[1]:
        d = dnf(c, limit)
        if d is None:
            return None
        terms = [t + x for t in terms for x in d]
        if len(terms) > limit:
            return None
    out = []
    for t in terms:
        pos = {a for a, p in t if p}
        neg = {a for a, p in t if not p}
        if pos & neg:
            continue  # contradictory term
        dedup = []
        for lit in t:
            if lit not in dedup:
                dedup.append(lit)
        if dedup not in out:
            out.append(dedup)
    return out


def from_literals(lits):
    return conj([("atom", a) if p else ("not", ("atom", a)) for a, p in lits]) if lits else TRUE


def atoms(node, acc=None):
    acc = [] if acc is None else acc
    if node[0] == "atom":
        if node[1] not in acc:
            acc.append(node[1])
    elif node[0] == "not":
        atoms(node[1], acc)
    elif node[0] in ("and", "or"):
        for c in node[1]:
            atoms(c, acc)
    return acc


def evaluate_with_table(node, table):
    """table: atom -> bool. Returns True / False / None (undetermined)."""
    r = substitute(node, lambda a: table.get(a))
    return r[1] if r[0] == "const" else None
