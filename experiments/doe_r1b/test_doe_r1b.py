"""Offline tests for the DOE-R1B pilot tooling. Synthetic captures only; no Godot process is ever started.

Every numeric value here is a test fixture, not an approved horizon, threshold or resource ceiling.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import compare  # noqa: E402
import cutsheet  # noqa: E402
import pilot_contract as contract  # noqa: E402
import run_pilot  # noqa: E402
import campaign  # noqa: E402
from verify_capture import CONTRACT_ID, DISPOSITION_FILES, PORTABLE_PLANES, SCENE_ID, SCENE_PATH  # noqa: E402

W, H = 4, 2
N = W * H
LONG, SHORT = 10.0, 4.0
MVID = "12345678-1234-5678-1234-567812345678"
HX = {k: hashlib.sha256(k.encode()).hexdigest() for k in ("src", "dll", "field", "geom", "bound", "exec", "polA", "polB", "qA", "qB")}
COMMIT = "1" * 40
POSE = [1065353216, 0, 0, 0, 1065353216, 0, 0, 0, 1065353216, 0, 0, 1088421888, 1109917696]


def fbits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def manifest() -> dict:
    fixed = {"steps": 100, "step_length": 0.05, "min_step": 0.05, "max_step": 0.2, "auto_range": False, "field": True}
    return {
        "schema": contract.SCHEMA, "campaign_id": "test-pilot",
        "approvals": {d: {"approved_by": "test", "reference": "fixture"} for d in ("D1", "D2", "D6")},
        "expected": {"commit": COMMIT, "source_fingerprint_sha256": HX["src"], "dll_sha256": HX["dll"],
                     "dll_mvid": MVID, "godot_version": "4.5.1-test"},
        "identity": {"camera_pose_raw_u32": list(POSE), "field_digest": HX["field"],
                     "geometry_snapshot_sha256": HX["geom"], "frozen_boundary_content_sha256": HX["bound"],
                     "boundary_execution_authority_sha256": HX["exec"]},
        "scene": {"path": SCENE_PATH, "semantic_scene_id": SCENE_ID},
        "film": {"size": [W, H], "resolution_scale": 0.05},
        "fixed": fixed,
        "treatment": {"parameter": "max_distance", "long": LONG, "short": SHORT, "evidence": "fixture"},
        "runs": [{"run_id": f"run-{r}", "role": r,
                  "settings": {**fixed, "max_distance": SHORT if r == "B" else LONG}} for r in contract.ROLES],
        "analysis": {"engagement_rule": contract.ENGAGEMENT_RULE, "min_engaged_pixels": 4,
                     "min_engaged_fraction": 0.5,
                     "classes": {"fault": "invalidate", "absorbed": "include", "truncated": "invalidate",
                                 "no_probe": "exclude", "contact": "include"}},
        "resources": {"max_wall_seconds_per_run": 60, "max_engine_frames": 100, "max_output_bytes_per_run": 10**6,
                      "max_output_bytes_total": 3 * 10**6, "min_free_bytes": 10 * 10**9},
    }


def write(path: Path, data: bytes) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def png() -> bytes:
    return cutsheet.png_gray(W, H, bytes(N))


def capture(cap: Path, doc: dict, root: str, sha: str, index: int, planes_override=None, mutate=None) -> None:
    role = contract.ROLES[index]
    run = doc["runs"][index]
    settings = run["settings"]
    limit = settings["max_distance"]
    planes = {
        "transport_status.bin": ("B", [0] * N), "transport_disposition.bin": ("B", [7] * N),
        "traveled_bits.bin": ("I", [fbits(limit)] * N), "steps_integrated.bin": ("i", [int(limit * 5)] * N),
        "question_count.bin": ("i", [int(limit)] * N), "queried_chord_bits.bin": ("I", [fbits(limit / 2)] * N),
        "max_unqueried_gap_bits.bin": ("I", [fbits(0.5)] * N), "first_contact_step.bin": ("i", [-2] * N),
        "remaps_before_first_contact.bin": ("i", [-2] * N), "outcomes.bin": ("B", [1] * N),
        "contact_counts.bin": ("i", [0] * N), "effort_valid.bin": ("B", [1] * N),
        "final_step_counts.bin": ("i", [int(limit * 5)] * N), "policy_max_steps.bin": ("i", [100] * N),
        "film_hit_target.bin": ("B", [255] * N), "film_hit_position_f32x3.bin": ("I", [0x7fc00000] * (N * 3)),
    }
    for name, values in (planes_override or {}).items():
        planes[name] = (planes[name][0], values)
    encoded = {name: struct.pack(f"<{len(values)}{code}", *values) for name, (code, values) in planes.items()}
    generation = 1
    policy = HX["polB"] if role == "B" else HX["polA"]
    query = HX["qB"] if role == "B" else HX["qA"]

    portable = {name: write(cap / "portable" / name, encoded[name]) for name in PORTABLE_PLANES}
    disposition = {}
    for name in DISPOSITION_FILES:
        disposition[name] = write(cap / "disposition" / name, encoded.get(name, b"fixture " + name.encode()))
    manifest_disposition = {
        "schema": "TransportDispositionObservationMap-v1-le",
        "source": {"engine_commit": COMMIT, "tree_state": "clean", "authored_diff_sha256": ""},
        "acquisition": {"width": W, "height": H, "film_stride": 1, "formal_policy_sha256": policy,
                        "canonical_query_dataset_sha256": query, "capture_generation": generation,
                        "geometry_snapshot_sha256": HX["geom"], "frozen_boundary_content_sha256": HX["bound"],
                        "boundary_execution_authority_sha256": HX["exec"], "camera_pose_raw_u32": list(POSE)},
        "recorder": {"enabled": True}, "artifacts": disposition,
    }
    manifest_portable = {
        "acquisition": {"state": "Complete", "width": W, "height": H, "total_pixels": N, "unprocessed": 0,
                        "generation": generation},
        "same_generation_proof": {"assert_same_generation": True, "generation_at_export_start": generation,
                                  "generation_at_export_end": generation,
                                  "source_hashes_equal_before_after_mapping": True,
                                  "transport_requests_during_export": 0, "render_steps_during_export": 0,
                                  "selected_transport_during_export": 0, "refinements_during_export": 0,
                                  "resets_during_export": 0},
        "engine": {"engine_commit": COMMIT},
        "scene": {"semantic_scene_id": SCENE_ID, "godot_scene_path": SCENE_PATH},
        "runtime_provenance": {"source_tree_state": "clean", "authored_diff_sha256": "",
                               "formal_policy_sha256": policy},
        "source_hashes": portable,
    }
    aux = {}
    for name, dtype, shape, order, data in (
            ("film.png", "png", [H, W], "png-scanline", png()),
            ("film_hit_target.bin", "uint8", [H, W], "row-major:y*width+x", encoded["film_hit_target.bin"]),
            ("film_hit_position_f32x3.bin", "float32le", [H, W, 3], "row-major:(y*width+x)*3+component",
             encoded["film_hit_position_f32x3.bin"])):
        record = write(cap / name, data)
        aux[name] = {"dtype": dtype, "shape": shape, "index_order": order, "byte_count": record["bytes"],
                     "sha256": record["sha256"], "acquisition_generation": generation}
    scale = doc["film"]["resolution_scale"]
    requested = {"StepsPerRay": settings["steps"], "StepLength": settings["step_length"],
                 "MinStepLength": settings["min_step"], "MaxStepLength": settings["max_step"],
                 "MaxDistance": limit, "AutoRangeDepth": False, "FieldEnabled": True,
                 "FilmResolutionScale": scale, "RecordFormalTransportLedger": True, "RenderStepMaxMs": 600000,
                 "UpdateEveryFrame_LIVE": False}
    readback = {
        "rbr": {"StepsPerRay": settings["steps"], "StepLength": contract.float32(settings["step_length"]),
                "MinStepLength": contract.float32(settings["min_step"]),
                "MaxStepLength": contract.float32(settings["max_step"]), "UseIntegratedField": True,
                "UpdateEveryFrame": False},
        "film": {"MaxDistance": limit, "AutoRangeDepth": False, "UseFieldGrid": False, "PixelStride": 1,
                 "RecordFormalTransportLedger": True, "UpdateEveryFrame": False,
                 "FilmResolutionScale": contract.float32(scale)},
        "field": {"Enabled": True, "Amp": 1.35},
    }
    meta = {
        "contract_id": CONTRACT_ID, "authority": "diagnostic-only", "label": role, "scene_path": SCENE_PATH,
        "semantic_scene_id": SCENE_ID,
        "campaign_binding": {"root": root, "run_id": run["run_id"], "prereg_sha256": sha, "cell_id": role,
                             "replicate_id": role},
        "engine_commit": COMMIT, "source_tree_state": "clean", "authored_diff_sha256": "",
        "source_fingerprint_sha256": HX["src"], "source_fingerprint_algorithm": "reach-r1b-source-state-v2",
        "authored_diff_algorithm": "reach-r1b-authored-diff-v1", "dll_sha256": HX["dll"],
        "dll_validation": "expected_sha256", "godot_version": {"string": "4.5.1-test"},
        "requested": requested, "authored": {**copy.deepcopy(readback), "film": {**readback["film"], "MaxDistance": 50.0}},
        "selected_before_formal": copy.deepcopy(readback), "effective_after_formal": copy.deepcopy(readback),
        "sealed_identity": {"field_source_content_sha256": HX["field"],
                            "frozen_field_source_content_sha256": HX["field"], "loaded_module_mvid": MVID},
        "execution_profile": {"os": "Windows", "display_server": "headless", "processor_name": "cpu",
                              "processor_count": 8, "pid": 100 + index, "start_unix_time": 1000.5 + index},
        "formal": {"state": "complete", "processed_pixels": N, "total_pixels": N, "contact_replay_complete": True,
                   "probe_view_available": True, "generation": generation, "sealed_generation": generation,
                   "formal_policy_sha256": policy, "query_dataset_sha256": query, "process_frames": 5,
                   "elapsed_us": 1000, "query_count": 10},
        "film_size": [W, H], "pixel_domain": {"width": W, "height": H, "index": "row-major:y*width+x"},
        "portable_bundle": "ok", "disposition_bundle": "ok", "aux_planes": aux,
    }
    if mutate:
        mutate(meta, manifest_disposition)
    write(cap / "disposition" / "transport_disposition_manifest.json", json.dumps(manifest_disposition).encode())
    write(cap / "portable" / "manifest.json", json.dumps(manifest_portable).encode())
    write(cap / "meta.json", json.dumps(meta).encode())


class Pilot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="doe_r1b_test_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.doc = manifest()

    def save(self) -> tuple[Path, str]:
        path = self.tmp / "manifest.json"
        data = json.dumps(self.doc).encode()
        path.write_bytes(data)
        return path, hashlib.sha256(data).hexdigest()

    def build(self, *, planes=None, mutate=None) -> tuple[Path, Path, str]:
        path, sha = self.save()
        root = self.tmp / "root"
        for index, role in enumerate(contract.ROLES):
            run_dir = root / self.doc["runs"][index]["run_id"]
            stage = run_dir / role
            capture(stage / "cap", self.doc, str(root), sha, index, (planes or {}).get(role), (mutate or {}).get(role))
            write(run_dir / "RUN.json", json.dumps({"run_id": run_dir.name, "prereg_sha256": sha, "role": role,
                                                    "order_index": index}).encode())
            write(stage / "COMPLETE.json", b"{}")
            run_pilot.write_sums(stage)
        return root, path, sha

    def verdict(self, expected: str, contains: str = "", **kwargs) -> dict:
        result = compare.evaluate(*self.build(**kwargs))
        self.assertEqual(expected, result["verdict"], result["reasons"])
        self.assertIn(contains, " | ".join(result["reasons"]))
        return result


class Manifest(Pilot):
    def refused(self, contains: str):
        with self.assertRaisesRegex(ValueError, contains):
            contract.validate_manifest(self.doc)

    def test_valid(self):
        self.assertEqual(set(contract.ROLES), set(contract.validate_manifest(self.doc)))

    def test_missing_and_unknown_keys(self):
        del self.doc["treatment"]
        self.refused("missing")
        self.doc = manifest()
        self.doc["fixed"]["extra"] = 1
        self.refused("unknown")

    def test_unapproved_decisions(self):
        for decision in ("D1", "D2", "D6"):
            self.doc = manifest()
            del self.doc["approvals"][decision]
            self.refused("approvals")
            self.doc = manifest()
            self.doc["approvals"][decision]["approved_by"] = ""
            self.refused("non-empty")

    def test_missing_evaluation_mask_and_threshold(self):
        for key in ("classes", "min_engaged_pixels", "min_engaged_fraction", "engagement_rule"):
            self.doc = manifest()
            del self.doc["analysis"][key]
            self.refused("analysis keys")

    def test_missing_resource_ceilings(self):
        for key in list(manifest()["resources"]):
            self.doc = manifest()
            del self.doc["resources"][key]
            self.refused("resources keys")
        self.doc = manifest()
        self.doc["resources"]["min_free_bytes"] = 10**9
        self.refused("10 GB")

    def test_numeric_types(self):
        for path, value in ((("treatment", "long"), 10), (("treatment", "short"), "4.0"), (("treatment", "short"), True),
                            (("fixed", "steps"), 100.0), (("fixed", "steps"), True), (("film", "size"), [4.0, 2]),
                            (("fixed", "auto_range"), 0), (("analysis", "min_engaged_pixels"), 4.0)):
            self.doc = manifest()
            self.doc[path[0]][path[1]] = value
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                contract.validate_manifest(self.doc)

    def test_horizons(self):
        for long_cap, short_cap, message in ((4.0, 10.0, "strictly less"), (4.0, 4.0, "strictly less"),
                                             (10.0, 0.1, "binary32"), (1e39, 4.0, "binary32"), (10.0, -4.0, "positive"),
                                             (float("inf"), 4.0, "finite"), (float("nan"), 4.0, "finite")):
            self.doc = manifest()
            self.doc["treatment"].update(long=long_cap, short=short_cap)
            with self.subTest(long=long_cap, short=short_cap):
                self.refused(message)

    def test_recipe_order_and_treatment(self):
        self.doc["runs"][2]["settings"]["max_distance"] = 9.0
        self.refused("run A2: treatment difference")
        self.doc = manifest()
        self.doc["runs"][2]["settings"]["steps"] = 101
        self.refused("run A2: unauthorised difference")
        self.doc = manifest()
        self.doc["runs"][1]["settings"]["step_length"] = 0.1
        self.refused("run B: unauthorised difference")
        self.doc = manifest()
        self.doc["runs"].reverse()
        self.refused("ordered")
        self.doc = manifest()
        self.doc["runs"][2]["run_id"] = self.doc["runs"][0]["run_id"].upper()
        self.refused("duplicate run id")
        self.doc = manifest()
        self.doc["runs"].append(self.doc["runs"][0])
        self.refused("exactly three")

    def test_digest_and_duplicate_member(self):
        path, sha = self.save()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            contract.load_manifest(path, "0" * 64)
        data = b'{"schema":1,"schema":2}'
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            contract.load_manifest(path, hashlib.sha256(data).hexdigest())

    def test_campaign_contract_unchanged(self):
        self.assertEqual((7, 3), (campaign.CELL_COUNT, campaign.REPLICATE_COUNT))


class Comparator(Pilot):
    def test_pass(self):
        result = self.verdict("PASS")
        self.assertEqual(N, result["denominators"]["engaged_pixels"])
        difference = result["cap_engagement_stratum"]["B_minus_A1"]["progress_difference_scene_units"]
        self.assertEqual((-6.0, -6.0, N), (difference["min"], difference["max"], difference["negative"]))
        self.assertIn("PASS", compare.report(result))
        compare.write_outputs(result, self.tmp / "out")
        with self.assertRaises(FileExistsError):
            compare.write_outputs(result, self.tmp / "out")

    def test_wrong_camera_pose(self):
        def mutate(meta, disposition):
            disposition["acquisition"]["camera_pose_raw_u32"][11] += 1
        self.verdict("INVALID", "camera pose", mutate={"B": mutate})

    def test_wrong_field_digest(self):
        def mutate(meta, disposition):
            meta["sealed_identity"]["field_source_content_sha256"] = "0" * 64
        for role in contract.ROLES:
            with self.subTest(role=role):
                shutil.rmtree(self.tmp / "root", True)
                self.verdict("INVALID", "field digest", mutate={role: mutate})

    def test_wrong_geometry_runtime_and_assembly(self):
        cases = (("geometry_snapshot", lambda m, d: d["acquisition"].update(geometry_snapshot_sha256="0" * 64)),
                 ("loaded assembly", lambda m, d: m["sealed_identity"].update(loaded_module_mvid="<null>")),
                 ("DLL differs", lambda m, d: m.update(dll_sha256="0" * 64)),
                 ("source fingerprint", lambda m, d: m.update(source_fingerprint_sha256="0" * 64)),
                 ("expected hash", lambda m, d: m.update(dll_validation="tracked_inputs_not_newer")),
                 ("Godot version", lambda m, d: m.update(godot_version={"string": "other"})),
                 ("processor_count", lambda m, d: m["execution_profile"].update(processor_count=4)),
                 ("sealed identity missing", lambda m, d: m.pop("sealed_identity")))
        for message, change in cases:
            with self.subTest(message):
                shutil.rmtree(self.tmp / "root", True)
                self.verdict("INVALID", message, mutate={"B": change})

    def test_effective_and_uncontrolled_settings(self):
        cases = (("disagrees", lambda m, d: m["effective_after_formal"]["film"].update(MaxDistance=10.0)),
                 ("disagrees", lambda m, d: m["effective_after_formal"]["rbr"].update(StepsPerRay=100.0)),
                 ("requested max_distance", lambda m, d: m["requested"].update(MaxDistance=4)),
                 ("recipe", lambda m, d: m["requested"].update(SMOKE_FilmResolutionScale=0.05)),
                 ("UseFieldGrid", lambda m, d: m["effective_after_formal"]["film"].update(UseFieldGrid=True)),
                 ("uncontrolled", lambda m, d: m["effective_after_formal"]["field"].update(Amp=1.4)),
                 ("film stride", lambda m, d: d["acquisition"].update(film_stride=2)))
        for message, change in cases:
            with self.subTest(message):
                shutil.rmtree(self.tmp / "root", True)
                self.verdict("INVALID", message, mutate={"B": change})

    def test_treatment_not_consumed(self):
        # Readbacks say SHORT, but the acquisition ran to the long cap.
        self.verdict("INVALID", "beyond-cap", planes={"B": {"traveled_bits.bin": [fbits(LONG)] * N}})

    def test_range_exhausted_short_of_cap(self):
        self.verdict("INVALID", "did not stop at the requested cap",
                     planes={"A1": {"traveled_bits.bin": [fbits(8.0)] * N}})

    def test_same_policy_hash(self):
        def mutate(meta, disposition):
            meta["formal"]["formal_policy_sha256"] = HX["polA"]
            disposition["acquisition"]["formal_policy_sha256"] = HX["polA"]
        root, path, sha = self.build(mutate={"B": mutate})
        portable = root / "run-B" / "B" / "cap" / "portable" / "manifest.json"
        doc = json.loads(portable.read_text())
        doc["runtime_provenance"]["formal_policy_sha256"] = HX["polA"]
        portable.write_text(json.dumps(doc))
        run_pilot.write_sums(root / "run-B" / "B")
        result = compare.evaluate(root, path, sha)
        self.assertEqual("INVALID", result["verdict"])
        self.assertIn("treatment was not consumed", result["reasons"][0])

    def test_swapped_run_order(self):
        def at(seconds):
            return lambda m, d: m["execution_profile"].update(start_unix_time=seconds)
        self.verdict("INVALID", "order A1, B, A2", mutate={"A1": at(2000.0)})

    def test_swapped_run_directories(self):
        root, path, sha = self.build()
        os.rename(root / "run-A1", root / "tmp")
        os.rename(root / "run-A2", root / "run-A1")
        os.rename(root / "tmp", root / "run-A2")
        self.assertEqual("INVALID", compare.evaluate(root, path, sha)["verdict"])

    def test_missing_and_corrupted_plane(self):
        root, path, sha = self.build()
        plane = root / "run-B" / "B" / "cap" / "disposition" / "traveled_bits.bin"
        data = bytearray(plane.read_bytes())
        data[0] ^= 1
        plane.write_bytes(bytes(data))
        self.assertIn("SHA-256 mismatch", compare.evaluate(root, path, sha)["reasons"][0])
        run_pilot.write_sums(root / "run-B" / "B")  # resealing the outer list does not authenticate the change
        self.assertEqual("INVALID", compare.evaluate(root, path, sha)["verdict"])
        plane.unlink()
        run_pilot.write_sums(root / "run-B" / "B")
        self.assertEqual("INVALID", compare.evaluate(root, path, sha)["verdict"])

    def test_sentinel_and_binary32_interpretation(self):
        for name, bits in (("sentinel", 0xffffffff), ("nan", 0x7fc00000), ("negative", fbits(-1.0))):
            with self.subTest(name):
                shutil.rmtree(self.tmp / "root", True)
                values = [fbits(LONG)] * (N - 1) + [bits]
                self.verdict("INVALID", planes={"A1": {"traveled_bits.bin": values}})
        self.assertEqual(1.0, compare.as_float(0x3f800000))
        self.assertEqual(0x41200000, fbits(LONG))  # little-endian binary32, not an integer count
        shutil.rmtree(self.tmp / "root", True)
        self.verdict("INVALID", "incomplete", planes={"B": {"transport_status.bin": [2] + [0] * (N - 1)}})

    def test_repeat_failure(self):
        self.verdict("INCONCLUSIVE", "repeatability", planes={"A2": {"question_count.bin": [11] + [10] * (N - 1)}})

    def test_insufficient_engagement(self):
        self.doc["analysis"]["min_engaged_pixels"] = N + 1
        self.verdict("INCONCLUSIVE", "insufficient cap engagement")

    def test_no_engagement_when_baseline_is_short(self):
        planes = {"traveled_bits.bin": [fbits(3.0)] * N, "transport_disposition.bin": [3] * N}
        self.verdict("INCONCLUSIVE", "insufficient cap engagement",
                     planes={r: dict(planes) for r in contract.ROLES})

    def test_binding_step_budget(self):
        planes = {"transport_disposition.bin": [6] + [7] * (N - 1), "traveled_bits.bin": [fbits(9.0)] + [fbits(LONG)] * (N - 1),
                  "steps_integrated.bin": [101] + [50] * (N - 1)}
        self.verdict("INCONCLUSIVE", "step budget binds", planes={"A1": planes, "A2": dict(planes)})

    def test_direction_failure(self):
        # Pixel 0 stops early in both baselines (absorbed at 3.0) yet travels further under the shorter cap.
        base = {"traveled_bits.bin": [fbits(3.0)] + [fbits(LONG)] * (N - 1),
                "transport_disposition.bin": [3] + [7] * (N - 1)}
        for role in ("A1", "A2"):
            with self.subTest(role):
                shutil.rmtree(self.tmp / "root", True)
                other = "A2" if role == "A1" else "A1"
                self.verdict("INCONCLUSIVE", f"direction failed against {role}", planes={role: dict(base), other: dict(base)})

    def test_baseline_that_stops_early_is_outside_the_stratum(self):
        base = {"traveled_bits.bin": [fbits(3.0)] + [fbits(LONG)] * (N - 1),
                "transport_disposition.bin": [3] + [7] * (N - 1)}
        short = {"traveled_bits.bin": [fbits(3.0)] + [fbits(SHORT)] * (N - 1),
                 "transport_disposition.bin": [3] + [7] * (N - 1)}
        result = self.verdict("PASS", planes={"A1": dict(base), "B": short, "A2": dict(base)})
        self.assertEqual(N - 1, result["denominators"]["cap_engagement_stratum"])

    def test_class_treatment(self):
        fault = {"transport_disposition.bin": [1] + [7] * (N - 1)}
        self.verdict("INVALID", "fault pixel", planes={r: dict(fault) for r in contract.ROLES})
        shutil.rmtree(self.tmp / "root", True)
        no_probe = {"transport_disposition.bin": [5] + [7] * (N - 1)}
        result = self.verdict("PASS", planes={"A1": dict(no_probe), "A2": dict(no_probe)})
        self.assertEqual((N - 1, {"no_probe": 2}), (result["denominators"]["primary_pixels"],
                                                    result["denominators"]["excluded_by_class"]))

    def test_incomplete_formal(self):
        self.verdict("INVALID", "incomplete Formal",
                     mutate={"B": lambda m, d: m["formal"].update(processed_pixels=N - 1)})

    def test_query_dataset_repeat(self):
        def mutate(meta, disposition):
            meta["formal"]["query_dataset_sha256"] = HX["qB"]
            disposition["acquisition"]["canonical_query_dataset_sha256"] = HX["qB"]
        self.verdict("INCONCLUSIVE", "query datasets", mutate={"A2": mutate})

    def test_failed_marker_and_ceilings(self):
        root, path, sha = self.build()
        (root / "run-B" / "FAILED.json").write_text("{}")
        self.assertIn("marked failed", compare.evaluate(root, path, sha)["reasons"][0])
        self.doc["resources"]["max_engine_frames"] = 4
        shutil.rmtree(root)
        self.verdict("INVALID", "frame ceiling")

    def test_cutsheet(self):
        width, height, pixels = cutsheet.sheet(*self.build())
        self.assertEqual((4 * W + 3 * cutsheet.GAP, H, width * H), (width, height, len(pixels)))
        data = cutsheet.png_gray(width, height, pixels)
        self.assertEqual(struct.unpack(">I", data[29:33])[0], zlib.crc32(data[12:29]))


def fake_assembly(mvid: str) -> bytes:
    """A minimal PE with a CLI header, a metadata root and a #GUID heap."""
    data = bytearray(0x600)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", data, 0x86, 1)      # sections
    struct.pack_into("<H", data, 0x94, 0xf0)   # optional header size
    struct.pack_into("<H", data, 0x98, 0x20b)  # PE32+
    struct.pack_into("<I", data, 0x98 + 112 + 14 * 8, 0x2000)
    struct.pack_into("<IIII", data, 0x98 + 0xf0 + 8, 0x200, 0x2000, 0x200, 0x400)
    struct.pack_into("<I", data, 0x408, 0x2040)
    root = 0x440
    data[root:root + 4] = b"BSJB"
    struct.pack_into("<I", data, root + 12, 4)
    struct.pack_into("<HH", data, root + 20, 0, 1)
    struct.pack_into("<II", data, root + 24, 0x40, 16)
    data[root + 32:root + 38] = b"#GUID\0"
    data[root + 0x40:root + 0x50] = uuid.UUID(mvid).bytes_le
    return bytes(data)


