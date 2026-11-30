"""HUD registry S0: help-text conformance against the generated registry (static, no Godot).

For each help surface in help_surfaces.json, the owning function's string literal is located in source
(CONF-ANCHOR), parsed into key claims (active / suspended / disabled) with the token vocabulary, and compared
with the registry status of every operator-facing control in each context the surface covers:

  CONF-TRUTH     every claimed-active key has an ACTIVE control; every claimed-suspended key has controls that
                 are all SUSPENDED (or DISABLED / ABSENT); every claimed-disabled key has no ACTIVE control
  CONF-COMPLETE  complete_reference surfaces list every ACTIVE and every SUSPENDED operator-facing scene key;
                 active_reference surfaces list every ACTIVE one (Pixel Life local keys and non-operator controls
                 are out of scope)
  CONF-REQUIRE   required phrases are present: pointer ("Scene shortcuts remain active"), the P policy note
                 (LIVE + next acquisition), and the seal note (existing sealed evidence unchanged)
  CONF-ROUTE     partial hints carry their route phrase

Presentation strings stay in their owning scripts; this tool only reads them. A proposed slice can be
evaluated without touching the tree: --patch applies a unified diff to temporary copies.

Usage: python conformance.py <repo_root> <registry.json> [--surfaces help_surfaces.json] [--patch p.patch ...]
                             [--only id,id] [--json out.json]
"""
from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def function_literals(text, func, is_gd=True):
    m = re.search(r"^func " + re.escape(func) + r"\(.*?$(.*?)(?=^func |\Z)", text, re.S | re.M)
    body = m.group(1) if m else ""
    lits = []
    for t in re.finditer(r'#[^\n]*|"((?:[^"\\\n]|\\.)*)"', body):
        if t.group(0).startswith("#"):
            continue
        lits.append(t.group(1).replace("\\n", "\n").replace('\\"', '"'))
    return lits, bool(m)


def apply_patch(files, patch_text):
    """Minimal unified-diff applier for exact-context hunks. files: rel -> text (modified in place)."""
    cur, hunks = None, []
    lines = patch_text.split("\n")
    i = 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("+++ "):
            p = l[4:].strip()
            cur = p[2:] if p.startswith(("a/", "b/")) else p
        elif l.startswith("@@") and cur:
            old, new = [], []
            i += 1
            while i < len(lines) and not lines[i].startswith(("@@", "--- ", "diff ")):
                x = lines[i]
                if x.startswith(" "):
                    old.append(x[1:]); new.append(x[1:])
                elif x.startswith("-"):
                    old.append(x[1:])
                elif x.startswith("+"):
                    new.append(x[1:])
                elif x == "" and i == len(lines) - 1:
                    pass
                i += 1
            hunks.append((cur, "\n".join(old), "\n".join(new)))
            continue
        i += 1
    for rel, old, new in hunks:
        if files[rel].count(old) != 1:
            raise ValueError(f"patch hunk does not apply exactly once to {rel}")
        files[rel] = files[rel].replace(old, new)
    return files


def claims(text, partition, vocab, header_only=False):
    if header_only:
        text = text.split("\n\n", 1)[0]
    active, suspended, disabled = set(), set(), set()

    def scan(t, into):
        for tok, rx in vocab.items():
            if re.search(rx, t, re.M):
                into.add(tok)
    if partition == "card":
        head, _, tail = text.partition("Suspended until Esc:")
        scan(head, active)
        if "until Esc" in text:
            active.add("Esc")
        scan(tail, suspended)
    elif partition == "disabled_lines":
        for line in text.split("\n"):
            if line.startswith("Disabled:"):
                scan(line[len("Disabled:"):], disabled)
            else:
                scan(line, active)
    else:
        scan(text, active)
    return active, suspended, disabled


def status_sets(reg, ctx, local_prefixes=("pixel_life.",)):
    by_tok = {}
    for e in reg["controls"]:
        if not e["operator_facing"] or not e["help_tokens"]:
            continue
        st = e["status_by_context"].get(ctx, {}).get("status")
        for t in e["help_tokens"]:
            by_tok.setdefault(t, []).append((e["control_id"], st))
    scene_scope = {t: v for t, v in by_tok.items() if not all(cid.startswith(local_prefixes) for cid, _ in v)}
    active = {t for t, v in scene_scope.items() if any(s == "ACTIVE" for _, s in v)}
    suspended = {t for t, v in scene_scope.items() if t not in active and any(s == "SUSPENDED" for _, s in v)}
    return by_tok, active, suspended


