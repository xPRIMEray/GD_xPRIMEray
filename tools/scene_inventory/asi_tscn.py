"""Read-only parser for the R1 text-scene profile asi-tscn-profile-r0.1.

RESOURCE_AND_INSTANCING_CONTRACT.md section 3.1. Every construct outside the profile is refused with
UNSUPPORTED_CONSTRUCT; nothing is skipped on a best-effort basis. The parser produces untyped value
ASTs; typing against the classification table happens in asi_classes / asi_units.

Raw value AST:
  ("num", text)              unsigned or signed decimal token, as written
  ("ident", text)            bare identifier other than true/false/null (e.g. inf, nan)
  ("bool", True|False)
  ("null",)
  ("str", text)              decoded string
  ("ctor", Name, [args])     Vector3(...), Color(...), Transform3D(...), NodePath(...),
                             SubResource(...), ExtResource(...)
"""
from asi_cj1 import Refusal

PARSER_PROFILE = "asi-tscn-profile-r0.1"
SUPPORTED_CTORS = {"Vector3", "Color", "Transform3D", "NodePath", "SubResource", "ExtResource"}
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", '"': '"', "\\": "\\", "'": "'"}
_IDENT_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_IDENT_CHARS = _IDENT_START | set("0123456789")
_KEY_CHARS = _IDENT_CHARS | {"/"}
_NUM_CHARS = set("0123456789+-.eE")
_NUM_START = set("0123456789+-.")


def U(detail):
    return Refusal("UNSUPPORTED_CONSTRUCT", detail, rule="V-12")


class _Lexer:
    def __init__(self, text):
        self.t = text
        self.i = 0
        self.line = 1

    def err(self, msg):
        return U(f"line {self.line}: {msg}")

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ""

    def adv(self, n=1):
        for _ in range(n):
            if self.t[self.i] == "\n":
                self.line += 1
            self.i += 1

    def spaces(self):
        while self.peek() in (" ", "\t") and self.peek() != "":
            self.adv()

    def expect(self, ch):
        if self.peek() != ch:
            raise self.err(f"expected {ch!r}, found {self.peek()!r}")
        self.adv()

    def ident(self):
        if self.peek() not in _IDENT_START or self.peek() == "":
            raise self.err(f"expected identifier, found {self.peek()!r}")
        s = self.i
        while self.peek() in _IDENT_CHARS and self.peek() != "":
            self.adv()
        return self.t[s:self.i]

    def string(self):
        self.expect('"')
        out = []
        while True:
            c = self.peek()
            if c == "":
                raise self.err("unterminated string")
            if c == '"':
                self.adv()
                return "".join(out)
            if c == "\\":
                self.adv()
                e = self.peek()
                if e in _ESCAPES:
                    out.append(_ESCAPES[e])
                    self.adv()
                elif e == "u":
                    self.adv()
                    hx = self.t[self.i:self.i + 4]
                    if len(hx) != 4 or any(ch not in "0123456789abcdefABCDEF" for ch in hx):
                        raise self.err("bad \\u escape")
                    out.append(chr(int(hx, 16)))
                    self.adv(4)
                else:
                    raise self.err(f"unsupported string escape \\{e}")
                continue
            out.append(c)
            self.adv()

    def value(self):
        c = self.peek()
        if c == '"':
            return ("str", self.string())
        if c in _NUM_START and c != "":
            s = self.i
            while self.peek() in _NUM_CHARS and self.peek() != "":
                self.adv()
            if self.peek() in _IDENT_START and self.peek() != "":  # e.g. -inf
                while self.peek() in _IDENT_CHARS and self.peek() != "":
                    self.adv()
                return ("ident", self.t[s:self.i])
            return ("num", self.t[s:self.i])
        if c in _IDENT_START and c != "":
            name = self.ident()
            if self.peek() == "(":
                if name not in SUPPORTED_CTORS:
                    raise self.err(f"value constructor {name}(...) is outside the R1 profile")
                self.adv()
                args = []
                self.spaces()
                if self.peek() != ")":
                    while True:
                        self.spaces()
                        args.append(self.value())
                        self.spaces()
                        if self.peek() == ",":
                            self.adv()
                            continue
                        break
                self.spaces()
                self.expect(")")
                return ("ctor", name, args)
            if name == "true":
                return ("bool", True)
            if name == "false":
                return ("bool", False)
            if name == "null":
                return ("null",)
            return ("ident", name)
        if c in ("[", "{", "&", "^"):
            raise self.err(f"value form starting with {c!r} (array, dictionary, StringName or NodePath literal) "
                           "is outside the R1 profile")
        raise self.err(f"unexpected character {c!r} in value")

    def end_of_line(self):
        self.spaces()
        if self.peek() == "":
            return
        if self.peek() != "\n":
            raise self.err(f"trailing characters after value: {self.peek()!r}")
        self.adv()


