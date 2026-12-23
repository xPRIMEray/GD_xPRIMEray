"""Adversarial offline tests for REACH-R1B campaign isolation, provenance and preregistration. No Godot.

Every preregistration value below is a synthetic test fixture, not a proposed scientific setting.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import campaign
from test_tools import COMMIT, DLL_SHA, FINGERPRINT, make_capture, seal
from verify_capture import AUX_PLANES, SCENE_ID, SCENE_PATH, comparison_identity, load_json, verify_capture, verify_rung

SHARED_DRIVE = os.path.isdir("W:\\")
REQUESTED = {"steps": "StepsPerRay", "step_length": "StepLength", "min_step": "MinStepLength",
             "max_step": "MaxStepLength", "max_distance": "MaxDistance", "auto_range": "AutoRangeDepth",
             "field": "FieldEnabled"}


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def rewrite(path: Path, change) -> None:
    value = load_json(path)
    change(value)
    write_json(path, value)


def fixture_prereg(expected=None) -> dict:
    cells = [{"cell_id": f"c{i}", "deliberate": {"steps": i}} for i in range(1, 8)]
    replicates = ["r1", "r2", "r3"]
    return {
        "schema": campaign.PREREG_SCHEMA, "campaign_id": "test-only",
        "expected": expected or {"commit": COMMIT, "source_fingerprint_sha256": FINGERPRINT, "dll_sha256": DLL_SHA},
        "scene": {"path": SCENE_PATH, "semantic_scene_id": SCENE_ID}, "film_size": [3, 2],
        "fixed": {"step_length": 1.0, "min_step": 1.0, "max_step": 2.0, "max_distance": 3.0,
                  "auto_range": False, "field": True},
        "cells": cells, "replicates": replicates,
        "order": {"method": "test", "seed": 0, "sequence": [
            {"run_id": f"{c['cell_id']}-{r}", "cell_id": c["cell_id"], "replicate_id": r}
            for r in replicates for c in cells]},
        "resources": {"max_wall_seconds_per_run": 120, "max_output_bytes_per_run": 10_000_000,
                      "min_free_bytes_before_run": campaign.MIN_FREE_FLOOR, "budget_frames": 5},
        "abort_rules": ["test"], "metrics": ["test"], "contrasts": ["test"],
    }


def fake_godot(argv: list[str]) -> int:
    """Stand-in for the capture harness: writes a synthetic v2 capture from the runner's arguments."""
    opts = dict(a[2:].split("=", 1) for a in argv[argv.index("--") + 1:] if a.startswith("--") and "=" in a)
    cap = make_capture(Path(opts["out"]), opts["label"], source_state=opts["source-state"])
    number = {k: float(opts[k.replace("_", "-")]) for k in ("step_length", "min_step", "max_step", "max_distance")
              if k.replace("_", "-") in opts}
    settings = dict(number, steps=int(opts.get("steps", 1)),
                    auto_range=opts.get("auto-range") == "true", field=opts.get("field") == "true")
    if os.environ.get("FAKE_OVERRIDE_STEPS"):
        settings["steps"] += 1
    requested = {REQUESTED[k]: v for k, v in settings.items()}
    requested.update(RecordFormalTransportLedger=True, RenderStepMaxMs=600000, UpdateEveryFrame_LIVE=False)

    def meta(value):
        value.update(engine_commit=opts["commit"], authored_diff_sha256=opts["diff-sha"],
                     source_fingerprint_sha256=opts["source-fingerprint"], dll_sha256=opts["dll-sha"],
                     requested=requested, effective_after_formal={
                         "rbr": {k: requested.get(k) for k in
                                 ("StepsPerRay", "StepLength", "MinStepLength", "MaxStepLength")},
                         "film": {k: requested.get(k) for k in ("MaxDistance", "AutoRangeDepth")},
                         "field": {"Enabled": requested.get("FieldEnabled")}},
                     campaign_binding={"root": opts["campaign-root"], "run_id": opts["run-id"],
                                       "prereg_sha256": opts["prereg-sha"], "cell_id": opts["cell-id"],
                                       "replicate_id": opts["replicate-id"]})

    rewrite(cap / "meta.json", meta)
    rewrite(cap / "portable" / "manifest.json", lambda m: (
        m["engine"].update(engine_commit=opts["commit"]),
        m["runtime_provenance"].update(authored_diff_sha256=opts["diff-sha"])))
    rewrite(cap / "disposition" / "transport_disposition_manifest.json", lambda m: m["source"].update(
        engine_commit=opts["commit"], authored_diff_sha256=opts["diff-sha"]))
    return 0


