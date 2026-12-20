"""Contact-authority-aware analysis of three REACH-R1B diagnostic rungs."""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_capture import load_json, verify_capture

BACKDROP_CODE = 15
DOT_CODES = set(range(15))
OUTCOME_NAMES = {
    0: "Unprocessed", 1: "HitGeometry", 2: "BackgroundResolved",
    3: "MaxStepsExhausted", 4: "StoppedEarlyAbsorbed", 5: "NumericalFailure",
}


def read_i32_array(path: Path, count: int) -> tuple[int, ...]:
    data = path.read_bytes()
    if len(data) != count * 4:
        raise ValueError(f"{path}: byte length {len(data)} != {count * 4}")
    return tuple(v[0] for v in struct.iter_unpack("<i", data))


def analyze_cap(cap_dir: Path) -> dict:
    meta = verify_capture(cap_dir)
    width, height = meta["film_size"]
    pixels = width * height
    target = (cap_dir / "film_hit_target.bin").read_bytes()
    outcomes = (cap_dir / "portable" / "outcomes.bin").read_bytes()
    contacts = read_i32_array(cap_dir / "portable" / "contact_counts.bin", pixels)
    formal = meta["formal"]

    dot_contact = sum(target[i] in DOT_CODES and contacts[i] > 0 for i in range(pixels))
    backdrop_contact = sum(target[i] == BACKDROP_CODE and contacts[i] > 0 for i in range(pixels))
    dot_bg = sum(target[i] in DOT_CODES and contacts[i] == 0 and outcomes[i] == 2 for i in range(pixels))
    backdrop_bg = sum(target[i] == BACKDROP_CODE and contacts[i] == 0 and outcomes[i] == 2 for i in range(pixels))
    outcome_counts = {}
    for value in outcomes:
        name = OUTCOME_NAMES.get(value, f"Unknown_{value}")
        outcome_counts[name] = outcome_counts.get(name, 0) + 1

    return {
        "authority": "diagnostic-only",
        "label": meta["label"],
        "film_size": [width, height],
        "commit": meta["engine_commit"],
        "source_state": meta["source_tree_state"],
        "source_fingerprint_sha256": meta["source_fingerprint_sha256"],
        "dll_sha256": meta["dll_sha256"],
        "scene_path": meta["scene_path"],
        "steps": meta["effective_after_formal"]["rbr"]["StepsPerRay"],
        "step_length": meta["effective_after_formal"]["rbr"]["StepLength"],
        "formal_state": formal["state"],
        "formal_generation": formal["generation"],
        "sealed_generation": formal["sealed_generation"],
        "formal_policy_sha256": formal["formal_policy_sha256"],
        "query_dataset_sha256": formal["query_dataset_sha256"],
        "query_count": formal["query_count"],
        "elapsed_s": formal["elapsed_us"] / 1_000_000,
        "dot_px_contact": dot_contact,
        "backdrop_px_contact": backdrop_contact,
        "dot_bg_no_contact": dot_bg,
        "backdrop_bg_no_contact": backdrop_bg,
        "outcomes": outcome_counts,
        "_target": target,
        "_contacts": contacts,
    }


def _classify(target: int, contacts: int) -> str:
    if contacts > 0:
        if target in DOT_CODES:
            return "dot_contact"
        if target == BACKDROP_CODE:
            return "backdrop_contact"
        return "other_contact"
    if target == 255:
        return "no_hit"
    if target == BACKDROP_CODE:
        return "backdrop_unconfirmed"
    if target in DOT_CODES:
        return "dot_unconfirmed"
    return "unknown"


def transitions(left: dict, right: dict) -> dict[str, int]:
    if left["film_size"] != right["film_size"]:
        raise ValueError("cannot compare different film dimensions")
    result = {}
    for target_a, contacts_a, target_b, contacts_b in zip(
            left["_target"], left["_contacts"], right["_target"], right["_contacts"], strict=True):
        key = f"{_classify(target_a, contacts_a)}->{_classify(target_b, contacts_b)}"
        result[key] = result.get(key, 0) + 1
    return result


def compare_expected(observed: dict, expected: dict) -> dict:
    fields = expected.get("fields", expected)
    result = {}
    for key, wanted in fields.items():
        if key.startswith("_"):
            continue
        result[key] = {"expected": wanted, "observed": observed.get(key), "match": observed.get(key) == wanted}
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("pilot_dir", help="contains reference/ and extended/")
    parser.add_argument("intermediate_dir", help="contains intermediate/")
    parser.add_argument("--out-json")
    parser.add_argument("--expected-json", help="optional versioned expectation fixture; never inferred from captures")
    args = parser.parse_args()
    pilot = Path(args.pilot_dir)
    intermediate = Path(args.intermediate_dir)
    paths = {
        "reference": pilot / "reference" / "cap",
        "intermediate": intermediate / "intermediate" / "cap",
        "extended": pilot / "extended" / "cap",
    }
    try:
        results = {label: analyze_cap(path) for label, path in paths.items()}
        expected_steps = {"reference": 350, "intermediate": 525, "extended": 700}
        for label, result in results.items():
            if result["label"] != label:
                raise ValueError(f"rung label mismatch: directory={label} metadata={result['label']}")
            if result["steps"] != expected_steps[label]:
                raise ValueError(f"rung step ordering mismatch: {label}={result['steps']}")
            if len(result["query_dataset_sha256"]) != 64:
                raise ValueError(f"rung query dataset identity unavailable: {label}")
        identities = {(v["commit"], v["source_fingerprint_sha256"], v["dll_sha256"],
                       v["scene_path"], tuple(v["film_size"]))
                      for v in results.values()}
        if len(identities) != 1:
            raise ValueError("rungs do not share source, DLL, scene, and film identity")
        results["transitions_reference_to_intermediate"] = transitions(results["reference"], results["intermediate"])
        results["transitions_intermediate_to_extended"] = transitions(results["intermediate"], results["extended"])
        results["transitions_reference_to_extended"] = transitions(results["reference"], results["extended"])

        mismatch = False
        if args.expected_json:
            fixture = load_json(Path(args.expected_json))
            if fixture.get("authority") != "versioned-diagnostic-expectation":
                raise ValueError("expectation fixture lacks explicit diagnostic authority")
            for label in ("reference", "intermediate", "extended"):
                comparison = compare_expected(results[label], fixture.get("rungs", {}).get(label, {}))
                results[label]["expected_comparison"] = comparison
                mismatch |= any(not item["match"] for item in comparison.values())

        for value in results.values():
            if isinstance(value, dict):
                value.pop("_target", None)
                value.pop("_contacts", None)
        if args.out_json:
            Path(args.out_json).write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print("REACH_R1B_ANALYSIS PASS authority=diagnostic-only")
        for label in ("reference", "intermediate", "extended"):
            r = results[label]
            print(f"{label}: steps={r['steps']} contacts={r['dot_px_contact'] + r['backdrop_px_contact']} "
                  f"queries={r['query_count']} film={r['film_size'][0]}x{r['film_size'][1]}")
        return 3 if mismatch else 0
    except Exception as exc:
        print(f"REACH_R1B_ANALYSIS FAIL: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
