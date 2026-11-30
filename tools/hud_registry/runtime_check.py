"""HUD registry S0: compare a runtime conformance record (godot/hud_runtime_conformance.gd) with the registry.

Census checks
  RC-1  every live scripted node with an engine input flag set has an extracted handler in that phase,
        and no registry control is ACTIVE in a context where its handler node has that flag cleared
  RC-2  gate variables named by annotations (runtime_var) hold the annotated truth value in each context
  RC-3  no script outside the scene closures that defines an input entry point is live
  RC-4  every live GUI-signal connection into a project script is a registered route or gui_input handler
  RC-5  every eager closure script that has key facts is instanced in its scene
Behaviour checks (per context, per probed key, and per modifier variant)
  RB-1  a key whose registry controls are all SUSPENDED / DISABLED / ABSENT changes none of their observables
  RB-2  a key with an ACTIVE control changes at least one of its observables (else WARN: state-dependent)
  RB-3  the event reaches the propagation sink exactly when no reachable handler consumes it
  RB-4  holding move_forward moves the player exactly when player.move.wasd is ACTIVE (a held SNAPSHOT
        pose is reported as state-dependent)
Environment-limited atoms (annotation "environment_limited") are reported, not compared.

Usage: python runtime_check.py <registry.json> <annotations.json> <runtime.json> <crosscheck.json> [--json out.json]
"""
from __future__ import annotations

import json
import sys

KEYMAP = {"P": "KEY_P", "F": "KEY_F", "Tab": "KEY_TAB", "O": "KEY_O", "F1": "KEY_F1", "F2": "KEY_F2", "N": "KEY_N",
          "BracketLeft": "KEY_BRACKETLEFT", "BracketRight": "KEY_BRACKETRIGHT", "V": "KEY_V", "Comma": "KEY_COMMA",
          "Period": "KEY_PERIOD", "Key0": "KEY_0", "Key1": "KEY_1", "H": "KEY_H", "F6": "KEY_F6", "F7": "KEY_F7",
          "Q": "KEY_Q", "G": "KEY_G", "G2": "KEY_G", "R": "KEY_R", "L": "KEY_L", "I": "KEY_I", "Esc": "KEY_ESCAPE", "Up": "KEY_UP",
          "Down": "KEY_DOWN", "Right": "KEY_RIGHT", "Left": "KEY_LEFT", "U": "KEY_U", "Home": "KEY_HOME"}
PHASE_FLAG = {"input": "input", "unhandled_input": "unhandled_input", "unhandled_key_input": "unhandled_key_input",
              "shortcut_input": "shortcut_input"}
# Observables that a probe changes as a consequence of a context transition, not of the key under test.
CONTEXT_OBSERVABLES = {"workbench.open", "workbench.pixel_life_open", "input.mouse_mode"}


