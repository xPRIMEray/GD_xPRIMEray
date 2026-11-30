"""HUD registry S0: deterministic builder for the offline control registry.

    facts (extract.py, from source)  +  annotations.json (curated, anchored)  ->  control_registry.json

Every registry entry carries: source location and content hash of each handler, the input initiator,
the handler phase (Godot 4 dispatch order), press / echo / modifier semantics, propagation, the
authoritative state owner, the invoked setter, effect gates, scene applicability, and a status per
operator context (ACTIVE / SUSPENDED / DISABLED / ABSENT / UNBOUND) with the reason.

Checks (each failure is reported; any failure makes the build exit non-zero):
  REG-ANCHOR   an annotation matches no fact, its recorded anchors differ from the facts it now matches
               (source changed: re-review required), or a named effect gate is no longer extracted
  REG-COVER    an effective input fact is matched by no control, a state atom used by a matched fact or
               gate has no context truth value, or an unbound action is not acknowledged
  REG-CONSIST  the invoked setter is not called by the matched facts, an observable is not in the
               runtime vocabulary, a control id is duplicated, or a context names an unknown scene
  REG-GEN      (--check) the committed registry differs from a fresh build

The output contains no timestamps or absolute paths, so a rebuild from the same sources and
annotations is byte-identical.

Usage:
  python build_registry.py <repo_root> --annotations annotations.json --out generated/control_registry.json
  python build_registry.py <repo_root> --annotations annotations.json --check generated/control_registry.json
  python build_registry.py <repo_root> --annotations annotations.json --refresh-anchors   (review aid: rewrites anchors)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boolexpr as bx  # noqa: E402
import extract  # noqa: E402

SCHEMA = "xPRIMEray.HudControlRegistry"
VERSION = "1.0"
PRIMARY_PRESS = ("press", "held(poll)", "motion")
BUILTIN_ACTIONS = {"ui_accept", "ui_select", "ui_cancel", "ui_focus_next", "ui_focus_prev", "ui_left", "ui_right", "ui_up",
                   "ui_down", "ui_page_up", "ui_page_down", "ui_home", "ui_end"}


def canon(obj) -> str:
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def input_key(f):
    return f"{f['input']['kind']}:{f['input']['code']}"


def required_mods(f):
    return sorted(m for m, v in f["modifiers"].items() if v == "required")


def effective(f):
    return not f["implicit_noop"] and f["echo"] != "only"


def matches(ann_match, f):
    if f["script"] != ann_match["script"]:
        return False
    if "function" in ann_match and f["function"] != ann_match["function"]:
        return False
    if input_key(f) not in ann_match["inputs"]:
        return False
    if not effective(f):
        return False
    if f["press"] not in ann_match.get("press", PRIMARY_PRESS):
        return False
    if required_mods(f) != sorted(ann_match.get("modifiers_required", [])):
        return False
    state = {(s["atom"], s["polarity"]) for s in f["state_conditions"]}
    for atom, pol in ann_match.get("when", []):
        if (atom, pol) not in state:
            return False
    return True


def atom_value(table, script, atom, ctx):
    entry = table.get(f"{script}::{atom}")
    if entry is None:
        return None
    return entry["values"].get(ctx, entry["values"].get("*"))


def eval_cond(text, script, table, ctx, missing):
    """Evaluate a gate condition. Returns True / False / None (free or undetermined)."""
    ast = bx.parse(extract.normalize_cond(text, [], "cs" if script.endswith(".cs") else "gd"))

    def res(a):
        v = atom_value(table, script, a, ctx)
        if v is None:
            missing.add(f"{script}::{a}")
            return None
        return None if v == "*" else bool(v)
    r = bx.substitute(ast, res)
    return r[1] if r[0] == "const" else None


def fact_reachable(f, table, ctx, missing):
    blocked = []
    for s in f["state_conditions"]:
        v = atom_value(table, f["script"], s["atom"], ctx)
        if v is None:
            missing.add(f"{f['script']}::{s['atom']}")
            continue
        if v == "*":
            continue
        if bool(v) != s["polarity"]:
            blocked.append(("" if s["polarity"] else "not ") + s["atom"])
    return not blocked, blocked


def build(root, annotations):
    doc = extract.extract(root)
    facts, routes = doc["facts"], doc["gui_routes"]
    closure = doc["closure"]
    sources = doc["sources"]
    input_map = doc["input_map"]
    table = annotations["state_atoms"]
    contexts = annotations["contexts"]
    ctx_ids = [c["id"] for c in contexts]
    observables = set(annotations["observable_vocabulary"])
    findings = []

    def find(kind, **kw):
        findings.append(dict(kind=kind, **kw))

    for c in contexts:
        if c["scene"] not in closure:
            find("REG-CONSIST", control=None, detail=f"context {c['id']} names unknown scene {c['scene']}")
    seen_ids = set()
    matched_anchor_set = set()
    entries = []
    missing_atoms = set()
    for ann in annotations["controls"]:
        cid = ann["control_id"]
        if cid in seen_ids:
            find("REG-CONSIST", control=cid, detail="duplicate control_id")
        seen_ids.add(cid)
        mfacts = [f for f in facts if matches(ann["match"], f)]
        anchors = sorted(f["anchor_sha256"] for f in mfacts)
        matched_anchor_set.update(anchors)
        if not mfacts:
            find("REG-ANCHOR", control=cid, detail="annotation matches no extracted fact")
        elif anchors != sorted(ann.get("anchors", [])):
            find("REG-ANCHOR", control=cid, detail="matched facts changed since review (anchors differ)",
                 expected=sorted(ann.get("anchors", [])), actual=anchors)
        calls = {c for f in mfacts for c in f["calls"]}
        call_names = {c.split(":")[-1].split(".")[-1] for c in calls}
        setter = ann["invoked_setter"]
        if setter and setter.split("::")[-1] not in call_names:
            find("REG-CONSIST", control=cid, detail=f"invoked_setter {setter} is not called by the matched handler(s)",
                 calls=sorted(calls))
        for o in ann.get("observables", []):
            if o not in observables:
                find("REG-CONSIST", control=cid, detail=f"observable {o} not in runtime vocabulary")
        gate_defs = []
        extracted_gates = {(g["resolved"], gg["condition"]) for f in mfacts for g in f["effect_gates"]
                           if g.get("resolved") for gg in g["guards"]}
        for g in ann.get("effect_gates", []):
            if (g["function"], g["condition"]) not in extracted_gates:
                find("REG-ANCHOR", control=cid, detail=f"effect gate not extracted: {g['function']} | {g['condition']}")
            gate_defs.append(g)
        status = {}
        for c in contexts:
            ctx, scene = c["id"], c["scene"]
            scene_facts = []
            for f in mfacts:
                reach = closure.get(scene, {}).get(f["script"])
                if reach is None:
                    continue
                if not reach["eager"] and f["script"] not in c.get("lazy_instanced", []):
                    continue
                scene_facts.append(f)
            if not scene_facts:
                status[ctx] = {"status": "ABSENT", "reason": "handler script not instanced in this context"}
                continue
            unbound = [f for f in scene_facts if f["input"]["kind"] in ("action_poll", "action_event")
                       and f["input"]["code"] not in input_map and f["input"]["code"] not in BUILTIN_ACTIONS]
            if unbound and len(unbound) == len(scene_facts):
                status[ctx] = {"status": "UNBOUND", "reason": f"action {unbound[0]['input']['code']} is not in the project input map"}
                continue
            reach_any, blocked_reasons = False, []
            for f in scene_facts:
                ok, blocked = fact_reachable(f, table, ctx, missing_atoms)
                reach_any = reach_any or ok
                blocked_reasons += [b for b in blocked if b not in blocked_reasons]
            gate_true = []
            gate_free = []
            if reach_any:
                for g in gate_defs:
                    gscript = g["function"].split("::")[0]
                    v = eval_cond(g["condition"], gscript, table, ctx, missing_atoms)
                    if v is True:
                        gate_true.append(f"{g['function']} | {g['condition']}")
                    elif v is None:
                        gate_free.append(f"{g['function']} | {g['condition']}")
            if reach_any and not gate_true:
                status[ctx] = {"status": "ACTIVE", "reason": "dispatch reached; no effect gate holds" +
                               (f"; state-dependent gates: {gate_free}" if gate_free else "")}
            else:
                status[ctx] = {"status": "BLOCKED", "reason": "; ".join(gate_true) if reach_any else " / ".join(blocked_reasons)}
        # BLOCKED in every context of a scene where it is present = DISABLED (scene gate); otherwise SUSPENDED.
        for scene in sorted({c["scene"] for c in contexts}):
            sc = [c["id"] for c in contexts if c["scene"] == scene and status[c["id"]]["status"] not in ("ABSENT", "UNBOUND")]
            all_blocked = sc and all(status[x]["status"] == "BLOCKED" for x in sc)
            for x in sc:
                if status[x]["status"] == "BLOCKED":
                    status[x]["status"] = "DISABLED" if all_blocked else "SUSPENDED"
        props = sorted({f["propagation"] for f in mfacts})
        entries.append({
            "control_id": cid, "label": ann["label"], "help_tokens": ann.get("help_tokens", []),
            "initiator": ann["initiator"], "operator_facing": ann.get("operator_facing", True),
            "authoritative_state_owner": ann["authoritative_state_owner"], "invoked_setter": setter,
            "effect_class": ann["effect_class"], "scientific_effect": ann.get("scientific_effect", "none"),
            "observables": ann.get("observables", []), "notes": ann.get("notes", ""),
            "effect_gates": gate_defs,
            "scene_applicability": {s: ("eager" if any(closure[s].get(f["script"], {}).get("eager") for f in mfacts) else
                                        "lazy" if any(f["script"] in closure[s] for f in mfacts) else "absent")
                                    for s in sorted(closure)},
            "propagation": props[0] if len(props) == 1 else "conditional:" + "/".join(props),
            "handlers": [{
                "script": f["script"], "script_sha256": sources[f["script"]]["sha256"],
                "script_git_blob": sources[f["script"]]["git_blob_sha1"], "function": f["function"], "line": f["line"],
                "phase": f["phase"], "phase_rank": (doc["phase_order"].index(f["phase"]) if f["phase"] in doc["phase_order"] else None),
                "input": f["input"], "press": f["press"], "echo": f["echo"], "modifiers": f["modifiers"],
                "state_conditions": f["state_conditions"], "propagation": f["propagation"], "calls": f["calls"],
                "anchor_sha256": f["anchor_sha256"]} for f in sorted(mfacts, key=lambda x: (x["script"], x["line"], x["anchor_sha256"]))],
            "status_by_context": status,
        })
    for a in sorted(missing_atoms):
        find("REG-COVER", control=None, detail=f"state atom without context truth values: {a}")
    acknowledged = {a["anchor_sha256"]: a for a in annotations.get("acknowledged_unregistered", [])}
    unregistered = []
    for f in facts:
        if not effective(f) or f["input"]["kind"] not in ("key", "mouse_button", "mouse_motion", "action_event", "action_poll", "key_poll"):
            continue
        if f["anchor_sha256"] in matched_anchor_set:
            continue
        if f["anchor_sha256"] in acknowledged:
            unregistered.append({"anchor_sha256": f["anchor_sha256"], "script": f["script"], "line": f["line"],
                                 "input": input_key(f), "reason": acknowledged[f["anchor_sha256"]]["reason"]})
            continue
        find("REG-COVER", control=None, detail=f"unregistered effective fact {f['script']}:{f['line']} {input_key(f)} "
             f"press={f['press']} mods={required_mods(f)} state={f['state_conditions']}", anchor=f["anchor_sha256"])
    route_entries, route_anchor_set = [], set()
    for ann in annotations.get("routes", []):
        m = ann["match"]
        rs = [r for r in routes if r["script"] == m["script"] and r["source"] == m["source"] and r["signal"] == m["signal"]]
        anchors = sorted(r["anchor_sha256"] for r in rs)
        route_anchor_set.update(anchors)
        if not rs:
            find("REG-ANCHOR", control=ann["control_id"], detail="route annotation matches no extracted route")
        elif anchors != sorted(ann.get("anchors", [])):
            find("REG-ANCHOR", control=ann["control_id"], detail="route changed since review (anchors differ)",
                 expected=sorted(ann.get("anchors", [])), actual=anchors)
        calls = {c.split(":")[-1].split(".")[-1] for r in rs for c in r["calls"]}
        if ann["invoked_setter"] and ann["invoked_setter"] not in calls:
            find("REG-CONSIST", control=ann["control_id"], detail=f"route setter {ann['invoked_setter']} not called", calls=sorted(calls))
        route_entries.append({
            "control_id": ann["control_id"], "label": ann["label"], "initiator": "gui_signal",
            "authoritative_state_owner": ann["authoritative_state_owner"], "invoked_setter": ann["invoked_setter"],
            "effect_class": ann["effect_class"], "scientific_effect": ann.get("scientific_effect", "none"),
            "notes": ann.get("notes", ""),
            "scene_applicability": {s: ("eager" if closure[s].get(m["script"], {}).get("eager") else
                                        "lazy" if m["script"] in closure[s] else "absent") for s in sorted(closure)},
            "routes": [{"script": r["script"], "script_sha256": sources[r["script"]]["sha256"], "line": r["line"],
                        "source": r["source"], "signal": r["signal"], "callback": r["callback"], "calls": r["calls"],
                        "anchor_sha256": r["anchor_sha256"]} for r in rs],
        })
    for r in routes:
        if r["anchor_sha256"] not in route_anchor_set:
            find("REG-COVER", control=None, detail=f"unregistered GUI route {r['script']}:{r['line']} {r['source']}.{r['signal']}")
    for a in annotations.get("acknowledged_findings", []):
        pass
    unbound_actions = sorted({f["input"]["code"] for f in facts if f["input"]["kind"] in ("action_poll", "action_event")
                              and f["input"]["code"] not in input_map and f["input"]["code"] not in BUILTIN_ACTIONS})
    acked = {a["action"] for a in annotations.get("acknowledged_findings", []) if a.get("kind") == "UNBOUND_ACTION"}
    for act in unbound_actions:
        if act not in acked:
            find("REG-COVER", control=None, detail=f"unbound action {act} not acknowledged")
    ann_sha = hashlib.sha256(canon(annotations).encode()).hexdigest()
    registry = {
        "schema": SCHEMA, "version": VERSION,
        "generated_from": {
            "extractor": f"{extract.SCHEMA}/{extract.VERSION}",
            "annotations_sha256": ann_sha,
            "sources": sources,
        },
        "phase_order": doc["phase_order"],
        "contexts": contexts,
        "scene_closure": {s: sorted(k for k in v if k.endswith((".gd", ".cs"))) for s, v in closure.items()},
        "navigates": doc["navigates"],
        "input_map": input_map,
        "controls": sorted(entries, key=lambda e: e["control_id"]),
        "gui_routes": sorted(route_entries, key=lambda e: e["control_id"]),
        "acknowledged_unregistered": sorted(unregistered, key=lambda u: (u["script"], u["line"], u["anchor_sha256"])),
        "unbound_actions": unbound_actions,
        "summary": {"controls": len(entries), "gui_routes": len(route_entries), "facts": len(facts),
                    "facts_registered": len(matched_anchor_set), "acknowledged_unregistered": len(unregistered)},
    }
    return registry, findings, facts, routes


def refresh_anchors(root, ann_path):
    annotations = json.load(open(ann_path, encoding="utf-8"))
    doc = extract.extract(root)
    for ann in annotations["controls"]:
        ann["anchors"] = sorted(f["anchor_sha256"] for f in doc["facts"] if matches(ann["match"], f))
    for ann in annotations.get("routes", []):
        m = ann["match"]
        ann["anchors"] = sorted(r["anchor_sha256"] for r in doc["gui_routes"]
                                if r["script"] == m["script"] and r["source"] == m["source"] and r["signal"] == m["signal"])
    with open(ann_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(canon(annotations))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--annotations", required=True)
    ap.add_argument("--out")
    ap.add_argument("--check")
    ap.add_argument("--refresh-anchors", action="store_true")
    ap.add_argument("--findings-json")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.refresh_anchors:
        refresh_anchors(a.root, a.annotations)
        print("ANCHORS refreshed (review the diff before committing)")
        return 0
    annotations = json.load(open(a.annotations, encoding="utf-8"))
    registry, findings, _f, _r = build(a.root, annotations)
    text = canon(registry)
    if a.check:
        existing = open(a.check, encoding="utf-8").read() if os.path.exists(a.check) else ""
        if existing != text:
            findings.append({"kind": "REG-GEN", "control": None, "detail": f"{a.check} differs from a fresh build"})
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    if a.findings_json:
        with open(a.findings_json, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(canon(findings))
    for f in findings:
        print(f"{f['kind']:<12} {f.get('control')}: {f['detail']}")
    print(f"REGISTRY controls={registry['summary']['controls']} routes={registry['summary']['gui_routes']} "
          f"facts={registry['summary']['facts']} registered={registry['summary']['facts_registered']} "
          f"findings={len(findings)} -> {'PASS' if not findings else 'FAIL'}")
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
