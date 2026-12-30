"""Offline tests for the DOE-R1B pilot tooling. Synthetic captures only; no Godot process is ever started.

Every numeric value here is a test fixture, not an approved horizon, threshold or resource ceiling.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time
import unittest
import uuid
import zlib
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import compare  # noqa: E402
import completion  # noqa: E402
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
                     "min_engaged_fraction": 0.5, "gate_auxiliary_repeat": False,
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


# Raw terminal record the engine would have produced for a fixture disposition code: (termination, flags).
RAW = {7: (2, 2), 6: (3, 4), 5: (2, 2), 4: (4, 8), 3: (1, 1), 2: (2, 2), 1: (2, 2 | 32), 0: (2, 2)}
WORKTREE = str(run_pilot.WORKTREE)


def consumed_inputs(doc: dict, settings: dict) -> dict:
    values = {"s": "s:fixture", "b": "b:false", "i": "i:1", "f32": "f32:" + format(fbits(0.5), "08x")}
    inputs = {key: values[kind] for key, kind in compare.CONSUMED_KEYS.items()}
    width, height = doc["film"]["size"]
    cap, identity = settings["max_distance"], doc["identity"]
    inputs.update({
        "far_for_sim": compare.f32_bits(cap), "film_max_distance": compare.f32_bits(cap),
        "steps_per_ray": f"i:{settings['steps']}", "effective_loop_budget": f"i:{settings['steps']}",
        "step_length": compare.f32_bits(settings["step_length"]), "min_step_length": compare.f32_bits(settings["min_step"]),
        "max_step_length": compare.f32_bits(settings["max_step"]), "use_integrated_field": "b:true",
        "film_stride": "i:1", "film_width": f"i:{width}", "film_height": f"i:{height}",
        "field_source_content_sha256": "s:" + identity["field_digest"],
        "boundary_content_sha256": "s:" + identity["frozen_boundary_content_sha256"],
        "boundary_execution_sha256": "s:" + identity["boundary_execution_authority_sha256"],
        "boundary_ownership": "s:FrozenFormal", "active_transport_model": "s:GRIN_Optical",
        "metric_steering_law": "s:MetricLaw_CurrentEnvelope", "curvature_grid_sha256": "s:" + HX["geom"],
        "metric_comparison_scalar": "f32:3f800000", "has_field_sources": "b:true", "pass1_hit_test": "b:true",
    })
    return inputs


def capture(cap: Path, doc: dict, sha: str, index: int, command: list, child: dict, planes_override=None,
            mutate=None) -> None:
    """A synthetic capture as the harness would write it for this launched command and child process."""
    role = contract.ROLES[index]
    run = doc["runs"][index]
    settings = run["settings"]
    limit = settings["max_distance"]
    args = command[command.index("--") + 1:]
    opts = dict(a[2:].split("=", 1) for a in args)
    override = dict(planes_override or {})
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
    extra = {"termination.bin", "raw_terminal_flags.bin"}
    for name, values in override.items():
        if name not in extra:
            planes[name] = (planes[name][0], values)

    def derive(name, values):  # keep dependent planes what the engine would have written, unless a test sets them
        if name not in override:
            planes[name] = (planes[name][0] if name in planes else "B", values)

    dispositions = planes["transport_disposition.bin"][1]
    progress = [compare.as_float(bits) for bits in planes["traveled_bits.bin"][1]]
    steps = planes["steps_integrated.bin"][1]
    derive("question_count.bin", [0 if d == 5 else q for d, q in zip(dispositions, planes["question_count.bin"][1])])
    derive("contact_counts.bin", [1 if d == 2 else 0 for d in dispositions])
    planes["termination.bin"] = ("B", override.get("termination.bin", [RAW[d][0] for d in dispositions]))
    planes["raw_terminal_flags.bin"] = ("I", override.get("raw_terminal_flags.bin", [RAW[d][1] for d in dispositions]))
    numerical = [bool(f & 16) for f in planes["raw_terminal_flags.bin"][1]]
    derive("outcomes.bin", [5 if bad else {1: 4, 2: 1, 3: 3, 4: 1}.get(t, 1)
                            for t, bad in zip(planes["termination.bin"][1], numerical)])
    derive("effort_valid.bin", [0 if bad else 1 for bad in numerical])
    derive("final_step_counts.bin", list(steps))
    derive("policy_max_steps.bin", [settings["steps"] + 1] * N)
    finite = [v if 0.0 <= v < float("inf") else 0.0 for v in progress]
    questions = planes["question_count.bin"][1]  # without a question nothing is covered and the gap is everything
    derive("queried_chord_bits.bin", [fbits(v / 2) if q else 0 for v, q in zip(finite, questions)])
    derive("max_unqueried_gap_bits.bin",
           [fbits(min(0.5, v)) if q else bits
            for v, q, bits in zip(finite, questions, planes["traveled_bits.bin"][1])])
    contacts = planes["contact_counts.bin"][1]
    derive("first_contact_step.bin", [2 if c else -2 for c in contacts])
    derive("remaps_before_first_contact.bin", [0 if c else -2 for c in contacts])
    derive("film_hit_position_f32x3.bin",
           [bits for code in planes["film_hit_target.bin"][1] for bits in [0x7fc00000 if code == 255 else 0] * 3])
    planes["terminal_steps.bin"] = planes["steps_integrated.bin"]
    planes["terminal_traveled_bits.bin"] = planes["traveled_bits.bin"]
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
        "artifact_class": "diagnostic_acquisition",  # required by the unpublished REACH candidate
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
    evidence = {
        "schema": compare.EVIDENCE_SCHEMA, "capture_generation": generation, "formal_policy_sha256": policy,
        "canonical_query_dataset_sha256": query, "total_pixels": N,
        "consumed": {"schema": compare.CONSUMED_SCHEMA, "inputs": consumed_inputs(doc, settings),
                     "observations": 1, "divergent_observations": 0, "rows_dispatched": H},
        "artifacts": {name: write(cap / "formal_evidence" / name, encoded[name])
                      for name, _ in compare.EVIDENCE_PLANES},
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
        "campaign_binding": {"root": opts["campaign-root"], "run_id": run["run_id"], "prereg_sha256": sha,
                             "cell_id": role, "replicate_id": role},
        "engine_commit": COMMIT, "source_tree_state": "clean", "authored_diff_sha256": "",
        "source_fingerprint_sha256": HX["src"], "source_fingerprint_algorithm": "reach-r1b-source-state-v2",
        "authored_diff_algorithm": "reach-r1b-authored-diff-v1", "dll_sha256": HX["dll"],
        "dll_validation": "expected_sha256", "godot_version": {"string": "4.5.1-test"},
        "cmdline_user_args": list(args),
        "requested": requested, "authored": {**copy.deepcopy(readback), "film": {**readback["film"], "MaxDistance": 50.0}},
        "selected_before_formal": copy.deepcopy(readback), "effective_after_formal": copy.deepcopy(readback),
        "sealed_identity": {"field_source_content_sha256": HX["field"],
                            "frozen_field_source_content_sha256": HX["field"], "loaded_module_mvid": MVID},
        "execution_profile": {"os": "Windows", "display_server": "headless", "processor_name": "cpu",
                              "processor_count": 8, "pid": child["pid"],
                              "start_unix_time": (child["started_unix"] + child["finished_unix"]) / 2,
                              "execution_id": opts["execution-id"]},
        "formal": {"state": "complete", "processed_pixels": N, "total_pixels": N, "contact_replay_complete": True,
                   "probe_view_available": True, "generation": generation, "sealed_generation": generation,
                   "formal_policy_sha256": policy, "query_dataset_sha256": query, "process_frames": 5,
                   "elapsed_us": 1000, "query_count": 10},
        "film_size": [W, H], "pixel_domain": {"width": W, "height": H, "index": "row-major:y*width+x"},
        "portable_bundle": "ok", "disposition_bundle": "ok", "formal_evidence": "ok", "aux_planes": aux,
    }
    if mutate:
        mutate(meta, manifest_disposition, evidence)
    write(cap / "formal_evidence" / "manifest.json", json.dumps(evidence).encode())
    write(cap / "disposition" / "transport_disposition_manifest.json", json.dumps(manifest_disposition).encode())
    write(cap / "portable" / "manifest.json", json.dumps(manifest_portable).encode())
    write(cap / "meta.json", json.dumps(meta).encode())


def stage_files(stage: Path) -> dict:
    return {p.relative_to(stage).as_posix(): p.read_bytes() for p in stage.rglob("*") if p.is_file()}


def reseal(root: Path, role: str, change=None) -> None:
    """Regenerate the artifact list and checksums after editing a stage, as a forger or a careless tool would."""
    stage = root / f"run-{role}" / role
    path = stage / completion.RECORD
    value = json.loads(path.read_text())
    value["artifacts"] = completion.artifact_hashes(stage_files(stage))
    if change:
        change(value)
    path.write_text(json.dumps(value))
    run_pilot.write_sums(stage)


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

    def build(self, *, planes=None, mutate=None, starts=None) -> tuple[Path, Path, str]:
        path, sha = self.save()
        root = self.tmp / "root"
        for index, role in enumerate(contract.ROLES):
            run = self.doc["runs"][index]
            run_dir = root / run["run_id"]
            stage = run_dir / role
            execution_id = hashlib.sha256(role.encode()).hexdigest()[:32]
            started = (starts or {}).get(role, 1000.0 + index)
            child = {"pid": 100 + index, "started_unix": started, "finished_unix": started + 0.5}
            command = completion.harness_command("godot", WORKTREE, stage, str(root), self.doc, run, sha, execution_id)
            capture(stage / "cap", self.doc, sha, index, command, child, (planes or {}).get(role),
                    (mutate or {}).get(role))
            write(run_dir / "RUN.json", json.dumps({"run_id": run["run_id"], "prereg_sha256": sha, "role": role,
                                                    "order_index": index, "execution_id": execution_id}).encode())
            write(stage / "command.json", json.dumps(command).encode())
            write(stage / "exit_code.txt", b"0\n")
            record = completion.record(self.doc, sha, run, index, execution_id, command, child,
                                       completion.artifact_hashes(stage_files(stage)))
            write(stage / completion.RECORD, json.dumps(record).encode())
            run_pilot.write_sums(stage)
        return root, path, sha

    def verdict(self, expected: str, contains: str = "", **kwargs) -> dict:
        shutil.rmtree(self.tmp / "root", True)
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
        def mutate(meta, disposition, evidence):
            disposition["acquisition"]["camera_pose_raw_u32"][11] += 1
        self.verdict("INVALID", "camera pose", mutate={"B": mutate})

    def test_wrong_field_digest(self):
        def mutate(meta, disposition, evidence):
            meta["sealed_identity"]["field_source_content_sha256"] = "0" * 64
        for role in contract.ROLES:
            with self.subTest(role=role):
                self.verdict("INVALID", "field digest", mutate={role: mutate})

    def test_wrong_geometry_runtime_and_assembly(self):
        cases = (("geometry_snapshot", lambda m, d, e: d["acquisition"].update(geometry_snapshot_sha256="0" * 64)),
                 ("loaded assembly", lambda m, d, e: m["sealed_identity"].update(loaded_module_mvid="<null>")),
                 ("DLL differs", lambda m, d, e: m.update(dll_sha256="0" * 64)),
                 ("source fingerprint", lambda m, d, e: m.update(source_fingerprint_sha256="0" * 64)),
                 ("expected hash", lambda m, d, e: m.update(dll_validation="tracked_inputs_not_newer")),
                 ("Godot version", lambda m, d, e: m.update(godot_version={"string": "other"})),
                 ("processor_count", lambda m, d, e: m["execution_profile"].update(processor_count=4)),
                 ("sealed identity missing", lambda m, d, e: m.pop("sealed_identity")))
        for message, change in cases:
            with self.subTest(message):
                shutil.rmtree(self.tmp / "root", True)
                self.verdict("INVALID", message, mutate={"B": change})

    def test_effective_and_uncontrolled_settings(self):
        cases = (("disagrees", lambda m, d, e: m["effective_after_formal"]["film"].update(MaxDistance=10.0)),
                 ("disagrees", lambda m, d, e: m["effective_after_formal"]["rbr"].update(StepsPerRay=100.0)),
                 ("requested max_distance", lambda m, d, e: m["requested"].update(MaxDistance=4)),
                 ("recipe", lambda m, d, e: m["requested"].update(SMOKE_FilmResolutionScale=0.05)),
                 ("UseFieldGrid", lambda m, d, e: m["effective_after_formal"]["film"].update(UseFieldGrid=True)),
                 ("uncontrolled", lambda m, d, e: m["effective_after_formal"]["field"].update(Amp=1.4)),
                 ("film stride", lambda m, d, e: d["acquisition"].update(film_stride=2)))
        for message, change in cases:
            with self.subTest(message):
                shutil.rmtree(self.tmp / "root", True)
                self.verdict("INVALID", message, mutate={"B": change})

    def test_treatment_not_consumed(self):
        # Readbacks say SHORT, but the acquisition ran to the long cap.
        self.verdict("INVALID", "beyond-cap", planes={"B": {"traveled_bits.bin": [fbits(LONG)] * N}})

    def test_range_exhausted_short_of_cap(self):
        self.verdict("INVALID", "range termination short of",
                     planes={"A1": {"traveled_bits.bin": [fbits(8.0)] * N}})

    def test_same_policy_hash(self):
        def mutate(meta, disposition, evidence):
            meta["formal"]["formal_policy_sha256"] = HX["polA"]
            disposition["acquisition"]["formal_policy_sha256"] = HX["polA"]
            evidence["formal_policy_sha256"] = HX["polA"]
        root, path, sha = self.build(mutate={"B": mutate})
        portable = root / "run-B" / "B" / "cap" / "portable" / "manifest.json"
        doc = json.loads(portable.read_text())
        doc["runtime_provenance"]["formal_policy_sha256"] = HX["polA"]
        portable.write_text(json.dumps(doc))
        reseal(root, "B")
        result = compare.evaluate(root, path, sha)
        self.assertEqual("INVALID", result["verdict"])
        self.assertIn("treatment was not consumed", result["reasons"][0])

    def test_swapped_run_order(self):
        self.verdict("INVALID", "order A1, B, A2", starts={"A1": 2000.0})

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
        self.assertIn("contradicts the run: artifacts", compare.evaluate(root, path, sha)["reasons"][0])
        reseal(root, "B")  # relisting the bytes does not authenticate them against the capture's own manifest
        self.assertIn("SHA-256 mismatch", compare.evaluate(root, path, sha)["reasons"][0])
        plane.unlink()
        reseal(root, "B")
        self.assertEqual("INVALID", compare.evaluate(root, path, sha)["verdict"])

    def test_sentinel_and_binary32_interpretation(self):
        for name, bits in (("sentinel", 0xffffffff), ("nan", 0x7fc00000), ("negative", fbits(-1.0))):
            with self.subTest(name):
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

    def test_whole_mask_monotonicity_is_diagnostic_only(self):
        # Pixel 0 is absorbed at 3.0 in both baselines yet travels further under the shorter cap.
        base = {"traveled_bits.bin": [fbits(3.0)] + [fbits(LONG)] * (N - 1),
                "transport_disposition.bin": [3] + [7] * (N - 1)}
        result = self.verdict("PASS", planes={"A1": dict(base), "A2": dict(base)})
        self.assertEqual({"longer_under_B_than_A1_on_primary": 1, "longer_under_B_than_A2_on_primary": 1},
                         result["monotonicity_diagnostic"])

    def test_direction_failure_on_the_stratum(self):
        self.doc["analysis"]["min_engaged_pixels"] = 1
        short = {"traveled_bits.bin": [fbits(LONG - 1)] + [fbits(SHORT)] * (N - 1),
                 "transport_disposition.bin": [3] + [7] * (N - 1)}
        base = {"traveled_bits.bin": [fbits(8.0)] + [fbits(LONG)] * (N - 1),
                "transport_disposition.bin": [3] + [7] * (N - 1)}
        # B's pixel 0 exceeds its own cap, so the evidence is refused before direction is considered.
        self.verdict("INVALID", "beyond-cap", planes={"A1": dict(base), "B": short, "A2": dict(base)})
        base = {"traveled_bits.bin": [fbits(SHORT + 0.00005)] + [fbits(LONG)] * (N - 1),
                "transport_disposition.bin": [3] + [7] * (N - 1)}
        same = {"traveled_bits.bin": [fbits(SHORT)] * N}
        self.verdict("PASS", planes={"A1": dict(base), "B": same, "A2": dict(base)})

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
        no_probe = {"transport_disposition.bin": [5] + [7] * (N - 1)}
        result = self.verdict("PASS", planes={"A1": dict(no_probe), "A2": dict(no_probe)})
        counts = result["denominators"]
        self.assertEqual((N - 1, 1, {"no_probe": 1}), (counts["primary_pixels"], counts["unique_excluded_pixels"],
                                                       counts["unique_excluded_by_class"]))
        self.assertEqual({"A1": {"no_probe": 1}, "B": {}, "A2": {"no_probe": 1}},
                         counts["excluded_occurrences_by_run"])

    def test_incomplete_formal(self):
        self.verdict("INVALID", "incomplete Formal",
                     mutate={"B": lambda m, d, e: m["formal"].update(processed_pixels=N - 1)})

    def test_query_dataset_repeat(self):
        def mutate(meta, disposition, evidence):
            meta["formal"]["query_dataset_sha256"] = HX["qB"]
            disposition["acquisition"]["canonical_query_dataset_sha256"] = HX["qB"]
            evidence["canonical_query_dataset_sha256"] = HX["qB"]
        self.verdict("INCONCLUSIVE", "query datasets", mutate={"A2": mutate})

    def test_failed_marker_and_ceilings(self):
        root, path, sha = self.build()
        (root / "run-B" / "FAILED.json").write_text("{}")
        self.assertIn("marked failed", compare.evaluate(root, path, sha)["reasons"][0])
        self.doc["resources"]["max_engine_frames"] = 4
        shutil.rmtree(root)
        self.verdict("INVALID", "frame ceiling")

    def test_cutsheet_states_the_verdict(self):
        sheets = {}
        for verdict, minimum in (("PASS", 4), ("INCONCLUSIVE", N + 1)):
            self.doc["analysis"]["min_engaged_pixels"] = minimum
            shutil.rmtree(self.tmp / "root", True)
            out = self.tmp / f"{verdict}.png"
            meta = cutsheet.write_cutsheet(*self.build(), out)
            data = out.read_bytes()
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual(verdict, meta["verdict"])
            self.assertEqual(verdict, json.loads((self.tmp / f"{verdict}.png.json").read_text())["verdict"])
            self.assertIn(cutsheet.BANNERS[verdict].encode(), data)
            self.assertEqual(struct.unpack(">I", data[29:33])[0], zlib.crc32(data[12:29]))
            _, _, pixels, _ = cutsheet.sheet(self.tmp / "root", *self.save())
            text = cutsheet.BANNERS[verdict]
            self.assertEqual(bytes(cutsheet.banner(text, width)), pixels[:width * cutsheet.TEXT_ROWS])
            self.assertIn(0, pixels[:width * cutsheet.TEXT_ROWS])
            self.assertEqual(width * height, len(pixels))
            sheets[verdict] = pixels[:width * cutsheet.TEXT_ROWS]
        self.assertNotEqual(sheets["PASS"], sheets["INCONCLUSIVE"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            cutsheet.write_cutsheet(self.tmp / "root", *self.save(), self.tmp / "PASS.png")

    def test_cutsheet_refuses_invalid_and_does_not_reread(self):
        root, path, sha = self.build()
        calls = []
        original = compare.load_run
        self.addCleanup(setattr, compare, "load_run", original)
        compare.load_run = lambda *a: calls.append(a[-1]) or original(*a)
        cutsheet.sheet(root, path, sha)
        self.assertEqual([0, 1, 2], calls)  # the drawing reuses the runs the verdict came from
        (root / "run-B" / "FAILED.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "invalid"):
            cutsheet.sheet(root, path, sha)


def fake_assembly(mvid: str, decoy: str = "00000000-0000-0000-0000-0000000000d1") -> bytes:
    """A minimal PE whose Module table points at the SECOND GUID; a first-GUID shortcut reads the decoy."""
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
    struct.pack_into("<HH", data, root + 20, 0, 2)
    struct.pack_into("<II", data, root + 24, 0x40, 0x40)
    data[root + 32:root + 36] = b"#~\0\0"
    struct.pack_into("<II", data, root + 36, 0x80, 32)
    data[root + 44:root + 50] = b"#GUID\0"
    tables = root + 0x40
    struct.pack_into("<BBBB", data, tables + 4, 2, 0, 0, 1)
    struct.pack_into("<Q", data, tables + 8, 1)       # only the Module table
    struct.pack_into("<I", data, tables + 24, 1)      # one row
    struct.pack_into("<HHH", data, tables + 28, 0, 1, 2)  # Generation, Name, Mvid = GUID #2
    data[root + 0x80:root + 0x90] = uuid.UUID(decoy).bytes_le
    data[root + 0x90:root + 0xa0] = uuid.UUID(mvid).bytes_le
    return bytes(data)


class AuditFindings(Pilot):
    """Negative fixtures for the DOE-R1B independent audit."""

    def test_selected_cap_differs_from_requested(self):
        self.verdict("INVALID", "selected pre-Formal max_distance",
                     mutate={"B": lambda m, d, e: m["selected_before_formal"]["film"].update(MaxDistance=LONG)})

    def test_consumed_cap_differs_from_requested(self):
        def mutate(meta, disposition, evidence):
            evidence["consumed"]["inputs"]["far_for_sim"] = compare.f32_bits(LONG)
        self.verdict("INVALID", "consumed far_for_sim", mutate={"B": mutate})

    def test_additional_consumed_policy_input_differs(self):
        def mutate(meta, disposition, evidence):
            evidence["consumed"]["inputs"]["radius_safety"] = compare.f32_bits(0.75)
        self.verdict("INVALID", "horizon only", mutate={"B": mutate})
        self.verdict("INVALID", "A1 and A2 consumed different", mutate={"A2": mutate})

    def test_consumed_record_must_be_complete_stable_and_from_this_acquisition(self):
        cases = (("consumed input set", lambda m, d, e: e["consumed"]["inputs"].pop("beta")),
                 ("consumed input set", lambda m, d, e: e["consumed"]["inputs"].update(new_knob="i:1")),
                 ("mistyped", lambda m, d, e: e["consumed"]["inputs"].update(beta="0.5")),
                 ("changed during", lambda m, d, e: e["consumed"].update(divergent_observations=1)),
                 ("never observed", lambda m, d, e: e["consumed"].update(observations=0)),
                 ("every row", lambda m, d, e: e["consumed"].update(rows_dispatched=H - 1)),
                 ("another acquisition", lambda m, d, e: e.update(capture_generation=2)),
                 ("effective loop budget contradict", lambda m, d, e: e["consumed"]["inputs"].update(effective_loop_budget="i:400")),
                 ("not exported", lambda m, d, e: m.pop("formal_evidence")))
        for message, change in cases:
            with self.subTest(message):
                self.verdict("INVALID", message, mutate={"B": change})

    def test_absorption_at_the_cap_is_not_engagement(self):
        planes = {"transport_disposition.bin": [3] * N, "traveled_bits.bin": [fbits(SHORT)] * N}
        result = self.verdict("INCONCLUSIVE", "insufficient cap engagement", planes={"B": planes})
        self.assertEqual(0, result["denominators"]["engaged_pixels"])
        self.assertEqual((N, 0), (result["cap_accounting"]["B"]["reached_or_approached_cap"],
                                  result["cap_accounting"]["B"]["range_termination_unambiguous"]))

    def test_zero_question_zero_step_cannot_claim_range_exhaustion(self):
        zero = {"question_count.bin": [0] * N, "steps_integrated.bin": [0] * N}
        self.verdict("INVALID", "steps outside", planes={r: dict(zero) for r in contract.ROLES})
        silent = {"question_count.bin": [0] * N}
        self.verdict("INVALID", "disposition contradicts", planes={r: dict(silent) for r in contract.ROLES})

    def test_terminal_contradictions(self):
        for message, planes in (
                ("flags contradict", {"raw_terminal_flags.bin": [4] * N}),
                ("unsupported or unknown", {"termination.bin": [0] * N}),
                ("budget termination incompatible", {"transport_disposition.bin": [6] * N}),
                ("more questions than query opportunities", {"question_count.bin": [10 ** 6] * N})):
            with self.subTest(message):
                self.verdict("INVALID", message, planes={"A1": planes})

    def test_binary32_cap_boundary(self):
        threshold = compare.range_threshold(LONG)
        below = compare.as_float(fbits(threshold) - 1)
        self.assertLess(threshold, LONG - 1e-4)  # a binary64 comparison would refuse the engine's own boundary value
        on = {"traveled_bits.bin": [fbits(threshold)] * N}
        self.verdict("PASS", planes={"A1": dict(on), "A2": dict(on)})
        under = {"traveled_bits.bin": [fbits(below)] * N}
        self.verdict("INVALID", "range termination short of", planes={"A1": dict(under), "A2": dict(under)})

    def test_budget_exhaustion_hidden_by_disposition(self):
        planes = {"transport_disposition.bin": [2] + [7] * (N - 1), "termination.bin": [3] + [2] * (N - 1),
                  "raw_terminal_flags.bin": [4] + [2] * (N - 1),
                  "traveled_bits.bin": [fbits(9.0)] + [fbits(LONG)] * (N - 1),
                  "steps_integrated.bin": [101] + [50] * (N - 1)}
        result = self.verdict("INCONCLUSIVE", "step budget binds", planes={"A1": planes, "A2": dict(planes)})
        self.assertEqual(1, result["cap_accounting"]["A1"]["raw_budget_exhaustion"])
        self.assertNotIn("NoContact_BudgetExhausted", result["disposition_counts"]["A1"])

    def test_auxiliary_only_drift(self):
        drift = {"film_hit_target.bin": [3] + [255] * (N - 1)}
        result = self.verdict("PASS", planes={"A2": drift})
        self.assertEqual(1, result["auxiliary_A1_A2_differing_values"]["film_hit_target.bin"])
        self.doc["analysis"]["gate_auxiliary_repeat"] = True
        self.verdict("INCONCLUSIVE", "auxiliary repeatability", planes={"A2": drift})

    def test_wrong_complete_role_and_nonzero_exit(self):
        root, path, sha = self.build()
        stage = root / "run-B" / "B"
        good = (stage / completion.RECORD).read_bytes()
        reason = lambda: compare.evaluate(root, path, sha)["reasons"][0]
        # The audit reproduction: a wrong record, exit status 7 and regenerated checksums.
        (stage / completion.RECORD).write_text(json.dumps({"role": "wrong"}))
        (stage / "exit_code.txt").write_text("7\n")
        run_pilot.write_sums(stage)
        self.assertIn("zero exit", reason())
        (stage / "exit_code.txt").write_bytes(b"0\n")
        run_pilot.write_sums(stage)
        self.assertIn("completion record keys", reason())
        for key, value in (("role", "wrong"), ("run_id", "run-A1"), ("order_index", 2), ("manifest_sha256", "0" * 64),
                           ("exit_code", 7), ("exit_code", False), ("verification", "pending"),
                           ("command_sha256", "0" * 64), ("execution_id", "0" * 32), ("schema", "v0")):
            with self.subTest(key=key, value=value):
                (stage / completion.RECORD).write_bytes(good)
                reseal(root, "B", lambda record: record.update({key: value}))
                self.assertIn(f"contradicts the run: {key}", reason())
        (stage / completion.RECORD).write_bytes(good)
        run_pilot.write_sums(stage)
        self.assertEqual("PASS", compare.evaluate(root, path, sha)["verdict"])
        (root / "run-B" / "FAILED.json").write_text("{}")  # failure evidence outranks a valid record
        self.assertIn("marked failed", reason())

    def test_stale_or_duplicated_producer(self):
        def reused(meta, disposition, evidence):
            meta["execution_profile"]["execution_id"] = hashlib.sha256(b"A1").hexdigest()[:32]
        self.verdict("INVALID", "another execution identifier", mutate={"A2": reused})
        cases = (("not the launched child", lambda m, d, e: m["execution_profile"].update(pid=999)),
                 ("outside the launched process", lambda m, d, e: m["execution_profile"].update(start_unix_time=1.0)),
                 ("command line differs", lambda m, d, e: m["cmdline_user_args"].append("--max-distance=10.0")))
        for message, change in cases:
            with self.subTest(message):
                self.verdict("INVALID", message, mutate={"A2": change})

    def test_interrupted_publication(self):
        root, path, sha = self.build()
        stage = root / "run-A2" / "A2"
        os.replace(stage / completion.RECORD, stage / completion.PENDING)
        run_pilot.write_sums(stage)
        self.assertIn("interrupted", compare.evaluate(root, path, sha)["reasons"][0])


class ClosureFindings(Pilot):
    """Negative fixtures for the DOE-R1B offline-closure brief."""

    def every(self, change) -> dict:
        return {role: change for role in contract.ROLES}

    def consumed(self, **values) -> dict:
        return self.every(lambda m, d, e: e["consumed"]["inputs"].update(values))

    def test_invalid_outcome_and_effort_bytes(self):
        for name, message in (("outcomes.bin", "invalid outcome value"), ("effort_valid.bin", "invalid effort-valid")):
            for value in (255, 0 if name == "outcomes.bin" else 2):
                with self.subTest(name=name, value=value):
                    self.verdict("INVALID", message, planes=self.every({name: [value] * N}))
        self.verdict("INVALID", "invalid outcome value",
                     planes=self.every({"outcomes.bin": [255] * N, "effort_valid.bin": [255] * N}))

    def test_plane_values_that_contradict_their_neighbours(self):
        for message, planes in (
                ("outcome contradicts", {"outcomes.bin": [4] * N}),
                ("outcome contradicts", {"outcomes.bin": [5] * N}),
                ("no-numerical-failure", {"effort_valid.bin": [0] * N}),
                ("final step count", {"final_step_counts.bin": [1] * N}),
                ("policy step limit", {"policy_max_steps.bin": [100] * N}),
                ("outside 0..progress", {"queried_chord_bits.bin": [fbits(LONG + 1)] * N}),
                ("outside 0..progress", {"max_unqueried_gap_bits.bin": [0x7fc00000] * N}),
                ("without a contact", {"first_contact_step.bin": [3] * N}),
                ("outside the recorded path", {"contact_counts.bin": [1] * N, "first_contact_step.bin": [-2] * N,
                                               "transport_disposition.bin": [2] * N}),
                ("invalid hit-target", {"film_hit_target.bin": [200] * N}),
                ("hit position contradicts", {"film_hit_target.bin": [3] * N,
                                              "film_hit_position_f32x3.bin": [0x7fc00000] * (N * 3)})):
            with self.subTest(message=message, planes=sorted(planes)):
                self.verdict("INVALID", message, planes={"A1": planes})

    def test_missing_wrong_or_extra_terminal_plane_content(self):
        cases = (("plane hash mismatch", "termination.bin", bytes([3]) * N),
                 ("files missing or unexpected", "terminal_steps.bin", None),
                 ("files missing or unexpected", "extra.bin", b"x"))
        for message, name, data in cases:
            with self.subTest(name):
                shutil.rmtree(self.tmp / "root", True)
                root, path, sha = self.build()
                target = root / "run-B" / "B" / "cap" / "formal_evidence" / name
                if data is None:
                    target.unlink()
                else:
                    target.write_bytes(data)
                reseal(root, "B")
                message = "evidence hash mismatch" if message == "plane hash mismatch" else message
                self.assertIn(message, compare.evaluate(root, path, sha)["reasons"][0])
        self.verdict("INVALID", "wrong acquisition evidence schema",
                     mutate={"B": lambda m, d, e: e.update(note="extra")})

    def test_consumed_encodings_are_strict(self):
        for key, value, message in (("hit_back_faces", "b:maybe", "not a boolean"),
                                    ("hit_back_faces", "b:True", "not a boolean"),
                                    ("collision_every_n_steps", "i:01", "not a canonical integer"),
                                    ("collision_every_n_steps", "i:1.0", "not a canonical integer"),
                                    ("beta", "f32:7fc00000", "not a finite binary32"),
                                    ("beta", "f32:3F000000", "not a finite binary32"),
                                    ("boundary_ownership", "s:", "is empty"),
                                    ("curvature_grid_sha256", "s:latest", "not a SHA-256"),
                                    ("metric_steering_law", "s:Other", "unknown metric steering law"),
                                    ("active_transport_model", "s:Other", "unknown transport model")):
            with self.subTest(key=key, value=value):
                self.verdict("INVALID", message, mutate=self.consumed(**{key: value}))

    def test_contradictory_branch_and_budget(self):
        self.verdict("INVALID", "contradict each other",
                     mutate=self.consumed(emit_every_metric_step="b:true", effective_loop_budget="i:400"))
        self.verdict("INVALID", "contradict each other", mutate=self.consumed(effective_loop_budget="i:400"))

    def test_budget_derivation_follows_the_engine_resolver(self):
        base = {"use_integrated_field": "b:true", "steps_per_ray": "i:100", "metric_max_subdivisions": "i:2",
                "active_transport_model": "s:Metric_NullGeodesic"}
        self.assertEqual((True, 400), compare.resolve_budget(base))
        self.assertEqual((True, 3200), compare.resolve_budget({**base, "metric_max_subdivisions": "i:9"}))
        self.assertEqual((False, 100), compare.resolve_budget({**base, "use_integrated_field": "b:false"}))
        self.assertEqual((False, 100), compare.resolve_budget({**base, "active_transport_model": "s:GRIN_Optical"}))
        source = (run_pilot.WORKTREE / "RayBeamRenderer.cs").read_text(encoding="utf-8")
        for line in ("emitEveryMetricStep = UseIntegratedField && activeTransport == TransportModel.Metric_NullGeodesic;",
                     "? Mathf.Max(1, StepsPerRay * GetMetricAdaptiveStepMultiplier())",
                     "int subdivisions = Mathf.Clamp(MetricAdaptiveMaxSubdivisions, 0, 5);",
                     "return 1 << subdivisions;"):
            self.assertIn(line, source)

    def test_unsupported_branch_or_active_override(self):
        cases = ({"override_derivative_step": "b:true"}, {"derivative_aware_stepping": "b:true"},
                 {"override_derivative_min_steps": "b:true"}, {"override_metric_law": "b:true"},
                 {"override_metric_scalar": "b:true"}, {"metric_comparison_scalar": "f32:40000000"},
                 {"field_grid": "b:true"}, {"insight_plane": "b:true"},
                 {"active_transport_model": "s:Metric_NullGeodesic", "emit_every_metric_step": "b:true",
                  "metric_max_subdivisions": "i:2", "effective_loop_budget": "i:400"})
        for values in cases:
            with self.subTest(values=sorted(values)):
                self.verdict("INVALID", "unsupported branch or active override", mutate=self.consumed(**values))

    def test_curvature_grid_content_must_match(self):
        self.verdict("INVALID", "horizon only",
                     mutate={"B": lambda m, d, e: e["consumed"]["inputs"].update(curvature_grid_sha256="s:none")})

    def test_record_reads_resolved_values(self):
        source = (run_pilot.WORKTREE / "RayBeamRenderer.cs").read_text(encoding="utf-8")
        for call in ("IsDerivativeAwareSteppingEnabled()", "ResolveDerivativeAwareMinimumActiveAcceptedSteps()",
                     "GetEffectiveMetricSteeringLaw()", "ResolveMetricComparisonScalarOverride()"):
            start = source.index("public void DescribeConsumedTransportSettings(")
            self.assertIn(call, source[start:source.index("public int BuildRaySegmentsCamera_Pass1(")])

    def test_range_classification_on_the_final_iteration(self):
        coincident = {"steps_integrated.bin": [101] * N}
        result = self.verdict("INCONCLUSIVE", "final budget iteration", planes={"B": coincident})
        counts = result["denominators"]
        self.assertEqual((0, N), (counts["engaged_pixels"], counts["engagement_excluded_final_iteration"]))
        accounting = result["cap_accounting"]["B"]
        self.assertEqual((100, 0, N, 0, 0), tuple(accounting[k] for k in (
            "effective_loop_budget", "range_termination_unambiguous", "range_termination_on_final_iteration",
            "raw_budget_exhaustion", "other_termination")))
        # A baseline on its final iteration disqualifies that pixel too; step 100 of budget 100 does not.
        one = {"steps_integrated.bin": [101] + [50] * (N - 1)}
        result = self.verdict("PASS", planes={"A1": one, "A2": one})
        self.assertEqual((N - 1, 1), (result["denominators"]["engaged_pixels"],
                                      result["denominators"]["engagement_excluded_final_iteration"]))
        result = self.verdict("PASS", planes={"B": {"steps_integrated.bin": [100] * N}})
        self.assertEqual(N, result["denominators"]["engaged_pixels"])


class QueryAndTerminalClosure(Pilot):
    """Query/coverage relationships of the recorder, and what a ray's end may be called."""

    def every(self, change) -> dict:
        return {role: change for role in contract.ROLES}

    def all_rows(self, **values):
        return self.every({name + ".bin": [value] * N for name, value in values.items()})

    def test_reproduction_zero_queries_with_queried_chord(self):
        self.doc["analysis"]["classes"]["no_probe"] = "include"
        planes = {"transport_disposition.bin": [5] * N, "queried_chord_bits.bin": [fbits(LONG / 2)] * N,
                  "max_unqueried_gap_bits.bin": [fbits(0.5)] * N}
        self.verdict("INVALID", "queried chord without a question", planes=self.every(planes))

    def test_reproduction_two_contacts_for_one_question(self):
        self.verdict("INVALID", "more contacts than questions",
                     planes=self.all_rows(transport_disposition=2, question_count=1, contact_counts=2))

    def test_each_relationship(self):
        launch = {"transport_disposition.bin": [5] * N}
        cases = (("unqueried gap is not the whole progress", {**launch, "max_unqueried_gap_bits.bin": [fbits(0.5)] * N}),
                 ("more questions than query opportunities", {"question_count.bin": [10 ** 6] * N}),
                 ("more questions than query opportunities", {"question_count.bin": [-1] * N}),
                 ("queried chord beside a whole-progress gap", {"max_unqueried_gap_bits.bin": [fbits(SHORT)] * N,
                                                                "traveled_bits.bin": [fbits(SHORT)] * N}),
                 ("contact detail outside", {"transport_disposition.bin": [2] * N, "first_contact_step.bin": [1] * N}),
                 ("query failure without a question", {"transport_disposition.bin": [1] * N,
                                                       "raw_terminal_flags.bin": [2 | 32] * N,
                                                       "question_count.bin": [0] * N}))
        for message, planes in cases:
            with self.subTest(message=message, planes=sorted(planes)):
                self.verdict("INVALID", message, planes={"B": planes})

    def test_relationships_hold_outside_the_engagement_stratum(self):
        one = [2] + [1] * (N - 1)  # a single pixel of one run
        self.verdict("INVALID", "more contacts than questions",
                     planes={"A2": {"transport_disposition.bin": [2] + [7] * (N - 1), "contact_counts.bin":
                                    [one[0]] + [0] * (N - 1), "question_count.bin": [1] + [10] * (N - 1)}})

    def test_questions_while_hit_testing_is_off(self):
        off = lambda m, d, e: e["consumed"]["inputs"].update(pass1_hit_test="b:false")
        self.verdict("INVALID", "pass 1 had hit testing off", mutate=dict.fromkeys(contract.ROLES, off))

    def test_positive_progress_neither_queried_nor_unqueried(self):
        planes = self.all_rows(question_count=1, queried_chord_bits=0, max_unqueried_gap_bits=0)
        self.verdict("INVALID", "neither queried nor unqueried", planes=planes)

    def terminal(self, result, role="B"):
        return result["terminal_semantics"][role]

    def test_absorption_at_zero_travel(self):
        planes = {"transport_disposition.bin": [3] * N, "traveled_bits.bin": [0] * N, "steps_integrated.bin": [1] * N,
                  "question_count.bin": [0] * N}
        result = self.verdict("INCONCLUSIVE", "insufficient cap engagement", planes={"B": planes})
        self.assertEqual((N, 0, 0, 0), tuple(self.terminal(result)[k] for k in (
            "confirmed_field_absorption", "contact_related_early_stop", "unsupported_terminal_reason",
            "recorder_incomplete_or_failed")))
        self.assertEqual(0, self.terminal(result, "A1")["confirmed_field_absorption"])

    def test_absorption_after_contact(self):
        planes = {"transport_disposition.bin": [2] * N, "termination.bin": [1] * N, "raw_terminal_flags.bin": [1] * N,
                  "traveled_bits.bin": [fbits(SHORT)] * N}
        result = self.verdict("INCONCLUSIVE", "insufficient cap engagement", planes={"B": planes})
        self.assertEqual((N, N, 0), tuple(self.terminal(result)[k] for k in (
            "confirmed_field_absorption", "confirmed_field_absorption_after_contact", "contact_related_early_stop")))

    def test_complete_contact_record_is_impossible_when_contact_stops_the_ray(self):
        stop = {role: lambda m, d, e: e["consumed"]["inputs"].update(stop_on_hit="b:true") for role in contract.ROLES}
        self.verdict("INVALID", "contact stops the ray as unsupported", mutate=stop,
                     planes=self.all_rows(transport_disposition=2))

    def refused_with(self, planes) -> dict:
        result = self.verdict("INVALID", "incomplete or carry the unavailable sentinel", planes={"B": planes})
        counts = self.terminal(result)
        self.assertEqual((N, N, N), (counts["recorder_incomplete_or_failed"], counts["film_processed_pixels"],
                                     counts["film_total_pixels"]))
        self.assertEqual(0, counts["confirmed_field_absorption"])
        return counts

    def incomplete(self, **values) -> dict:
        base = {"transport_status": 4, "transport_disposition": 0}
        return {name + ".bin": [value] * N for name, value in {**base, **values}.items()}

    def test_unsupported_contact_stop_is_not_absorption(self):
        counts = self.refused_with(self.incomplete(termination=0, raw_terminal_flags=0, contact_counts=1, outcomes=4))
        self.assertEqual((N, 0, N), (counts["contact_related_early_stop"], counts["unsupported_terminal_reason"],
                                     counts["legacy_early_stop_outcome"]))

    def test_unsupported_terminal_reason_without_contact(self):
        counts = self.refused_with(self.incomplete(termination=0, raw_terminal_flags=0, outcomes=4))
        self.assertEqual((0, N), (counts["contact_related_early_stop"], counts["unsupported_terminal_reason"]))

    def test_incomplete_recorder_on_a_fully_processed_film(self):
        for status in (1, 2, 3, 4):
            with self.subTest(status=status):
                shutil.rmtree(self.tmp / "root", True)
                counts = self.refused_with(self.incomplete(transport_status=status))
                self.assertEqual((0, 0), (counts["contact_related_early_stop"], counts["unsupported_terminal_reason"]))

    def test_report_keeps_terminal_counts_for_a_refused_run(self):
        root, path, sha = self.build(planes={"B": self.incomplete(termination=0, raw_terminal_flags=0,
                                                                 contact_counts=1, outcomes=4)})
        self.assertIn('"contact_related_early_stop": 8', compare.report(compare.evaluate(root, path, sha)))

    def test_zero_coverage_matches_the_engine_formula(self):
        source = (run_pilot.WORKTREE / "src" / "XPrimeRay.ObservationLayer" / "FormalQueryCoverageV1.cs").read_text(
            encoding="utf-8")
        for line in ("float covered = 0f, maxGap = 0f, cursor = 0f;", "maxGap = Math.Max(maxGap, traveled - cursor);",
                     "BitConverter.SingleToUInt32Bits(Math.Min(traveled, covered)),"):
            self.assertIn(line, source)


