"""DOE-R1B paired comparator and fail-closed acceptance for the three-run pilot.

Verdicts:
  INVALID       the evidence cannot be trusted or is not the preregistered experiment.
  INCONCLUSIVE  trustworthy evidence that does not support the prespecified contrast.
  PASS          every preregistered gate held. It is a diagnostic sensitivity result for this fixture only.

Pixels are paired observations inside one run, never independent replicates.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import pilot_contract as contract  # noqa: E402
from verify_capture import load_json, verify_rung  # noqa: E402

# The engine's own cap test: RayBeamRenderer.cs classifies MaxDistance when traveled >= maxDistance - 1e-4f.
CAP_EPSILON = 1e-4
FLOAT_SENTINEL = 0xffffffff
# TransportDispositionV1 (src/XPrimeRay.ObserverInstrumentation/TransportDispositionObservationMapV1.cs)
DISPOSITIONS = ("Incomplete", "FaultNumericalOrQuery", "FirstContactObserved_Unqualified", "AbsorbedAtSample",
                "SegmentCapacityTruncated", "NoProbePerformed", "NoContact_BudgetExhausted",
                "NoContact_RangeExhausted")
CLASS_OF = {1: "fault", 2: "contact", 3: "absorbed", 4: "truncated", 5: "no_probe"}
BUDGET, RANGE = 6, 7
# directory, file, struct code
PLANES = (
    ("disposition", "transport_status.bin", "B"), ("disposition", "transport_disposition.bin", "B"),
    ("disposition", "traveled_bits.bin", "I"), ("disposition", "steps_integrated.bin", "i"),
    ("disposition", "question_count.bin", "i"), ("disposition", "queried_chord_bits.bin", "I"),
    ("disposition", "max_unqueried_gap_bits.bin", "I"), ("disposition", "first_contact_step.bin", "i"),
    ("disposition", "remaps_before_first_contact.bin", "i"), ("portable", "outcomes.bin", "B"),
    ("portable", "contact_counts.bin", "i"), ("portable", "effort_valid.bin", "B"),
    ("portable", "final_step_counts.bin", "i"), ("portable", "policy_max_steps.bin", "i"),
    ("", "film_hit_target.bin", "B"), ("", "film_hit_position_f32x3.bin", "I"),
)
EXECUTION_KEYS = {"os", "display_server", "processor_name", "processor_count"}


class Invalid(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Invalid(message)


def as_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def read_plane(path: Path, code: str, count: int) -> list[int]:
    data = path.read_bytes()
    require(len(data) == count * struct.calcsize("<" + code), f"plane byte length mismatch: {path.name}")
    return list(struct.unpack(f"<{count}{code}", data))


def _matches(observed, wanted, float32: bool) -> bool:
    if type(observed) is not type(wanted):
        return False
    return contract.float32(observed) == contract.float32(wanted) if float32 else observed == wanted


# (harness key, effective group, effective key)
APPLIED = {
    "steps": ("StepsPerRay", "rbr", "StepsPerRay"), "step_length": ("StepLength", "rbr", "StepLength"),
    "min_step": ("MinStepLength", "rbr", "MinStepLength"), "max_step": ("MaxStepLength", "rbr", "MaxStepLength"),
    "max_distance": ("MaxDistance", "film", "MaxDistance"), "auto_range": ("AutoRangeDepth", "film", "AutoRangeDepth"),
    "field": ("FieldEnabled", "field", "Enabled"),
}
PINNED_EFFECTIVE = (
    ("film", "UseFieldGrid", False), ("film", "PixelStride", 1), ("film", "RecordFormalTransportLedger", True),
    ("film", "UpdateEveryFrame", False), ("film", "AutoRangeDepth", False), ("rbr", "UseIntegratedField", True),
    ("rbr", "UpdateEveryFrame", False), ("field", "Enabled", True),
)


def check_settings(meta: dict, settings: dict, scale: float, role: str) -> None:
    fixed = {"RecordFormalTransportLedger": True, "RenderStepMaxMs": 600000, "UpdateEveryFrame_LIVE": False}
    requested = meta.get("requested")
    require(isinstance(requested, dict), f"{role}: requested settings missing")
    require(set(requested) == {a[0] for a in APPLIED.values()} | set(fixed) | {"FilmResolutionScale"},
            f"{role}: requested setting set differs from the pilot recipe")
    for key, wanted in fixed.items():
        require(_matches(requested[key], wanted, False), f"{role}: requested {key}={requested[key]!r}")
    require(_matches(requested["FilmResolutionScale"], scale, True), f"{role}: requested film scale differs")
    effective = meta.get("effective_after_formal", {})
    require(_matches(effective.get("film", {}).get("FilmResolutionScale"), scale, True),
            f"{role}: effective film scale differs")
    for name, (key, group, applied) in APPLIED.items():
        float32 = name in contract.FLOAT_SETTINGS
        # Floats compare at binary32 precision: that is what the engine holds, and Godot's JSON writer rounds doubles.
        require(_matches(requested[key], settings[name], float32), f"{role}: requested {name} differs from manifest")
        require(_matches(effective.get(group, {}).get(applied), settings[name], float32),
                f"{role}: effective {name}={effective.get(group, {}).get(applied)!r} disagrees with {settings[name]!r}")
    for group, key, wanted in PINNED_EFFECTIVE:
        require(_matches(effective.get(group, {}).get(key), wanted, False),
                f"{role}: {group}.{key} must be {wanted!r}")


def uncontrolled_settings(meta: dict) -> str:
    """Every recorded readback except the treatment. Readbacks are a consistency check, not consumption evidence."""
    groups = {}
    for stage in ("authored", "selected_before_formal", "effective_after_formal"):
        value = json.loads(json.dumps(meta.get(stage)))
        require(isinstance(value, dict) and isinstance(value.get("film"), dict), f"{stage} readback missing")
        if stage != "authored":
            value["film"].pop("MaxDistance", None)
        groups[stage] = value
    return json.dumps(groups, sort_keys=True)


def load_run(root: Path, doc: dict, settings: dict, sha: str, index: int) -> dict:
    run, role = doc["runs"][index], contract.ROLES[index]
    run_dir = root / run["run_id"]
    rung = run_dir / role
    require(not list(run_dir.glob("FAILED*")) and not (rung / "FAILED.json").exists(), f"{role}: run is marked failed")
    require((rung / "COMPLETE.json").is_file(), f"{role}: no completion record")
    try:
        meta = verify_rung(rung / "cap")
    except Exception as exc:
        raise Invalid(f"{role}: capture verification failed: {exc}") from exc
    record = load_json(run_dir / "RUN.json")
    require(record == {"run_id": run["run_id"], "prereg_sha256": sha, "role": role, "order_index": index},
            f"{role}: run record does not match its preregistered position")
    binding = {"root": str(root.resolve()), "run_id": run["run_id"], "prereg_sha256": sha,
               "cell_id": role, "replicate_id": role}
    require(meta["campaign_binding"] == binding and meta.get("label") == role,
            f"{role}: capture is bound to a different run")

    expected = doc["expected"]
    require(meta["engine_commit"] == expected["commit"], f"{role}: source commit differs")
    require(meta["source_fingerprint_sha256"] == expected["source_fingerprint_sha256"],
            f"{role}: source fingerprint differs")
    require(meta["source_tree_state"] == "clean", f"{role}: source tree is not clean")
    require(meta["dll_sha256"] == expected["dll_sha256"], f"{role}: DLL differs")
    require(meta["dll_validation"] == "expected_sha256", f"{role}: DLL was not checked against an expected hash")
    version = meta.get("godot_version")
    require(isinstance(version, dict) and version.get("string") == expected["godot_version"],
            f"{role}: Godot version differs")
    sealed = meta.get("sealed_identity")
    require(isinstance(sealed, dict) and set(sealed) == {"field_source_content_sha256", "frozen_field_source_content_sha256",
                                                         "loaded_module_mvid"}, f"{role}: sealed identity missing")
    require(sealed["loaded_module_mvid"] == expected["dll_mvid"], f"{role}: loaded assembly is not the expected build")
    identity = doc["identity"]
    for key in ("field_source_content_sha256", "frozen_field_source_content_sha256"):
        require(sealed[key] == identity["field_digest"], f"{role}: sealed field digest differs")
    execution = meta.get("execution_profile")
    require(isinstance(execution, dict) and set(execution) == EXECUTION_KEYS | {"pid", "start_unix_time"},
            f"{role}: execution profile missing")

    width, height = doc["film"]["size"]
    require(meta["film_size"] == [width, height], f"{role}: film size differs")
    manifest = load_json(rung / "cap" / "disposition" / "transport_disposition_manifest.json")
    acquisition = manifest.get("acquisition", {})
    for key in ("geometry_snapshot_sha256", "frozen_boundary_content_sha256", "boundary_execution_authority_sha256"):
        require(acquisition.get(key) == identity[key], f"{role}: sealed {key} differs")
    pose = acquisition.get("camera_pose_raw_u32")
    require(pose == identity["camera_pose_raw_u32"], f"{role}: sealed camera pose differs")
    require(type(acquisition.get("film_stride")) is int and acquisition["film_stride"] == 1,
            f"{role}: sealed film stride is not 1")
    require(manifest.get("recorder", {}).get("enabled") is True, f"{role}: recorder was not enabled")
    check_settings(meta, settings[role], doc["film"]["resolution_scale"], role)

    pixels = width * height
    planes = {}
    for directory, name, code in PLANES:
        count = pixels * 3 if name == "film_hit_position_f32x3.bin" else pixels
        planes[name] = read_plane(rung / "cap" / directory / name, code, count)
    status, disposition = planes["transport_status.bin"], planes["transport_disposition.bin"]
    bits = planes["traveled_bits.bin"]
    incomplete = sum(1 for i in range(pixels) if status[i] != 0 or bits[i] == FLOAT_SENTINEL or disposition[i] == 0)
    require(incomplete == 0, f"{role}: {incomplete} pixels are incomplete or carry the unavailable sentinel")
    require(all(d < len(DISPOSITIONS) for d in disposition), f"{role}: unknown disposition code")
    progress = [as_float(b) for b in bits]
    cap = settings[role]["max_distance"]
    bad = sum(1 for v in progress if not (v >= 0.0 and v <= cap + CAP_EPSILON))
    require(bad == 0, f"{role}: {bad} pixels have non-finite, negative or beyond-cap progress")
    off_cap = sum(1 for i in range(pixels) if disposition[i] == RANGE and abs(progress[i] - cap) > CAP_EPSILON)
    require(off_cap == 0, f"{role}: {off_cap} range-exhausted pixels did not stop at the requested cap; "
                          "the acquisition did not consume the requested horizon")
    return {"role": role, "meta": meta, "planes": planes, "progress": progress, "acquisition": acquisition,
            "dir": run_dir, "bytes": sum(f.stat().st_size for f in run_dir.rglob("*") if f.is_file())}


def summary(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    n = len(ordered)
    median = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    return {"n": n, "min": ordered[0], "median": median, "max": ordered[-1], "mean": sum(ordered) / n,
            "mean_abs": sum(abs(v) for v in ordered) / n,
            "negative": sum(1 for v in ordered if v < 0), "zero": sum(1 for v in ordered if v == 0),
            "positive": sum(1 for v in ordered if v > 0)}


def transitions(before: list[int], after: list[int], names=None) -> dict:
    label = (lambda v: names[v]) if names else str
    return {f"{label(a)} -> {label(b)}": n for (a, b), n in sorted(Counter(zip(before, after)).items())}


def paired(base: dict, variant: dict, domain: list[int]) -> dict:
    def diff(name, decode=None):
        values = []
        for i in domain:
            a, b = base["planes"][name][i], variant["planes"][name][i]
            if decode is as_float and FLOAT_SENTINEL in (a, b):
                continue
            if decode is None and (a < 0 or b < 0):
                continue
            values.append((decode or float)(b) - (decode or float)(a))
        return summary(values)

    def pick(run, name):
        return [run["planes"][name][i] for i in domain]

    return {
        "pixels": len(domain),
        "progress_difference_scene_units": summary([variant["progress"][i] - base["progress"][i] for i in domain]),
        "disposition_transitions": transitions(pick(base, "transport_disposition.bin"),
                                               pick(variant, "transport_disposition.bin"), DISPOSITIONS),
        "formal_outcome_transitions": transitions(pick(base, "outcomes.bin"), pick(variant, "outcomes.bin")),
        "contact_count_transitions": transitions(pick(base, "contact_counts.bin"), pick(variant, "contact_counts.bin")),
        "steps_integrated_difference": diff("steps_integrated.bin"),
        "question_count_difference": diff("question_count.bin"),
        "queried_chord_difference": diff("queried_chord_bits.bin", as_float),
        "max_unqueried_gap_difference": diff("max_unqueried_gap_bits.bin", as_float),
        "diagnostic_target_class_changes": sum(1 for i in domain if base["planes"]["film_hit_target.bin"][i]
                                               != variant["planes"]["film_hit_target.bin"][i]),
    }


def analyse(doc: dict, settings: dict, runs: dict) -> dict:
    """Numerical comparison of three already-validated runs."""
    a1, b, a2 = (runs[r] for r in contract.ROLES)
    width, height = doc["film"]["size"]
    pixels = width * height
    classes = doc["analysis"]["classes"]
    short_cap = doc["treatment"]["short"]

    present = Counter()
    excluded = set()
    for run in (a1, b, a2):
        for i, code in enumerate(run["planes"]["transport_disposition.bin"]):
            name = CLASS_OF.get(code)
            if name and classes[name] != "include":
                present[name] += 1
                require(classes[name] != "invalidate", f"{run['role']}: a {name} pixel invalidates this preregistration")
                excluded.add(i)
    primary = [i for i in range(pixels) if i not in excluded]
    stratum = [i for i in primary if a1["progress"][i] > short_cap + CAP_EPSILON
               and a2["progress"][i] > short_cap + CAP_EPSILON]
    engaged = [i for i in stratum if abs(b["progress"][i] - short_cap) <= CAP_EPSILON]

    repeat_differences = {name: sum(1 for x, y in zip(a1["planes"][name], a2["planes"][name]) if x != y)
                          for name in a1["planes"]}
    budget = {}
    for run in (a1, b, a2):
        steps, cap = settings[run["role"]]["steps"], settings[run["role"]]["max_distance"]
        budget[run["role"]] = sum(
            1 for i in primary
            if run["planes"]["transport_disposition.bin"][i] == BUDGET
            or (run["planes"]["steps_integrated.bin"][i] >= steps + 1 and run["progress"][i] < cap - CAP_EPSILON))

    inconclusive = []
    differing = {k: v for k, v in repeat_differences.items() if v}
    if differing:
        inconclusive.append(f"A1/A2 repeatability failed: {differing}")
    if not primary:
        inconclusive.append("the primary analysis mask is empty")
    fraction = len(engaged) / len(primary) if primary else 0.0
    if len(engaged) < doc["analysis"]["min_engaged_pixels"] or fraction < doc["analysis"]["min_engaged_fraction"]:
        inconclusive.append(f"insufficient cap engagement: {len(engaged)} pixels ({fraction:.6f} of the primary mask)")
    if any(budget.values()):
        inconclusive.append(f"the step budget binds on the primary mask: {budget}")
    # On the stratum "B lower" already follows from the cap checks, so the direction is also tested on the whole
    # primary mask: a shorter cap must never lengthen recorded progress.
    for base in (a1, a2):
        not_lower = sum(1 for i in stratum if not b["progress"][i] < base["progress"][i])
        longer = sum(1 for i in primary if b["progress"][i] > base["progress"][i] + CAP_EPSILON)
        if not_lower or longer:
            inconclusive.append(f"expected direction failed against {base['role']}: {not_lower} engagement-stratum "
                                f"pixels not lower, {longer} primary pixels longer under B")

    return {
        "verdict": "INCONCLUSIVE" if inconclusive else "PASS",
        "reasons": inconclusive,
        "denominators": {
            "film_pixels": pixels, "finite_complete_pixels": pixels, "missing": 0, "sentinel": 0, "invalid": 0,
            "excluded_by_class": dict(present), "primary_pixels": len(primary),
            "cap_engagement_stratum": len(stratum), "engaged_pixels": len(engaged),
            "engaged_fraction_of_primary": fraction,
        },
        "range_cap_engagement_counts": {r: sum(1 for d in runs[r]["planes"]["transport_disposition.bin"] if d == RANGE)
                                        for r in contract.ROLES},
        "step_budget_binding_on_primary": budget,
        "disposition_counts": {r: {DISPOSITIONS[k]: v for k, v in sorted(Counter(
            runs[r]["planes"]["transport_disposition.bin"]).items())} for r in contract.ROLES},
        "repeat_A1_A2_differing_values": repeat_differences,
        "complete_valid_domain": {"B_minus_A1": paired(a1, b, list(range(pixels))),
                                  "B_minus_A2": paired(a2, b, list(range(pixels)))},
        "primary_mask": {"B_minus_A1": paired(a1, b, primary), "B_minus_A2": paired(a2, b, primary)},
        "cap_engagement_stratum": {"B_minus_A1": paired(a1, b, stratum), "B_minus_A2": paired(a2, b, stratum)},
        "cost": {r: {k: runs[r]["meta"]["formal"].get(k) for k in (
            "elapsed_us", "process_frames", "physics_frames", "query_count", "raw_query_count",
            "work_unit_commits", "work_unit_replacements")} for r in contract.ROLES},
    }


def evaluate(root: Path, manifest_path: Path, sha: str) -> dict:
    result = {"schema": "xprimeray.doe-r1b.result.v1", "prereg_sha256": sha, "authority": "diagnostic-only",
              "replicates": "one B process; pixels are paired observations, not replicates"}
    try:
        doc, settings = contract.load_manifest(manifest_path, sha)
        root = Path(root).resolve(strict=True)
        runs = {}
        for index, role in enumerate(contract.ROLES):
            runs[role] = load_run(root, doc, settings, sha, index)
        a1, b, a2 = (runs[r] for r in contract.ROLES)

        starts = [runs[r]["meta"]["execution_profile"]["start_unix_time"] for r in contract.ROLES]
        require(all(type(v) is float for v in starts) and starts[0] < starts[1] < starts[2],
                "runs did not execute in the order A1, B, A2")
        require(len({(runs[r]["meta"]["execution_profile"]["pid"], s)
                     for r, s in zip(contract.ROLES, starts)}) == 3, "runs do not come from independent processes")
        for other in (b, a2):
            for key in sorted(EXECUTION_KEYS):
                require(other["meta"]["execution_profile"][key] == a1["meta"]["execution_profile"][key],
                        f"{other['role']}: execution profile {key} drifted")
            require(other["meta"]["godot_version"] == a1["meta"]["godot_version"], f"{other['role']}: runtime drifted")
            require(uncontrolled_settings(other["meta"]) == uncontrolled_settings(a1["meta"]),
                    f"{other['role']}: an uncontrolled setting differs from A1")
        policy = {r: runs[r]["meta"]["formal"]["formal_policy_sha256"] for r in contract.ROLES}
        require(policy["A1"] == policy["A2"], "A1 and A2 sealed different Formal policies")
        require(policy["B"] != policy["A1"], "B sealed the same Formal policy as A1: the treatment was not consumed")

        limits = doc["resources"]
        for run in runs.values():
            require(run["bytes"] <= limits["max_output_bytes_per_run"], f"{run['role']}: output ceiling exceeded")
            frames = run["meta"]["formal"]["process_frames"]
            require(type(frames) is int and frames <= limits["max_engine_frames"], f"{run['role']}: frame ceiling exceeded")
        require(sum(r["bytes"] for r in runs.values()) <= limits["max_output_bytes_total"],
                "aggregate output ceiling exceeded")

        result.update(analyse(doc, settings, runs))
        result["identity"] = {
            "expected": doc["expected"], "sealed": doc["identity"], "formal_policy_sha256": policy,
            "query_dataset_sha256": {r: runs[r]["meta"]["formal"]["query_dataset_sha256"] for r in contract.ROLES},
            "A1_A2_query_dataset_equal": a1["meta"]["formal"]["query_dataset_sha256"]
            == a2["meta"]["formal"]["query_dataset_sha256"],
            "treatment": doc["treatment"], "campaign_id": doc["campaign_id"],
        }
        if not result["identity"]["A1_A2_query_dataset_equal"]:
            result["verdict"] = "INCONCLUSIVE"
            result["reasons"].append("A1 and A2 issued different query datasets")
    except Exception as exc:  # every unexpected condition is a refusal, never a pass
        result.update(verdict="INVALID", reasons=[f"{type(exc).__name__}: {exc}"])
    return result


def report(result: dict) -> str:
    lines = [f"# DOE-R1B pilot comparison: {result['verdict']}", "",
             "Diagnostic sensitivity of this implementation in one fixture. Not a convergence, accuracy or "
             "physical-transport claim. Pixels are not independent replicates.", ""]
    lines += [f"- {reason}" for reason in result["reasons"]] or ["- All preregistered gates held."]
    if "denominators" not in result:
        return "\n".join(lines) + "\n"
    lines += ["", "## Denominators", ""] + [f"- {k}: {v}" for k, v in result["denominators"].items()]
    lines += ["", "## Progress difference (scene units)", "",
              "| Domain | Pair | n | min | median | max | mean |", "|---|---|---:|---:|---:|---:|---:|"]
    for domain in ("complete_valid_domain", "primary_mask", "cap_engagement_stratum"):
        for pair, data in result[domain].items():
            s = data["progress_difference_scene_units"]
            cells = [f"{s[k]:.9g}" if k in s else "-" for k in ("min", "median", "max", "mean")]
            lines.append(f"| {domain} | {pair} | {s['n']} | " + " | ".join(cells) + " |")
    for title, key in (("Disposition counts", "disposition_counts"), ("Range-exhausted pixels", "range_cap_engagement_counts"),
                       ("Step-budget binding (primary mask)", "step_budget_binding_on_primary"),
                       ("A1 versus A2 differing values", "repeat_A1_A2_differing_values"), ("Cost", "cost")):
        lines += ["", f"## {title}", "", "```json", json.dumps(result[key], indent=2), "```"]
    for domain in ("complete_valid_domain", "primary_mask", "cap_engagement_stratum"):
        lines += ["", f"## Transitions and diagnostics: {domain}", "", "```json",
                  json.dumps(result[domain], indent=2), "```"]
    lines += ["", "Diagnostic target-class changes are not wrong-object findings. PNG colours are not measurements."]
    return "\n".join(lines) + "\n"


def write_outputs(result: dict, out: Path) -> None:
    out = Path(out)
    out.mkdir(parents=True)  # never overwrite an earlier analysis
    (out / ".gdignore").write_bytes(b"")
    (out / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "report.md").write_text(report(result), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify and compare a DOE-R1B three-run pilot. Runs nothing.")
    parser.add_argument("--root", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", required=True, help="new directory outside the campaign root")
    args = parser.parse_args(argv)
    out, root = Path(args.out).resolve(), Path(args.root).resolve()
    if out == root or root in out.parents:
        print("DOE_R1B FAIL: --out must be outside the campaign root", file=sys.stderr)
        return 2
    result = evaluate(root, Path(args.manifest), args.manifest_sha256)
    write_outputs(result, out)
    print(f"DOE_R1B {result['verdict']}")
    return {"PASS": 0, "INCONCLUSIVE": 1, "INVALID": 2}[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
