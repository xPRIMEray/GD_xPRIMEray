"""Campaign-root isolation and frozen preregistration checks for REACH-R1B. No scientific value is supplied here."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_capture import (HEX40, HEX64, SCENE_ID, SCENE_PATH, load_json, verify_capture, verify_rung)

REQUIRED_DRIVE = "W:"
MARKER = "CAMPAIGN.json"
MARKER_SCHEMA = "xprimeray.reach-r1b.campaign-root.v1"
RUN_RECORD = "RUN.json"
PREREG_SCHEMA = "xprimeray.reach-r1b.prereg.v1"
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
MIN_FREE_FLOOR = 10 * 10**9  # AGENTS.md: no new Godot runs below 10 GB free
CELL_COUNT = 7
REPLICATE_COUNT = 3

# Every transport setting the capture harness can apply: name -> (harness flag, type).
PARAMETERS = {
    "steps": ("steps", int),
    "step_length": ("step-length", float),
    "min_step": ("min-step", float),
    "max_step": ("max-step", float),
    "max_distance": ("max-distance", float),
    "auto_range": ("auto-range", bool),
    "field": ("field", bool),
}


# ---- campaign root -------------------------------------------------------------------------------------------------

def _inside(child: str, parent: str) -> bool:
    child, parent = os.path.normcase(child), os.path.normcase(parent)
    return child == parent or child.startswith(parent.rstrip("\\/") + os.sep)


def registered_worktrees(worktree: Path) -> list[str]:
    out = subprocess.run(["git", "--no-optional-locks", "-C", str(worktree), "worktree", "list", "--porcelain"],
                         capture_output=True, check=True).stdout.decode("utf-8")
    return [os.path.realpath(line[len("worktree "):]) for line in out.splitlines() if line.startswith("worktree ")]


def canonical_root(root: str, worktrees: list[str]) -> str:
    """Resolve links and refuse any root that is not an external directory on the required drive."""
    if not os.path.isabs(root) or root.startswith(("\\\\", "//")):
        raise ValueError("campaign root must be an absolute local path")
    real = os.path.realpath(root)
    drive = os.path.splitdrive(real)[0].upper()
    if drive != REQUIRED_DRIVE:
        raise ValueError(f"campaign root must be on {REQUIRED_DRIVE}, resolved to {real}")
    if os.path.dirname(real) == real:
        raise ValueError("campaign root must not be a drive root")
    probe = real
    while True:
        if os.path.exists(os.path.join(probe, ".git")):
            raise ValueError(f"campaign root is inside a Git worktree: {probe}")
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    for tree in worktrees:
        if _inside(real, tree) or _inside(tree, real):
            raise ValueError(f"campaign root overlaps a registered worktree: {tree}")
    return real


def open_root(root: str, worktrees: list[str], prereg_sha256: str) -> str:
    """Initialise an empty root, or re-open one that holds only this campaign's runs."""
    real = canonical_root(root, worktrees)
    path = Path(real)
    path.mkdir(parents=True, exist_ok=True)
    marker = path / MARKER
    expected = {"schema": MARKER_SCHEMA, "root": real, "prereg_sha256": prereg_sha256}
    entries = sorted(path.iterdir())
    if not marker.exists():
        if entries:
            raise ValueError("campaign root is not empty and carries no campaign marker")
        with marker.open("x", encoding="utf-8") as stream:
            json.dump(expected, stream, indent=2, sort_keys=True)
        return real
    if load_json(marker) != expected:
        raise ValueError("campaign marker does not match this root and preregistration")
    for entry in entries:
        if entry == marker:
            continue
        if not entry.is_dir() or os.path.realpath(entry) != os.path.join(real, entry.name) \
                or not (entry / RUN_RECORD).is_file():
            raise ValueError(f"contaminated campaign root: foreign entry {entry.name}")
    return real


def claim_run(root: str, run_id: str, record: dict) -> Path:
    if not SAFE_ID.fullmatch(run_id) or run_id.endswith("."):
        raise ValueError(f"invalid run id: {run_id!r}")
    if any(entry.name.lower() == run_id.lower() for entry in Path(root).iterdir()):
        raise ValueError(f"duplicate run id: {run_id}")
    run_dir = Path(root) / run_id
    run_dir.mkdir()  # exclusive
    (run_dir / RUN_RECORD).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return run_dir


# ---- preregistration -----------------------------------------------------------------------------------------------

def _refuse_constant(value):
    raise ValueError(f"non-finite number in preregistration: {value}")