class Runner(Pilot):
    IDENTITY = {"commit": COMMIT, "source_state": "clean", "source_fingerprint_sha256": HX["src"],
                "dll_sha256": HX["dll"], "dll_mvid": MVID}

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, campaign, "REQUIRED_DRIVE", campaign.REQUIRED_DRIVE)
        campaign.REQUIRED_DRIVE = os.path.splitdrive(str(self.tmp))[0].upper()
        self.root = str(self.tmp / "campaign")
        self.launched = []

    def run_pilot(self, launcher=None, identity=None, busy=lambda: False, environ=None):
        path, sha = self.save()

        def fake(command, stage, wall, ceiling):
            self.launched.append(stage.name)
            started = time.time()
            child = {"pid": 500 + len(self.launched), "started_unix": started, "finished_unix": started}
            capture(stage / "cap", self.doc, sha, contract.ROLES.index(stage.name), command, child)
            return 0, child
        run_pilot.execute(path, sha, self.root, "godot", launcher=launcher or fake,
                          identity=identity or (lambda g, d: dict(self.IDENTITY)), busy=busy, worktrees=[],
                          environ=environ if environ is not None else {})
        return path, sha

    def test_three_runs_then_verify(self):
        path, sha = self.run_pilot()
        self.assertEqual(list(contract.ROLES), self.launched)
        result = compare.evaluate(Path(self.root), path, sha)
        self.assertEqual("PASS", result["verdict"], result["reasons"])
        self.assertEqual(3, len(set(result["identity"]["execution_ids"].values())))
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
            return 7, {"pid": 1, "started_unix": 1.0, "finished_unix": 2.0}
        with self.assertRaisesRegex(ValueError, "exited 7"):
            self.run_pilot(launcher=fail)
        self.assertEqual(["A1"], self.launched)
        self.assertTrue((Path(self.root) / "run-A1" / "FAILED.json").is_file())
        self.assertFalse((Path(self.root) / "run-A1" / "A1" / completion.RECORD).exists())
        with self.assertRaisesRegex(ValueError, "never replaced"):
            self.run_pilot()

    def test_interrupted_completion_publication_is_retained(self):
        def interrupted(source, target):
            raise KeyboardInterrupt
        self.addCleanup(setattr, run_pilot.os, "replace", os.replace)
        run_pilot.os.replace = interrupted
        with self.assertRaises(KeyboardInterrupt):
            self.run_pilot()
        stage = Path(self.root) / "run-A1" / "A1"
        self.assertTrue((stage / completion.PENDING).is_file())
        self.assertFalse((stage / completion.RECORD).exists())
        self.assertTrue((Path(self.root) / "run-A1" / "FAILED.json").is_file())
        self.assertFalse(Path(self.root + ".lock").exists())

    def test_identity_drift(self):
        for key, value in (("source_state", "dirty"), ("dll_sha256", "0" * 64), ("dll_mvid", str(uuid.UUID(int=0))),
                           ("commit", "2" * 40)):
            self.root = str(self.tmp / f"drift-{key}")
            with self.subTest(key), self.assertRaises(ValueError):
                self.run_pilot(identity=lambda g, d: {**self.IDENTITY, key: value})
        self.assertEqual([], self.launched)
        calls = []

        def drift(godot, doc):
            calls.append(1)
            return {**self.IDENTITY, "source_state": "dirty" if len(calls) > 1 else "clean"}
        self.root = str(self.tmp / "drift-late")
        with self.assertRaisesRegex(ValueError, "not clean"):
            self.run_pilot(identity=drift)
        self.assertTrue((Path(self.root) / "run-A1" / "FAILED.json").is_file())

    def damaged(self, damage):
        def launcher(command, stage, wall, ceiling):
            self.launched.append(stage.name)
            now = time.time()
            child = {"pid": 7, "started_unix": now, "finished_unix": now}
            capture(stage / "cap", self.doc, self.save()[1], contract.ROLES.index(stage.name), command, child,
                    *damage[1:])
            damage[0](stage / "cap")
            return 0, child
        return launcher

    def assert_no_completion(self, message: str, damage) -> None:
        self.root = str(self.tmp / f"damaged-{len(self.launched)}")
        with self.assertRaisesRegex(ValueError, message):
            self.run_pilot(launcher=self.damaged(damage))
        root = Path(self.root)
        self.assertEqual([], sorted(root.rglob(completion.RECORD)))
        failure = json.loads((root / "run-A1" / "FAILED.json").read_text())
        self.assertEqual((run_pilot.FAILURE_SCHEMA, "A1"), (failure["schema"], failure["role"]))
        self.assertTrue((root / "run-A1" / "A1" / "cap" / "meta.json").is_file())  # evidence is retained
        self.assertFalse((root / "run-B").exists())
        self.assertEqual("INVALID", compare.evaluate(root, *self.save())["verdict"])

    def test_missing_formal_evidence_publishes_no_completion(self):
        self.assert_no_completion("files missing or unexpected",
                                  (lambda cap: shutil.rmtree(cap / "formal_evidence"),))

    def test_unverifiable_evidence_publishes_no_completion(self):
        self.assert_no_completion("evidence hash mismatch",
                                  (lambda cap: (cap / "formal_evidence" / "termination.bin").write_bytes(b"\3" * N),))
        self.assert_no_completion("files missing or unexpected",
                                  (lambda cap: (cap / "formal_evidence" / "manifest.json").unlink(),))
        self.assert_no_completion("invalid outcome value", (lambda cap: None, {"outcomes.bin": [255] * N}))
        self.assert_no_completion("another acquisition", (lambda cap: None, None,
                                                          lambda m, d, e: e.update(formal_policy_sha256="0" * 64)))
        self.assert_no_completion("not a boolean", (lambda cap: None, None,
                                                    lambda m, d, e: e["consumed"]["inputs"].update(has_camera="b:1")))

    def test_complete_acquisition_may_still_be_inconclusive(self):
        self.doc["analysis"]["min_engaged_pixels"] = N + 1
        path, sha = self.run_pilot()
        records = sorted(Path(self.root).rglob(completion.RECORD))
        self.assertEqual(3, len(records))
        self.assertEqual("acquisition_verified", json.loads(records[0].read_text())["verification"])
        self.assertNotIn("verdict", records[0].read_text())
        self.assertEqual("INCONCLUSIVE", compare.evaluate(Path(self.root), path, sha)["verdict"])

    def test_completion_is_the_last_write(self):
        seen = []
        real_replace = os.replace
        self.addCleanup(setattr, run_pilot.os, "replace", real_replace)

        def recording(source, target):
            run_dir = Path(target).parent.parent
            seen.append((sorted(p.name for p in Path(target).parent.glob("*")), (run_dir / "FAILED.json").exists()))
            real_replace(source, target)
        run_pilot.os.replace = recording
        self.run_pilot()
        for names, failed in seen:
            self.assertIn("SHA256SUMS.txt", names)
            self.assertNotIn(completion.RECORD, names)
            self.assertFalse(failed)
        self.assertEqual(3, len(seen))

    def test_environment_and_console_wrapper_refused(self):
        for name in ("XPRIME_WORKTREE", "XPRIME_PYTHON", "XPRIME_GODOT", "git_dir", "BASH_ENV", "DOTNET_STARTUP_HOOKS",
                     "XPRIMERAY_BUILD_FINGERPRINT", "WORMHOLE_PASS2_FIRST_HIT_REFINEMENT", "OVERSPACE_CAPTURE_PATH"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "environment overrides"):
                self.run_pilot(environ={name: "elsewhere"})
        path, sha = self.save()
        with self.assertRaisesRegex(ValueError, "console wrapper"):
            run_pilot.execute(path, sha, self.root, "Godot_console.exe", launcher=lambda *a: (0, {}), environ={})
        self.assertFalse(Path(self.root).exists())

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
        self.assertTrue((Path(self.root) / "run-A1" / "FAILED.json").is_file())

    def test_root_inside_worktree(self):
        path, sha = self.save()
        with self.assertRaisesRegex(ValueError, "overlaps"):
            run_pilot.execute(path, sha, self.root, "godot", launcher=lambda *a: 0, worktrees=[str(self.tmp)], environ={})

    def test_harness_command(self):
        command = completion.harness_command("godot", WORKTREE, self.tmp, "root", self.doc, self.doc["runs"][1], "s", "e")
        for wanted in ("--max-distance=4.0", "--auto-range=false", "--field=true", "--film-scale=0.05", "--live=off",
                       "--recorder=true", "--doe-evidence=true", "--execution-id=e",
                       "--dll-validation=expected_sha256"):
            self.assertIn(wanted, command)
        self.assertEqual(WORKTREE, command[command.index("--path") + 1])
        harness = (_HERE.parent / "reach_r1b" / "reach_capture.gd").read_text(encoding="utf-8")
        for argument in command[command.index("--") + 1:]:
            self.assertIn(argument[2:].split("=")[0], harness)
        self.assertIn('film.call("CaptureFormalAcquisitionEvidenceBundle"', harness)

    def test_consumed_schema_matches_the_engine_writer(self):
        source = "".join((run_pilot.WORKTREE / name).read_text(encoding="utf-8")
                         for name in ("GrinFilmCamera.cs", "RayBeamRenderer.cs"))
        written = set(re.findall(r'(?:consumed|inputs)\["([a-z0-9_]+)"\] = ', source))
        self.assertEqual(set(compare.CONSUMED_KEYS), written)

    def test_mvid_comes_from_the_module_table(self):
        self.assertEqual(MVID, run_pilot.read_mvid(fake_assembly(MVID)))
        self.assertNotEqual(MVID, run_pilot.read_mvid(fake_assembly("00000000-0000-0000-0000-0000000000ff")))
        for data in (b"MZ", bytes(64), fake_assembly(MVID)[:0x450]):
            with self.assertRaises(ValueError):
                run_pilot.read_mvid(data)


if __name__ == "__main__":
    unittest.main()
