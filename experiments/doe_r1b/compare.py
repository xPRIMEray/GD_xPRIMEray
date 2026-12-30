"""DOE-R1B paired comparator and fail-closed acceptance for the three-run pilot.

Verdicts:
  INVALID       the evidence cannot be trusted or is not the preregistered experiment.
  INCONCLUSIVE  trustworthy evidence that does not support the prespecified contrast.
  PASS          every preregistered gate held. It is a diagnostic sensitivity result for this fixture only.

Pixels are paired observations inside one run, never independent replicates.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
import tempfile
from collections import Counter
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import pilot_contract as contract  # noqa: E402
import completion  # noqa: E402
from verify_capture import verify_capture, verify_rung  # noqa: E402

# RayBeamRenderer.cs classifies a ray as MaxDistance when, in binary32, traveled >= maxDistance - 1e-4f.
ENGINE_RANGE_EPSILON = 1e-4
# Declared analysis tolerances. They are not engine behaviour.
BEYOND_CAP_TOLERANCE = 1e-4  # integrity: recorded progress may not exceed the cap by more than this
STRATUM_MARGIN = 1e-4        # a baseline must exceed the short cap by more than this to enter the stratum
FLOAT_SENTINEL = 0xffffffff
# Pass1TransportTerminationV1 and RawTerminalFlagsV1 (src/XPrimeRay.ObservationLayer/TransportLedgerV1Contracts.cs)
TERMINATIONS = ("None", "AbsorbedAtSample", "MaxDistance", "MaxSteps", "SegmentCapacityTruncated")
ABSORBED, MAX_DISTANCE, MAX_STEPS, CAPACITY = 1, 2, 3, 4
TERMINATION_FLAG = {ABSORBED: 1, MAX_DISTANCE: 2, MAX_STEPS: 4, CAPACITY: 8}
TERMINATION_FLAGS_MASK = 0x0f
FAULT_FLAGS = 16 | 32 | 128  # NumericalFailure, ProbeQueryFailed, ZeroAdvance
KNOWN_FLAGS = 0xff
EVIDENCE_SCHEMA = "xprimeray.formal-acquisition-evidence.v1"
CONSUMED_SCHEMA = "xprimeray.formal-consumed-transport.v1"
EVIDENCE_PLANES = (("termination.bin", "B"), ("raw_terminal_flags.bin", "I"), ("terminal_steps.bin", "i"),
                   ("terminal_traveled_bits.bin", "I"))
# Canonical consumed inputs: key -> value type prefix. A missing or extra key is a refusal.
CONSUMED_TYPES = {
    "s": ("active_transport_model", "boundary_content_sha256", "boundary_execution_sha256", "boundary_ownership",
          "curvature_grid_sha256", "field_source_content_sha256", "metric_steering_law"),
    "b": ("auto_range", "derivative_aware_stepping", "override_derivative_min_steps", "override_derivative_step",
          "override_metric_law", "override_metric_scalar",
          "derivative_hysteresis", "derivative_minimum_active_span", "derivative_second_derivative",
          "emit_every_metric_step", "field_grid", "has_camera", "has_field_sources", "hit_back_faces",
          "hit_from_inside", "insight_plane", "pass1_hit_test", "screen_space_collision_cadence", "stop_on_hit",
          "use_integrated_field"),
    "i": ("collision_every_n_steps", "collision_mask", "derivative_history_length", "derivative_minimum_active_steps",
          "effective_loop_budget", "film_height", "film_stride", "film_width", "max_segments_per_ray",
          "metric_max_subdivisions", "min_collision_every_n_steps", "probe_every_n_segments", "steps_per_ray"),
    "f32": ("bend_scale", "beta", "camera_pixels_per_radian", "collision_max_error_pixels",
            "derivative_deadband", "derivative_difficulty_threshold", "derivative_hysteresis_engage",
            "derivative_hysteresis_release", "derivative_max_scale_down", "derivative_max_scale_up",
            "derivative_scale_strength", "derivative_smoothing_alpha", "far_for_sim", "field_center_x",
            "field_center_y", "field_center_z", "field_strength", "film_max_distance", "gamma", "insight_epsilon",
            "metric_comparison_scalar",
            "low_curvature_perp_accel", "low_curvature_step_boost", "max_step_length", "metric_curvature_gain",
            "metric_error_tolerance", "metric_turn_threshold_degrees", "min_depth_for_error", "min_step_length",
            "probe_min_travel_delta", "radius_min", "radius_safety", "step_adapt_gain", "step_length"),
}
CONSUMED_KEYS = {key: kind for kind, keys in CONSUMED_TYPES.items() for key in keys}
# Value domains. TransportModel and MetricSteeringLaw: RendererCore/Config/ResearchModeConfig.cs.
TRANSPORT_MODELS = ("GRIN_Optical", "Metric_NullGeodesic", "Hybrid_Research", "Metric_Adapter_EffectiveMedium")
STEERING_LAWS = ("MetricLaw_CurrentEnvelope", "MetricLaw_ImpactParameterApprox")
SHA256_HEX = re.compile(r"[0-9a-f]{64}\Z")
# The only configuration this pilot supports. Every other branch or active override is refused, not interpreted.
SUPPORTED = {
    "active_transport_model": "s:GRIN_Optical", "emit_every_metric_step": "b:false",
    "derivative_aware_stepping": "b:false", "override_derivative_step": "b:false",
    "override_derivative_min_steps": "b:false", "override_metric_law": "b:false",
    "override_metric_scalar": "b:false", "metric_comparison_scalar": "f32:3f800000", "field_grid": "b:false",
    "insight_plane": "b:false",
}
# ProbeOutcomeCode (CathedralProbe/ProbeOutcomeCode.cs). 0 Unprocessed and 255 Invalid cannot be evidence.
OUTCOME_HIT, OUTCOME_BACKGROUND, OUTCOME_BUDGET, OUTCOME_ABSORBED, OUTCOME_NUMERICAL = 1, 2, 3, 4, 5
NUMERICAL_FAILURE_FLAG = 16
QUERY_FAILED_FLAG = 32
NO_TERMINATION = 0  # Pass1TransportTerminationV1.None
# film_hit_target codes written by reach_capture.gd: fixture colliders 0..24, 254 unknown collider, 255 no hit.
HIT_TARGETS = frozenset(range(25)) | {254, 255}
NO_HIT = 255
CONTACT_NOT_APPLICABLE = -2  # TransportDispositionObservationMapV1: no contact
TREATMENT_INPUTS = {"far_for_sim", "film_max_distance"}
AUXILIARY_PLANES = ("film_hit_target.bin", "film_hit_position_f32x3.bin")
# TransportDispositionV1 (src/XPrimeRay.ObserverInstrumentation/TransportDispositionObservationMapV1.cs)
DISPOSITIONS = ("Incomplete", "FaultNumericalOrQuery", "FirstContactObserved_Unqualified", "AbsorbedAtSample",
                "SegmentCapacityTruncated", "NoProbePerformed", "NoContact_BudgetExhausted",
                "NoContact_RangeExhausted")
CLASS_OF = {1: "fault", 2: "contact", 3: "absorbed", 4: "truncated", 5: "no_probe"}
BUDGET, RANGE = 6, 7
# directory, file, struct code
PLANES = (
    ("disposition", "transport_status.bin", "B"), ("disposition", "transport_disposition.bin", "B"),
    ("disposition", "traveled_bits.bin", "I"), ("disposition", "steps_integrated.bin", "i"),
    ("disposition", "question_count.bin", "i"), ("disposition", "queried_chord_bits.bin", "I"),
    ("disposition", "max_unqueried_gap_bits.bin", "I"), ("disposition", "first_contact_step.bin", "i"),
    ("disposition", "remaps_before_first_contact.bin", "i"), ("portable", "outcomes.bin", "B"),
    ("portable", "contact_counts.bin", "i"), ("portable", "effort_valid.bin", "B"),
    ("portable", "final_step_counts.bin", "i"), ("portable", "policy_max_steps.bin", "i"),
    ("", "film_hit_target.bin", "B"), ("", "film_hit_position_f32x3.bin", "I"),
)
EVIDENCE_KEYS = {"schema", "capture_generation", "formal_policy_sha256", "canonical_query_dataset_sha256",
                 "total_pixels", "consumed", "artifacts"}
EVIDENCE_FILES = {name for name, _ in EVIDENCE_PLANES} | {"manifest.json"}
EXECUTION_KEYS = {"os", "display_server", "processor_name", "processor_count"}
PROFILE_KEYS = EXECUTION_KEYS | {"pid", "start_unix_time", "execution_id"}


class Invalid(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Invalid(message)


def as_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def f32_bits(value: float) -> str:
    return "f32:" + format(struct.unpack("<I", struct.pack("<f", value))[0], "08x")


def range_threshold(cap: float) -> float:
    """The engine's `maxDistance - 1e-4f`, in binary32."""
    return contract.float32(contract.float32(cap) - contract.float32(ENGINE_RANGE_EPSILON))


