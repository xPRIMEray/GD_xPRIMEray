"""DOE-R1B execution wrapper: three independent processes, A1 then B then A2.

ACQUISITION IS DISABLED in this revision. Enabling it is a reviewed source change, not a flag or an environment
variable. `validate` and `plan` run nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import pilot_contract as contract  # noqa: E402
import campaign  # noqa: E402
from verify_capture import verify_capture, verify_rung  # noqa: E402

ACQUISITION_ENABLED = False
WORKTREE = _HERE.parent.parent
DLL = WORKTREE / ".godot" / "mono" / "temp" / "bin" / "Debug" / "Physical Light and Camera Units.dll"
FINGERPRINT_ALGORITHM = "reach-r1b-source-state-v2"
DIFF_ALGORITHM = "reach-r1b-authored-diff-v1"
FLAGS = {"steps": "steps", "step_length": "step-length", "min_step": "min-step", "max_step": "max-step",
         "max_distance": "max-distance", "auto_range": "auto-range", "field": "field"}


def read_mvid(path: Path) -> str:
    """Module version id of a .NET assembly, read from its #GUID heap without loading it."""
    data = Path(path).read_bytes()
    try:
        pe = struct.unpack_from("<I", data, 0x3c)[0]
        if data[:2] != b"MZ" or data[pe:pe + 4] != b"PE\0\0":
            raise ValueError("not a PE file")
        sections, optional_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
        optional = pe + 24
        directory = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20b else 96)
        clr_rva = struct.unpack_from("<I", data, directory + 14 * 8)[0]

        def offset(rva: int) -> int:
            for i in range(sections):
                size, address, raw_size, raw = struct.unpack_from("<IIII", data, optional + optional_size + 40 * i + 8)
                if address <= rva < address + max(size, raw_size):
                    return raw + rva - address
            raise ValueError("unmapped RVA")

        root = offset(struct.unpack_from("<I", data, offset(clr_rva) + 8)[0])
        if not clr_rva or data[root:root + 4] != b"BSJB":
            raise ValueError("no CLI metadata")
        cursor = root + 16 + struct.unpack_from("<I", data, root + 12)[0]
        count = struct.unpack_from("<H", data, cursor + 2)[0]
        cursor += 4
        for _ in range(count):
            start = struct.unpack_from("<I", data, cursor)[0]
            end = data.index(b"\0", cursor + 8)
            name = data[cursor + 8:end]
            cursor += 8 + ((len(name) + 4) & ~3)
            if name == b"#GUID":
                return str(uuid.UUID(bytes_le=data[root + start:root + start + 16]))
    except (struct.error, IndexError) as exc:
        raise ValueError(f"truncated assembly: {path}") from exc
    raise ValueError(f"assembly has no #GUID heap: {path}")


def harness_command(godot: str, stage: Path, root: str, doc: dict, run: dict, sha: str, identity: dict) -> list[str]:
    settings = run["settings"]
    args = [f"--{flag}={str(settings[name]).lower() if type(settings[name]) is bool else repr(settings[name])}"
            for name, flag in FLAGS.items()]
    return [godot, "--headless", "--path", str(WORKTREE), "--script", "res://experiments/reach_r1b/reach_capture.gd",
            "--", f"--out={stage / 'cap'}", f"--label={run['role']}", *args,
            f"--film-scale={doc['film']['resolution_scale']!r}",
            f"--budget-frames={doc['resources']['max_engine_frames']}",
            f"--campaign-root={root}", f"--run-id={run['run_id']}", f"--prereg-sha={sha}",
            f"--cell-id={run['role']}", f"--replicate-id={run['role']}",
            "--live=off", "--render-step-max-ms=600000", "--recorder=true",
            f"--commit={identity['commit']}", f"--source-state={identity['source_state']}", "--diff-sha=",
            f"--source-fingerprint={identity['source_fingerprint_sha256']}",
            f"--source-fingerprint-algorithm={FINGERPRINT_ALGORITHM}",
            f"--authored-diff-algorithm={DIFF_ALGORITHM}",
            f"--dll-sha={identity['dll_sha256']}", "--dll-validation=expected_sha256"]


