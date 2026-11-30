"""HUD registry S0: independent source comparison for the handler extractor.

This check deliberately does not reuse extract.py's parser. It sweeps every .gd/.cs file in the
project line by line for input-relevant tokens, attributes each hit to its enclosing function with a
separate, simpler method (nearest preceding declaration), and then requires that every hit inside a
scene-closure script is explained by the extractor's output:

  MISSING_FUNCTION  an input entry point / poll function with no extracted fact
  MISSING_LITERAL   a key / mouse-button / action literal inside an entry function with no fact for it
  MISSING_ROUTE     a GUI signal connection line with no extracted route
  UNREACHED_HELPER  a non-entry function holding key literals that no fact's calls reach (warning)
  UNBOUND_ACTION    a polled / matched action that is neither in project.godot [input] nor built in
                    (warning: the fact exists; the registry must mark the control unbound)

Hits in scripts outside the scene closures are listed (OUT_OF_CLOSURE) but not required: the runtime
census (godot/hud_runtime_census.gd) independently shows which scripts are live in each scene.

Usage: python crosscheck.py <repo_root> <facts.json> [--json out.json]
Exit status: 0 when no MISSING_* finding exists, 1 otherwise.
"""
from __future__ import annotations

import json
import os
import re
import sys

TOKEN = re.compile(
    r"func _(?:input|unhandled_input|unhandled_key_input|shortcut_input|gui_input)\(|gui_input\.connect|\bInput\.|"
    r"is_action|\bKEY_[A-Z0-9_]+|MOUSE_BUTTON_[A-Z_]+|InputEvent|"
    r"\.(?:pressed|toggled|item_selected|id_pressed|value_changed|text_submitted|text_changed|button_down|button_up)\.connect|"
    r"set_input_as_handled|accept_event|override void _(?:Input|UnhandledInput|UnhandledKeyInput|ShortcutInput|GuiInput)\(|"
    r"\bKey\.[A-Z]\w*|MouseButton\.\w+|SetInputAsHandled|AcceptEvent|"
    r"\.(?:Pressed|Toggled|ItemSelected|IdPressed|ValueChanged|TextSubmitted)\s*\+=|"
    r"set_process_(?:unhandled_)?(?:key_)?input|SetProcess(?:Unhandled)?(?:Key)?Input|\"ui_\w+\"")
ENTRY_GD = re.compile(r"^func (_input|_unhandled_input|_unhandled_key_input|_shortcut_input|_gui_input)\(")
ENTRY_CS = re.compile(r"override void (_Input|_UnhandledInput|_UnhandledKeyInput|_ShortcutInput|_GuiInput)\(")
POLL = re.compile(r"\bInput\.(?:is_action_pressed|is_action_just_pressed|is_action_just_released|is_key_pressed|"
                  r"get_vector|get_axis|get_action_strength|IsActionPressed|IsActionJustPressed|IsKeyPressed|GetVector|GetAxis)\(")
GD_FUNC = re.compile(r"^(?:static\s+)?func\s+(\w+)\s*\(")
CS_FUNC = re.compile(r"^\s*(?:public|private|protected|internal)\s+[^=;()]*?\b(\w+)\s*\([^;]*$")
LIT = re.compile(r"\b(KEY_[A-Z0-9_]+|MOUSE_BUTTON_[A-Z_]+)\b|(?<![\w.])Key\.([A-Z]\w*)|(?<![\w.])MouseButton\.(\w+)")
ACTION_LIT = re.compile(r'(?:is_action(?:_pressed|_just_pressed|_just_released)?|IsActionPressed|IsActionJustPressed|get_action_strength)\("(\w+)"\)')
NON_INPUT_LITERALS = {"KEY_NONE"}
BUILTIN_ACTIONS = {"ui_accept", "ui_select", "ui_cancel", "ui_focus_next", "ui_focus_prev", "ui_left", "ui_right", "ui_up",
                   "ui_down", "ui_page_up", "ui_page_down", "ui_home", "ui_end", "ui_cut", "ui_copy", "ui_paste", "ui_undo",
                   "ui_redo", "ui_text_completion_query", "ui_text_newline", "ui_menu", "ui_text_delete"}


def all_scripts(root):
    out = []
    for dp, dns, fns in os.walk(root):
        rel = os.path.relpath(dp, root).replace("\\", "/")
        rel = "" if rel == "." else rel
        if os.path.exists(os.path.join(dp, ".gdignore")) or rel.split("/")[0] in (".godot", ".git") or \
                re.search(r"(^|/)(bin|obj)(/|$)", rel):
            dns[:] = []
            continue
        out += [(rel + "/" + f).lstrip("/") for f in fns if f.endswith((".gd", ".cs"))]
    return sorted(out)


def enclosing(lines, idx, is_gd):
    for j in range(idx, -1, -1):
        m = (GD_FUNC.match(lines[j]) if is_gd else CS_FUNC.match(lines[j]))
        if m and not re.match(r"\s*(?:if|for|while|switch|foreach|return|new)\b", lines[j]):
            return m.group(1), j
    return None, None


def code_of(line, is_gd):
    s = line.split("#", 1)[0] if is_gd and '"' not in line.split("#", 1)[0][-1:] else line
    if not is_gd:
        s = s.split("//", 1)[0]
    return s