def classify(flags: int, contacts: int, termination: int, questions: int) -> int:
    """TransportDispositionObservationMapV1.Classify."""
    if flags & FAULT_FLAGS:
        return 1
    if contacts > 0:
        return 2
    if termination == ABSORBED:
        return 3
    if termination == CAPACITY:
        return 4
    if questions == 0:
        return 5
    return BUDGET if termination == MAX_STEPS else RANGE


def parse_plane(files: dict, name: str, code: str, count: int) -> list[int]:
    data = files.get(name)
    require(data is not None and len(data) == count * struct.calcsize("<" + code), f"plane byte length mismatch: {name}")
    return list(struct.unpack(f"<{count}{code}", data))


def parse_json(files: dict, name: str):
    require(name in files, f"missing record: {name}")

    def no_duplicates(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs), f"duplicate JSON member in {name}")
        return value

    return json.loads(files[name].decode("utf-8"), object_pairs_hook=no_duplicates,
                      parse_constant=lambda v: require(False, f"non-finite number in {name}"))


def snapshot(directory: Path) -> dict[str, bytes]:
    """Read a run directory once. Everything verified and analysed afterwards comes from these bytes."""
    require(directory.is_dir() and os.path.realpath(directory) == str(directory),
            f"run directory is not canonical: {directory}")
    files = {}
    for entry in sorted(directory.rglob("*")):
        require(not entry.is_symlink() and os.path.realpath(entry) == str(entry), f"link inside run directory: {entry}")
        if entry.is_file():
            files[entry.relative_to(directory).as_posix()] = entry.read_bytes()
    return files


def _matches(observed, wanted, float32: bool) -> bool:
    if type(observed) is not type(wanted):
        return False
    return contract.float32(observed) == contract.float32(wanted) if float32 else observed == wanted


# (harness key, effective group, effective key)
APPLIED = {
    "steps": ("StepsPerRay", "rbr", "StepsPerRay"), "step_length": ("StepLength", "rbr", "StepLength"),
    "min_step": ("MinStepLength", "rbr", "MinStepLength"), "max_step": ("MaxStepLength", "rbr", "MaxStepLength"),
    "max_distance": ("MaxDistance", "film", "MaxDistance"), "auto_range": ("AutoRangeDepth", "film", "AutoRangeDepth"),
    "field": ("FieldEnabled", "field", "Enabled"),
}
PINNED_EFFECTIVE = (
    ("film", "UseFieldGrid", False), ("film", "PixelStride", 1), ("film", "RecordFormalTransportLedger", True),
    ("film", "UpdateEveryFrame", False), ("film", "AutoRangeDepth", False), ("rbr", "UseIntegratedField", True),
    ("rbr", "UpdateEveryFrame", False), ("field", "Enabled", True),
)


def check_settings(meta: dict, settings: dict, scale: float, role: str) -> None:
    fixed = {"RecordFormalTransportLedger": True, "RenderStepMaxMs": 600000, "UpdateEveryFrame_LIVE": False}
    requested = meta.get("requested")
    require(isinstance(requested, dict), f"{role}: requested settings missing")
    require(set(requested) == {a[0] for a in APPLIED.values()} | set(fixed) | {"FilmResolutionScale"},
            f"{role}: requested setting set differs from the pilot recipe")
    for key, wanted in fixed.items():
        require(_matches(requested[key], wanted, False), f"{role}: requested {key}={requested[key]!r}")
    require(_matches(requested["FilmResolutionScale"], scale, True), f"{role}: requested film scale differs")
    effective = meta.get("effective_after_formal", {})
    selected = meta.get("selected_before_formal", {})
    for name, (key, group, applied) in APPLIED.items():
        require(_matches(selected.get(group, {}).get(applied), settings[name], name in contract.FLOAT_SETTINGS),
                f"{role}: selected pre-Formal {name}={selected.get(group, {}).get(applied)!r} disagrees with "
                f"{settings[name]!r}")
    require(_matches(effective.get("film", {}).get("FilmResolutionScale"), scale, True),
            f"{role}: effective film scale differs")
    for name, (key, group, applied) in APPLIED.items():
        float32 = name in contract.FLOAT_SETTINGS
        # Floats compare at binary32 precision: that is what the engine holds, and Godot's JSON writer rounds doubles.
        require(_matches(requested[key], settings[name], float32), f"{role}: requested {name} differs from manifest")
        require(_matches(effective.get(group, {}).get(applied), settings[name], float32),
                f"{role}: effective {name}={effective.get(group, {}).get(applied)!r} disagrees with {settings[name]!r}")
    for group, key, wanted in PINNED_EFFECTIVE:
        require(_matches(effective.get(group, {}).get(key), wanted, False),
                f"{role}: {group}.{key} must be {wanted!r}")