class Section:
    def __init__(self, kind, attrs, line, ordinal):
        self.kind = kind
        self.attrs = attrs          # name -> raw value AST
        self.props = []             # [(key, raw value AST, line)]
        self.line = line
        self.ordinal = ordinal      # index among sections of the same kind


def _parse_sections(text):
    lx = _Lexer(text)
    sections = []
    counts = {}
    cur = None
    while True:
        while lx.peek() == "\n":
            lx.adv()
        if lx.peek() == "":
            break
        if lx.peek() in (" ", "\t"):
            raise lx.err("leading whitespace")
        if lx.peek() == ";":
            raise lx.err("comment lines are outside the R1 profile")
        if lx.peek() == "[":
            line = lx.line
            lx.adv()
            kind = lx.ident()
            attrs = {}
            while True:
                lx.spaces()
                if lx.peek() == "]":
                    lx.adv()
                    break
                name = lx.ident()
                if lx.peek() != "=":
                    raise lx.err(f"attribute {name} without '='")
                lx.adv()
                if name in attrs:
                    raise lx.err(f"duplicate attribute {name}")
                if lx.peek() == "[":  # groups=[ "a", "b" ]
                    lx.adv()
                    items = []
                    lx.spaces()
                    if lx.peek() != "]":
                        while True:
                            lx.spaces()
                            if lx.peek() != '"':
                                raise lx.err("only string arrays are allowed in section headers")
                            items.append(lx.string())
                            lx.spaces()
                            if lx.peek() == ",":
                                lx.adv()
                                continue
                            break
                    lx.spaces()
                    lx.expect("]")
                    attrs[name] = ("list", items)
                else:
                    attrs[name] = lx.value()
            lx.end_of_line()
            counts[kind] = counts.get(kind, 0)
            cur = Section(kind, attrs, line, counts[kind])
            counts[kind] += 1
            sections.append(cur)
            continue
        # property line
        if cur is None:
            raise lx.err("property before the first section")
        line = lx.line
        s = lx.i
        while lx.peek() in _KEY_CHARS and lx.peek() != "":
            lx.adv()
        key = lx.t[s:lx.i]
        if not key or key[0] not in _IDENT_START:
            raise lx.err(f"bad property key {key!r}")
        lx.spaces()
        lx.expect("=")
        lx.spaces()
        val = lx.value()
        lx.end_of_line()
        if any(k == key for k, _, _ in cur.props):
            raise U(f"line {line}: property {key} stored twice in one section")
        cur.props.append((key, val, line))
    return sections


def _attr_str(sec, name, required=True):
    v = sec.attrs.get(name)
    if v is None:
        if required:
            raise U(f"line {sec.line}: [{sec.kind}] lacks {name}=")
        return None
    if v[0] != "str":
        raise U(f"line {sec.line}: [{sec.kind}] {name}= must be a string")
    return v[1]


def _only_attrs(sec, allowed):
    extra = sorted(set(sec.attrs) - set(allowed))
    if extra:
        raise U(f"line {sec.line}: [{sec.kind}] attribute(s) {extra} outside the R1 profile")


class ParsedScene:
    """Structural view of one .tscn file. No typing, no identity."""

    def __init__(self):
        self.header = {}
        self.ext = {}       # id -> {"type", "path", "uid", "line"}
        self.sub = []       # [{"type", "id", "props": [(k, raw, line)], "line"}] in file order
        self.nodes = []     # [{"name","type","parent","path","instance","groups","script","props",
                            #   "ordinal","line","override_of"}] in file order (all [node] sections)


