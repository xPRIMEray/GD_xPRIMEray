"""Fail-closed structural verifier for REACH-R1B diagnostic captures."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

CONTRACT_ID = "xprimeray.reach-r1b.diagnostic-capture.v1"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")


def _object_no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON member: {key}")
        result[key] = value
    return result


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_object_no_duplicates)


def _require_file(path: Path, size: int | None = None) -> None:
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"missing or non-regular file: {path}")
    actual = path.stat().st_size
    if actual <= 0 or (size is not None and actual != size):
        raise ValueError(f"invalid byte length: {path} got={actual} expected={size}")


def verify_capture(cap_dir: Path, *, expected_commit: str | None = None,
                   expected_label: str | None = None,
                   expected_source_fingerprint: str | None = None) -> dict:
    cap_dir = cap_dir.resolve(strict=True)
    meta_path = cap_dir / "meta.json"
    _require_file(meta_path)
    meta = load_json(meta_path)

    if meta.get("contract_id") != CONTRACT_ID or meta.get("authority") != "diagnostic-only":
        raise ValueError("wrong or missing diagnostic contract/authority")
    commit = str(meta.get("engine_commit", ""))
    fingerprint = str(meta.get("authored_diff_sha256", ""))
    if not HEX40.fullmatch(commit) or not HEX64.fullmatch(fingerprint):
        raise ValueError("invalid commit or source fingerprint")
    if expected_commit and commit != expected_commit:
        raise ValueError("commit mismatch")
    if expected_label and meta.get("label") != expected_label:
        raise ValueError("label mismatch")
    if expected_source_fingerprint and fingerprint != expected_source_fingerprint:
        raise ValueError("source fingerprint mismatch")
    if meta.get("source_tree_state") not in {"clean", "dirty"}:
        raise ValueError("invalid source state")

    dims = meta.get("film_size")
    if not (isinstance(dims, list) and len(dims) == 2 and
            all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in dims)):
        raise ValueError("invalid film dimensions")
    width, height = dims
    pixels = width * height
    domain = meta.get("pixel_domain", {})
    if domain.get("width") != width or domain.get("height") != height or domain.get("index") != "row-major:y*width+x":
        raise ValueError("pixel-domain mismatch")

    formal = meta.get("formal", {})
    if formal.get("state") != "complete" or formal.get("processed_pixels") != pixels or formal.get("total_pixels") != pixels:
        raise ValueError("incomplete Formal acquisition")
    if not formal.get("contact_replay_complete") or not formal.get("probe_view_available"):
        raise ValueError("sealed contact/probe evidence unavailable")
    if formal.get("generation") != formal.get("sealed_generation"):
        raise ValueError("generation/seal mismatch")

    _require_file(cap_dir / "film.png")
    _require_file(cap_dir / "film_hit_target.bin", pixels)
    _require_file(cap_dir / "film_hit_position_f32x3.bin", pixels * 3 * 4)
    portable = cap_dir / "portable"
    _require_file(portable / "manifest.json")
    _require_file(portable / "contact_counts.bin", pixels * 4)
    _require_file(portable / "outcomes.bin", pixels)
    _require_file(portable / "effort_valid.bin", pixels)
    _require_file(portable / "final_step_counts.bin", pixels * 4)
    _require_file(portable / "policy_max_steps.bin", pixels * 4)
    return meta


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("capture")
    parser.add_argument("--expected-commit")
    parser.add_argument("--expected-label")
    parser.add_argument("--expected-source-fingerprint")
    args = parser.parse_args()
    try:
        meta = verify_capture(Path(args.capture), expected_commit=args.expected_commit,
                              expected_label=args.expected_label,
                              expected_source_fingerprint=args.expected_source_fingerprint)
    except Exception as exc:
        print(f"VERIFY_CAPTURE FAIL: {exc}", file=sys.stderr)
        return 2
    print(f"VERIFY_CAPTURE PASS label={meta['label']} film={meta['film_size'][0]}x{meta['film_size'][1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