def uncontrolled_settings(meta: dict) -> str:
    """Every recorded readback except the treatment. Readbacks are a consistency check, not consumption evidence."""
    groups = {}
    for stage in ("authored", "selected_before_formal", "effective_after_formal"):
        value = json.loads(json.dumps(meta.get(stage)))
        require(isinstance(value, dict) and isinstance(value.get("film"), dict), f"{stage} readback missing")
        if stage != "authored":
            value["film"].pop("MaxDistance", None)
        groups[stage] = value
    return json.dumps(groups, sort_keys=True)


def check_consumed(consumed: dict, doc: dict, settings: dict, role: str) -> dict:
    require(isinstance(consumed, dict) and set(consumed) == {"schema", "inputs", "observations",
                                                            "divergent_observations", "rows_dispatched"}
            and consumed["schema"] == CONSUMED_SCHEMA, f"{role}: consumed transport record malformed")
    for key in ("observations", "divergent_observations", "rows_dispatched"):
        require(type(consumed[key]) is int, f"{role}: consumed {key} is not an integer")
    require(consumed["observations"] > 0 and consumed["divergent_observations"] == 0,
            f"{role}: consumed inputs changed during the acquisition or were never observed")
    require(consumed["rows_dispatched"] >= doc["film"]["size"][1], f"{role}: not every row was observed")
    inputs = consumed["inputs"]
    require(isinstance(inputs, dict) and set(inputs) == set(CONSUMED_KEYS),
            f"{role}: consumed input set differs from {CONSUMED_SCHEMA}: "
            f"missing={sorted(set(CONSUMED_KEYS) - set(inputs or {}))} unknown={sorted(set(inputs or {}) - set(CONSUMED_KEYS))}")
    for key, kind in CONSUMED_KEYS.items():
        check_encoding(inputs[key], kind, f"{role}: consumed {key}")

    width, height = doc["film"]["size"]
    cap, identity = settings["max_distance"], doc["identity"]
    wanted = {
        "far_for_sim": f32_bits(cap), "film_max_distance": f32_bits(cap), "auto_range": "b:false",
        "steps_per_ray": f"i:{settings['steps']}",
        "step_length": f32_bits(settings["step_length"]), "min_step_length": f32_bits(settings["min_step"]),
        "max_step_length": f32_bits(settings["max_step"]), "use_integrated_field": "b:true",
        "has_field_sources": "b:true", "film_stride": "i:1", "film_width": f"i:{width}", "film_height": f"i:{height}",
        "field_source_content_sha256": "s:" + identity["field_digest"],
        "boundary_content_sha256": "s:" + identity["frozen_boundary_content_sha256"],
        "boundary_execution_sha256": "s:" + identity["boundary_execution_authority_sha256"],
        "boundary_ownership": "s:FrozenFormal",
    }
    for key, expected in wanted.items():
        require(inputs[key] == expected, f"{role}: consumed {key}={inputs[key]} but the preregistration needs {expected}")
    require(inputs["active_transport_model"][2:] in TRANSPORT_MODELS, f"{role}: unknown transport model")
    require(inputs["metric_steering_law"][2:] in STEERING_LAWS, f"{role}: unknown metric steering law")
    require(inputs["curvature_grid_sha256"] == "s:none" or SHA256_HEX.fullmatch(inputs["curvature_grid_sha256"][2:]),
            f"{role}: curvature grid identity is not a SHA-256")
    emit, budget = resolve_budget(inputs)
    require(inputs["emit_every_metric_step"] == ("b:true" if emit else "b:false")
            and inputs["effective_loop_budget"] == f"i:{budget}",
            f"{role}: integrator branch, emission flag and effective loop budget contradict each other: the engine's "
            f"resolver gives emit={emit}, budget={budget}")
    for key, expected in SUPPORTED.items():
        require(inputs[key] == expected,
                f"{role}: unsupported branch or active override: consumed {key}={inputs[key]}, pilot needs {expected}")
    return inputs


def check_encoding(value, kind: str, what: str) -> None:
    """One canonical spelling per type, as FormalConsumedTransportV1 writes it."""
    require(isinstance(value, str) and value.startswith(kind + ":"), f"{what} is mistyped")
    text = value[len(kind) + 1:]
    if kind == "b":
        require(text in ("true", "false"), f"{what} is not a boolean: {value}")
    elif kind == "i":
        require(re.fullmatch(r"0|-?[1-9][0-9]*", text) is not None, f"{what} is not a canonical integer: {value}")
    elif kind == "f32":
        require(re.fullmatch(r"[0-9a-f]{8}", text) is not None and math.isfinite(as_float(int(text, 16))),
                f"{what} is not a finite binary32: {value}")
    else:
        require(text != "", f"{what} is empty")


def resolve_budget(inputs: dict) -> tuple[bool, int]:
    """RayBeamRenderer.ResolveIntegrationBudget with GetMetricAdaptiveStepMultiplier."""
    number = lambda key: int(inputs[key][2:])
    emit = inputs["use_integrated_field"] == "b:true" and inputs["active_transport_model"] == "s:Metric_NullGeodesic"
    steps = number("steps_per_ray")
    if not emit:
        return emit, steps
    return emit, max(1, steps * (1 << min(max(number("metric_max_subdivisions"), 0), 5)))


