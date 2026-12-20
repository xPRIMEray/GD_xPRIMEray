"""Strict K3 comparison of two hud_identity_history results over EVERY common checkpoint node.

analyze_identity.py k3 reads only the four scientific groups, so a change that precedes the player, camera,
renderer, film, FilmController or HUD (for example loading a PackedScene during world construction) can leave it
equal while shifting every later ObjectDB id. This tool compares all nodes the two runs have in common, at every
checkpoint, and fails on any shift.

  python -I tools/portal_authoring/compare_checkpoint_ids.py <baseline.json> <candidate.json>
        [--allow-candidate-only-substring OpticalWorkbenchHud] [--json <out.json>]

Candidate-only nodes (the composed Optics HUD) are allowed only when their path contains an allowed substring;
baseline-only nodes always fail. Exit 0 = zero shifts.
"""
import argparse
import json
import sys


def compare(base, cand, allow=("OpticalWorkbenchHud",)):
    report = {"checkpoints": [], "common": 0, "shifted": 0, "candidate_only_unallowed": 0, "baseline_only": 0,
              "label_mismatch": False}
    bc, cc = base.get("checkpoints", []), cand.get("checkpoints", [])
    if [c["label"] for c in bc] != [c["label"] for c in cc]:
        report["label_mismatch"] = True
    for b, c in zip(bc, cc):
        bn = {p: i for p, i in b["nodes"]}
        cn = {p: i for p, i in c["nodes"]}
        common = [p for p in bn if p in cn]
        shifted = [(p, bn[p], cn[p]) for p in common if bn[p] != cn[p]]
        base_only = [p for p in bn if p not in cn]
        cand_only = [p for p in cn if p not in bn]
        bad_cand = [p for p in cand_only if not any(a in p for a in allow)]
        report["checkpoints"].append({"label": b["label"], "common": len(common), "shifted": shifted,
                                      "baseline_only": base_only, "candidate_only": len(cand_only),
                                      "candidate_only_unallowed": bad_cand})
        report["common"] += len(common)
        report["shifted"] += len(shifted)
        report["baseline_only"] += len(base_only)
        report["candidate_only_unallowed"] += len(bad_cand)
    report["pass"] = (not report["label_mismatch"] and report["shifted"] == 0 and report["baseline_only"] == 0
                      and report["candidate_only_unallowed"] == 0 and report["common"] > 0
                      and len(bc) == len(cc))
    return report


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("baseline")
    ap.add_argument("candidate")
    ap.add_argument("--allow-candidate-only-substring", action="append", default=None)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    allow = tuple(a.allow_candidate_only_substring or ["OpticalWorkbenchHud"])
    with open(a.baseline, encoding="utf-8") as f:
        base = json.load(f)
    with open(a.candidate, encoding="utf-8") as f:
        cand = json.load(f)
    r = compare(base, cand, allow)
    sys.stdout.reconfigure(encoding="utf-8")
    for c in r["checkpoints"]:
        print("checkpoint %-34s common=%d shifted=%d baseline_only=%d candidate_only=%d unallowed=%d" % (
            c["label"], c["common"], len(c["shifted"]), len(c["baseline_only"]), c["candidate_only"],
            len(c["candidate_only_unallowed"])))
        for p, x, y in c["shifted"][:10]:
            print("   SHIFT %s %d -> %d (%+d)" % (p, x, y, y - x))
    print("K3-ALL-NODES %s common=%d shifted=%d" % ("PASS" if r["pass"] else "FAIL", r["common"], r["shifted"]))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=1)
    return 0 if r["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
