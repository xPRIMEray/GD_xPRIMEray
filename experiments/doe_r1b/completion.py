"""DOE-R1B producer identity: the launched command, the completion record and the checks binding them to a capture.

COMPLETE means: the process exited 0 and its evidence passed compare.verify_acquisition. It is not a scientific
verdict; a complete acquisition may still be INCONCLUSIVE.

The record detects stale, mismatched, interrupted and failed evidence. It is not a signature: someone who can write
the campaign root can forge a whole consistent run.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import pilot_contract as contract  # noqa: E402
import campaign  # noqa: E402

SCHEMA = "xprimeray.doe-r1b.completion.v2"
RECORD = "COMPLETE.json"
PENDING = "COMPLETE.json.tmp"
SUMS = "SHA256SUMS.txt"
EXECUTION_ID = re.compile(r"[0-9a-f]{32}\Z")
FINGERPRINT_ALGORITHM = "reach-r1b-source-state-v2"
DIFF_ALGORITHM = "reach-r1b-authored-diff-v1"
FLAGS = {"steps": "steps", "step_length": "step-length", "min_step": "min-step", "max_step": "max-step",
         "max_distance": "max-distance", "auto_range": "auto-range", "field": "field"}


def harness_command(godot: str, worktree: str, stage: Path, root: str, doc: dict, run: dict, sha: str,
                    execution_id: str) -> list[str]:
    """The only command a run may be launched with. Identities come from the preregistration."""
    settings, expected = run["settings"], doc["expected"]
    args = [f"--{flag}={str(settings[name]).lower() if type(settings[name]) is bool else repr(settings[name])}"
            for name, flag in FLAGS.items()]
    return [godot, "--headless", "--path", worktree, "--script", "res://experiments/reach_r1b/reach_capture.gd",
            "--", f"--out={stage / 'cap'}", f"--label={run['role']}", *args,
            f"--film-scale={doc['film']['resolution_scale']!r}",
            f"--budget-frames={doc['resources']['max_engine_frames']}",
            f"--campaign-root={root}", f"--run-id={run['run_id']}", f"--prereg-sha={sha}",
            f"--cell-id={run['role']}", f"--replicate-id={run['role']}",
            "--live=off", "--render-step-max-ms=600000", "--recorder=true",
            "--doe-evidence=true", f"--execution-id={execution_id}",
            f"--commit={expected['commit']}", "--source-state=clean", "--diff-sha=",
            f"--source-fingerprint={expected['source_fingerprint_sha256']}",
            f"--source-fingerprint-algorithm={FINGERPRINT_ALGORITHM}",
            f"--authored-diff-algorithm={DIFF_ALGORITHM}",
            f"--dll-sha={expected['dll_sha256']}", "--dll-validation=expected_sha256"]


def command_sha256(command: list[str]) -> str:
    return hashlib.sha256(json.dumps(command, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def artifact_hashes(files: dict[str, bytes]) -> dict[str, str]:
    """Every stage file except the record itself and the outer checksum list."""
    return {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())
            if name not in (RECORD, SUMS)}


def record(doc: dict, sha: str, run: dict, index: int, execution_id: str, command: list[str], child: dict,
           artifacts: dict[str, str]) -> dict:
    return {"schema": SCHEMA, "manifest_sha256": sha, "campaign_id": doc["campaign_id"], "run_id": run["run_id"],
            "role": run["role"], "order_index": index, "execution_id": execution_id,
            "command_sha256": command_sha256(command), "child": child, "exit_code": 0, "verification": "acquisition_verified",
            "artifacts": artifacts}


def check_record(value: dict, doc: dict, sha: str, run: dict, index: int, execution_id: str, command: list[str],
                 artifacts: dict[str, str]) -> dict:
    """Raise ValueError unless the record states exactly this completed, verified launch. Returns the child."""
    campaign._keys(value, {"schema", "manifest_sha256", "campaign_id", "run_id", "role", "order_index",
                           "execution_id", "command_sha256", "child", "exit_code", "verification", "artifacts"},
                   "completion record")
    child = campaign._keys(value["child"], {"pid", "started_unix", "finished_unix"}, "completion child")
    if type(child["pid"]) is not int or child["pid"] <= 0:
        raise ValueError("completion child pid is not a positive integer")
    started, finished = child["started_unix"], child["finished_unix"]
    if type(started) is not float or type(finished) is not float or not math.isfinite(finished) \
            or not 0 < started <= finished:
        raise ValueError("completion child times are invalid")
    wanted = record(doc, sha, run, index, execution_id, command, child, artifacts)
    for key, expected in wanted.items():
        if type(value[key]) is not type(expected) or value[key] != expected:
            raise ValueError(f"completion record contradicts the run: {key}")
    return child


def check_capture_binding(meta: dict, command: list[str], execution_id: str, child: dict) -> None:
    """The capture must have been written by the process the runner started, with the command it issued."""
    profile = meta.get("execution_profile")
    if not isinstance(profile, dict):
        raise ValueError("execution profile missing")
    if profile.get("execution_id") != execution_id:
        raise ValueError("capture carries another execution identifier (stale or duplicated producer)")
    if type(profile.get("pid")) is not int or profile["pid"] != child["pid"]:
        raise ValueError("capture process is not the launched child process")
    start = profile.get("start_unix_time")
    if type(start) is not float or not child["started_unix"] <= start <= child["finished_unix"]:
        raise ValueError("capture start time lies outside the launched process lifetime")
    if meta.get("cmdline_user_args") != command[command.index("--") + 1:]:
        raise ValueError("capture command line differs from the launched command")


def check_command(command, stage: Path, root: str, doc: dict, run: dict, sha: str, execution_id: str) -> list[str]:
    if not isinstance(command, list) or len(command) < 8 or not all(isinstance(v, str) for v in command):
        raise ValueError("launched command record is malformed")
    wanted = harness_command(command[0], command[3], stage, root, doc, run, sha, execution_id)
    if command != wanted:
        raise ValueError("launched command differs from the preregistered recipe")
    return command