def verify_acquisition(staged: dict, stage: Path, root: str, doc: dict, settings: dict, sha: str, index: int,
                       execution_id: str, command, child: dict, verify=verify_capture) -> dict:
    """Everything one run's evidence must satisfy. The runner calls it before publishing COMPLETE and the comparator
    calls it again. Passing says the acquisition is complete and coherent, not that the pilot's contrast holds."""
    run, role = doc["runs"][index], contract.ROLES[index]
    command = completion.check_command(command, stage, root, doc, run, sha, execution_id)

    with tempfile.TemporaryDirectory(prefix="doe_r1b_verify_") as private:
        copy = Path(private) / "rung"
        for name, data in staged.items():
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            (copy / name).write_bytes(data)
        try:
            meta = verify(copy / "cap")
        except Exception as exc:
            raise Invalid(f"{role}: capture verification failed: {exc}") from exc

    binding = {"root": root, "run_id": run["run_id"], "prereg_sha256": sha, "cell_id": role, "replicate_id": role}
    require(meta["campaign_binding"] == binding and meta.get("label") == role,
            f"{role}: capture is bound to a different run")
    completion.check_capture_binding(meta, command, execution_id, child)

    expected = doc["expected"]
    require(meta["engine_commit"] == expected["commit"], f"{role}: source commit differs")
    require(meta["source_fingerprint_sha256"] == expected["source_fingerprint_sha256"],
            f"{role}: source fingerprint differs")
    require(meta["source_tree_state"] == "clean", f"{role}: source tree is not clean")
    require(meta["dll_sha256"] == expected["dll_sha256"], f"{role}: DLL differs")
    require(meta["dll_validation"] == "expected_sha256", f"{role}: DLL was not checked against an expected hash")
    version = meta.get("godot_version")
    require(isinstance(version, dict) and version.get("string") == expected["godot_version"],
            f"{role}: Godot version differs")
    sealed = meta.get("sealed_identity")
    require(isinstance(sealed, dict) and set(sealed) == {"field_source_content_sha256", "frozen_field_source_content_sha256",
                                                         "loaded_module_mvid"}, f"{role}: sealed identity missing")
    require(sealed["loaded_module_mvid"] == expected["dll_mvid"], f"{role}: loaded assembly is not the expected build")
    identity = doc["identity"]
    for key in ("field_source_content_sha256", "frozen_field_source_content_sha256"):
        require(sealed[key] == identity["field_digest"], f"{role}: sealed field digest differs")
    execution = meta.get("execution_profile")
    require(isinstance(execution, dict) and set(execution) == PROFILE_KEYS, f"{role}: execution profile malformed")

    width, height = doc["film"]["size"]
    require(meta["film_size"] == [width, height], f"{role}: film size differs")
    manifest = parse_json(staged, "cap/disposition/transport_disposition_manifest.json")
    acquisition = manifest.get("acquisition", {})
    for key in ("geometry_snapshot_sha256", "frozen_boundary_content_sha256", "boundary_execution_authority_sha256"):
        require(acquisition.get(key) == identity[key], f"{role}: sealed {key} differs")
    pose = acquisition.get("camera_pose_raw_u32")
    require(pose == identity["camera_pose_raw_u32"], f"{role}: sealed camera pose differs")
    require(type(acquisition.get("film_stride")) is int and acquisition["film_stride"] == 1,
            f"{role}: sealed film stride is not 1")
    require(manifest.get("recorder", {}).get("enabled") is True, f"{role}: recorder was not enabled")
    check_settings(meta, settings[role], doc["film"]["resolution_scale"], role)

    formal = meta["formal"]
    frames = formal.get("process_frames")
    require(type(frames) is int and 0 <= frames <= doc["resources"]["max_engine_frames"],
            f"{role}: frame ceiling exceeded")

    # Sealed consumed inputs and raw terminal reasons of the same acquisition.
    require(meta.get("formal_evidence") == "ok", f"{role}: sealed acquisition evidence was not exported")
    prefix = "cap/formal_evidence/"
    present = {name[len(prefix):] for name in staged if name.startswith(prefix)}
    require(present == EVIDENCE_FILES, f"{role}: acquisition evidence files missing or unexpected: "
                                       f"missing={sorted(EVIDENCE_FILES - present)} extra={sorted(present - EVIDENCE_FILES)}")
    evidence = parse_json(staged, prefix + "manifest.json")
    require(isinstance(evidence, dict) and set(evidence) == EVIDENCE_KEYS and evidence["schema"] == EVIDENCE_SCHEMA,
            f"{role}: wrong acquisition evidence schema")
    for key, wanted in (("capture_generation", formal["generation"]), ("total_pixels", width * height),
                        ("formal_policy_sha256", formal["formal_policy_sha256"]),
                        ("canonical_query_dataset_sha256", formal["query_dataset_sha256"])):
        require(type(evidence[key]) is type(wanted) and evidence[key] == wanted,
                f"{role}: acquisition evidence {key} belongs to another acquisition")
    inputs = check_consumed(evidence["consumed"], doc, settings[role], role)
    artifacts = evidence["artifacts"]
    require(isinstance(artifacts, dict) and set(artifacts) == {name for name, _ in EVIDENCE_PLANES},
            f"{role}: acquisition evidence plane set mismatch")

    pixels = width * height
    planes = {}
    for directory, name, code in PLANES:
        count = pixels * 3 if name == "film_hit_position_f32x3.bin" else pixels
        relative = "/".join(part for part in ("cap", directory, name) if part)
        planes[name] = parse_plane({name: staged.get(relative)}, name, code, count)
    for name, code in EVIDENCE_PLANES:
        data = staged[prefix + name]
        require(artifacts[name] == {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()},
                f"{role}: acquisition evidence hash mismatch: {name}")
        planes[name] = parse_plane({name: data}, name, code, pixels)

    # Reported whatever happens next: a refused run still says why its rays ended.
    terminal = terminal_report(planes, meta["formal"])
    try:
        status, disposition = planes["transport_status.bin"], planes["transport_disposition.bin"]
        bits = planes["traveled_bits.bin"]
        incomplete = sum(1 for i in range(pixels) if status[i] != 0 or bits[i] == FLOAT_SENTINEL or disposition[i] == 0)
        require(incomplete == 0, f"{role}: {incomplete} pixels are incomplete or carry the unavailable sentinel")
        require(all(d < len(DISPOSITIONS) for d in disposition), f"{role}: unknown disposition code")
        require(planes["terminal_traveled_bits.bin"] == bits, f"{role}: recorder progress disagrees with the sealed planes")
        require(planes["terminal_steps.bin"] == planes["steps_integrated.bin"],
                f"{role}: recorder step counts disagree with the sealed planes")

        progress = [as_float(b) for b in bits]
        cap = settings[role]["max_distance"]
        bad = sum(1 for v in progress if not (v >= 0.0 and v <= contract.float32(cap) + BEYOND_CAP_TOLERANCE))
        require(bad == 0, f"{role}: {bad} pixels have non-finite, negative or beyond-cap progress")
        budget = int(inputs["effective_loop_budget"][2:])
        check_domains(planes, progress, settings[role]["steps"], inputs, role)
        check_terminals(planes, progress, cap, budget, role)
    except Invalid as exc:
        exc.terminal = {role: terminal}
        raise
    return {"role": role, "meta": meta, "planes": planes, "progress": progress, "inputs": inputs, "child": child,
            "budget": budget, "terminal": terminal,
            "execution_id": execution_id}


