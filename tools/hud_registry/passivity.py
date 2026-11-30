"""HUD-CANON S0: runtime-input equivalence of two worktrees (static passivity proof for tooling-only slices).

Compares a baseline and a candidate tree on everything the Godot runtime can read:
  PAS-FILES   every file outside gdignored directories, .git, .godot and build-output directories:
              identical relative path set and identical raw bytes (no line-ending normalization)
  PAS-UID     every editor-generated .uid file identical (path set and raw bytes)
  PAS-CACHE   the runtime caches .godot/uid_cache.bin and .godot/global_script_class_cache.cfg identical
  PAS-ASM     the built game assembly under .godot/mono/temp/bin identical (reported; differences are listed)
  PAS-SCOPE   the candidate's extra files all lie under gdignored directories (tools/hud_registry/)

If PAS-FILES, PAS-UID and PAS-CACHE pass, the engine receives byte-identical project inputs in both trees, so
a tooling-only candidate cannot change runtime behaviour through its files. This is a statement about inputs;
it does not replace the identity campaign, whose baseline non-repeatability is reported separately.

DIAG-EOL is a separate diagnostic and never part of a verdict. It repeats the PAS-FILES and PAS-UID comparison
with CRLF normalized to LF and lists the files whose bytes differ only in line endings. Such a file is a real
byte difference to Godot and fails PAS-FILES or PAS-UID.

Usage: python passivity.py <baseline_root> <candidate_root> [--json out.json]
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

SKIP_TOP = {".git", ".godot", ".vs", ".vscode"}
CRLF = b"\r\n"
LF = b"\n"


def walk(root, normalize_eol=False):
    """Hash every Godot-visible file. Raw bytes by default; normalize_eol=True is for DIAG-EOL only."""
    visible, ignored, uids = {}, [], {}
    for dp, dns, fns in os.walk(root):
        rel = os.path.relpath(dp, root).replace("\\", "/")
        rel = "" if rel == "." else rel
        top = rel.split("/")[0] if rel else ""
        if top in SKIP_TOP or re.search(r"(^|/)(bin|obj)(/|$)", rel):
            dns[:] = []
            continue
        if os.path.exists(os.path.join(dp, ".gdignore")):
            for sdp, _sdn, sfns in os.walk(dp):
                ignored += [os.path.relpath(os.path.join(sdp, f), root).replace("\\", "/") for f in sfns]
            dns[:] = []
            continue
        for f in fns:
            p = (rel + "/" + f).lstrip("/")
            if p == ".git":
                continue  # worktree gitdir pointer file (differs by worktree name; not read by Godot)
            with open(os.path.join(dp, f), "rb") as fh:
                data = fh.read()
            if normalize_eol:
                data = data.replace(CRLF, LF)
            (uids if f.endswith(".uid") else visible)[p] = hashlib.sha256(data).hexdigest()
    return visible, sorted(ignored), uids


def sha(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def assemblies(root):
    out = {}
    base = os.path.join(root, ".godot", "mono", "temp", "bin")
    for dp, _dn, fns in os.walk(base):
        for f in fns:
            if f.endswith(".dll") and not f.startswith(("GodotSharp", "System", "Microsoft")):
                out[os.path.relpath(os.path.join(dp, f), base).replace("\\", "/")] = sha(os.path.join(dp, f))
    return out


def diff(a, b):
    return {"only_baseline": sorted(set(a) - set(b)), "only_candidate": sorted(set(b) - set(a)),
            "content_differs": sorted(k for k in set(a) & set(b) if a[k] != b[k])}


def compare(b, c):
    """Run every PAS check (raw bytes) and the DIAG-EOL diagnostic; return the result document."""
    vb, ib, ub = walk(b)
    vc, ic, uc = walk(c)
    res = {"PAS-FILES": diff(vb, vc), "PAS-UID": diff(ub, uc)}
    nvb, _nib, nub = walk(b, normalize_eol=True)
    nvc, _nic, nuc = walk(c, normalize_eol=True)
    nf, nu = diff(nvb, nvc), diff(nub, nuc)
    res["DIAG-EOL"] = {
        "note": "diagnostic only: CRLF normalized to LF; never part of the verdict",
        "normalized_files": nf,
        "normalized_uid": nu,
        "eol_only_differences": sorted((set(res["PAS-FILES"]["content_differs"]) - set(nf["content_differs"]))
                                       | (set(res["PAS-UID"]["content_differs"]) - set(nu["content_differs"]))),
    }
    res["PAS-CACHE"] = {f: {"baseline": sha(os.path.join(b, ".godot", f)), "candidate": sha(os.path.join(c, ".godot", f))}
                        for f in ("uid_cache.bin", "global_script_class_cache.cfg")}
    ab, ac = assemblies(b), assemblies(c)
    res["PAS-ASM"] = {"baseline": ab, "candidate": ac, "equal": ab == ac}
    extra = sorted(set(ic) - set(ib))
    res["PAS-SCOPE"] = {"candidate_only_ignored_files": extra,
                        "outside_tools_hud_registry": [p for p in extra if not p.startswith("tools/hud_registry/")],
                        "baseline_only_ignored_files": sorted(set(ib) - set(ic))}
    res["verdict"] = {
        "PAS-FILES": not any(res["PAS-FILES"].values()),
        "PAS-UID": not any(res["PAS-UID"].values()),
        "PAS-CACHE": all(v["baseline"] == v["candidate"] and v["baseline"] for v in res["PAS-CACHE"].values()),
        "PAS-ASM": res["PAS-ASM"]["equal"],
        "PAS-SCOPE": not res["PAS-SCOPE"]["outside_tools_hud_registry"],
    }
    res["counts"] = {"visible_files": len(vb), "uid_files": len(ub), "candidate_only_ignored": len(extra)}
    return res


def inputs_identical(res):
    ok = res["verdict"]
    return ok["PAS-FILES"] and ok["PAS-UID"] and ok["PAS-CACHE"] and ok["PAS-SCOPE"]


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    res = compare(argv[1], argv[2])
    ok, counts = res["verdict"], res["counts"]
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8", newline="\n") as fh:
            json.dump(res, fh, indent=1, sort_keys=True)
            fh.write("\n")
    for k, v in ok.items():
        print(f"{k:<10} {'PASS' if v else 'FAIL'}")
    print(f"visible files {counts['visible_files']} / uid files {counts['uid_files']} / "
          f"candidate-only gdignored files {counts['candidate_only_ignored']}")
    eol = res["DIAG-EOL"]["eol_only_differences"]
    print(f"DIAG-EOL   diagnostic (not a verdict): line-ending-only differences {len(eol)}"
          + (f" {eol[:20]}" if eol else ""))
    if not ok["PAS-FILES"]:
        print(json.dumps(res["PAS-FILES"], indent=1)[:2000])
    if not ok["PAS-ASM"]:
        ab, ac = res["PAS-ASM"]["baseline"], res["PAS-ASM"]["candidate"]
        print("assemblies differ:", {k: (ab.get(k, "")[:12], ac.get(k, "")[:12]) for k in set(ab) | set(ac) if ab.get(k) != ac.get(k)})
    core = inputs_identical(res)
    print(f"PASSIVITY inputs {'IDENTICAL' if core else 'DIFFER'} (raw bytes); assembly {'identical' if ok['PAS-ASM'] else 'differs'}")
    return 0 if core else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
