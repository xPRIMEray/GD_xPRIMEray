from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_three_rungs import analyze_cap, transitions
from verify_capture import verify_capture


COMMIT = "1" * 40
FINGERPRINT = "2" * 64


def make_capture(root: Path, label: str, width: int = 3, height: int = 2,
                 target: bytes | None = None, contacts: tuple[int, ...] | None = None) -> Path:
    root.mkdir(parents=True)
    portable = root / "portable"
    portable.mkdir()
    pixels = width * height
    target = target if target is not None else bytes([0, 15, 255, 1, 15, 255])
    contacts = contacts if contacts is not None else (1, 0, 0, 0, 2, 0)
    meta = {
        "contract_id": "xprimeray.reach-r1b.diagnostic-capture.v1",
        "authority": "diagnostic-only",
        "label": label,
        "engine_commit": COMMIT,
        "source_tree_state": "clean",
        "authored_diff_sha256": FINGERPRINT,
        "film_size": [width, height],
        "pixel_domain": {"width": width, "height": height, "index": "row-major:y*width+x"},
        "effective_after_formal": {"rbr": {"StepsPerRay": 350, "StepLength": 0.05}},
        "formal": {
            "state": "complete", "processed_pixels": pixels, "total_pixels": pixels,
            "contact_replay_complete": True, "probe_view_available": True,
            "generation": 3, "sealed_generation": 3,
            "formal_policy_sha256": "3" * 64, "query_dataset_sha256": "4" * 64,
            "query_count": 100, "elapsed_us": 1_000_000,
        },
    }
    (root / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (root / "film.png").write_bytes(b"png")
    (root / "film_hit_target.bin").write_bytes(target)
    (root / "film_hit_position_f32x3.bin").write_bytes(bytes(pixels * 12))
    (portable / "manifest.json").write_text("{}", encoding="utf-8")
    (portable / "contact_counts.bin").write_bytes(b"".join(struct.pack("<I", x) for x in contacts))
    (portable / "outcomes.bin").write_bytes(bytes([1, 2, 2, 2, 1, 2]))
    (portable / "effort_valid.bin").write_bytes(bytes([1] * pixels))
    (portable / "final_step_counts.bin").write_bytes(bytes(pixels * 4))
    (portable / "policy_max_steps.bin").write_bytes(bytes(pixels * 4))
    return root


class ReachR1bToolsTest(unittest.TestCase):
    def test_rectangular_capture_and_contact_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            verify_capture(cap, expected_commit=COMMIT, expected_label="reference",
                           expected_source_fingerprint=FINGERPRINT)
            result = analyze_cap(cap)
            self.assertEqual(result["film_size"], [3, 2])
            self.assertEqual(result["dot_px_contact"], 1)
            self.assertEqual(result["backdrop_px_contact"], 1)
            self.assertEqual(result["dot_bg_no_contact"], 1)
            self.assertEqual(result["backdrop_bg_no_contact"], 1)

    def test_wrong_plane_length_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            (cap / "film_hit_target.bin").write_bytes(b"short")
            with self.assertRaisesRegex(ValueError, "byte length"):
                verify_capture(cap)

    def test_generation_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            meta = json.loads((cap / "meta.json").read_text())
            meta["formal"]["sealed_generation"] = 4
            (cap / "meta.json").write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, "generation/seal mismatch"):
                verify_capture(cap)

    def test_expected_source_identity_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            with self.assertRaisesRegex(ValueError, "source fingerprint mismatch"):
                verify_capture(cap, expected_source_fingerprint="9" * 64)

    def test_duplicate_json_member_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = make_capture(Path(tmp) / "cap", "reference")
            text = (cap / "meta.json").read_text()
            (cap / "meta.json").write_text(text[:-1] + ',"label":"duplicate"}')
            with self.assertRaisesRegex(ValueError, "duplicate JSON member"):
                verify_capture(cap)

    def test_transition_dimension_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            left = analyze_cap(make_capture(Path(tmp) / "a", "a"))
            right = analyze_cap(make_capture(Path(tmp) / "b", "b", width=2, height=3,
                                             target=bytes([0, 15, 255, 1, 15, 255])))
            with self.assertRaisesRegex(ValueError, "different film dimensions"):
                transitions(left, right)


if __name__ == "__main__":
    unittest.main()