def load_run(root: Path, doc: dict, settings: dict, sha: str, index: int) -> dict:
    run, role = doc["runs"][index], contract.ROLES[index]
    run_dir = root / run["run_id"]
    files = snapshot(run_dir)
    stage = run_dir / role
    staged = {name[len(role) + 1:]: data for name, data in files.items() if name.startswith(role + "/")}

    # Failure evidence takes precedence over anything that claims completion.
    require(not any(Path(name).name.startswith("FAILED") for name in files), f"{role}: run is marked failed")
    require(staged.get("exit_code.txt", b"").strip() == b"0", f"{role}: no observed zero exit status")
    require(completion.PENDING not in staged, f"{role}: completion publication was interrupted")
    require(completion.RECORD in staged, f"{role}: no completion record")

    entry = parse_json(files, "RUN.json")
    require(isinstance(entry, dict) and set(entry) == {"run_id", "prereg_sha256", "role", "order_index",
                                                       "execution_id"}
            and entry["run_id"] == run["run_id"] and entry["prereg_sha256"] == sha and entry["role"] == role
            and type(entry["order_index"]) is int and entry["order_index"] == index
            and isinstance(entry["execution_id"], str) and completion.EXECUTION_ID.fullmatch(entry["execution_id"]),
            f"{role}: run record does not match its preregistered position")
    execution_id = entry["execution_id"]
    command = completion.check_command(parse_json(staged, "command.json"), stage, str(root), doc, run, sha,
                                       execution_id)
    child = completion.check_record(parse_json(staged, completion.RECORD), doc, sha, run, index, execution_id,
                                    command, completion.artifact_hashes(staged))
    result = verify_acquisition(staged, stage, str(root), doc, settings, sha, index, execution_id, command, child,
                                verify=verify_rung)
    result["bytes"] = sum(len(data) for data in files.values())
    return result


def check_terminals(planes: dict, progress: list[float], cap: float, budget: int, role: str) -> None:
    """Raw terminal reason, flags, steps, questions, progress and disposition must tell one story per pixel."""
    threshold = range_threshold(cap)
    broken = Counter()
    for i, value in enumerate(progress):
        termination = planes["termination.bin"][i]
        flags = planes["raw_terminal_flags.bin"][i]
        steps = planes["steps_integrated.bin"][i]
        questions = planes["question_count.bin"][i]
        contacts = planes["contact_counts.bin"][i]
        if termination not in TERMINATION_FLAG:
            broken["unsupported or unknown raw termination"] += 1
            continue
        if flags & ~KNOWN_FLAGS or flags & TERMINATION_FLAGS_MASK != TERMINATION_FLAG[termination]:
            broken["raw flags contradict the raw termination"] += 1
        if not 1 <= steps <= budget + 1:
            broken["integrated steps outside 1..budget+1"] += 1
        if termination == MAX_DISTANCE and not value >= threshold:
            broken["range termination short of the engine's cap threshold"] += 1
        if termination == MAX_STEPS and not (steps >= budget + 1 and value < threshold):
            broken["budget termination incompatible with steps or progress"] += 1
        if planes["transport_disposition.bin"][i] != classify(flags, contacts, termination, questions):
            broken["disposition contradicts the raw terminal record"] += 1
        # GrinFilmCamera.ClassifyCathedralProbeOutcome, restricted to the terminations admitted above.
        numerical = bool(flags & NUMERICAL_FAILURE_FLAG)
        allowed = ((OUTCOME_NUMERICAL,) if numerical else
                   {ABSORBED: (OUTCOME_ABSORBED,), MAX_DISTANCE: (OUTCOME_HIT, OUTCOME_BACKGROUND),
                    MAX_STEPS: (OUTCOME_BUDGET,), CAPACITY: (OUTCOME_HIT, OUTCOME_BACKGROUND, OUTCOME_BUDGET)}[termination])
        if planes["outcomes.bin"][i] not in allowed:
            broken["outcome contradicts the raw terminal record"] += 1
        if planes["effort_valid.bin"][i] != (0 if numerical else 1):
            broken["effort-valid byte is not the engine's no-numerical-failure flag"] += 1
    require(not broken, f"{role}: contradictory terminal evidence: {dict(broken)}")


def terminal_report(planes: dict, formal: dict) -> dict:
    """Why rays ended, from the raw terminal record. Portable outcome 4 is the legacy "stopped early" class, which a
    contact stop also produces, so it is counted but never read as absorption."""
    pixels = range(len(planes["transport_status.bin"]))
    status, termination = planes["transport_status.bin"], planes["termination.bin"]
    flags, contacts = planes["raw_terminal_flags.bin"], planes["contact_counts.bin"]
    absorbed = [i for i in pixels if status[i] == 0 and termination[i] == ABSORBED
                and flags[i] & 0x0F == TERMINATION_FLAG[ABSORBED]]
    unsupported = [i for i in pixels if termination[i] == NO_TERMINATION]
    return {
        "confirmed_field_absorption": len(absorbed),
        "confirmed_field_absorption_after_contact": sum(1 for i in absorbed if contacts[i] > 0),
        "contact_related_early_stop": sum(1 for i in unsupported if contacts[i] > 0),
        "unsupported_terminal_reason": sum(1 for i in unsupported if contacts[i] <= 0),
        "recorder_incomplete_or_failed": sum(1 for i in pixels if status[i] != 0),
        "legacy_early_stop_outcome": sum(1 for v in planes["outcomes.bin"] if v == OUTCOME_ABSORBED),
        "film_processed_pixels": formal.get("processed_pixels"),
        "film_total_pixels": formal.get("total_pixels"),
    }