class CaptureTampering(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def cap(self, name="a", **kwargs) -> Path:
        return make_capture(self.base / name / "cap", "reference", **kwargs)

    def test_flipped_byte_in_each_auxiliary_plane_refused(self):
        for index, plane in enumerate(("film.png", "film_hit_target.bin", "film_hit_position_f32x3.bin")):
            cap = self.cap(str(index))
            data = bytearray((cap / plane).read_bytes())
            data[-1] ^= 1
            (cap / plane).write_bytes(data)
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                verify_capture(cap)

    def test_auxiliary_record_dtype_shape_count_order_generation_refused(self):
        cases = [("dtype", "int8", "dtype"), ("shape", [3, 2], "shape"), ("byte_count", 7, "byte length"),
                 ("index_order", "column-major", "index order"), ("acquisition_generation", 4, "generation"),
                 ("sha256", "0" * 64, "SHA-256 mismatch")]
        for index, (field, value, message) in enumerate(cases):
            cap = self.cap(str(index))
            rewrite(cap / "meta.json", lambda m: m["aux_planes"]["film_hit_target.bin"].update({field: value}))
            with self.assertRaisesRegex(ValueError, message):
                verify_capture(cap)

    def test_missing_or_extra_auxiliary_record_refused(self):
        cap = self.cap()
        rewrite(cap / "meta.json", lambda m: m["aux_planes"].pop("film.png"))
        with self.assertRaisesRegex(ValueError, "plane set"):
            verify_capture(cap)

    def test_earlier_contract_refused(self):
        cap = self.cap()
        rewrite(cap / "meta.json", lambda m: m.update(contract_id="xprimeray.reach-r1b.diagnostic-capture.v1"))
        with self.assertRaisesRegex(ValueError, "contract"):
            verify_capture(cap)

    def test_invalid_film_dimensions_refused(self):
        for index, size in enumerate(([0, 2], [3, -2], [3], [True, 2], [2, 3])):
            cap = self.cap(str(index))
            rewrite(cap / "meta.json", lambda m: m.update(film_size=size))
            with self.assertRaises(ValueError):
                verify_capture(cap)

    def test_rung_checksums_required_and_exact(self):
        cap = self.cap()
        with self.assertRaisesRegex(ValueError, "missing"):
            verify_rung(cap)
        seal(cap)
        verify_rung(cap)
        (cap / "stray.txt").write_text("x")
        with self.assertRaisesRegex(ValueError, "does not match"):
            verify_rung(cap)
        (cap / "stray.txt").unlink()
        (cap / "film.png").write_bytes((cap / "film.png").read_bytes() + b"x")
        with self.assertRaisesRegex(ValueError, "rung SHA-256 mismatch"):
            verify_rung(cap)

    def test_comparison_identity_separates_dll_and_fingerprint_on_clean_trees(self):
        meta = verify_capture(self.cap())
        for key in ("dll_sha256", "source_fingerprint_sha256", "scene_path"):
            self.assertNotEqual(comparison_identity(meta), comparison_identity(dict(meta, **{key: "9" * 64})))

    def comparison_set(self) -> dict:
        caps = {}
        for label, run in (("reference", "p"), ("intermediate", "i"), ("extended", "p")):
            caps[label] = make_capture(self.base / run / label / "cap", label)
            seal(caps[label])
        return caps

    def run_images(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", "-B", str(HERE / "make_comparison_images.py"),
                               str(self.base / "p"), str(self.base / "i"), str(self.base / "out")],
                              capture_output=True, text=True)

    def test_comparison_images_label_fingerprint_and_authored_diff_correctly(self):
        self.comparison_set()
        result = self.run_images()
        self.assertEqual(result.returncode, 0, result.stderr)
        record = load_json(self.base / "out" / "PROVENANCE.json")["captures"]["reference"]
        self.assertEqual(record["source_fingerprint_sha256"], FINGERPRINT)
        self.assertEqual(record["authored_diff_sha256"], "")
        self.assertEqual(record["dll_sha256"], DLL_SHA)

    def test_comparison_images_refuse_mismatched_dll(self):
        caps = self.comparison_set()
        rewrite(caps["intermediate"] / "meta.json", lambda m: m.update(dll_sha256="8" * 64))
        seal(caps["intermediate"])
        result = self.run_images()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DLL", result.stderr)
        self.assertFalse((self.base / "out").exists())

    def run_tool(self, script: str, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", "-B", str(HERE / script), *map(str, args)],
                              capture_output=True, text=True)

    def test_analyzers_accept_a_matched_set_and_refuse_a_mismatched_dll(self):
        caps = self.comparison_set()
        for label, steps in (("intermediate", 525), ("extended", 700)):
            rewrite(caps[label] / "meta.json",
                    lambda m: m["effective_after_formal"]["rbr"].update(StepsPerRay=steps))
            seal(caps[label])
        runs = (("analyze_pilot.py", self.base / "p"), ("analyze_three_rungs.py", self.base / "p", self.base / "i"))
        for run in runs:
            result = self.run_tool(*run)
            self.assertEqual(result.returncode, 0, result.stderr)
        rewrite(caps["extended"] / "meta.json", lambda m: m.update(dll_sha256="8" * 64))
        seal(caps["extended"])
        for run in runs:
            result = self.run_tool(*run)
            self.assertEqual(result.returncode, 2)
            self.assertIn("DLL", result.stderr)