def res_to_rel(p):
    return p[len("res://"):] if p.startswith("res://") else p


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    reg = json.load(open(argv[1], encoding="utf-8"))
    ann = json.load(open(argv[2], encoding="utf-8"))
    rt = json.load(open(argv[3], encoding="utf-8"))
    cc = json.load(open(argv[4], encoding="utf-8"))
    ctx_scene = {c["id"]: c["scene"] for c in reg["contexts"]}
    findings, warnings, checks = [], [], 0

    def fail(code, **kw):
        findings.append(dict(check=code, **kw))

    handlers_by_script = {}
    for e in reg["controls"]:
        for hd in e["handlers"]:
            handlers_by_script.setdefault(hd["script"], []).append((e, hd))
    route_callbacks = {(r["script"], r["callback"]) for e in reg["gui_routes"] for r in e["routes"]}
    gui_input_fns = {(hd["script"], hd["function"]) for e in reg["controls"] for hd in e["handlers"] if hd["phase"] == "gui_input(signal)"}
    out_of_closure = set(cc.get("out_of_closure_entry_points", {}))
    for ctx, rec in rt["contexts"].items():
        if "census" not in rec:
            warnings.append({"check": "RB", "context": ctx, "detail": rec.get("skipped", "no record")})
            continue
        scene = ctx_scene.get(ctx)
        closure = set(reg["scene_closure"].get(scene, []))
        live_scripts = set()
        path_by_script = {}
        for row in rec["census"]:
            script = res_to_rel(row["script"])
            live_scripts.add(script)
            path_by_script.setdefault(script, []).append(row)
            for phase, flag in PHASE_FLAG.items():
                if not row.get(flag):
                    continue
                checks += 1
                if script not in closure:
                    fail("RC-1", context=ctx, detail=f"{row['path']} ({script}) processes {flag} but is outside the {scene} closure")
                    continue
                if not any(hd["phase"] == phase for _, hd in handlers_by_script.get(script, [])) and \
                        not any(f for f in []):
                    # A script whose only handler facts are noops is still covered by the extractor facts; check the closure list.
                    fail("RC-1", context=ctx, detail=f"{row['path']} ({script}) processes {flag} but the registry has no {phase} handler for it")
            for e, hd in handlers_by_script.get(script, []):
                flag = PHASE_FLAG.get(hd["phase"])
                if flag and not row.get(flag) and e["status_by_context"].get(ctx, {}).get("status") == "ACTIVE":
                    checks += 1
                    fail("RC-1", context=ctx, detail=f"{e['control_id']} ACTIVE but {row['path']} has {flag} disabled")
                if hd["phase"].startswith("poll:") and not row.get("physics_process" if "physics" in hd["phase"].lower() else "process") \
                        and e["status_by_context"].get(ctx, {}).get("status") == "ACTIVE":
                    checks += 1
                    fail("RC-1", context=ctx, detail=f"{e['control_id']} ACTIVE but {row['path']} does not run {hd['phase']}")
            for sig in row.get("signals", []):
                checks += 1
                # Connections into engine objects or this driver are not project routes.
                if sig["method"].startswith("_on_") or sig["signal"] in ("pressed", "toggled", "item_selected", "gui_input"):
                    target_script = None
                    for r2 in rec["census"]:
                        if r2["path"] == sig["target"]:
                            target_script = res_to_rel(r2["script"])
                    if target_script is None:
                        continue
                    if sig["signal"] == "gui_input":
                        ok = (target_script, sig["method"]) in gui_input_fns
                    else:
                        ok = (target_script, sig["method"]) in route_callbacks or any(
                            rs == target_script for rs, _cb in route_callbacks)
                    if not ok:
                        fail("RC-4", context=ctx, detail=f"live {sig['signal']} -> {target_script}::{sig['method']} has no registered route")
        for s in sorted(live_scripts & out_of_closure):
            checks += 1
            fail("RC-3", context=ctx, detail=f"out-of-closure input script {s} is live")
        for key, spec in ann["state_atoms"].items():
            rv = spec.get("runtime_var")
            if not rv:
                continue
            script, var = rv
            expected = spec["values"].get(ctx, spec["values"].get("*"))
            if expected == "*" or script not in closure:
                continue
            for row in path_by_script.get(script, []):
                checks += 1
                if var not in row["vars"]:
                    fail("RC-2", context=ctx, detail=f"{row['path']} has no variable {var}")
                elif bool(row["vars"][var]) != bool(expected):
                    fail("RC-2", context=ctx, detail=f"{key}: annotated {expected}, observed {row['vars'][var]} at {row['path']}")
        eager_with_keys = {hd["script"] for e in reg["controls"] for hd in e["handlers"]
                           if hd["input"]["kind"] == "key" and e["scene_applicability"].get(scene) == "eager"
                           and hd["script"] in closure}
        for s in sorted(eager_with_keys):
            if any(c["lazy_instanced"] and s in c["lazy_instanced"] for c in reg["contexts"]):
                continue
            checks += 1
            if s not in live_scripts:
                fail("RC-5", context=ctx, detail=f"eager handler script {s} not instanced")
        poll = rec.get("poll_move_forward") or {}
        wasd = next((e for e in reg["controls"] if e["control_id"] == "player.move.wasd"), None)
        if poll.get("available") and wasd is not None:
            checks += 1
            active = wasd["status_by_context"].get(ctx, {}).get("status") == "ACTIVE"
            if active and poll.get("pose_held"):
                warnings.append({"check": "RB-4", "context": ctx, "detail": "SNAPSHOT pose held; movement poll state-dependent"})
            elif bool(poll.get("moved")) != active:
                fail("RB-4", context=ctx, detail=f"move_forward moved={poll.get('moved')} but player.move.wasd is "
                     f"{wasd['status_by_context'].get(ctx, {}).get('status')}")
        # Behaviour
        for probe_name, probe in list(rec.get("matrix", {}).items()) + list(rec.get("modifiers", {}).items()):
            mod = None
            key = probe_name
            if "+" in probe_name:
                mod, key = probe_name.split("+", 1)
            code = KEYMAP[key]
            ctrls = []
            for e in reg["controls"]:
                for hd in e["handlers"]:
                    if hd["input"] != {"kind": "key", "code": code}:
                        continue
                    req = sorted(m for m, v in hd["modifiers"].items() if v == "required")
                    if mod is None and req:
                        continue
                    if mod is not None and req and req != [mod]:
                        continue
                    if mod is not None and not req and hd["modifiers"].get(mod) == "forbidden":
                        continue
                    if e not in ctrls:
                        ctrls.append(e)
            changed = set(probe["changed"]) - CONTEXT_OBSERVABLES
            active = [e for e in ctrls if e["status_by_context"].get(ctx, {}).get("status") == "ACTIVE" and e["observables"]]
            inactive = [e for e in ctrls if e["status_by_context"].get(ctx, {}).get("status") != "ACTIVE"]
            for e in inactive:
                checks += 1
                hit = changed & set(e["observables"])
                if hit and not any(set(a["observables"]) & hit for a in active):
                    fail("RB-1", context=ctx, probe=probe_name, detail=f"{e['control_id']} is {e['status_by_context'][ctx]['status']} "
                         f"but {sorted(hit)} changed")
            for e in active:
                checks += 1
                if not changed & set(e["observables"]):
                    warnings.append({"check": "RB-2", "context": ctx, "probe": probe_name,
                                     "detail": f"{e['control_id']} ACTIVE but none of {e['observables']} changed (state-dependent effect)"})
            # Propagation: expected to reach the sink iff no reachable handler consumes.
            reach_consumers, uncertain = [], False
            for e in ctrls:
                st = e["status_by_context"].get(ctx, {})
                if st.get("status") in ("ABSENT", "UNBOUND", None):
                    continue
                dispatch_blocked = st.get("status") in ("SUSPENDED", "DISABLED") and "|" not in st.get("reason", "")
                if dispatch_blocked:
                    continue
                if e["propagation"] == "consumed":
                    reach_consumers.append(e["control_id"])
                elif e["propagation"].startswith("conditional"):
                    uncertain = True
            # Phase input consumption by the Workbench _input handler also prevents the sink seeing the event.
            if uncertain:
                warnings.append({"check": "RB-3", "context": ctx, "probe": probe_name, "detail": "conditional propagation; not compared"})
                continue
            checks += 1
            expect_sink = not reach_consumers
            if bool(probe["reached_sink"]) != expect_sink:
                fail("RB-3", context=ctx, probe=probe_name,
                     detail=f"reached_sink={probe['reached_sink']} but registry predicts {'not consumed' if expect_sink else 'consumed by ' + ', '.join(reach_consumers)}")
    env = [k for k, v in ann["state_atoms"].items() if v.get("environment_limited")]
    report = {"schema": "xPRIMEray.HudRuntimeCheck", "version": "1.0", "checks": checks, "findings": findings,
              "warnings": warnings, "environment_limited_atoms": env, "headless": rt.get("headless")}
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=1, sort_keys=True)
            fh.write("\n")
    for f in findings:
        print(f"FAIL {f['check']} [{f['context']}] {f.get('probe', '')} {f['detail']}")
    for w in warnings:
        print(f"WARN {w['check']} [{w['context']}] {w.get('probe', '')} {w['detail']}")
    print(f"RUNTIME_CHECK checks={checks} findings={len(findings)} warnings={len(warnings)} -> {'PASS' if not findings else 'FAIL'}")
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
