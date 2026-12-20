"""Two-rung compatibility analysis using sealed contact counts as authority."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_three_rungs import analyze_cap, transitions


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("pilot_dir", help="contains reference/cap and extended/cap")
    parser.add_argument("--out-json")
    args = parser.parse_args()
    root = Path(args.pilot_dir)
    try:
        reference = analyze_cap(root / "reference" / "cap")
        extended = analyze_cap(root / "extended" / "cap")
        if reference["label"] != "reference" or extended["label"] != "extended":
            raise ValueError("rung directory/metadata label mismatch")
        if reference["steps"] != 350 or extended["steps"] != 700:
            raise ValueError("rung step ordering mismatch")
        if len(reference["query_dataset_sha256"]) != 64 or len(extended["query_dataset_sha256"]) != 64:
            raise ValueError("rung query dataset identity unavailable")
        left_identity = (reference["commit"], reference["source_fingerprint_sha256"],
                         reference["dll_sha256"], reference["scene_path"],
                         reference["film_size"])
        right_identity = (extended["commit"], extended["source_fingerprint_sha256"],
                          extended["dll_sha256"], extended["scene_path"],
                          extended["film_size"])
        if left_identity != right_identity:
            raise ValueError("rungs do not share source, DLL, scene, and film identity")
        result = {
            "authority": "diagnostic-only",
            "reference": reference,
            "extended": extended,
            "transitions_reference_to_extended": transitions(reference, extended),
        }
        for value in (reference, extended):
            value.pop("_target", None)
            value.pop("_contacts", None)
        if args.out_json:
            Path(args.out_json).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print("REACH_R1B_PILOT_ANALYSIS PASS authority=diagnostic-only")
        return 0
    except Exception as exc:
        print(f"REACH_R1B_PILOT_ANALYSIS FAIL: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
