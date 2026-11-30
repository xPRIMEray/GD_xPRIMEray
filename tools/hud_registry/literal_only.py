"""HUD registry S0: literal-only boundary check for proposed R1 slices (BND-1 / BND-2). Static, no Godot.

  BND-1  the patch touches exactly one existing .gd file, the one the slice declares; no other file, no new file,
         no scene / resource / project file
  BND-2  token-stream comparison of before/after: every non-string token is identical and in the same order,
         comments are unchanged, and only string-literal tokens inside the declared function differ

This is the identity-safety rule adopted after the Codex finding that a never-read `const` changed
process-local identity. Passing BND-1/2 does not prove identity neutrality (hypothesis H-21); each slice is
still measured by the identity campaign.

Usage: python literal_only.py <repo_root> --patch slice.patch --file UI/X.gd --function _name
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conformance  # noqa: E402

TOKEN = re.compile(r'(?P<comment>#[^\n]*)|(?P<string>"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\')|(?P<ws>[ \t]+)|(?P<nl>\n)|'
                   r'(?P<other>\w+|[^\w\s])')


def tokens(src):
    out, func = [], None
    for m in TOKEN.finditer(src):
        kind = m.lastgroup
        if kind in ("ws", "nl"):
            continue
        if kind == "other" and m.group(0) == "func":
            func = "<pending>"
        elif func == "<pending>" and kind == "other":
            func = m.group(0)
        out.append((kind, m.group(0), func))
    return out


def literal_only(before_src, after_src, allowed_func):
    a, b = tokens(before_src), tokens(after_src)
    if len(a) != len(b):
        return False, f"token count changed {len(a)} -> {len(b)}"
    changed = 0
    for (ka, ta, fa), (kb, tb, fb) in zip(a, b):
        if ka != kb or fa != fb:
            return False, f"token kind/function changed at {ta!r} -> {tb!r}"
        if ka == "string" and ta != tb:
            if fa != allowed_func:
                return False, f"string changed outside {allowed_func}: {ta[:40]!r}"
            changed += 1
        if ka == "comment" and ta != tb:
            return False, f"comment changed: {ta[:40]!r}"
        if ka not in ("string", "comment") and ta != tb:
            return False, f"code token changed {ta!r} -> {tb!r}"
    if changed == 0:
        return False, "no string literal changed"
    return True, f"literal-only ({changed} literal(s) in {allowed_func})"


def patch_files(patch_text):
    return re.findall(r"^\+\+\+ (?:b/)?(\S+)", patch_text, re.M), re.findall(r"^--- (?:a/)?(\S+)", patch_text, re.M)


def check(root, patch_path, rel, func):
    text = open(patch_path, encoding="utf-8").read().replace("\r\n", "\n")
    new_files, old_files = patch_files(text)
    if new_files != [rel] or old_files != [rel]:
        return False, f"BND-1 patch touches {sorted(set(new_files) | set(old_files))}, expected only {rel}"
    if not rel.endswith(".gd") or not os.path.exists(os.path.join(root, rel)):
        return False, f"BND-1 {rel} is not an existing .gd file"
    before = open(os.path.join(root, rel), encoding="utf-8").read().replace("\r\n", "\n")
    files = conformance.apply_patch({rel: before}, text)
    ok, why = literal_only(before, files[rel], func)
    return ok, ("BND-2 " + why)


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    root = argv[1]
    patch = argv[argv.index("--patch") + 1]
    rel = argv[argv.index("--file") + 1]
    func = argv[argv.index("--function") + 1]
    ok, why = check(root, patch, rel, func)
    print(f"LITERAL_ONLY {os.path.basename(patch)} {rel}::{func} -> {'PASS' if ok else 'FAIL'} ({why})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