def check_domains(planes: dict, progress: list[float], steps_per_ray: int, inputs: dict, role: str) -> None:
    """Every required plane holds only values the engine can write, consistent with its neighbours."""
    broken = Counter()
    positions = planes["film_hit_position_f32x3.bin"]
    for i, value in enumerate(progress):
        steps = planes["steps_integrated.bin"][i]
        if planes["outcomes.bin"][i] not in (OUTCOME_HIT, OUTCOME_BACKGROUND, OUTCOME_BUDGET, OUTCOME_ABSORBED,
                                             OUTCOME_NUMERICAL):
            broken["invalid outcome value"] += 1
        if planes["effort_valid.bin"][i] not in (0, 1):
            broken["invalid effort-valid value"] += 1
        if planes["final_step_counts.bin"][i] != steps:
            broken["final step count differs from integrated steps"] += 1
        if planes["policy_max_steps.bin"][i] != steps_per_ray + 1:
            broken["policy step limit is not steps + 1"] += 1
        for name in ("queried_chord_bits.bin", "max_unqueried_gap_bits.bin"):
            length = as_float(planes[name][i])
            if not (math.isfinite(length) and 0.0 <= length <= value):
                broken[f"{name} outside 0..progress"] += 1
        # One query is at most one question and at most one sealed-replay contact; the first loop iteration never
        # queries (RayBeamRenderer pass 1, SpatialKernelDualValidator, FormalQueryCoverageV1).
        questions = planes["question_count.bin"][i]
        contacts = planes["contact_counts.bin"][i]
        chord, gap = planes["queried_chord_bits.bin"][i], planes["max_unqueried_gap_bits.bin"][i]
        traveled = planes["traveled_bits.bin"][i]
        if not 0 <= questions <= max(0, steps - 1):
            broken["more questions than query opportunities"] += 1
        if not 0 <= contacts <= max(0, questions):
            broken["more contacts than questions"] += 1
        if questions == 0 and chord != 0:
            broken["queried chord without a question"] += 1
        if questions == 0 and gap != traveled:
            broken["unqueried gap is not the whole progress without a question"] += 1
        if value > 0.0 and gap == traveled and chord != 0:
            broken["queried chord beside a whole-progress gap"] += 1
        if planes["raw_terminal_flags.bin"][i] & QUERY_FAILED_FLAG and questions < 1:
            broken["query failure without a question"] += 1
        if inputs["pass1_hit_test"] == "b:false" and questions != 0:
            broken["question although pass 1 had hit testing off"] += 1
        # any queried length is covered, anything else is a gap: both cannot be zero over a positive path
        if value > 0.0 and chord == 0 and gap == 0:
            broken["positive progress neither queried nor unqueried"] += 1
        first = planes["first_contact_step.bin"][i]
        remaps = planes["remaps_before_first_contact.bin"][i]
        if contacts == 0:
            if first != CONTACT_NOT_APPLICABLE or remaps != CONTACT_NOT_APPLICABLE:
                broken["contact detail without a contact"] += 1
        elif contacts > 0:
            # later contacts fall on later steps, so the first leaves room for them
            if not (2 <= first <= steps - contacts + 1 and remaps >= 0):
                broken["contact detail outside the recorded path"] += 1
            if inputs["stop_on_hit"] == "b:true" and planes["transport_status.bin"][i] == 0:
                broken["complete record although contact stops the ray as unsupported"] += 1
        target = planes["film_hit_target.bin"][i]
        point = [as_float(bits) for bits in positions[3 * i:3 * i + 3]]
        if target not in HIT_TARGETS:
            broken["invalid hit-target code"] += 1
        elif not (all(map(math.isnan, point)) if target == NO_HIT else all(map(math.isfinite, point))):
            broken["hit position contradicts the hit-target code"] += 1
    require(not broken, f"{role}: impossible plane values: {dict(broken)}")


def final_iteration(run: dict, i: int) -> bool:
    """The loop runs for steps 1..budget+1. A range classification on the last one cannot be told from a ray the
    budget would have stopped."""
    return (run["planes"]["termination.bin"][i] == MAX_DISTANCE
            and run["planes"]["steps_integrated.bin"][i] >= run["budget"] + 1)