def parse_tscn(data: bytes) -> ParsedScene:
    if b"\r" in data:
        raise Refusal("SOURCE_CRLF_UNSUPPORTED", "CR byte in source (R1 inputs must be LF-only checkouts)",
                      rule="V-11")
    if data.startswith(b"\xef\xbb\xbf"):
        raise U("UTF-8 BOM in scene source")
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as e:
        raise U(f"scene source is not UTF-8: {e}")
    sections = _parse_sections(text)
    ps = ParsedScene()
    if not sections or sections[0].kind != "gd_scene":
        raise U("file must start with [gd_scene ...]")
    seen_node = False
    for sec in sections:
        k = sec.kind
        if k == "gd_scene":
            if sec is not sections[0]:
                raise U(f"line {sec.line}: second [gd_scene]")
            _only_attrs(sec, {"load_steps", "format", "uid"})
            fmt = sec.attrs.get("format")
            if fmt != ("num", "3"):
                raise U(f"line {sec.line}: only format=3 is in the R1 profile")
            ls = sec.attrs.get("load_steps")
            if ls is not None and (ls[0] != "num" or not ls[1].isdigit()):
                raise U(f"line {sec.line}: load_steps must be an integer")
            if sec.props:
                raise U(f"line {sec.line}: properties under [gd_scene]")
            ps.header = {"load_steps": ls[1] if ls else None, "uid": _attr_str(sec, "uid", False)}
        elif k == "ext_resource":
            if seen_node:
                raise U(f"line {sec.line}: [ext_resource] after a [node]")
            _only_attrs(sec, {"type", "uid", "path", "id"})
            rid = _attr_str(sec, "id")
            if rid in ps.ext:
                raise U(f"line {sec.line}: duplicate ext_resource id {rid}")
            if sec.props:
                raise U(f"line {sec.line}: properties under [ext_resource]")
            ps.ext[rid] = {"type": _attr_str(sec, "type"), "path": _attr_str(sec, "path"),
                           "uid": _attr_str(sec, "uid", False), "line": sec.line}
        elif k == "sub_resource":
            if seen_node:
                raise U(f"line {sec.line}: [sub_resource] after a [node]")
            _only_attrs(sec, {"type", "id"})
            rid = _attr_str(sec, "id")
            if any(s["id"] == rid for s in ps.sub):
                raise U(f"line {sec.line}: duplicate sub_resource id {rid}")
            ps.sub.append({"type": _attr_str(sec, "type"), "id": rid, "props": sec.props, "line": sec.line})
        elif k == "node":
            seen_node = True
            _only_attrs(sec, {"name", "type", "parent", "instance", "groups"})
            node = {"name": _attr_str(sec, "name"), "type": _attr_str(sec, "type", False),
                    "parent": _attr_str(sec, "parent", False), "instance": None, "groups": [],
                    "script": None, "props": [], "ordinal": sec.ordinal, "line": sec.line, "override_of": None}
            if not node["name"] or "/" in node["name"] or node["name"] in (".", ".."):
                raise U(f"line {sec.line}: invalid node name {node['name']!r}")
            inst = sec.attrs.get("instance")
            if inst is not None:
                if inst[0] != "ctor" or inst[1] != "ExtResource" or len(inst[2]) != 1 or inst[2][0][0] != "str":
                    raise U(f"line {sec.line}: instance= must be ExtResource(\"id\")")
                node["instance"] = inst[2][0][1]
            g = sec.attrs.get("groups")
            if g is not None:
                if g[0] != "list":
                    raise U(f"line {sec.line}: groups= must be a string array")
                if len(set(g[1])) != len(g[1]):
                    raise U(f"line {sec.line}: duplicate group name")
                node["groups"] = list(g[1])
            for key, raw, line in sec.props:
                if key == "script":
                    node["script"] = (raw, line)
                elif key.startswith("metadata/"):
                    raise U(f"line {line}: {key}: node metadata (including metadata/xpr_*) is outside the R1 profile")
                else:
                    node["props"].append((key, raw, line))
            ps.nodes.append(node)
        else:
            raise U(f"line {sec.line}: section [{k}] is outside the R1 profile")
    _resolve_paths(ps)
    return ps


def _resolve_paths(ps):
    if not ps.nodes:
        raise U("scene has no [node] sections")
    by_path = {}
    instance_paths = set()
    for i, n in enumerate(ps.nodes):
        if i == 0:
            if n["parent"] is not None:
                raise U(f"line {n['line']}: first node must be the root (no parent=)")
            if n["instance"] is not None:
                raise U(f"line {n['line']}: inherited scene root (instanced root) is outside the R1 profile")
            if n["type"] is None:
                raise U(f"line {n['line']}: root node without type=")
            n["path"] = "."
            by_path["."] = n
            continue
        if n["parent"] is None:
            raise U(f"line {n['line']}: second root node {n['name']!r}")
        parent = n["parent"]
        path = n["name"] if parent == "." else parent + "/" + n["name"]
        n["path"] = path
        # Which instance (if any) does the parent path pass through?
        inst_owner = None
        for ip in instance_paths:
            if parent == ip or parent.startswith(ip + "/"):
                inst_owner = ip
        if inst_owner is not None:
            if n["type"] is not None or n["instance"] is not None:
                raise U(f"line {n['line']}: node {path!r} added under instance {inst_owner!r} "
                        "(structural edits of instances are outside the R1 profile)")
            rel = parent[len(inst_owner) + 1:] if parent != inst_owner else ""
            inner = n["name"] if rel == "" else rel + "/" + n["name"]
            n["override_of"] = (inst_owner, inner)
            if n["groups"] or n["script"] is not None:
                raise U(f"line {n['line']}: groups or script on an editable-child override section")
            continue
        if parent not in by_path:
            raise U(f"line {n['line']}: parent {parent!r} is not an earlier node of this file")
        if path in by_path:
            raise U(f"line {n['line']}: duplicate node path {path!r}")
        if n["instance"] is not None:
            if n["type"] is not None:
                raise U(f"line {n['line']}: node with both type= and instance=")
            if n["script"] is not None or n["groups"]:
                raise U(f"line {n['line']}: script or groups on an instance node")
            instance_paths.add(path)
        elif n["type"] is None:
            raise U(f"line {n['line']}: node {path!r} without type= outside any instance")
        by_path[path] = n
    # an override section may not target the instance node itself under another name
    for n in ps.nodes:
        if n["override_of"] and n["override_of"][1] == "":
            raise U(f"line {n['line']}: empty override target")
