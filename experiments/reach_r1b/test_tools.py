from __future__ import annotations

import hashlib
import json
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_three_rungs import analyze_cap, transitions
from verify_capture import (AUTHORED_DIFF_ALGORITHM, AUX_PLANES, CONTRACT_ID, SOURCE_FINGERPRINT_ALGORITHM,
                            verify_capture, verify_rung)


COMMIT = "1" * 40
FINGERPRINT = "2" * 64
DLL_SHA = "5" * 64
POLICY_SHA = "3" * 64
QUERY_SHA = "4" * 64


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    rows = b"".join(b"\0" + bytes(width * 4) for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def hash_record(path: Path) -> dict:
    return {"bytes": path.stat().st_size, "sha256": sha(path)}


def aux_records(root: Path, width: int, height: int, generation: int) -> dict:
    records = {}
    for name, (dtype, suffix, _, order) in AUX_PLANES.items():
        records[name] = {"dtype": dtype, "shape": [height, width, *suffix], "index_order": order,
                         "byte_count": (root / name).stat().st_size, "sha256": sha(root / name),
                         "acquisition_generation": generation}
    return records


def seal(cap: Path) -> Path:
    """Write the rung checksum list the way run_pilot.sh does."""
    rung = cap.parent
    lines = [f"{sha(p)}  ./{p.relative_to(rung).as_posix()}" for p in sorted(rung.rglob("*"))
             if p.is_file() and p.name != "SHA256SUMS.txt"]
    (rung / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cap


def make_capture(root: Path, label: str, width: int = 3, height: int = 2,
                 target: bytes | None = None, contacts: tuple[int, ...] | None = None,
                 source_state: str = "clean") -> Path:
    root.mkdir(parents=True)
    portable = root / "portable"
    disposition = root / "disposition"
    portable.mkdir()
    disposition.mkdir()
    pixels = width * height
    target = target if target is not None else bytes([0, 15, 255, 1, 15, 255])
    contacts = contacts if contacts is not None else (1, 0, 0, 0, 2, 0)
    authored_diff = "" if source_state == "clean" else "6" * 64
    meta = {
        "contract_id": CONTRACT_ID,
        "authority": "diagnostic-only", "label": label,
        "engine_commit": COMMIT, "source_tree_state": source_state,
        "authored_diff_sha256": authored_diff,
        "source_fingerprint_sha256": FINGERPRINT,
        "source_fingerprint_algorithm": SOURCE_FINGERPRINT_ALGORITHM,
        "authored_diff_algorithm": AUTHORED_DIFF_ALGORITHM,
        "dll_sha256": DLL_SHA, "dll_validation": "expected_sha256",
        "scene_path": "res://test-grin-basic-visual.tscn",
        "semantic_scene_id": "xprimeray.fixtures.grin_basic_visual.test_harness",
        "film_size": [width, height],
        "pixel_domain": {"width": width, "height": height, "index": "row-major:y*width+x"},
        "effective_after_formal": {"rbr": {"StepsPerRay": 350, "StepLength": 0.05}},
        "requested": {"RecordFormalTransportLedger": True},
        "portable_bundle": "ok", "disposition_bundle": "ok",
        "campaign_binding": {"root": "W:\\test-root", "run_id": "test-run", "prereg_sha256": "",
                             "cell_id": "", "replicate_id": ""},
        "formal": {
            "state": "complete", "processed_pixels": pixels, "total_pixels": pixels,
            "contact_replay_complete": True, "probe_view_available": True,
            "generation": 3, "sealed_generation": 3,
            "formal_policy_sha256": POLICY_SHA, "query_dataset_sha256": QUERY_SHA,
            "query_count": 100, "elapsed_us": 1_000_000,
        },
    }
    (root / "film.png").write_bytes(png(width, height))
    (root / "film_hit_target.bin").write_bytes(target)
    (root / "film_hit_position_f32x3.bin").write_bytes(bytes(pixels * 12))
    meta["aux_planes"] = aux_records(root, width, height, 3)
    plane_data = {
        "contact_counts.bin": b"".join(struct.pack("<i", x) for x in contacts),
        "outcomes.bin": bytes([1, 2, 2, 2, 1, 2]),
        "effort_valid.bin": bytes([1] * pixels),
        "final_step_counts.bin": bytes(pixels * 4),
        "policy_max_steps.bin": bytes(pixels * 4),
    }
    for name, data in plane_data.items():
        (portable / name).write_bytes(data)
    source_hashes = {name: hash_record(portable / name) for name in plane_data}
    portable_manifest = {
        "engine": {"engine_commit": COMMIT},
        "scene": {"semantic_scene_id": meta["semantic_scene_id"], "godot_scene_path": meta["scene_path"]},
        "runtime_provenance": {"source_tree_state": source_state, "authored_diff_sha256": authored_diff,
                               "formal_policy_sha256": POLICY_SHA},
        "acquisition": {"state": "Complete", "generation": 3, "width": width, "height": height,
                        "total_pixels": pixels, "unprocessed": 0},
        "same_generation_proof": {"assert_same_generation": True, "generation_at_export_start": 3,
                                  "generation_at_export_end": 3,
                                  "source_hashes_equal_before_after_mapping": True,
                                  "transport_requests_during_export": 0, "render_steps_during_export": 0,
                                  "selected_transport_during_export": 0, "refinements_during_export": 0,
                                  "resets_during_export": 0},
        "source_hashes": source_hashes,
    }
    (portable / "manifest.json").write_text(json.dumps(portable_manifest), encoding="utf-8")
    disposition_names = {
        "transport_status.bin", "transport_disposition.bin", "traveled_bits.bin",
        "steps_integrated.bin", "question_count.bin", "queried_chord_bits.bin",
        "max_unqueried_gap_bits.bin", "first_contact_step.bin",
        "remaps_before_first_contact.bin", "transport_disposition.png",
        "transport_disposition_legend.json",
    }
    for name in disposition_names:
        (disposition / name).write_bytes(bytes([1] * pixels))
    disposition_manifest = {
        "schema": "TransportDispositionObservationMap-v1-le",
        "source": {"engine_commit": COMMIT, "tree_state": source_state, "authored_diff_sha256": authored_diff},
        "acquisition": {"width": width, "height": height, "capture_generation": 3,
                        "formal_policy_sha256": POLICY_SHA, "canonical_query_dataset_sha256": QUERY_SHA},
        "artifacts": {name: hash_record(disposition / name) for name in disposition_names},
    }
    (disposition / "transport_disposition_manifest.json").write_text(json.dumps(disposition_manifest), encoding="utf-8")
    (root / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return root


class ReachR1bToolsTest(unittest.TestCase):
    def test_clean_capture_uses_empty_authored_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference", source_state="clean")
            meta = verify_capture(cap, expected_commit=COMMIT, expected_label="reference",
                                  expected_source_fingerprint=FINGERPRINT, expected_dll_sha256=DLL_SHA,
                                  expected_source_state="clean")
            self.assertEqual(meta["authored_diff_sha256"], "")

    def test_dirty_capture_requires_authored_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference", source_state="dirty")
            meta = verify_capture(cap, expected_source_state="dirty")
            self.assertEqual(meta["authored_diff_sha256"], "6" * 64)

    def test_rectangular_capture_and_contact_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = seal(make_capture(Path(tmp) / "a" / "cap", "reference"))
            result = analyze_cap(cap)
            self.assertEqual(result["film_size"], [3, 2])
            self.assertEqual((result["dot_px_contact"], result["backdrop_px_contact"]), (1, 1))
            self.assertEqual((result["dot_bg_no_contact"], result["backdrop_bg_no_contact"]), (1, 1))

    def test_wrong_plane_length_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            (cap / "film_hit_target.bin").write_bytes(b"short")
            with self.assertRaisesRegex(ValueError, "byte length"):
                verify_capture(cap)

    def test_flipped_portable_plane_byte_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            plane = cap / "portable" / "contact_counts.bin"
            data = bytearray(plane.read_bytes()); data[0] ^= 1; plane.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                verify_capture(cap)

    def test_corrupt_or_duplicate_manifest_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            manifest = cap / "portable" / "manifest.json"
            manifest.write_text('{"acquisition":{},"acquisition":{}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate JSON member"):
                verify_capture(cap)

    def test_malformed_manifest_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            (cap / "portable" / "manifest.json").write_text('{"acquisition":', encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                verify_capture(cap)

    def test_missing_disposition_bundle_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            shutil.rmtree(cap / "disposition")
            with self.assertRaisesRegex(ValueError, "missing or non-regular"):
                verify_capture(cap)

    def test_generation_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            manifest = json.loads((cap / "portable" / "manifest.json").read_text())
            manifest["same_generation_proof"]["generation_at_export_end"] = 4
            (cap / "portable" / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "same-generation proof"):
                verify_capture(cap)

    def test_source_metadata_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            manifest = json.loads((cap / "portable" / "manifest.json").read_text())
            manifest["runtime_provenance"]["source_tree_state"] = "dirty"
            (cap / "portable" / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "source-state mismatch"):
                verify_capture(cap)

    def test_expected_source_or_dll_identity_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            with self.assertRaisesRegex(ValueError, "source fingerprint mismatch"):
                verify_capture(cap, expected_source_fingerprint="9" * 64)
            with self.assertRaisesRegex(ValueError, "DLL SHA-256 mismatch"):
                verify_capture(cap, expected_dll_sha256="8" * 64)

    def test_duplicate_meta_json_member_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            text = (cap / "meta.json").read_text()
            (cap / "meta.json").write_text(text[:-1] + ',"label":"duplicate"}')
            with self.assertRaisesRegex(ValueError, "duplicate JSON member"):
                verify_capture(cap)

    def test_transition_dimension_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            left = analyze_cap(seal(make_capture(Path(tmp) / "a" / "cap", "a")))
            right = analyze_cap(seal(make_capture(Path(tmp) / "b" / "cap", "b", width=2, height=3,
                                                  target=bytes([0, 15, 255, 1, 15, 255]))))
            with self.assertRaisesRegex(ValueError, "different film dimensions"):
                transitions(left, right)


if __name__ == "__main__":
    unittest.main()