def _keys(value, expected: set[str], where: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    if set(value) != expected:
        raise ValueError(f"{where} keys: missing={sorted(expected - set(value))} unknown={sorted(set(value) - expected)}")
    return value


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} must be a non-empty string")
    return value


def _identifier(value, where: str) -> str:
    if not isinstance(value, str) or not SAFE_ID.fullmatch(value) or value.endswith("."):
        raise ValueError(f"{where} is not a valid identifier")
    return value


def _positive_int(value, where: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{where} must be a positive integer")
    return value


def _parameter(name: str, value, where: str):
    kind = PARAMETERS[name][1]
    if kind is bool:
        if type(value) is not bool:
            raise ValueError(f"{where}.{name} must be true or false")
        return value
    if kind is int:
        return _positive_int(value, f"{where}.{name}")
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{where}.{name} must be a positive finite number")
    return float(value)


def validate_prereg(doc) -> dict:
    top = _keys(doc, {"schema", "campaign_id", "expected", "scene", "film_size", "fixed", "cells", "replicates",
                      "order", "resources", "abort_rules", "metrics", "contrasts"}, "preregistration")
    if top["schema"] != PREREG_SCHEMA:
        raise ValueError("unknown preregistration schema")
    _identifier(top["campaign_id"], "campaign_id")
    expected = _keys(top["expected"], {"commit", "source_fingerprint_sha256", "dll_sha256"}, "expected")
    if not HEX40.fullmatch(str(expected["commit"])):
        raise ValueError("expected.commit must be 40 lowercase hex")
    for key in ("source_fingerprint_sha256", "dll_sha256"):
        if not HEX64.fullmatch(str(expected[key])):
            raise ValueError(f"expected.{key} must be 64 lowercase hex")
    if _keys(top["scene"], {"path", "semantic_scene_id"}, "scene") != {"path": SCENE_PATH, "semantic_scene_id": SCENE_ID}:
        raise ValueError("scene identity is not the harness scene")
    size = top["film_size"]
    if not isinstance(size, list) or len(size) != 2:
        raise ValueError("film_size must be [width, height]")
    for value in size:
        _positive_int(value, "film_size")

    fixed = top["fixed"]
    if not isinstance(fixed, dict) or not set(fixed) <= set(PARAMETERS):
        raise ValueError("fixed holds unknown parameters")
    cells = top["cells"]
    if not isinstance(cells, list) or len(cells) != CELL_COUNT:
        raise ValueError(f"exactly {CELL_COUNT} cells required")
    deliberate_names = set(PARAMETERS) - set(fixed)
    if not deliberate_names:
        raise ValueError("no deliberate parameter")
    settings = {}
    seen_settings = set()
    for cell in cells:
        _keys(cell, {"cell_id", "deliberate"}, "cell")
        cell_id = _identifier(cell["cell_id"], "cell_id")
        if cell_id.lower() in {c.lower() for c in settings}:
            raise ValueError(f"duplicate cell id: {cell_id}")
        deliberate = _keys(cell["deliberate"], deliberate_names, f"cell {cell_id} deliberate")
        merged = {n: _parameter(n, v, "fixed") for n, v in fixed.items()}
        merged.update({n: _parameter(n, v, f"cell {cell_id}") for n, v in deliberate.items()})
        if merged["min_step"] > merged["max_step"]:
            raise ValueError(f"cell {cell_id}: min_step exceeds max_step")
        key = tuple(merged[n] for n in PARAMETERS)
        if key in seen_settings:
            raise ValueError(f"cell {cell_id} repeats another cell's settings")
        seen_settings.add(key)
        settings[cell_id] = merged

    replicates = top["replicates"]
    if not isinstance(replicates, list) or len(replicates) != REPLICATE_COUNT:
        raise ValueError(f"exactly {REPLICATE_COUNT} replicates required")
    for value in replicates:
        _identifier(value, "replicate id")
    if len(set(replicates)) != REPLICATE_COUNT:
        raise ValueError("duplicate replicate id")

    order = _keys(top["order"], {"method", "seed", "sequence"}, "order")
    _text(order["method"], "order.method")
    if type(order["seed"]) is not int:
        raise ValueError("order.seed must be an integer")
    sequence = order["sequence"]
    total = CELL_COUNT * REPLICATE_COUNT
    if not isinstance(sequence, list) or len(sequence) != total:
        raise ValueError(f"order.sequence must list exactly {total} runs")
    run_ids, pairs = set(), set()
    for run in sequence:
        _keys(run, {"run_id", "cell_id", "replicate_id"}, "sequence entry")
        run_id = _identifier(run["run_id"], "run_id")
        if run_id.lower() in run_ids:
            raise ValueError(f"duplicate run id: {run_id}")
        run_ids.add(run_id.lower())
        if run["cell_id"] not in settings or run["replicate_id"] not in replicates:
            raise ValueError(f"run {run_id} names an unknown cell or replicate")
        pair = (run["cell_id"], run["replicate_id"])
        if pair in pairs:
            raise ValueError(f"duplicate cell/replicate run: {pair}")
        pairs.add(pair)

    resources = _keys(top["resources"], {"max_wall_seconds_per_run", "max_output_bytes_per_run",
                                         "min_free_bytes_before_run", "budget_frames"}, "resources")
    for key, value in resources.items():
        _positive_int(value, f"resources.{key}")
    if resources["min_free_bytes_before_run"] < MIN_FREE_FLOOR:
        raise ValueError("resources.min_free_bytes_before_run is below the 10 GB floor")
    for key in ("abort_rules", "metrics", "contrasts"):
        if not isinstance(top[key], list) or not top[key]:
            raise ValueError(f"{key} must be a non-empty list")
        for value in top[key]:
            _text(value, key)
    return settings


def load_prereg(path: Path, sha256: str) -> tuple[dict, dict]:
    """The digest is supplied by the operator, separately from the file."""
    data = Path(path).read_bytes()
    if not HEX64.fullmatch(sha256) or hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("preregistration does not match the supplied SHA-256")

    def no_duplicates(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON member in preregistration")
        return result

    doc = json.loads(data.decode("utf-8"), object_pairs_hook=no_duplicates, parse_constant=_refuse_constant)
    return doc, validate_prereg(doc)


def harness_args(settings: dict, budget_frames: int) -> list[str]:
    args = []
    for name, (flag, kind) in PARAMETERS.items():
        value = settings[name]
        args.append(f"--{flag}={str(value).lower() if kind is bool else repr(value)}")
    args.append(f"--budget-frames={budget_frames}")
    return args


# Effective values that the engine holds as C# `float`. Only these may differ from the frozen value, and only by the
# rounding to 32 bits. Every requested value, and every integer or boolean, must match exactly in type and value.
EFFECTIVE_FLOAT32 = frozenset({"step_length", "min_step", "max_step", "max_distance"})
HARNESS_FIXED = {"RecordFormalTransportLedger": True, "RenderStepMaxMs": 600000, "UpdateEveryFrame_LIVE": False}


def _float32(value: float) -> bytes:
    return struct.pack("<f", value)


def _matches(observed, wanted, float32: bool) -> bool:
    if type(wanted) is float:
        if type(observed) not in (int, float):  # JSON may write 3.0 as 3; bool is not accepted
            return False
        return _float32(observed) == _float32(wanted) if float32 else observed == wanted
    return type(observed) is type(wanted) and observed == wanted


def check_applied(meta: dict, settings: dict) -> None:
    """Refuse a capture whose requested or effective settings differ from the frozen cell."""
    requested = meta.get("requested", {})
    names = {"steps": "StepsPerRay", "step_length": "StepLength", "min_step": "MinStepLength",
             "max_step": "MaxStepLength", "max_distance": "MaxDistance", "auto_range": "AutoRangeDepth",
             "field": "FieldEnabled"}
    if set(requested) != set(names.values()) | set(HARNESS_FIXED):
        raise ValueError("capture requested settings differ from the preregistered set")
    for key, wanted in HARNESS_FIXED.items():
        if not _matches(requested[key], wanted, False):
            raise ValueError(f"overridden harness setting {key}: expected={wanted!r} observed={requested[key]!r}")
    effective = meta.get("effective_after_formal", {})
    where = {"steps": "rbr", "step_length": "rbr", "min_step": "rbr", "max_step": "rbr",
             "max_distance": "film", "auto_range": "film", "field": "field"}
    for name, key in names.items():
        wanted = settings[name]
        applied = effective.get(where[name], {}).get("Enabled" if name == "field" else key)
        for source, observed, float32 in (("requested", requested.get(key), False),
                                          ("effective", applied, name in EFFECTIVE_FLOAT32)):
            if not _matches(observed, wanted, float32):
                raise ValueError(f"overridden setting {name} ({source}): preregistered={wanted!r} observed={observed!r}")


def check_run(rung: Path, meta: dict, doc: dict, settings: dict, prereg_sha256: str, run: dict) -> None:
    """A capture must carry exactly the labels, identities and settings frozen for its run."""
    root = os.path.realpath(rung.parent.parent)
    wanted = {"root": root, "run_id": run["run_id"], "prereg_sha256": prereg_sha256,
              "cell_id": run["cell_id"], "replicate_id": run["replicate_id"]}
    if meta["campaign_binding"] != wanted or meta.get("label") != run["cell_id"]:
        raise ValueError(f"provenance labels differ from preregistered run {run['run_id']}")
    observed = {"commit": meta["engine_commit"], "source_fingerprint_sha256": meta["source_fingerprint_sha256"],
                "dll_sha256": meta["dll_sha256"]}
    if observed != doc["expected"]:
        raise ValueError("capture identity differs from preregistration")
    check_applied(meta, settings[run["cell_id"]])
    if meta["film_size"] != doc["film_size"]:
        raise ValueError(f"film size {meta['film_size']} differs from preregistered {doc['film_size']}")


def plan_run(doc: dict, settings: dict, root: str, run_id: str, prereg_sha256: str) -> dict:
    """The one run that may start now: it must be next in the frozen sequence."""
    sequence = doc["order"]["sequence"]
    index = next((i for i, run in enumerate(sequence) if run["run_id"] == run_id), None)
    if index is None:
        raise ValueError(f"run id is not preregistered: {run_id}")
    base = Path(root)
    for run in sequence[:index]:
        rung = base / run["run_id"] / run["cell_id"]
        if not (rung / "COMPLETE.json").is_file():
            raise ValueError(f"out of order: earlier run {run['run_id']} is not complete")
        check_run(rung, verify_rung(rung / "cap"), doc, settings, prereg_sha256, run)
    for run in sequence[index:]:
        if (base / run["run_id"]).exists():
            raise ValueError(f"duplicate run id or out of order: {run['run_id']} already exists")
    return sequence[index]


# ---- command line used by run_pilot.sh -----------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "open", "claim", "plan", "check"):
        command = sub.add_parser(name)
        if name != "validate":
            command.add_argument("--root", required=name != "check")
        if name in ("open", "claim"):
            command.add_argument("--worktree", required=True)
        command.add_argument("--prereg", required=name in ("validate", "plan", "check"))
        command.add_argument("--prereg-sha256", default="", required=name in ("validate", "plan", "check"))
        if name in ("claim", "plan", "check"):
            command.add_argument("--run-id", required=True)
        if name == "check":
            command.add_argument("--rung", required=True)
    args = parser.parse_args()
    try:
        doc = settings = None
        if args.prereg:
            doc, settings = load_prereg(Path(args.prereg), args.prereg_sha256)
        elif args.prereg_sha256:
            raise ValueError("preregistration digest supplied without a preregistration")
        if args.command == "validate":
            print("PREREG_VALID")
        elif args.command == "open":
            print(open_root(args.root, registered_worktrees(Path(args.worktree)), args.prereg_sha256))
        elif args.command == "claim":
            open_root(args.root, registered_worktrees(Path(args.worktree)), args.prereg_sha256)
            claim_run(args.root, args.run_id, {"run_id": args.run_id, "prereg_sha256": args.prereg_sha256})
        elif args.command == "plan":
            run = plan_run(doc, settings, args.root, args.run_id, args.prereg_sha256)
            resources = doc["resources"]
            if shutil.disk_usage(args.root).free < resources["min_free_bytes_before_run"]:
                raise ValueError("free space is below the preregistered minimum")
            lines = [("CELL", run["cell_id"]), ("REPLICATE", run["replicate_id"]),
                     ("COMMIT", doc["expected"]["commit"]),
                     ("FINGERPRINT", doc["expected"]["source_fingerprint_sha256"]),
                     ("DLL", doc["expected"]["dll_sha256"]),
                     ("WALL", resources["max_wall_seconds_per_run"]),
                     ("ARGS", " ".join(harness_args(settings[run["cell_id"]], resources["budget_frames"])))]
            sys.stdout.reconfigure(newline="\n")
            for key, value in lines:
                print(f"{key}={value}")
        else:  # check: after capture, before publication
            run = next(r for r in doc["order"]["sequence"] if r["run_id"] == args.run_id)
            rung = Path(args.rung)
            # The staging directory sits one level below the run directory, like the published rung.
            check_run(rung, verify_capture(rung / "cap"), doc, settings, args.prereg_sha256, run)
            used = sum(f.stat().st_size for f in rung.rglob("*") if f.is_file())
            if used > doc["resources"]["max_output_bytes_per_run"]:
                raise ValueError(f"output ceiling exceeded: {used} bytes")
    except Exception as exc:
        print(f"CAMPAIGN FAIL: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
