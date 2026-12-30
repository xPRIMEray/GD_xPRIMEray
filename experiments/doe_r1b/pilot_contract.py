"""DOE-R1B three-run maximum-distance pilot manifest. Strict and fail-closed; it supplies no scientific value.

This is separate from the REACH-R1B seven-cell campaign (experiments/reach_r1b/campaign.py), which it does not change.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "reach_r1b"))
import campaign  # noqa: E402  (reused: key, type, identifier and root checks)
from verify_capture import HEX40, HEX64, SCENE_ID, SCENE_PATH  # noqa: E402

SCHEMA = "xprimeray.doe-r1b.pilot.v1"
ROLES = ("A1", "B", "A2")
FLOAT_SETTINGS = ("step_length", "min_step", "max_step", "max_distance")
SETTINGS = ("steps", "step_length", "min_step", "max_step", "max_distance", "auto_range", "field")
APPROVALS = ("D1", "D2", "D6")
ENGAGEMENT_RULE = "baseline_progress_exceeds_short_cap"
CLASS_CHOICES = {
    "fault": ("exclude", "invalidate"),
    "absorbed": ("include", "exclude"),
    "truncated": ("exclude", "invalidate"),
    "no_probe": ("include", "exclude"),
    "contact": ("include", "exclude"),
}
CAMERA_WORDS = 13
IDENTITY_HASHES = ("field_digest", "geometry_snapshot_sha256", "frozen_boundary_content_sha256",
                   "boundary_execution_authority_sha256")


def float32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _number(value, where: str) -> float:
    """A JSON number written as a float. Integers and booleans are refused: Godot records 3.0, not 3."""
    if type(value) is not float or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{where} must be a positive finite JSON float")
    try:
        narrowed = float32(value)
    except OverflowError as exc:
        raise ValueError(f"{where} does not fit binary32") from exc
    if not math.isfinite(narrowed) or narrowed <= 0:
        raise ValueError(f"{where} does not fit binary32")
    return value


def _horizon(value, where: str) -> float:
    _number(value, where)
    if float32(value) != value:
        raise ValueError(f"{where} is not exactly representable in binary32: {value!r}")
    return value


def _hex(value, pattern, where: str) -> None:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"{where} is not a lowercase hex identity of the required length")


def _settings(value, where: str) -> dict:
    campaign._keys(value, set(SETTINGS), where)
    campaign._positive_int(value["steps"], f"{where}.steps")
    for name in FLOAT_SETTINGS:
        _number(value[name], f"{where}.{name}")
    for name in ("auto_range", "field"):
        if type(value[name]) is not bool:
            raise ValueError(f"{where}.{name} must be true or false")
    return value


def validate_manifest(doc) -> dict:
    """Return {role: settings}. Raises ValueError for anything missing, unknown, mistyped or unapproved."""
    top = campaign._keys(doc, {"schema", "campaign_id", "approvals", "expected", "identity", "scene", "film", "fixed",
                               "treatment", "runs", "analysis", "resources"}, "manifest")
    if top["schema"] != SCHEMA:
        raise ValueError("unknown pilot schema")
    campaign._identifier(top["campaign_id"], "campaign_id")

    approvals = campaign._keys(top["approvals"], set(APPROVALS), "approvals")
    for name in APPROVALS:
        record = campaign._keys(approvals[name], {"approved_by", "reference"}, f"approvals.{name}")
        campaign._text(record["approved_by"], f"approvals.{name}.approved_by")
        campaign._text(record["reference"], f"approvals.{name}.reference")

    expected = campaign._keys(top["expected"], {"commit", "source_fingerprint_sha256", "dll_sha256", "dll_mvid",
                                                "godot_version"}, "expected")
    _hex(expected["commit"], HEX40, "expected.commit")
    _hex(expected["source_fingerprint_sha256"], HEX64, "expected.source_fingerprint_sha256")
    _hex(expected["dll_sha256"], HEX64, "expected.dll_sha256")
    campaign._text(expected["dll_mvid"], "expected.dll_mvid")
    campaign._text(expected["godot_version"], "expected.godot_version")

    identity = campaign._keys(top["identity"], {"camera_pose_raw_u32", *IDENTITY_HASHES}, "identity")
    pose = identity["camera_pose_raw_u32"]
    if not isinstance(pose, list) or len(pose) != CAMERA_WORDS or \
            any(type(v) is not int or not 0 <= v <= 0xffffffff for v in pose):
        raise ValueError(f"identity.camera_pose_raw_u32 must be {CAMERA_WORDS} unsigned 32-bit integers")
    for name in IDENTITY_HASHES:
        _hex(identity[name], HEX64, f"identity.{name}")

    if campaign._keys(top["scene"], {"path", "semantic_scene_id"}, "scene") != \
            {"path": SCENE_PATH, "semantic_scene_id": SCENE_ID}:
        raise ValueError("scene identity is not the harness scene")
    film = campaign._keys(top["film"], {"size", "resolution_scale"}, "film")
    if not isinstance(film["size"], list) or len(film["size"]) != 2:
        raise ValueError("film.size must be [width, height]")
    for value in film["size"]:
        campaign._positive_int(value, "film.size")
    _number(film["resolution_scale"], "film.resolution_scale")

    fixed = campaign._keys(top["fixed"], set(SETTINGS) - {"max_distance"}, "fixed")
    _settings({**fixed, "max_distance": 1.0}, "fixed")
    if fixed["auto_range"] is not False:
        raise ValueError("fixed.auto_range must be false")
    if fixed["field"] is not True:
        raise ValueError("fixed.field must be true")
    if fixed["min_step"] > fixed["max_step"]:
        raise ValueError("fixed.min_step exceeds fixed.max_step")

    treatment = campaign._keys(top["treatment"], {"parameter", "long", "short", "evidence"}, "treatment")
    if treatment["parameter"] != "max_distance":
        raise ValueError("the only authorised treatment is max_distance")
    long_cap = _horizon(treatment["long"], "treatment.long")
    short_cap = _horizon(treatment["short"], "treatment.short")
    if not short_cap < long_cap:
        raise ValueError("treatment.short must be strictly less than treatment.long")
    campaign._text(treatment["evidence"], "treatment.evidence")

    runs = top["runs"]
    if not isinstance(runs, list) or len(runs) != len(ROLES):
        raise ValueError("exactly three runs are required")
    ids, settings = set(), {}
    for role, run in zip(ROLES, runs):
        campaign._keys(run, {"run_id", "role", "settings"}, f"run {role}")
        run_id = campaign._identifier(run["run_id"], "run_id")
        if run_id.lower() in ids:
            raise ValueError(f"duplicate run id: {run_id}")
        ids.add(run_id.lower())
        if run["role"] != role:
            raise ValueError(f"runs must be ordered {', '.join(ROLES)}; found {run['role']!r} where {role} belongs")
        declared = _settings(run["settings"], f"run {role} settings")
        wanted = {**fixed, "max_distance": short_cap if role == "B" else long_cap}
        for name in SETTINGS:
            if declared[name] != wanted[name]:
                kind = "treatment" if name == "max_distance" else "unauthorised"
                raise ValueError(f"run {role}: {kind} difference in {name}: {declared[name]!r} != {wanted[name]!r}")
        settings[role] = declared

    analysis = campaign._keys(top["analysis"], {"engagement_rule", "min_engaged_pixels", "min_engaged_fraction",
                                                "classes", "gate_auxiliary_repeat"}, "analysis")
    if type(analysis["gate_auxiliary_repeat"]) is not bool:
        raise ValueError("analysis.gate_auxiliary_repeat must be true or false")
    if analysis["engagement_rule"] != ENGAGEMENT_RULE:
        raise ValueError(f"analysis.engagement_rule must be {ENGAGEMENT_RULE!r}")
    campaign._positive_int(analysis["min_engaged_pixels"], "analysis.min_engaged_pixels")
    fraction = analysis["min_engaged_fraction"]
    if type(fraction) is not float or not 0.0 < fraction <= 1.0:
        raise ValueError("analysis.min_engaged_fraction must be a JSON float in (0, 1]")
    classes = campaign._keys(analysis["classes"], set(CLASS_CHOICES), "analysis.classes")
    for name, choices in CLASS_CHOICES.items():
        if classes[name] not in choices:
            raise ValueError(f"analysis.classes.{name} must be one of {choices}")

    resources = campaign._keys(top["resources"], {"max_wall_seconds_per_run", "max_engine_frames",
                                                  "max_output_bytes_per_run", "max_output_bytes_total",
                                                  "min_free_bytes"}, "resources")
    for name, value in resources.items():
        campaign._positive_int(value, f"resources.{name}")
    if resources["min_free_bytes"] < campaign.MIN_FREE_FLOOR:
        raise ValueError("resources.min_free_bytes is below the 10 GB floor")
    return settings


def load_manifest(path: Path, sha256: str) -> tuple[dict, dict]:
    """The digest is supplied by the operator, separately from the file."""
    data = Path(path).read_bytes()
    if not HEX64.fullmatch(sha256) or hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("manifest does not match the supplied SHA-256")

    def no_duplicates(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON member in manifest")
        return result

    doc = json.loads(data.decode("utf-8"), object_pairs_hook=no_duplicates, parse_constant=campaign._refuse_constant)
    return doc, validate_manifest(doc)