class Preregistration(unittest.TestCase):
    def test_complete_fixture_accepted(self):
        settings = campaign.validate_prereg(fixture_prereg())
        self.assertEqual(len(settings), 7)

    def test_malformed_documents_refused(self):
        def mutate(change):
            doc = fixture_prereg()
            change(doc)
            return doc
        sequence = lambda d: d["order"]["sequence"]
        cases = {
            "missing member": lambda d: d.pop("metrics"),
            "unknown member": lambda d: d.update(override={}),
            "null setting": lambda d: d["fixed"].update(step_length=None),
            "null seed": lambda d: d["order"].update(seed=None),
            "six cells": lambda d: d["cells"].pop(),
            "duplicate cell": lambda d: d["cells"][1].update(cell_id="C1"),
            "equal cells": lambda d: d["cells"][1].update(deliberate={"steps": 1}),
            "fixed and deliberate": lambda d: d["fixed"].update(steps=1),
            "parameter missing": lambda d: d["fixed"].pop("field"),
            "unknown parameter": lambda d: d["fixed"].update(bend_scale=1.0),
            "bool as int": lambda d: d["cells"][0]["deliberate"].update(steps=True),
            "negative": lambda d: d["fixed"].update(max_distance=-1),
            "min above max": lambda d: d["fixed"].update(min_step=9.0),
            "two replicates": lambda d: d["replicates"].pop(),
            "repeated replicate": lambda d: d.update(replicates=["r1", "r1", "r2"]),
            "20 runs": lambda d: sequence(d).pop(),
            "duplicate run id": lambda d: sequence(d)[1].update(run_id=sequence(d)[0]["run_id"].upper()),
            "duplicate pair": lambda d: sequence(d)[1].update(cell_id="c1"),
            "traversal run id": lambda d: sequence(d)[0].update(run_id="..\\x"),
            "free floor": lambda d: d["resources"].update(min_free_bytes_before_run=1),
            "no ceiling": lambda d: d["resources"].pop("max_output_bytes_per_run"),
            "empty abort rules": lambda d: d.update(abort_rules=[]),
            "other scene": lambda d: d["scene"].update(path="res://other.tscn"),
            "short commit": lambda d: d["expected"].update(commit="abc"),
        }
        for name, change in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                campaign.validate_prereg(mutate(change))

    def test_digest_duplicate_member_and_non_finite_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prereg.json"
            text = json.dumps(fixture_prereg())
            for body, message in ((text[:-1] + ',"campaign_id":"x"}', "duplicate JSON"),
                                  (text.replace('"max_distance": 3.0', '"max_distance": NaN'), "non-finite")):
                path.write_text(body, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, message):
                    campaign.load_prereg(path, hashlib.sha256(path.read_bytes()).hexdigest())
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "supplied SHA-256"):
                campaign.load_prereg(path, "0" * 64)