def norm_lit(m):
    if m.group(1):
        return m.group(1)
    if m.group(2):
        return "KEY_" + m.group(2).upper()
    return "MOUSE_BUTTON_" + m.group(3).upper()


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    root, facts_path = argv[1], argv[2]
    doc = json.load(open(facts_path, encoding="utf-8"))
    closure_scripts = set(doc["scripts_scanned"])
    facts, routes = doc["facts"], doc["gui_routes"]
    input_map = set(doc.get("input_map", {}))
    by_fn = {}
    for f in facts:
        by_fn.setdefault((f["script"], f["function"]), set()).add(f["input"]["code"])
    called = {}
    for f in facts:
        for c in f["calls"]:
            called.setdefault(f["script"], set()).add(c.split(".")[-1].replace("dyn:", ""))
    route_lines = {(r["script"], r["line"]) for r in routes}
    findings, out_of_closure, hits_total, refs = [], {}, 0, {}
    for rel in all_scripts(root):
        is_gd = rel.endswith(".gd")
        lines = open(os.path.join(root, rel), encoding="utf-8", errors="replace").read().replace("\r\n", "\n").split("\n")
        consts = dict(re.findall(r"const\s+Key\s+(\w+)\s*=\s*Key\.(\w+)", "\n".join(lines)))
        poll_fns = set()
        for i, l in enumerate(lines):
            if POLL.search(code_of(l, is_gd)):
                fn, _ = enclosing(lines, i, is_gd)
                if fn:
                    poll_fns.add(fn)
        connected = set(re.findall(r"\.gui_input\.connect\((\w+)", "\n".join(lines)))
        for i, l in enumerate(lines):
            c = code_of(l, is_gd)
            if not TOKEN.search(c):
                continue
            hits_total += 1
            fn, _ = enclosing(lines, i, is_gd)
            if rel not in closure_scripts:
                if (ENTRY_GD.match(c) if is_gd else ENTRY_CS.search(c)):
                    out_of_closure.setdefault(rel, []).append(i + 1)
                continue
            entry = fn is not None and (
                (is_gd and re.match(r"_(input|unhandled_input|unhandled_key_input|shortcut_input|gui_input)$", fn)) or
                (not is_gd and fn in ("_Input", "_UnhandledInput", "_UnhandledKeyInput", "_ShortcutInput", "_GuiInput")) or
                fn in poll_fns or fn in connected)
            if re.search(r"\.(?:pressed|toggled|item_selected|id_pressed|value_changed|text_submitted|text_changed|"
                         r"button_down|button_up)\.connect|\.(?:Pressed|Toggled|ItemSelected|IdPressed|ValueChanged|"
                         r"TextSubmitted)\s*\+=", c):
                if (rel, i + 1) not in route_lines:
                    findings.append({"kind": "MISSING_ROUTE", "script": rel, "line": i + 1, "text": c.strip()})
                continue
            if entry:
                if (rel, fn) not in by_fn:
                    findings.append({"kind": "MISSING_FUNCTION", "script": rel, "line": i + 1, "function": fn})
                    continue
                for m in LIT.finditer(c):
                    lit = norm_lit(m)
                    if lit in NON_INPUT_LITERALS:
                        continue
                    if lit not in by_fn[(rel, fn)]:
                        findings.append({"kind": "MISSING_LITERAL", "script": rel, "line": i + 1, "function": fn, "literal": lit})
                for name in re.findall(r"\b(\w+)\b", c):
                    if name in consts and "KEY_" + consts[name].upper() not in by_fn[(rel, fn)]:
                        findings.append({"kind": "MISSING_LITERAL", "script": rel, "line": i + 1, "function": fn,
                                         "literal": "KEY_" + consts[name].upper()})
                for act in ACTION_LIT.findall(c):
                    if act not in by_fn[(rel, fn)]:
                        findings.append({"kind": "MISSING_LITERAL", "script": rel, "line": i + 1, "function": fn, "literal": act})
                    if act not in input_map and act not in BUILTIN_ACTIONS:
                        # Not blocking for the extractor (the fact exists); the registry must mark the control unbound.
                        findings.append({"kind": "UNBOUND_ACTION", "script": rel, "line": i + 1, "action": act})
                continue
            lits = [norm_lit(m) for m in LIT.finditer(c) if norm_lit(m) not in NON_INPUT_LITERALS]
            is_const = re.match(r"(?:(?:private|public|internal|protected)\s+)?const\b", c.strip())
            if is_const:
                # Key constants: each must be dispatched by some fact of this script (C# switch labels).
                for lit in lits:
                    if not any(lit in codes for (s_, _f), codes in by_fn.items() if s_ == rel):
                        findings.append({"kind": "MISSING_LITERAL", "script": rel, "line": i + 1, "function": "<const>",
                                         "literal": lit})
            elif lits and fn and fn not in called.get(rel, set()):
                findings.append({"kind": "UNREACHED_HELPER", "script": rel, "line": i + 1, "function": fn, "literals": lits})
            refs.setdefault(rel, []).append({"line": i + 1, "function": fn, "text": c.strip()[:120]})
    blocking = [f for f in findings if f["kind"].startswith("MISSING")]
    report = {"schema": "xPRIMEray.HudCrosscheck", "version": "1.0", "token_hits": hits_total,
              "closure_scripts": len(closure_scripts), "findings": findings, "blocking": len(blocking),
              "out_of_closure_entry_points": out_of_closure, "non_handler_references": refs}
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=1, sort_keys=True)
            fh.write("\n")
    for f in findings:
        print(f"{f['kind']:<17} {f['script']}:{f['line']} {json.dumps({k: v for k, v in f.items() if k not in ('kind', 'script', 'line')})}")
    print(f"OUT_OF_CLOSURE entry-point files: {len(out_of_closure)} ({sum(len(v) for v in out_of_closure.values())} entry points)")
    print(f"NON_HANDLER_REFERENCES in closure scripts: {sum(len(v) for v in refs.values())}")
    print(f"CROSSCHECK token_hits={hits_total} findings={len(findings)} blocking={len(blocking)} -> "
          f"{'PASS' if not blocking else 'FAIL'}")
    return 0 if not blocking else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