def git_bash() -> str:
    """Git's own bash. A bare "bash" on Windows can resolve to WSL, which sees different paths and tools."""
    if os.name != "nt":
        found = shutil.which("bash")
    else:
        git = shutil.which("git")
        candidates = [parent / "bin" / "bash.exe" for parent in Path(git).resolve().parents] if git else []
        found = next((str(c) for c in candidates if c.is_file()), None)
    if not found:
        raise ValueError("Git bash is required to measure source identity")
    return found


def measure_identity(godot: str, doc: dict) -> dict:
    """Source and DLL identity from the existing REACH driver (same fingerprint algorithm), plus the DLL's MVID."""
    env = {**os.environ, "XPRIME_GODOT": godot, "XPRIME_EXPECTED_DLL_SHA256": doc["expected"]["dll_sha256"]}
    done = subprocess.run([git_bash(), (WORKTREE / "experiments" / "reach_r1b" / "run_pilot.sh").as_posix(), "--print-identity"],
                          capture_output=True, text=True, env=env, timeout=600)
    if done.returncode != 0:
        raise ValueError(f"identity measurement refused: {done.stdout.strip()} {done.stderr.strip()}")
    identity = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    identity["dll_mvid"] = read_mvid(DLL)
    return identity


def check_identity(identity: dict, doc: dict) -> None:
    if identity.get("source_state") != "clean":
        raise ValueError("source tree is not clean")
    for key in ("commit", "source_fingerprint_sha256", "dll_sha256", "dll_mvid"):
        if identity.get(key) != doc["expected"][key]:
            raise ValueError(f"{key} differs from the preregistration: {identity.get(key)!r}")


def other_godot_running() -> bool:
    command = ('$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like "Godot*" -and '
               '$_.CommandLine -notmatch "--editor" }; if ($p) { exit 0 } else { exit 1 }')
    done = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], capture_output=True)
    if done.returncode not in (0, 1):
        raise ValueError("cannot determine process ownership")
    return done.returncode == 0


def tree_bytes(path: Path) -> int:
    total = 0
    for entry in path.rglob("*"):
        try:
            total += entry.stat().st_size if entry.is_file() else 0
        except FileNotFoundError:  # the running process may remove a temporary file
            pass
    return total


def launch(command: list[str], stage: Path, wall: int, ceiling: int) -> int:
    """Run one acquisition under wall-time and size ceilings. Kills only the process it started."""
    if not ACQUISITION_ENABLED:
        raise ValueError("Godot acquisition is disabled in this revision (DOE-R1B implementation milestone)")
    env = {**os.environ, "APPDATA": str(stage / "appdata")}
    with (stage / "run.out").open("xb") as out, (stage / "run.err").open("xb") as err:
        process = subprocess.Popen(command, cwd=stage, env=env, stdout=out, stderr=err)
        deadline = time.monotonic() + wall
        while process.poll() is None:
            if time.monotonic() > deadline or tree_bytes(stage) > ceiling:
                process.kill()
                process.wait()
                raise ValueError("wall-time or output ceiling exceeded; the started process was terminated")
            time.sleep(1.0)
    return process.returncode