def summary(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    n = len(ordered)
    median = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    return {"n": n, "min": ordered[0], "median": median, "max": ordered[-1], "mean": sum(ordered) / n,
            "mean_abs": sum(abs(v) for v in ordered) / n,
            "negative": sum(1 for v in ordered if v < 0), "zero": sum(1 for v in ordered if v == 0),
            "positive": sum(1 for v in ordered if v > 0)}


def transitions(before: list[int], after: list[int], names=None) -> dict:
    label = (lambda v: names[v]) if names else str
    return {f"{label(a)} -> {label(b)}": n for (a, b), n in sorted(Counter(zip(before, after)).items())}


def paired(base: dict, variant: dict, domain: list[int]) -> dict:
    def diff(name, decode=None):
        values = []
        for i in domain:
            a, b = base["planes"][name][i], variant["planes"][name][i]
            if decode is as_float and FLOAT_SENTINEL in (a, b):
                continue
            if decode is None and (a < 0 or b < 0):
                continue
            values.append((decode or float)(b) - (decode or float)(a))
        return summary(values)

    def pick(run, name):
        return [run["planes"][name][i] for i in domain]

    return {
        "pixels": len(domain),
        "progress_difference_scene_units": summary([variant["progress"][i] - base["progress"][i] for i in domain]),
        "disposition_transitions": transitions(pick(base, "transport_disposition.bin"),
                                               pick(variant, "transport_disposition.bin"), DISPOSITIONS),
        "formal_outcome_transitions": transitions(pick(base, "outcomes.bin"), pick(variant, "outcomes.bin")),
        "contact_count_transitions": transitions(pick(base, "contact_counts.bin"), pick(variant, "contact_counts.bin")),
        "steps_integrated_difference": diff("steps_integrated.bin"),
        "question_count_difference": diff("question_count.bin"),
        "queried_chord_difference": diff("queried_chord_bits.bin", as_float),
        "max_unqueried_gap_difference": diff("max_unqueried_gap_bits.bin", as_float),
        "diagnostic_target_class_changes": sum(1 for i in domain if base["planes"]["film_hit_target.bin"][i]
                                               != variant["planes"]["film_hit_target.bin"][i]),
    }


def analyse(doc: dict, settings: dict, runs: dict) -> dict:
    """Numerical comparison of three already-validated runs."""
    a1, b, a2 = (runs[r] for r in contract.ROLES)
    width, height = doc["film"]["size"]
    pixels = width * height
    classes = doc["analysis"]["classes"]
    short_cap = doc["treatment"]["short"]

    excluded, by_class, occurrences = set(), {}, {}
    for run in (a1, b, a2):
        counts = Counter()
        for i, code in enumerate(run["planes"]["transport_disposition.bin"]):
            name = CLASS_OF.get(code)
            if name and classes[name] != "include":
                require(classes[name] != "invalidate", f"{run['role']}: a {name} pixel invalidates this preregistration")
                counts[name] += 1
                excluded.add(i)
                by_class.setdefault(name, set()).add(i)
        occurrences[run["role"]] = dict(counts)
    primary = [i for i in range(pixels) if i not in excluded]
    stratum = [i for i in primary if a1["progress"][i] > short_cap + STRATUM_MARGIN
               and a2["progress"][i] > short_cap + STRATUM_MARGIN]
    # Cap-caused termination is read from the raw terminal reason, never inferred from where a ray ended.
    reached = [i for i in stratum if b["planes"]["termination.bin"][i] == MAX_DISTANCE]
    ambiguous = [i for i in reached if any(final_iteration(run, i) for run in (a1, b, a2))]
    engaged = [i for i in reached if i not in set(ambiguous)]

    scientific = {name: sum(1 for x, y in zip(a1["planes"][name], a2["planes"][name]) if x != y)
                  for name in a1["planes"] if name not in AUXILIARY_PLANES}
    auxiliary = {name: sum(1 for x, y in zip(a1["planes"][name], a2["planes"][name]) if x != y)
                 for name in AUXILIARY_PLANES}
    cap_accounting = {}
    for run in (a1, b, a2):
        cap, budget = settings[run["role"]]["max_distance"], run["budget"]
        threshold = range_threshold(cap)
        termination = run["planes"]["termination.bin"]
        unambiguous = sum(1 for i, t in enumerate(termination) if t == MAX_DISTANCE and not final_iteration(run, i))
        coincident = sum(1 for i in range(pixels) if final_iteration(run, i))
        exhausted = sum(1 for t in termination if t == MAX_STEPS)
        cap_accounting[run["role"]] = {
            "effective_loop_budget": budget,
            "reached_or_approached_cap": sum(1 for v in run["progress"] if v >= threshold),
            "range_termination_unambiguous": unambiguous,
            "range_termination_on_final_iteration": coincident,
            "raw_budget_exhaustion": exhausted,
            "other_termination": pixels - unambiguous - coincident - exhausted,
            "range_exhausted_disposition": sum(1 for d in run["planes"]["transport_disposition.bin"] if d == RANGE),
            "exhausted_step_budget_on_primary": sum(1 for i in primary if termination[i] == MAX_STEPS),
        }
    budget = {r: cap_accounting[r]["exhausted_step_budget_on_primary"] for r in contract.ROLES}

    inconclusive = []
    differing = {k: v for k, v in scientific.items() if v}
    if differing:
        inconclusive.append(f"A1/A2 repeatability failed: {differing}")
    if doc["analysis"]["gate_auxiliary_repeat"] and any(auxiliary.values()):
        inconclusive.append(f"preregistered auxiliary repeatability failed: {auxiliary}")
    if not primary:
        inconclusive.append("the primary analysis mask is empty")
    fraction = len(engaged) / len(primary) if primary else 0.0
    if len(engaged) < doc["analysis"]["min_engaged_pixels"] or fraction < doc["analysis"]["min_engaged_fraction"]:
        inconclusive.append(f"insufficient cap engagement: {len(engaged)} pixels ({fraction:.6f} of the primary mask); "
                            f"{len(ambiguous)} more are excluded because a range termination fell on the final budget "
                            "iteration")
    if any(budget.values()):
        inconclusive.append(f"the step budget binds on the primary mask: {budget}")
    monotonicity = {}
    for base in (a1, a2):
        not_lower = sum(1 for i in stratum if not b["progress"][i] < base["progress"][i])
        monotonicity[f"longer_under_B_than_{base['role']}_on_primary"] = sum(
            1 for i in primary if b["progress"][i] > base["progress"][i])
        if not_lower:
            inconclusive.append(f"expected direction failed against {base['role']}: {not_lower} "
                                "engagement-stratum pixels not lower")

    return {
        "verdict": "INCONCLUSIVE" if inconclusive else "PASS",
        "reasons": inconclusive,
        "denominators": {
            "film_pixels": pixels, "finite_complete_pixels": pixels, "missing": 0, "sentinel": 0, "invalid": 0,
            "unique_excluded_pixels": len(excluded),
            "unique_excluded_by_class": {name: len(found) for name, found in sorted(by_class.items())},
            "excluded_occurrences_by_run": occurrences, "primary_pixels": len(primary),
            "cap_engagement_stratum": len(stratum), "engaged_pixels": len(engaged),
            "engagement_excluded_final_iteration": len(ambiguous),
            "engaged_fraction_of_primary": fraction,
        },
        "cap_accounting": cap_accounting,
        "step_budget_binding_on_primary": budget,
        "disposition_counts": {r: {DISPOSITIONS[k]: v for k, v in sorted(Counter(
            runs[r]["planes"]["transport_disposition.bin"]).items())} for r in contract.ROLES},
        "termination_counts": {r: {TERMINATIONS[k]: v for k, v in sorted(Counter(
            runs[r]["planes"]["termination.bin"]).items())} for r in contract.ROLES},
        "monotonicity_diagnostic": monotonicity,
        "repeat_A1_A2_differing_values": scientific,
        "auxiliary_A1_A2_differing_values": auxiliary,
        "complete_valid_domain": {"B_minus_A1": paired(a1, b, list(range(pixels))),
                                  "B_minus_A2": paired(a2, b, list(range(pixels)))},
        "primary_mask": {"B_minus_A1": paired(a1, b, primary), "B_minus_A2": paired(a2, b, primary)},
        "cap_engagement_stratum": {"B_minus_A1": paired(a1, b, stratum), "B_minus_A2": paired(a2, b, stratum)},
        "cost": {r: {k: runs[r]["meta"]["formal"].get(k) for k in (
            "elapsed_us", "process_frames", "physics_frames", "query_count", "raw_query_count",
            "work_unit_commits", "work_unit_replacements")} for r in contract.ROLES},
    }


def evaluate(root: Path, manifest_path: Path, sha: str, keep: dict | None = None) -> dict:
    """`keep`, when given, receives the manifest and the verified runs this verdict was computed from."""
    result = {"schema": "xprimeray.doe-r1b.result.v1", "prereg_sha256": sha, "authority": "diagnostic-only",
              "replicates": "one B process; pixels are paired observations, not replicates"}
    try:
        doc, settings = contract.load_manifest(manifest_path, sha)
        root = Path(root).resolve(strict=True)
        runs = {}
        for index, role in enumerate(contract.ROLES):
            runs[role] = load_run(root, doc, settings, sha, index)
            result.setdefault("terminal_semantics", {})[role] = runs[role]["terminal"]
        a1, b, a2 = (runs[r] for r in contract.ROLES)

        require(a1["child"]["finished_unix"] <= b["child"]["started_unix"]
                and b["child"]["finished_unix"] <= a2["child"]["started_unix"],
                "runs did not execute in the order A1, B, A2")
        require(len({r["execution_id"] for r in runs.values()}) == 3, "duplicated producer identity")
        for other in (b, a2):
            for key in sorted(EXECUTION_KEYS):
                require(other["meta"]["execution_profile"][key] == a1["meta"]["execution_profile"][key],
                        f"{other['role']}: execution profile {key} drifted")
            require(other["meta"]["godot_version"] == a1["meta"]["godot_version"], f"{other['role']}: runtime drifted")
            require(uncontrolled_settings(other["meta"]) == uncontrolled_settings(a1["meta"]),
                    f"{other['role']}: an uncontrolled setting differs from A1")
        changed = {key for key in CONSUMED_KEYS if a1["inputs"][key] != a2["inputs"][key]}
        require(not changed, f"A1 and A2 consumed different inputs: {sorted(changed)}")
        changed = {key for key in CONSUMED_KEYS if a1["inputs"][key] != b["inputs"][key]}
        require(changed == TREATMENT_INPUTS,
                f"B must differ from A1 in the horizon only; consumed differences: {sorted(changed)}")
        policy = {r: runs[r]["meta"]["formal"]["formal_policy_sha256"] for r in contract.ROLES}
        require(policy["A1"] == policy["A2"], "A1 and A2 sealed different Formal policies")
        require(policy["B"] != policy["A1"], "B sealed the same Formal policy as A1: the treatment was not consumed")

        limits = doc["resources"]
        for run in runs.values():
            require(run["bytes"] <= limits["max_output_bytes_per_run"], f"{run['role']}: output ceiling exceeded")
        require(sum(r["bytes"] for r in runs.values()) <= limits["max_output_bytes_total"],
                "aggregate output ceiling exceeded")

        result.update(analyse(doc, settings, runs))
        if keep is not None:
            keep.update(doc=doc, runs=runs)
        result["identity"] = {
            "consumed_inputs": {r: runs[r]["inputs"] for r in contract.ROLES},
            "execution_ids": {r: runs[r]["execution_id"] for r in contract.ROLES},
            "expected": doc["expected"], "sealed": doc["identity"], "formal_policy_sha256": policy,
            "query_dataset_sha256": {r: runs[r]["meta"]["formal"]["query_dataset_sha256"] for r in contract.ROLES},
            "A1_A2_query_dataset_equal": a1["meta"]["formal"]["query_dataset_sha256"]
            == a2["meta"]["formal"]["query_dataset_sha256"],
            "treatment": doc["treatment"], "campaign_id": doc["campaign_id"],
        }
        if not result["identity"]["A1_A2_query_dataset_equal"]:
            result["verdict"] = "INCONCLUSIVE"
            result["reasons"].append("A1 and A2 issued different query datasets")
    except Exception as exc:  # every unexpected condition is a refusal, never a pass
        result.update(verdict="INVALID", reasons=[f"{type(exc).__name__}: {exc}"])
        if getattr(exc, "terminal", None):
            result.setdefault("terminal_semantics", {}).update(exc.terminal)
    return result


def report(result: dict) -> str:
    lines = [f"# DOE-R1B pilot comparison: {result['verdict']}", "",
             "Diagnostic sensitivity of this implementation in one fixture. Not a convergence, accuracy or "
             "physical-transport claim. Pixels are not independent replicates.", ""]
    lines += [f"- {reason}" for reason in result["reasons"]] or ["- All preregistered gates held."]
    if "terminal_semantics" in result:
        lines += ["", "## Terminal semantics (raw record; counts can overlap)", "", "```json",
                  json.dumps(result["terminal_semantics"], indent=2), "```"]
    if "denominators" not in result:
        return "\n".join(lines) + "\n"
    lines += ["", "## Denominators", ""] + [f"- {k}: {v}" for k, v in result["denominators"].items()]
    lines += ["", "## Progress difference (scene units)", "",
              "| Domain | Pair | n | min | median | max | mean |", "|---|---|---:|---:|---:|---:|---:|"]
    for domain in ("complete_valid_domain", "primary_mask", "cap_engagement_stratum"):
        for pair, data in result[domain].items():
            s = data["progress_difference_scene_units"]
            cells = [f"{s[k]:.9g}" if k in s else "-" for k in ("min", "median", "max", "mean")]
            lines.append(f"| {domain} | {pair} | {s['n']} | " + " | ".join(cells) + " |")
    for title, key in (("Cap, termination and budget accounting", "cap_accounting"),
                       ("Raw termination counts", "termination_counts"), ("Disposition counts", "disposition_counts"),
                       ("Monotonicity (diagnostic, not a gate)", "monotonicity_diagnostic"),
                       ("A1 versus A2 differing values", "repeat_A1_A2_differing_values"),
                       ("A1 versus A2 auxiliary drift", "auxiliary_A1_A2_differing_values"), ("Cost", "cost")):
        lines += ["", f"## {title}", "", "```json", json.dumps(result[key], indent=2), "```"]
    for domain in ("complete_valid_domain", "primary_mask", "cap_engagement_stratum"):
        lines += ["", f"## Transitions and diagnostics: {domain}", "", "```json",
                  json.dumps(result[domain], indent=2), "```"]
    lines += ["", "Diagnostic target-class changes are not wrong-object findings. PNG colours are not measurements."]
    return "\n".join(lines) + "\n"


def write_outputs(result: dict, out: Path) -> None:
    out = Path(out)
    out.mkdir(parents=True)  # never overwrite an earlier analysis
    (out / ".gdignore").write_bytes(b"")
    (out / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "report.md").write_text(report(result), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify and compare a DOE-R1B three-run pilot. Runs nothing.")
    parser.add_argument("--root", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--out", required=True, help="new directory outside the campaign root")
    args = parser.parse_args(argv)
    out, root = Path(args.out).resolve(), Path(args.root).resolve()
    if out == root or root in out.parents:
        print("DOE_R1B FAIL: --out must be outside the campaign root", file=sys.stderr)
        return 2
    result = evaluate(root, Path(args.manifest), args.manifest_sha256)
    write_outputs(result, out)
    print(f"DOE_R1B {result['verdict']}")
    return {"PASS": 0, "INCONCLUSIVE": 1, "INVALID": 2}[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