class Runner(Pilot):
    IDENTITY = {"commit": COMMIT, "source_state": "clean", "source_fingerprint_sha256": HX["src"],
                "dll_sha256": HX["dll"], "dll_mvid": MVID}

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, campaign, "REQUIRED_DRIVE", campaign.REQUIRED_DRIVE)
        campaign.REQUIRED_DRIVE = os.path.splitdrive(str(self.tmp))[0].upper()
        self.root = str(self.tmp / "campaign")
        self.launched = []

    def run_pilot(self, launcher=None, identity=None, busy=lambda: False):
        path, sha = self.save()

        def fake(command, stage, wall, ceiling):
            self.launched.append(stage.name)
            capture(stage / "cap", self.doc, str(Path(self.root).resolve()), sha, contract.ROLES.index(stage.name))
            return 0
        run_pilot.execute(path, sha, self.root, "godot", launcher=launcher or fake,
                          identity=identity or (lambda g, d: dict(self.IDENTITY)), busy=busy, worktrees=[])
        return path, sha

    def test_three_runs_then_verify(self):
        path, sha = self.run_pilot()
        self.assertEqual(list(contract.ROLES), self.launched)
        self.assertEqual("PASS", compare.evaluate(Path(self.root), path, sha)["verdict"])
        with self.assertRaisesRegex(ValueError, "never replaced"):
            self.run_pilot()

    def test_acquisition_is_disabled(self):
        self.assertFalse(run_pilot.ACQUISITION_ENABLED)
        path, sha = self.save()
        with self.assertRaisesRegex(ValueError, "disabled"):
            run_pilot.execute(path, sha, self.root, "godot")
        with self.assertRaisesRegex(ValueError, "disabled"):
            run_pilot.launch(["godot"], self.tmp, 1, 1)
        self.assertEqual(2, run_pilot.main(["run", "--manifest", str(path), "--manifest-sha256", sha,
                                            "--root", self.root, "--godot", "godot"]))
        self.assertFalse(Path(self.root).exists())

    def test_failed_run_is_retained_and_not_retried(self):
        def fail(command, stage, wall, ceiling):
            self.launched.append(stage.name)
            return 7
        with self.assertRaisesRegex(ValueError, "exited 7"):
            self.run_pilot(launcher=fail)
        self.assertEqual(["A1"], self.launched)
        self.assertTrue((Path(self.root) / "run-A1" / "FAILED.json").is_file())
        with self.assertRaisesRegex(ValueError, "never replaced"):
            self.run_pilot()

    def test_identity_drift(self):
        for key, value in (("source_state", "dirty"), ("dll_sha256", "0" * 64), ("dll_mvid", str(uuid.UUID(int=0))),
                           ("commit", "2" * 40)):
            with self.subTest(key), self.assertRaises(ValueError):
                self.run_pilot(identity=lambda g, d: {**self.IDENTITY, key: value})
        self.assertEqual([], self.launched)
        calls = []

        def drift(godot, doc):
            calls.append(1)
            return {**self.IDENTITY, "source_state": "dirty" if len(calls) > 1 else "clean"}
        with self.assertRaisesRegex(ValueError, "not clean"):
            self.run_pilot(identity=drift)
        self.assertTrue((Path(self.root) / "run-A1" / "FAILED.json").is_file())

    def test_process_ownership_lock_and_space(self):
        with self.assertRaisesRegex(ValueError, "another Godot"):
            self.run_pilot(busy=lambda: True)
        lock = Path(self.root + ".lock")
        lock.write_text("")
        with self.assertRaises(FileExistsError):
            self.run_pilot()
        self.assertTrue(lock.is_file())  # a foreign lock is left alone
        lock.unlink()
        self.doc["resources"]["min_free_bytes"] = 10**18
        self.root = str(self.tmp / "other")
        with self.assertRaisesRegex(ValueError, "free space"):
            self.run_pilot()

    def test_output_ceiling(self):
        self.doc["resources"]["max_output_bytes_per_run"] = 100
        with self.assertRaisesRegex(ValueError, "ceiling"):
            self.run_pilot()

    def test_root_inside_worktree(self):
        path, sha = self.save()
        with self.assertRaisesRegex(ValueError, "overlaps"):
            run_pilot.execute(path, sha, self.root, "godot", launcher=lambda *a: 0, worktrees=[str(self.tmp)])

    def test_harness_command(self):
        command = run_pilot.harness_command("godot", self.tmp, "root", self.doc, self.doc["runs"][1], "s", self.IDENTITY)
        for wanted in ("--max-distance=4.0", "--auto-range=false", "--field=true", "--film-scale=0.05",
                       "--live=off", "--recorder=true", "--dll-validation=expected_sha256"):
            self.assertIn(wanted, command)
        harness = (_HERE.parent / "reach_r1b" / "reach_capture.gd").read_text(encoding="utf-8")
        for argument in command[command.index("--") + 1:]:
            self.assertIn(argument[2:].split("=")[0], harness)

    def test_mvid(self):
        path = self.tmp / "a.dll"
        path.write_bytes(fake_assembly(MVID))
        self.assertEqual(MVID, run_pilot.read_mvid(path))
        path.write_bytes(b"MZ")
        with self.assertRaises(ValueError):
            run_pilot.read_mvid(path)


if __name__ == "__main__":
    unittest.main()