def write_sums(directory: Path) -> None:
    files = sorted(p for p in directory.rglob("*") if p.is_file() and p.name != "SHA256SUMS.txt")
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(directory).as_posix()}" for p in files]
    (directory / "SHA256SUMS.txt").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def execute(manifest: Path, sha: str, root: str, godot: str, *, launcher=launch, identity=measure_identity,
            busy=other_godot_running, worktrees=None) -> str:
    """All three runs or a retained failure. No retry, no resume, no replacement."""
    if launcher is launch and not ACQUISITION_ENABLED:
        raise ValueError("Godot acquisition is disabled in this revision (DOE-R1B implementation milestone)")
    doc, _ = contract.load_manifest(manifest, sha)
    limits = doc["resources"]
    if worktrees is None:
        worktrees = campaign.registered_worktrees(WORKTREE)
    real = campaign.canonical_root(root, worktrees)
    Path(real).parent.mkdir(parents=True, exist_ok=True)
    lock = Path(real + ".lock")
    handle = lock.open("x")  # exclusive ownership of this campaign root; a leftover lock needs the operator
    try:
        campaign.open_root(root, worktrees, sha)
        claimed = [r["run_id"] for r in doc["runs"] if (Path(real) / r["run_id"]).exists()]
        if claimed:
            raise ValueError(f"runs already exist and are never replaced: {claimed}")
        if shutil.disk_usage(real).free < limits["min_free_bytes"] + limits["max_output_bytes_total"]:
            raise ValueError("free space is below the preregistered minimum plus the aggregate output ceiling")
        total = 0
        for index, run in enumerate(doc["runs"]):
            if busy():
                raise ValueError("another Godot process is running")
            if shutil.disk_usage(real).free < limits["min_free_bytes"]:
                raise ValueError("free space is below the preregistered minimum")
            before = identity(godot, doc)
            check_identity(before, doc)
            run_dir = campaign.claim_run(real, run["run_id"], {
                "run_id": run["run_id"], "prereg_sha256": sha, "role": run["role"], "order_index": index})
            stage = run_dir / run["role"]
            stage.mkdir()
            (run_dir / ".gdignore").write_bytes(b"")
            try:
                ceiling = min(limits["max_output_bytes_per_run"], limits["max_output_bytes_total"] - total)
                command = harness_command(godot, stage, real, doc, run, sha, before)
                (stage / "command.json").write_text(json.dumps(command, indent=2) + "\n", encoding="utf-8")
                code = launcher(command, stage, limits["max_wall_seconds_per_run"], ceiling)
                (stage / "exit_code.txt").write_text(f"{code}\n", encoding="utf-8")
                if code != 0:
                    raise ValueError(f"capture process exited {code}")
                check_identity(identity(godot, doc), doc)
                verify_capture(stage / "cap", expected_commit=doc["expected"]["commit"], expected_label=run["role"],
                               expected_source_fingerprint=doc["expected"]["source_fingerprint_sha256"],
                               expected_dll_sha256=doc["expected"]["dll_sha256"], expected_source_state="clean")
                size = tree_bytes(run_dir)
                total += size
                if size > limits["max_output_bytes_per_run"] or total > limits["max_output_bytes_total"]:
                    raise ValueError("output ceiling exceeded")
                (stage / "COMPLETE.json").write_text(json.dumps(
                    {"role": run["role"], "run_id": run["run_id"], "prereg_sha256": sha}) + "\n", encoding="utf-8")
                write_sums(stage)
                verify_rung(stage / "cap")
            except BaseException as exc:
                (run_dir / "FAILED.json").write_text(json.dumps(
                    {"role": run["role"], "reason": f"{type(exc).__name__}: {exc}"}) + "\n", encoding="utf-8")
                raise
        return real
    finally:
        handle.close()
        lock.unlink()  # our own lock only


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "plan", "run"):
        command = sub.add_parser(name)
        command.add_argument("--manifest", required=True)
        command.add_argument("--manifest-sha256", required=True)
        if name != "validate":
            command.add_argument("--root", required=True)
            command.add_argument("--godot", required=True)
    args = parser.parse_args(argv)
    try:
        doc, _ = contract.load_manifest(Path(args.manifest), args.manifest_sha256)
        if args.command == "validate":
            print("MANIFEST_VALID")
        elif args.command == "plan":
            real = campaign.canonical_root(args.root, campaign.registered_worktrees(WORKTREE))
            for run in doc["runs"]:
                identity = {"commit": doc["expected"]["commit"], "source_state": "clean",
                            "source_fingerprint_sha256": doc["expected"]["source_fingerprint_sha256"],
                            "dll_sha256": doc["expected"]["dll_sha256"]}
                stage = Path(real) / run["run_id"] / run["role"]
                print(json.dumps(harness_command(args.godot, stage, real, doc, run, args.manifest_sha256, identity)))
        else:
            execute(Path(args.manifest), args.manifest_sha256, args.root, args.godot)
            print("DOE_R1B_ACQUIRED: run compare.py for the verdict")
    except Exception as exc:
        print(f"DOE_R1B FAIL: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
