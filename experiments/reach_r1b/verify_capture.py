"""Fail-closed content verifier for REACH-R1B diagnostic captures."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

CONTRACT_ID = "xprimeray.reach-r1b.diagnostic-capture.v1"
SOURCE_FINGERPRINT_ALGORITHM = "reach-r1b-source-state-v2"
AUTHORED_DIFF_ALGORITHM = "reach-r1b-authored-diff-v1"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
PORTABLE_PLANES = {
    "outcomes.bin": 1,
    "contact_counts.bin": 4,
    "effort_valid.bin": 1,
    "final_step_counts.bin": 4,
    "policy_max_steps.bin": 4,
}
DISPOSITION_MANIFEST = "transport_disposition_manifest.json"
DISPOSITION_FILES = {
    "transport_status.bin", "transport_disposition.bin", "traveled_bits.bin",
    "steps_integrated.bin", "question_count.bin", "queried_chord_bits.bin",
    "max_unqueried_gap_bits.bin", "first_contact_step.bin",
    "remaps_before_first_contact.bin", "transport_disposition.png",
    "transport_disposition_legend.json",
}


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _png_dimensions(path: Path) -> tuple[int, int]:
    _require_file(path)
    with path.open("rb") as stream:
        header = stream.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise ValueError("film.png is not a PNG with an IHDR header")
    return struct.unpack(">II", header[16:24])


def _require_hash_record(directory: Path, name: str, record: object, expected_size: int | None = None) -> None:
    if not isinstance(record, dict):
        raise ValueError(f"missing hash record: {name}")
    path = directory / name
    stated_bytes = record.get("bytes")
    stated_hash = str(record.get("sha256", ""))
    if not isinstance(stated_bytes, int) or isinstance(stated_bytes, bool) or stated_bytes <= 0:
        raise ValueError(f"invalid byte count in hash record: {name}")
    if expected_size is not None and stated_bytes != expected_size:
        raise ValueError(f"manifest byte length mismatch: {name}")
    if not HEX64.fullmatch(stated_hash):
        raise ValueError(f"invalid SHA-256 in hash record: {name}")
    _require_file(path, stated_bytes)
    if _sha256(path) != stated_hash:
        raise ValueError(f"SHA-256 mismatch: {name}")


def _verify_portable(portable: Path, meta: dict, width: int, height: int) -> None:
    manifest_path = portable / "manifest.json"
    _require_file(manifest_path)
    manifest = load_json(manifest_path)
    pixels = width * height
    acquisition = manifest.get("acquisition", {})
    if (str(acquisition.get("state", "")).lower() != "complete" or
            acquisition.get("width") != width or acquisition.get("height") != height or
            acquisition.get("total_pixels") != pixels or acquisition.get("unprocessed") != 0):
        raise ValueError("portable acquisition dimensions/completion mismatch")
    generation = meta["formal"]["generation"]
    if acquisition.get("generation") != generation:
        raise ValueError("portable acquisition generation mismatch")
    proof = manifest.get("same_generation_proof", {})
    if (proof.get("assert_same_generation") is not True or
            proof.get("generation_at_export_start") != generation or
            proof.get("generation_at_export_end") != generation or
            proof.get("source_hashes_equal_before_after_mapping") is not True):
        raise ValueError("portable same-generation proof mismatch")
    for key in ("transport_requests_during_export", "render_steps_during_export",
                "selected_transport_during_export", "refinements_during_export", "resets_during_export"):
        if proof.get(key) != 0:
            raise ValueError(f"portable same-generation mutation count mismatch: {key}")
    engine = manifest.get("engine", {})
    scene = manifest.get("scene", {})
    provenance = manifest.get("runtime_provenance", {})
    if engine.get("engine_commit") != meta["engine_commit"]:
        raise ValueError("portable commit mismatch")
    if provenance.get("source_tree_state") != meta["source_tree_state"]:
        raise ValueError("portable source-state mismatch")
    if str(provenance.get("authored_diff_sha256", "")) != meta["authored_diff_sha256"]:
        raise ValueError("portable authored-diff mismatch")
    if provenance.get("formal_policy_sha256") != meta["formal"]["formal_policy_sha256"]:
        raise ValueError("portable formal-policy mismatch")
    if (scene.get("semantic_scene_id") != meta.get("semantic_scene_id") or
            scene.get("godot_scene_path") != meta.get("scene_path")):
        raise ValueError("portable scene identity mismatch")
    hashes = manifest.get("source_hashes", {})
    if not isinstance(hashes, dict) or set(hashes) != set(PORTABLE_PLANES):
        raise ValueError("portable source-hash plane set mismatch")
    for name, bytes_per_pixel in PORTABLE_PLANES.items():
        _require_hash_record(portable, name, hashes[name], pixels * bytes_per_pixel)


def _verify_disposition(directory: Path, meta: dict, width: int, height: int) -> None:
    manifest_path = directory / DISPOSITION_MANIFEST
    _require_file(manifest_path)
    manifest = load_json(manifest_path)
    if manifest.get("schema") != "TransportDispositionObservationMap-v1-le":
        raise ValueError("wrong disposition schema")
    source = manifest.get("source", {})
    if (source.get("engine_commit") != meta["engine_commit"] or
            source.get("tree_state") != meta["source_tree_state"] or
            str(source.get("authored_diff_sha256", "")) != meta["authored_diff_sha256"]):
        raise ValueError("disposition source identity mismatch")
    acquisition = manifest.get("acquisition", {})
    formal = meta["formal"]
    if (acquisition.get("width") != width or acquisition.get("height") != height or
            acquisition.get("capture_generation") != formal["generation"] or
            acquisition.get("formal_policy_sha256") != formal["formal_policy_sha256"] or
            acquisition.get("canonical_query_dataset_sha256") != formal["query_dataset_sha256"]):
        raise ValueError("disposition acquisition identity mismatch")
    artifacts = manifest.get("artifacts", {})
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("disposition artifact hashes unavailable")
    if not DISPOSITION_FILES.issubset(artifacts):
        raise ValueError("disposition required artifact set mismatch")
    for name in DISPOSITION_FILES:
        record = artifacts[name]
        if not isinstance(name, str) or not name or "/" in name or "\\" in name or name in {".", ".."}:
            raise ValueError("invalid disposition artifact path")
        _require_hash_record(directory, name, record)


def verify_capture(cap_dir: Path, *, expected_commit: str | None = None,
                   expected_label: str | None = None,
                   expected_source_fingerprint: str | None = None,
                   expected_dll_sha256: str | None = None,
                   expected_source_state: str | None = None) -> dict:
    cap_dir = cap_dir.resolve(strict=True)
    meta_path = cap_dir / "meta.json"
    _require_file(meta_path)
    meta = load_json(meta_path)

    if meta.get("contract_id") != CONTRACT_ID or meta.get("authority") != "diagnostic-only":
        raise ValueError("wrong or missing diagnostic contract/authority")
    commit = str(meta.get("engine_commit", ""))
    source_state = str(meta.get("source_tree_state", ""))
    fingerprint = str(meta.get("source_fingerprint_sha256", ""))
    authored_diff = str(meta.get("authored_diff_sha256", ""))
    dll_sha = str(meta.get("dll_sha256", ""))
    if not HEX40.fullmatch(commit) or not HEX64.fullmatch(fingerprint) or not HEX64.fullmatch(dll_sha):
        raise ValueError("invalid commit, source fingerprint, or DLL SHA-256")
    if meta.get("source_fingerprint_algorithm") != SOURCE_FINGERPRINT_ALGORITHM:
        raise ValueError("source fingerprint algorithm mismatch")
    if meta.get("authored_diff_algorithm") != AUTHORED_DIFF_ALGORITHM:
        raise ValueError("authored-diff algorithm mismatch")
    if meta.get("dll_validation") not in {"expected_sha256", "tracked_inputs_not_newer"}:
        raise ValueError("invalid DLL validation mode")
    if source_state == "clean":
        if authored_diff != "":
            raise ValueError("clean source tree carries an authored diff")
    elif source_state == "dirty":
        if not HEX64.fullmatch(authored_diff):
            raise ValueError("dirty source tree lacks an authored-diff SHA-256")
    else:
        raise ValueError("invalid source state")
    if expected_commit and commit != expected_commit:
        raise ValueError("commit mismatch")
    if expected_label and meta.get("label") != expected_label:
        raise ValueError("label mismatch")
    if expected_source_fingerprint and fingerprint != expected_source_fingerprint:
        raise ValueError("source fingerprint mismatch")
    if expected_dll_sha256 and dll_sha != expected_dll_sha256:
        raise ValueError("DLL SHA-256 mismatch")
    if expected_source_state and source_state != expected_source_state:
        raise ValueError("source state mismatch")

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
    if not HEX64.fullmatch(str(formal.get("formal_policy_sha256", ""))) or not HEX64.fullmatch(str(formal.get("query_dataset_sha256", ""))):
        raise ValueError("formal policy or query dataset identity unavailable")

    if _png_dimensions(cap_dir / "film.png") != (width, height):
        raise ValueError("film PNG dimensions mismatch")
    _require_file(cap_dir / "film_hit_target.bin", pixels)
    _require_file(cap_dir / "film_hit_position_f32x3.bin", pixels * 3 * 4)
    if meta.get("portable_bundle") != "ok":
        raise ValueError("portable bundle was not successful")
    _verify_portable(cap_dir / "portable", meta, width, height)
    recorder = bool(meta.get("requested", {}).get("RecordFormalTransportLedger", False))
    if recorder:
        if meta.get("disposition_bundle") != "ok":
            raise ValueError("required disposition bundle was not successful")
        _verify_disposition(cap_dir / "disposition", meta, width, height)
    elif meta.get("disposition_bundle") != "recorder_disabled":
        raise ValueError("unexpected disposition state for recorder-disabled capture")
    return meta


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("capture")
    parser.add_argument("--expected-commit")
    parser.add_argument("--expected-label")
    parser.add_argument("--expected-source-fingerprint")
    parser.add_argument("--expected-dll-sha256")
    parser.add_argument("--expected-source-state", choices=("clean", "dirty"))
    args = parser.parse_args()
    try:
        meta = verify_capture(Path(args.capture), expected_commit=args.expected_commit,
                              expected_label=args.expected_label,
                              expected_source_fingerprint=args.expected_source_fingerprint,
                              expected_dll_sha256=args.expected_dll_sha256,
                              expected_source_state=args.expected_source_state)
    except Exception as exc:
        print(f"VERIFY_CAPTURE FAIL: {exc}", file=sys.stderr)
        return 2
    print(f"VERIFY_CAPTURE PASS label={meta['label']} film={meta['film_size'][0]}x{meta['film_size'][1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