def check_surface(s, text, reg, spec):
    out = []
    vocab, phrases = spec["tokens"], spec["phrases"]
    act, sus, dis = claims(text, s["partition"], vocab, s.get("header_only", False))
    for ctx in s["contexts"]:
        by_tok, r_act, r_sus = status_sets(reg, ctx)
        for t in sorted(act):
            if t in by_tok and not any(st == "ACTIVE" for _, st in by_tok[t]):
                out.append(("CONF-TRUTH", ctx, f"claims {t} active; registry {sorted(set(st for _, st in by_tok[t]))}"))
        for t in sorted(sus):
            if t in by_tok and any(st == "ACTIVE" for _, st in by_tok[t]):
                out.append(("CONF-TRUTH", ctx, f"claims {t} suspended; registry ACTIVE ({[c for c, st in by_tok[t] if st == 'ACTIVE']})"))
        for t in sorted(dis):
            if t in by_tok and any(st == "ACTIVE" for _, st in by_tok[t]):
                out.append(("CONF-TRUTH", ctx, f"claims {t} disabled; registry ACTIVE"))
        if s["kind"] == "active_reference":
            missing_a = sorted(r_act - act)
            if missing_a:
                out.append(("CONF-COMPLETE", ctx, f"active scene keys not listed: {missing_a}"))
        if s["kind"] == "complete_reference":
            missing_a = sorted(r_act - act)
            missing_s = sorted(r_sus - sus - act - dis)
            if missing_a:
                out.append(("CONF-COMPLETE", ctx, f"active keys not listed: {missing_a}"))
            if missing_s:
                out.append(("CONF-COMPLETE", ctx, f"suspended keys not listed: {missing_s}"))
    for req in s.get("require", []):
        if not re.search(phrases[req], text):
            out.append(("CONF-REQUIRE", ",".join(s["contexts"]), f"missing required phrase '{req}'"))
    if s.get("route") and s["route"] not in text:
        out.append(("CONF-ROUTE", ",".join(s["contexts"]), f"missing route phrase '{s['route']}'"))
    return out, {"active": sorted(act), "suspended": sorted(sus), "disabled": sorted(dis)}


def run(root, reg, spec, patches=(), only=None):
    files = {}
    for s in spec["surfaces"]:
        if s["file"] not in files:
            files[s["file"]] = open(os.path.join(root, s["file"]), encoding="utf-8").read().replace("\r\n", "\n")
    for p in patches:
        apply_patch(files, open(p, encoding="utf-8").read().replace("\r\n", "\n"))
    results = []
    for s in spec["surfaces"]:
        if only and s["id"] not in only:
            continue
        lits, found = function_literals(files[s["file"]], s["function"])
        sel = [l for l in lits if s["select"]["contains"] in l]
        if not found or len(sel) != 1:
            results.append({"surface": s["id"], "findings": [("CONF-ANCHOR", "-", f"expected exactly one literal containing "
                            f"'{s['select']['contains']}' in {s['file']}::{s['function']}, found {len(sel)}")]})
            continue
        f, cl = check_surface(s, sel[0], reg, spec)
        results.append({"surface": s["id"], "text": sel[0], "claims": cl, "findings": f})
    return results


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    root, reg_path = argv[1], argv[2]
    spec = json.load(open(argv[argv.index("--surfaces") + 1] if "--surfaces" in argv else os.path.join(HERE, "help_surfaces.json"),
                          encoding="utf-8"))
    reg = json.load(open(reg_path, encoding="utf-8"))
    patches = [argv[i + 1] for i, a in enumerate(argv) if a == "--patch"]
    only = set(argv[argv.index("--only") + 1].split(",")) if "--only" in argv else None
    results = run(root, reg, spec, patches, only)
    total = 0
    for r in results:
        status = "PASS" if not r["findings"] else "FAIL"
        print(f"{r['surface']:<18} {status}  claims={r.get('claims')}")
        for code, ctx, detail in r["findings"]:
            total += 1
            print(f"    {code:<14} [{ctx}] {detail}")
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"schema": "xPRIMEray.HudConformance", "version": "1.0", "patches": [os.path.basename(p) for p in patches],
                       "results": results}, fh, indent=1, ensure_ascii=False)
            fh.write("\n")
    print(f"CONFORMANCE surfaces={len(results)} findings={total} -> {'PASS' if not total else 'FAIL'}")
    return 0 if not total else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