# Every place a capture states the Formal acquisition generation: (file, path to the object, key).
PORTABLE = "portable/manifest.json"
DISPOSITION = "disposition/transport_disposition_manifest.json"
LINKED_GENERATIONS = [("meta.json", ("formal",), "generation"), ("meta.json", ("formal",), "sealed_generation"),
                      *[("meta.json", ("aux_planes", plane), "acquisition_generation") for plane in AUX_PLANES],
                      (PORTABLE, ("acquisition",), "generation"),
                      (PORTABLE, ("same_generation_proof",), "generation_at_export_start"),
                      (PORTABLE, ("same_generation_proof",), "generation_at_export_end"),
                      (DISPOSITION, ("acquisition",), "capture_generation")]
ZERO_COUNTERS = [(("acquisition",), "unprocessed"),
                 *[(("same_generation_proof",), f"{name}_during_export") for name in
                   ("transport_requests", "render_steps", "selected_transport", "refinements", "resets")]]


def put(cap: Path, name: str, where: tuple, key: str, value) -> None:
    def change(document):
        for part in where:
            document = document[part]
        assert key in document
        document[key] = value
    rewrite(cap / name, change)


class GenerationIntegrity(unittest.TestCase):
    """Generation 1 is used throughout because True == 1 == 1.0 in Python."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cap = make_capture(Path(self.tmp.name) / "cap", "reference")
        for name, where, key in LINKED_GENERATIONS:
            put(self.cap, name, where, key, 1)
        self.clean = {path: path.read_bytes() for path in self.cap.rglob("*.json")}

    def restore(self):
        for path, data in self.clean.items():
            path.write_bytes(data)

    def test_consistent_positive_integer_generation_accepted(self):
        verify_capture(self.cap)

    def test_each_linked_generation_field_must_be_the_same_positive_integer(self):
        for name, where, key in LINKED_GENERATIONS:
            for value in (True, False, 1.0, "1", 0, -1, 2, None):
                self.restore()
                put(self.cap, name, where, key, value)
                with self.subTest(file=name, key=key, where=where, value=value), \
                        self.assertRaisesRegex(ValueError, "generation"):
                    verify_capture(self.cap)

    def test_consistently_wrong_type_everywhere_refused(self):
        for value in (True, 1.0, "1", 0, -1):
            self.restore()
            for name, where, key in LINKED_GENERATIONS:
                put(self.cap, name, where, key, value)
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "generation"):
                verify_capture(self.cap)

    def test_zero_counters_must_be_integer_zero(self):
        for where, key in ZERO_COUNTERS:
            for value in (False, 0.0, "0", 1, None):
                self.restore()
                put(self.cap, PORTABLE, where, key, value)
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    verify_capture(self.cap)


class CaptureMetadataTypes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cap = make_capture(Path(self.tmp.name) / "cap", "reference")
        self.clean = {path: path.read_bytes() for path in self.cap.rglob("*.json")}

    def restore(self):
        for path, data in self.clean.items():
            path.write_bytes(data)

    def test_dimension_and_pixel_count_types(self):
        fields = [("meta.json", ("pixel_domain",), "width", 3),
                  ("meta.json", ("pixel_domain",), "height", 2),
                  ("meta.json", ("formal",), "processed_pixels", 6),
                  ("meta.json", ("formal",), "total_pixels", 6),
                  (PORTABLE, ("acquisition",), "width", 3),
                  (PORTABLE, ("acquisition",), "height", 2),
                  (PORTABLE, ("acquisition",), "total_pixels", 6),
                  (DISPOSITION, ("acquisition",), "width", 3),
                  (DISPOSITION, ("acquisition",), "height", 2)]
        for name, where, key, expected in fields:
            for value in (float(expected), str(expected), True, None, 0, expected + 1):
                self.restore()
                put(self.cap, name, where, key, value)
                with self.subTest(file=name, where=where, key=key, value=value), \
                        self.assertRaisesRegex(ValueError, "dimensions|pixel-domain|acquisition"):
                    verify_capture(self.cap)

    def test_auxiliary_shape_components_are_integers(self):
        for plane in AUX_PLANES:
            shape = self.clean[self.cap / "meta.json"]
            shape = json.loads(shape)["aux_planes"][plane]["shape"]
            for index, expected in enumerate(shape):
                self.restore()
                wrong = shape.copy()
                wrong[index] = float(expected)
                put(self.cap, "meta.json", ("aux_planes", plane), "shape", wrong)
                with self.subTest(plane=plane, index=index), self.assertRaisesRegex(ValueError, "shape"):
                    verify_capture(self.cap)

    def test_completion_flags_require_true(self):
        for key in ("contact_replay_complete", "probe_view_available"):
            for value in (1, 1.0, "true", "false", [True], False, None):
                self.restore()
                put(self.cap, "meta.json", ("formal",), key, value)
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "sealed contact/probe"):
                    verify_capture(self.cap)

    def test_recorder_requires_explicit_boolean(self):
        for value in (1, 1.0, "true", "false", [True], 0, 0.0, None):
            self.restore()
            put(self.cap, "meta.json", ("requested",), "RecordFormalTransportLedger", value)
            # Falsey non-booleans used to bypass disposition verification.
            if not value:
                rewrite(self.cap / "meta.json", lambda m: m.update(disposition_bundle="recorder_disabled"))
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "RecordFormalTransportLedger"):
                verify_capture(self.cap)
        self.restore()
        rewrite(self.cap / "meta.json", lambda m: (m["requested"].pop("RecordFormalTransportLedger"),
                                                    m.update(disposition_bundle="recorder_disabled")))
        with self.assertRaisesRegex(ValueError, "RecordFormalTransportLedger"):
            verify_capture(self.cap)

    def test_both_explicit_recorder_modes_are_supported(self):
        verify_capture(self.cap)
        put(self.cap, "meta.json", ("requested",), "RecordFormalTransportLedger", False)
        rewrite(self.cap / "meta.json", lambda m: m.update(disposition_bundle="recorder_disabled"))
        verify_capture(self.cap)


def applied_fixture():
    """A frozen cell and the capture metadata that matches it exactly."""
    settings = {"steps": 2000000, "step_length": 0.05, "min_step": 0.05, "max_step": 0.2, "max_distance": 50.0,
                "auto_range": True, "field": False}
    requested = {REQUESTED[k]: v for k, v in settings.items()}
    requested.update(RecordFormalTransportLedger=True, RenderStepMaxMs=600000, UpdateEveryFrame_LIVE=False)
    f32 = lambda v: struct.unpack("<f", struct.pack("<f", v))[0]
    effective = {"rbr": {"StepsPerRay": 2000000, "StepLength": f32(0.05), "MinStepLength": f32(0.05),
                         "MaxStepLength": f32(0.2)},
                 "film": {"MaxDistance": 50.0, "AutoRangeDepth": True}, "field": {"Enabled": False}}
    return settings, {"requested": requested, "effective_after_formal": effective}


class AppliedSettings(unittest.TestCase):
    def refused(self, section, key, value):
        settings, meta = applied_fixture()
        target = meta["requested"] if section == "requested" else meta["effective_after_formal"][section]
        target[key] = value
        with self.subTest(section=section, key=key, value=value), \
                self.assertRaisesRegex(ValueError, "overridden"):
            campaign.check_applied(meta, settings)

    def test_exact_match_and_float32_readback_accepted(self):
        settings, meta = applied_fixture()
        campaign.check_applied(meta, settings)
        self.assertNotEqual(meta["effective_after_formal"]["rbr"]["MaxStepLength"], 0.2)

    def test_large_integer_off_by_one_refused(self):
        for section in ("requested", "rbr"):
            self.refused(section, "StepsPerRay", 2000001)
            self.refused(section, "StepsPerRay", 1999999)
        self.refused("requested", "RenderStepMaxMs", 600001)

    def test_near_tolerance_float_override_refused(self):
        for name, section, key in (("step_length", "rbr", "StepLength"), ("min_step", "rbr", "MinStepLength"),
                                   ("max_step", "rbr", "MaxStepLength"), ("max_distance", "film", "MaxDistance")):
            settings, meta = applied_fixture()
            near = settings[name] * (1 + 9e-7)  # inside the former 1e-6 relative tolerance
            self.refused(section, key, near)
            self.refused("requested", key, near)
            # even the float32 image of the value is not acceptable where the harness recorded its request
            self.refused("requested", key, meta["effective_after_formal"][section][key] * (1 + 1e-12))

    def test_booleans_and_integers_never_compare_equal(self):
        for section, key, value in (
                ("requested", "AutoRangeDepth", 1), ("film", "AutoRangeDepth", 1), ("requested", "FieldEnabled", 0),
                ("field", "Enabled", 0), ("requested", "RecordFormalTransportLedger", 1),
                ("requested", "UpdateEveryFrame_LIVE", 0), ("requested", "StepsPerRay", 2000000.0),
                ("rbr", "StepsPerRay", "2000000"), ("rbr", "StepLength", True), ("film", "MaxDistance", None)):
            self.refused(section, key, value)
        settings, meta = applied_fixture()
        settings["steps"] = 1
        meta["requested"]["StepsPerRay"] = meta["effective_after_formal"]["rbr"]["StepsPerRay"] = True
        with self.assertRaisesRegex(ValueError, "overridden"):
            campaign.check_applied(meta, settings)

    def test_float_settings_require_a_json_float(self):
        for key, section, wanted in (("StepLength", "rbr", 1.0), ("MinStepLength", "rbr", 1.0),
                                     ("MaxStepLength", "rbr", 2.0), ("MaxDistance", "film", 50.0)):
            for target in ("requested", section):
                settings, meta = applied_fixture()
                name = {v: k for k, v in REQUESTED.items()}[key]
                settings[name] = wanted
                meta["requested"][key] = meta["effective_after_formal"][section][key] = wanted
                campaign.check_applied(meta, settings)
                box = meta["requested"] if target == "requested" else meta["effective_after_formal"][target]
                for value in (int(wanted), str(wanted), True):
                    box[key] = value
                    with self.subTest(target=target, key=key, value=value), \
                            self.assertRaisesRegex(ValueError, "overridden"):
                        campaign.check_applied(meta, settings)

    def test_requested_float32_image_is_not_accepted(self):
        for key, section in (("StepLength", "rbr"), ("MinStepLength", "rbr"), ("MaxStepLength", "rbr")):
            settings, meta = applied_fixture()
            self.refused("requested", key, meta["effective_after_formal"][section][key])


@unittest.skipUnless(SHARED_DRIVE, "W: is not available")
class CampaignRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="reach_r1b_test_", dir="W:\\")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.tree = self.base / "tree"
        (self.tree / ".git").mkdir(parents=True)

    def open(self, root, sha=""):
        return campaign.open_root(str(root), [str(self.tree)], sha)

    def test_roots_in_around_or_off_drive_refused(self):
        for root in (self.tree / "output", self.base, "C:\\reach_campaign", "relative\\root", "W:\\"):
            with self.subTest(str(root)), self.assertRaises(ValueError):
                self.open(root)

    def test_junction_into_a_worktree_refused(self):
        link = self.base / "link"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.tree)], check=True, capture_output=True)
        self.addCleanup(os.rmdir, link)
        with self.assertRaisesRegex(ValueError, "inside a Git worktree|overlaps"):
            self.open(link / "campaign")

    def test_contaminated_roots_refused(self):
        dirty = self.base / "dirty"
        dirty.mkdir()
        (dirty / "left_over.txt").write_text("x")
        with self.assertRaisesRegex(ValueError, "no campaign marker"):
            self.open(dirty)
        root = self.base / "root"
        self.open(root)
        (root / "foreign").mkdir()
        with self.assertRaisesRegex(ValueError, "contaminated"):
            self.open(root)
        (root / "foreign").rmdir()
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.open(root, "1" * 64)

    def test_duplicate_run_ids_refused(self):
        root = self.open(self.base / "root")
        campaign.claim_run(root, "run-1", {"run_id": "run-1"})
        for run_id in ("run-1", "RUN-1"):
            with self.assertRaisesRegex(ValueError, "duplicate run id"):
                campaign.claim_run(root, run_id, {})
        with self.assertRaisesRegex(ValueError, "invalid run id"):
            campaign.claim_run(root, "../escape", {})


def git_bash() -> str | None:
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else ():
        if (parent / "bin" / "bash.exe").is_file():
            return str(parent / "bin" / "bash.exe")
    return None


@unittest.skipUnless(SHARED_DRIVE and git_bash(), "needs W: and Git Bash")
class RunnerEndToEnd(unittest.TestCase):
    """run_pilot.sh against a throwaway repository and the fake harness above."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="reach_r1b_e2e_", dir="W:\\")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.tree = self.base / "tree"
        build = self.tree / ".godot" / "mono" / "temp" / "bin" / "Debug"
        build.mkdir(parents=True)
        (build / "GodotSharp.dll").write_bytes(b"fake")
        (build / "Physical Light and Camera Units.dll").write_bytes(b"fake-game")
        (self.tree / ".gitignore").write_bytes(b".godot/\n")  # LF: the runner pins core.autocrlf=false
        for args in (["init", "-q"], ["add", ".gitignore"],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "t"]):
            subprocess.run(["git", "-C", str(self.tree), *args], check=True, capture_output=True)
        godot = self.base / "fake_godot.sh"
        godot.write_text(f'#!/usr/bin/env bash\nexec "{Path(sys.executable).as_posix()}" -I -B '
                         f'"{(HERE / "test_campaign.py").as_posix()}" --fake-godot "$@"\n', newline="\n")
        self.env = dict(os.environ, XPRIME_WORKTREE=self.tree.as_posix(), XPRIME_GODOT=godot.as_posix(),
                        XPRIME_PYTHON=Path(sys.executable).as_posix())
        self.env.pop("XPRIME_EXPECTED_DLL_SHA256", None)
        self.root = self.base / "campaign"

    def run_pilot(self, *args, **env):
        return subprocess.run([git_bash(), (HERE / "run_pilot.sh").as_posix(), *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", env=dict(self.env, **env))

    def prereg(self, **changes) -> list[str]:
        identity = self.run_pilot("--print-identity")
        self.assertEqual(identity.returncode, 0, identity.stderr)
        values = dict(line.split("=", 1) for line in identity.stdout.split())
        expected = {k: values[k] for k in ("commit", "source_fingerprint_sha256", "dll_sha256")}
        expected.update(changes)
        path = self.base / "prereg.json"
        write_json(path, fixture_prereg(expected))
        return [str(self.root), "--prereg", str(path), "--prereg-sha256",
                hashlib.sha256(path.read_bytes()).hexdigest(), "--run-id"]

    def test_preregistered_runs_follow_order_and_refuse_duplicates(self):
        args = self.prereg()
        early = self.run_pilot(*args, "c2-r1")
        self.assertNotEqual(early.returncode, 0)
        self.assertIn("out of order", early.stderr)
        for run_id in ("c1-r1", "c2-r1"):
            done = self.run_pilot(*args, run_id)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        meta = verify_rung(self.root / "c2-r1" / "c2" / "cap")
        self.assertEqual((meta["requested"]["StepsPerRay"], meta["campaign_binding"]["replicate_id"]), (2, "r1"))
        again = self.run_pilot(*args, "c2-r1")
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("duplicate run id", again.stderr)
        rewrite(self.root / "c1-r1" / "c1" / "cap" / "meta.json",
                lambda m: m["campaign_binding"].update(replicate_id="r2"))
        seal(self.root / "c1-r1" / "c1" / "cap")  # even a re-sealed rung with a wrong label is refused
        relabelled = self.run_pilot(*args, "c3-r1")
        self.assertNotEqual(relabelled.returncode, 0)
        self.assertIn("provenance labels", relabelled.stderr)

    def test_overridden_setting_is_not_published(self):
        result = self.run_pilot(*self.prereg(), "c1-r1", FAKE_OVERRIDE_STEPS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("overridden setting", result.stderr)
        self.assertFalse((self.root / "c1-r1" / "c1").exists())
        self.assertTrue((self.root / "c1-r1" / ".c1.staging").is_dir())

    def test_extra_arguments_and_identity_mismatch_refused_before_claim(self):
        extra = self.run_pilot(*self.prereg(), "c1-r1", "reference")
        self.assertIn("usage", extra.stdout)
        wrong = self.run_pilot(*self.prereg(dll_sha256="9" * 64), "c1-r1")
        self.assertIn("DLL differs", wrong.stdout)
        self.assertNotEqual((extra.returncode, wrong.returncode), (0, 0))
        self.assertFalse((self.root / "c1-r1").exists())

    def test_rung_mode_publishes_outside_the_worktree_with_a_stable_fingerprint(self):
        result = self.run_pilot(str(self.root), "pilot", "reference,extended")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        first, second = (verify_rung(self.root / "pilot" / name / "cap") for name in ("reference", "extended"))
        self.assertEqual(first["source_fingerprint_sha256"], second["source_fingerprint_sha256"])
        self.assertEqual(first["source_tree_state"], "clean")
        again = self.run_pilot(str(self.root), "pilot")
        self.assertIn("duplicate run id", again.stderr)
        inside = self.run_pilot(str(self.tree / "output"), "x")
        self.assertIn("campaign root", inside.stderr)
        self.assertFalse((self.tree / "output").exists())


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fake-godot"]:
        raise SystemExit(fake_godot(sys.argv[2:]))
    unittest.main()
