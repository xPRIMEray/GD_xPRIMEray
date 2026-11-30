"""HUD-CANON S0: identity campaign analysis (baseline B vs candidate C), per history.

Classes of evidence per run
  K1 scientific   Formal outputs: film image bytes, query dataset, contact/geometry/spatial hashes, policy,
                  profile, field-content digest, processed/total, seal/capture generations.
                  Must be identical across every run of a history in both groups.
  K2 structural   protected-node census with instance IDs removed (paths, transforms, visibility,
                  collision layers, process mode) plus the final scene. Must be identical everywhere.
  K3 identity     protected instance IDs and the field epoch (a hash over process-local IDs).
                  Each ID is decomposed (Godot 4 ObjectID): bit 63 reference flag, bits 24..62
                  validator (a global creation counter), bits 0..23 ObjectDB slot.

Baseline repeatability class (K3 across the baseline runs of one history)
  REPEATABLE  all baseline runs identical
  NR-OFFSET   slots identical; every protected validator shifted by one per-run constant
  NR-COUNTER  slots identical; validator shifts differ between objects
  NR-SLOT     validators identical; slots differ
  NR-OTHER    both differ

Verdicts
  FAIL                  K1 or K2 differ anywhere, or a REPEATABLE history's candidate K3 differs
  PASS-STRICT           REPEATABLE baseline and every candidate run K3-identical to it
  DRIFT-SUSPECT         non-repeatable baseline and a derived invariant that is constant in the baseline
                        (relative validator offsets between protected objects, slot vector) differs in C
  UNQUALIFIED           non-repeatable baseline with no detected drift. NOT a pass: absolute identity
                        could not be qualified and neutrality is not inferred from other histories or noise.

Earliest divergence: the first checkpoint (U-mode passive census, or L-mode ledger index) at which
runs of the same group disagree, and at which B and C distributions first separate.

Usage: python analyze_identity.py <campaign_dir> [--json out.json] [--md out.md]
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import sys

VAL_MASK = (1 << 39) - 1
SLOT_MASK = (1 << 24) - 1
K1_FIELDS = ["film_image_sha256", "query_sha256", "query_count", "contact_sha256", "geometry_sha256", "spatial_sha256",
             "policy_id", "policy_sha256", "profile", "field_digest", "processed", "total", "seal_generation",
             "capture_generation", "complete"]


def h(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def decompose(i):
    i = int(i) & ((1 << 64) - 1)
    return {"ref": i >> 63, "validator": (i >> 24) & VAL_MASK, "slot": i & SLOT_MASK}


def load(dirpath):
    plan = json.load(open(os.path.join(dirpath, "plan.json"), encoding="utf-8"))
    runs = [json.loads(l) for l in open(os.path.join(dirpath, "runs.jsonl"), encoding="utf-8") if l.strip()]
    out = collections.defaultdict(lambda: {"B": [], "C": []})
    for r in runs:
        p = os.path.join(dirpath, r["output"])
        doc = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None
        out[r["history"]][r["group"]].append({"meta": r, "doc": doc})
    return plan, out


def k1(doc):
    f = doc.get("formal", {})
    return {k: f.get(k) for k in K1_FIELDS}


def k2(doc):
    pre = doc.get("pre_formal", {})
    groups = {g: [{k: v for k, v in row.items() if k != "instance_id"} for row in rows] for g, rows in pre.get("groups", {}).items()}
    return {"scene": pre.get("scene"), "groups": groups, "final_scene": doc.get("final_scene"), "field_digest": pre.get("field_digest")}


def k3(doc):
    pre = doc.get("pre_formal", {})
    ids = []
    for g in sorted(pre.get("groups", {})):
        for row in pre["groups"][g]:
            ids.append((g, row["path"], int(row["instance_id"])))
    return {"ids": ids, "field_epoch": pre.get("field_epoch"), "formal_field_epoch": doc.get("formal", {}).get("field_epoch")}


def classify(k3s):
    sigs = [h(x) for x in k3s]
    if len(set(sigs)) == 1:
        return "REPEATABLE", {}
    ref = k3s[0]["ids"]
    if any(len(x["ids"]) != len(ref) or [p for _, p, _ in x["ids"]] != [p for _, p, _ in ref] for x in k3s):
        return "NR-OTHER", {"reason": "protected path list differs"}
    slots_equal = all([decompose(i)["slot"] for _, _, i in x["ids"]] == [decompose(i)["slot"] for _, _, i in ref] for x in k3s)
    vals_equal = all([decompose(i)["validator"] for _, _, i in x["ids"]] == [decompose(i)["validator"] for _, _, i in ref] for x in k3s)
    offsets = []
    constant = True
    for x in k3s:
        d = [decompose(i)["validator"] - decompose(j)["validator"] for (_, _, i), (_, _, j) in zip(x["ids"], ref)]
        offsets.append(sorted(set(d)))
        constant = constant and len(set(d)) == 1
    detail = {"validator_offsets_vs_first_run": offsets, "slots_equal": slots_equal, "validators_equal": vals_equal}
    if slots_equal and not vals_equal:
        return ("NR-OFFSET" if constant else "NR-COUNTER"), detail
    if vals_equal and not slots_equal:
        return "NR-SLOT", detail
    return "NR-OTHER", detail


def relative_invariant(x):
    """Shift-invariant view: validator offsets relative to the first protected object, and the slot vector."""
    if not x["ids"]:
        return None
    v0 = decompose(x["ids"][0][2])["validator"]
    return {"rel_validators": [decompose(i)["validator"] - v0 for _, _, i in x["ids"]],
            "slots": [decompose(i)["slot"] for _, _, i in x["ids"]]}


def checkpoint_divergence(runs):
    """First checkpoint index at which runs disagree on (object_count, node census)."""
    docs = [r["doc"] for r in runs if r["doc"]]
    if not docs:
        return None
    labels = [c["label"] for c in docs[0].get("checkpoints", [])]
    for idx, label in enumerate(labels):
        rows = []
        for d in docs:
            cps = d.get("checkpoints", [])
            if idx >= len(cps):
                rows.append(None)
                continue
            c = cps[idx]
            rows.append({"objects": c.get("object_count"), "nodes": c.get("node_count"),
                         "census": h(c.get("nodes")), "census_paths": h([p for p, _ in c.get("nodes", [])])})
        for key in ("census_paths", "objects", "nodes", "census"):
            if len({json.dumps(r.get(key) if r else None) for r in rows}) > 1:
                vals = collections.Counter(json.dumps(r.get(key) if r else None) for r in rows)
                return {"checkpoint_index": idx, "label": label, "first_differing": key, "distribution": dict(vals)}
    return {"checkpoint_index": None, "label": None, "first_differing": None}


def ledger_divergence(runs):
    docs = [r["doc"] for r in runs if r["doc"] and r["doc"].get("ledger")]
    if not docs:
        return None
    n = min(len(d["ledger"]) for d in docs)
    for i in range(n):
        ids = {d["ledger"][i][2] for d in docs}
        if len(ids) > 1:
            entry = docs[0]["ledger"][i]
            vals = collections.Counter(decompose(d["ledger"][i][2])["validator"] - decompose(docs[0]["ledger"][i][2])["validator"] for d in docs)
            slots = collections.Counter(decompose(d["ledger"][i][2])["slot"] for d in docs)
            prior = next((docs[0]["ledger"][j][0] for j in range(i, -1, -1) if docs[0]["ledger"][j][0].startswith("cp:")), None)
            return {"ledger_index": i, "label": entry[0], "frame": entry[1], "after_checkpoint": prior,
                    "validator_offset_distribution": dict(vals), "slot_distribution": {str(k): v for k, v in slots.items()}}
    return {"ledger_index": None, "length": n}


def analyze_history(name, grp):
    B, C = grp["B"], grp["C"]
    errors = [r["meta"]["run_id"] for r in B + C if r["doc"] is None or r["doc"].get("failed")]
    out = {"history": name, "runs": {"B": len(B), "C": len(C)}, "errors": errors}
    if errors:
        out["verdict"] = "FAIL"
        out["reason"] = "run errors"
        return out
    k1s = {g: [h(k1(r["doc"])) for r in grp[g]] for g in "BC"}
    k2s = {g: [h(k2(r["doc"])) for r in grp[g]] for g in "BC"}
    k3s = {g: [k3(r["doc"]) for r in grp[g]] for g in "BC"}
    out["K1_equal"] = len(set(k1s["B"] + k1s["C"])) == 1
    out["K2_equal"] = len(set(k2s["B"] + k2s["C"])) == 1
    out["K1_signature"] = k1s["B"][0]
    out["K1_values"] = k1(B[0]["doc"])
    cls_b, det_b = classify(k3s["B"])
    cls_c, det_c = classify(k3s["C"])
    out["baseline_class"], out["baseline_class_detail"] = cls_b, det_b
    out["candidate_class"], out["candidate_class_detail"] = cls_c, det_c
    sig = {g: collections.Counter(h(x) for x in k3s[g]) for g in "BC"}
    out["K3_distinct"] = {g: len(sig[g]) for g in "BC"}
    out["K3_shared_signatures"] = len(set(sig["B"]) & set(sig["C"]))
    out["epochs"] = {g: dict(collections.Counter(str(x["field_epoch"]) for x in k3s[g])) for g in "BC"}
    first = {g: [decompose(x["ids"][0][2]) if x["ids"] else None for x in k3s[g]] for g in "BC"}
    out["first_protected"] = {"path": k3s["B"][0]["ids"][0][1] if k3s["B"][0]["ids"] else None,
                              "validator": {g: dict(collections.Counter(str(f["validator"]) for f in first[g] if f)) for g in "BC"},
                              "slot": {g: dict(collections.Counter(str(f["slot"]) for f in first[g] if f)) for g in "BC"}}
    rel = {g: [h(relative_invariant(x)) for x in k3s[g]] for g in "BC"}
    out["relative_invariant"] = {"baseline_constant": len(set(rel["B"])) == 1, "candidate_constant": len(set(rel["C"])) == 1,
                                 "equal": len(set(rel["B"] + rel["C"])) == 1,
                                 "distinct": {g: len(set(rel[g])) for g in "BC"}}
    out["divergence"] = {"B": checkpoint_divergence(B), "C": checkpoint_divergence(C), "BC": checkpoint_divergence(B + C)}
    ld = {g: ledger_divergence(grp[g]) for g in "BC"}
    if ld["B"] is not None:
        out["ledger_divergence"] = {"B": ld["B"], "C": ld["C"], "BC": ledger_divergence(B + C)}
    if not out["K1_equal"] or not out["K2_equal"]:
        out["verdict"], out["reason"] = "FAIL", "scientific (K1) or structural (K2) difference"
    elif cls_b == "REPEATABLE":
        same = cls_c == "REPEATABLE" and h(k3s["C"][0]) == h(k3s["B"][0])
        out["verdict"] = "PASS-STRICT" if same else "FAIL"
        out["reason"] = "candidate identical to repeatable baseline" if same else "candidate identity differs from repeatable baseline"
    elif out["relative_invariant"]["baseline_constant"] and not out["relative_invariant"]["equal"]:
        out["verdict"], out["reason"] = "DRIFT-SUSPECT", "baseline-constant relative invariant differs in candidate"
    else:
        out["verdict"] = "UNQUALIFIED"
        out["reason"] = ("absolute identity not repeatable in the unchanged baseline; " +
                         ("relative invariant constant and equal in both groups" if out["relative_invariant"]["equal"]
                          else "relative invariant also not repeatable") + "; neutrality not inferred")
    return out


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    d = argv[1]
    plan, data = load(d)
    report = {"schema": "xPRIMEray.HudIdentityAnalysis", "version": "1.0", "campaign": os.path.basename(d.rstrip("/\\")),
              "mode": plan["mode"], "driver_sha256": plan["driver_sha256"], "seed": plan["seed"],
              "runs_per_group": plan["runs_per_group"], "histories": {}}
    for name in plan["histories"]:
        report["histories"][name] = analyze_history(name, data[name])
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=1, sort_keys=True)
            fh.write("\n")
    lines = [f"# Identity campaign {report['campaign']} (mode {report['mode']}, N={report['runs_per_group']} per group)", "",
             "| History | Verdict | K1 | K2 | Baseline class | Candidate class | K3 distinct B/C | Epochs B | Epochs C | First divergence (B) |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for name, r in report["histories"].items():
        if "K1_equal" not in r:
            lines.append(f"| {name} | {r['verdict']} | | | | | | | | {r.get('reason')} |")
            continue
        dv = r["divergence"]["B"] or {}
        lines.append(f"| {name} | **{r['verdict']}** | {'=' if r['K1_equal'] else 'DIFF'} | {'=' if r['K2_equal'] else 'DIFF'} | "
                     f"{r['baseline_class']} | {r['candidate_class']} | {r['K3_distinct']['B']}/{r['K3_distinct']['C']} | "
                     f"{len(r['epochs']['B'])} | {len(r['epochs']['C'])} | "
                     f"{dv.get('label') or 'none'}{(' (' + dv['first_differing'] + ')') if dv.get('first_differing') else ''} |")
    md = "\n".join(lines) + "\n"
    if "--md" in argv:
        open(argv[argv.index("--md") + 1], "w", encoding="utf-8", newline="\n").write(md)
    print(md)
    for name, r in report["histories"].items():
        print(name, r["verdict"], "-", r.get("reason"))
    return 0 if all(r["verdict"] in ("PASS-STRICT", "UNQUALIFIED") for r in report["histories"].values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
