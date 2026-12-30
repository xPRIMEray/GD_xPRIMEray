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
import compare  # noqa: E402
import completion  # noqa: E402
import campaign  # noqa: E402

ACQUISITION_ENABLED = False
WORKTREE = _HERE.parent.parent
DLL = WORKTREE / ".godot" / "mono" / "temp" / "bin" / "Debug" / "Physical Light and Camera Units.dll"
# Inherited values that could redirect the source, the build, the shell or the runtime. They are refused, not used.
FORBIDDEN_ENV = ("XPRIME_WORKTREE", "XPRIME_GODOT", "XPRIME_PYTHON", "XPRIME_EXPECTED_DLL_SHA256", "GIT_DIR",
                 "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_CONFIG", "GIT_CONFIG_GLOBAL",
                 "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "BASH_ENV", "ENV",
                 "DOTNET_STARTUP_HOOKS", "DOTNET_ADDITIONAL_DEPS", "DOTNET_SHARED_STORE", "CORECLR_ENABLE_PROFILING",
                 "CORECLR_PROFILER", "CORECLR_PROFILER_PATH")


# Prefixes the engine reads: build identity and launcher variables, pass-2 overrides, capture switches.
FORBIDDEN_PREFIXES = ("XPRIMERAY_", "WORMHOLE_", "OVERSPACE_")
FAILURE_SCHEMA = "xprimeray.doe-r1b.failure.v1"


def check_environment(environ) -> None:
    names = {key.upper() for key in environ}
    found = sorted({name for name in FORBIDDEN_ENV if name in names}
                   | {name for name in names if name.startswith(FORBIDDEN_PREFIXES)})
    if found:
        raise ValueError(f"unexpected environment overrides: {found}")


def read_mvid(data: bytes) -> str:
    """Module version id of a .NET assembly: the Mvid column of its Module table (ECMA-335 II.24, II.22.30)."""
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
        streams = {}
        for _ in range(count):
            start, size = struct.unpack_from("<II", data, cursor)
            end = data.index(b"\0", cursor + 8)
            name = data[cursor + 8:end]
            cursor += 8 + ((len(name) + 4) & ~3)
            if name in streams:
                raise ValueError("duplicate metadata stream")
            streams[name] = (root + start, size)
        tables = streams.get(b"#~") or streams.get(b"#-")
        guids = streams.get(b"#GUID")
        if tables is None or guids is None:
            raise ValueError("assembly lacks a table or GUID stream")
        heap_sizes = data[tables[0] + 6]
        valid = struct.unpack_from("<Q", data, tables[0] + 8)[0]
        if not valid & 1:
            raise ValueError("no Module table")
        present = bin(valid).count("1")
        if struct.unpack_from("<I", data, tables[0] + 24)[0] != 1:
            raise ValueError("Module table must hold exactly one row")
        row = tables[0] + 24 + 4 * present + (4 if heap_sizes & 0x40 else 0)
        string_width = 4 if heap_sizes & 0x01 else 2
        guid_width = 4 if heap_sizes & 0x02 else 2
        index = int.from_bytes(data[row + 2 + string_width:row + 2 + string_width + guid_width], "little")
        if not 1 <= index <= guids[1] // 16:
            raise ValueError("Module.Mvid index lies outside the GUID heap")
        start = guids[0] + 16 * (index - 1)
        return str(uuid.UUID(bytes_le=data[start:start + 16]))
    except (struct.error, IndexError) as exc:
        raise ValueError("truncated assembly") from exc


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
    """Source identity from the existing REACH driver, run on this worktree with this interpreter. DLL hash and MVID
    come from one read of the DLL."""
    check_environment(os.environ)
    data = DLL.read_bytes()
    env = {**os.environ, "XPRIME_GODOT": godot, "XPRIME_WORKTREE": WORKTREE.as_posix(),
           "XPRIME_PYTHON": sys.executable, "XPRIME_EXPECTED_DLL_SHA256": doc["expected"]["dll_sha256"]}
    done = subprocess.run([git_bash(), (WORKTREE / "experiments" / "reach_r1b" / "run_pilot.sh").as_posix(),
                           "--print-identity"], capture_output=True, text=True, env=env, timeout=600)
    if done.returncode != 0:
        raise ValueError(f"identity measurement refused: {done.stdout.strip()} {done.stderr.strip()}")
    identity = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    if identity.get("dll_sha256") != hashlib.sha256(data).hexdigest():
        raise ValueError("the DLL changed while its identity was measured")
    identity["dll_mvid"] = read_mvid(data)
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


def launch(command: list[str], stage: Path, wall: int, ceiling: int) -> tuple[int, dict]:
    """Run one acquisition under wall-time and size ceilings. Kills only the process it started."""
    if not ACQUISITION_ENABLED:
        raise ValueError("Godot acquisition is disabled in this revision (DOE-R1B implementation milestone)")
    env = {**os.environ, "APPDATA": str(stage / "appdata")}
    with (stage / "run.out").open("xb") as out, (stage / "run.err").open("xb") as err:
        started = time.time()
        process = subprocess.Popen(command, cwd=stage, env=env, stdout=out, stderr=err)
        try:
            deadline = time.monotonic() + wall
            while process.poll() is None:
                if time.monotonic() > deadline or tree_bytes(stage) > ceiling:
                    raise ValueError("wall-time or output ceiling exceeded; the started process was terminated")
                time.sleep(1.0)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    return process.returncode, {"pid": process.pid, "started_unix": started, "finished_unix": time.time()}


def write_sums(stage: Path, publishing: tuple[str, str] | None = None) -> dict:
    """Checksum every stage file. `publishing` lists a pending file under the name it is about to be renamed to."""
    names = {p.relative_to(stage).as_posix(): p for p in stage.rglob("*")
             if p.is_file() and p.name != "SHA256SUMS.txt"}
    if publishing:
        pending, final = publishing
        names[final] = names.pop(pending)
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sorted(names.items())}
    (stage / "SHA256SUMS.txt").write_bytes("".join(f"{d}  {n}\n" for n, d in digests.items()).encode())
    return digests


def canonical_directory(path: Path) -> None:
    if os.path.realpath(path) != str(path) or not path.is_dir():
        raise ValueError(f"staging path is not canonical: {path}")


def execute(manifest: Path, sha: str, root: str, godot: str, *, launcher=launch, identity=measure_identity,
            busy=other_godot_running, worktrees=None, environ=None) -> str:
    """All three runs or a retained failure. No retry, no resume, no replacement."""
    if launcher is launch and not ACQUISITION_ENABLED:
        raise ValueError("Godot acquisition is disabled in this revision (DOE-R1B implementation milestone)")
    check_environment(os.environ if environ is None else environ)
    if godot.lower().endswith("_console.exe"):
        raise ValueError("use the Godot executable itself: a console wrapper hides the capture's process identity")
    doc, settings = contract.load_manifest(manifest, sha)
    limits = doc["resources"]
    if worktrees is None:
        worktrees = campaign.registered_worktrees(WORKTREE)
    real = campaign.canonical_root(root, worktrees)
    Path(real).parent.mkdir(parents=True, exist_ok=True)
    lock, token = Path(real + ".lock"), uuid.uuid4().hex
    with lock.open("x") as handle:  # exclusive ownership; a leftover lock needs the operator
        handle.write(token)

    def free() -> int:
        return shutil.disk_usage(real).free

    try:
        campaign.open_root(root, worktrees, sha)
        canonical_directory(Path(real))
        claimed = [r["run_id"] for r in doc["runs"] if (Path(real) / r["run_id"]).exists()]
        if claimed:
            raise ValueError(f"runs already exist and are never replaced: {claimed}")
        if free() < limits["min_free_bytes"] + limits["max_output_bytes_total"]:
            raise ValueError("free space is below the preregistered minimum plus the aggregate output ceiling")
        total = 0
        for index, run in enumerate(doc["runs"]):
            if busy():
                raise ValueError("another Godot process is running")
            ceiling = min(limits["max_output_bytes_per_run"], limits["max_output_bytes_total"] - total)
            if free() < limits["min_free_bytes"] + max(ceiling, 0):
                raise ValueError("free space is below the preregistered minimum plus this run's ceiling")
            check_identity(identity(godot, doc), doc)
            execution_id = uuid.uuid4().hex
            run_dir = campaign.claim_run(real, run["run_id"], {
                "run_id": run["run_id"], "prereg_sha256": sha, "role": run["role"], "order_index": index,
                "execution_id": execution_id})
            stage = run_dir / run["role"]
            try:
                stage.mkdir()
                canonical_directory(run_dir)
                canonical_directory(stage)
                (run_dir / ".gdignore").write_bytes(b"")
                command = completion.harness_command(godot, str(WORKTREE), stage, real, doc, run, sha, execution_id)
                (stage / "command.json").write_text(json.dumps(command, indent=2) + "\n", encoding="utf-8")
                code, child = launcher(command, stage, limits["max_wall_seconds_per_run"], ceiling)
                (stage / "exit_code.txt").write_text(f"{code}\n", encoding="utf-8")
                if code != 0:
                    raise ValueError(f"capture process exited {code}")
                canonical_directory(stage)
                check_identity(identity(godot, doc), doc)
                files = compare.snapshot(stage)
                compare.verify_acquisition(files, stage, real, doc, settings, sha, index, execution_id, command, child)
                artifacts = completion.artifact_hashes(files)
                value = completion.record(doc, sha, run, index, execution_id, command, child, artifacts)
                pending = stage / completion.PENDING
                pending.write_bytes((json.dumps(value, indent=2, sort_keys=True) + "\n").encode())
                digests = write_sums(stage, publishing=(completion.PENDING, completion.RECORD))
                if {n: d for n, d in digests.items() if n != completion.RECORD} != artifacts:
                    raise ValueError("stage files changed after they were verified")
                size = tree_bytes(run_dir)
                total += size
                if size > limits["max_output_bytes_per_run"] or total > limits["max_output_bytes_total"]:
                    raise ValueError("output ceiling exceeded")
                if free() < limits["min_free_bytes"]:
                    raise ValueError("free space fell below the preregistered minimum")
                os.replace(pending, stage / completion.RECORD)  # the last step: nothing can fail after it
            except BaseException as exc:
                (run_dir / "FAILED.json").write_text(json.dumps(
                    {"schema": FAILURE_SCHEMA, "run_id": run["run_id"], "role": run["role"],
                     "execution_id": execution_id, "reason": f"{type(exc).__name__}: {exc}",
                     "terminal_semantics": getattr(exc, "terminal", None)}) + "\n",
                    encoding="utf-8")
                raise
        return real
    finally:
        if lock.is_file() and lock.read_text() == token:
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
            check_environment(os.environ)
            for run in doc["runs"]:
                stage = Path(real) / run["run_id"] / run["role"]
                print(json.dumps(completion.harness_command(args.godot, str(WORKTREE), stage, real, doc, run,
                                                            args.manifest_sha256, "<issued-at-launch>")))
        else:
            execute(Path(args.manifest), args.manifest_sha256, args.root, args.godot)
            print("DOE_R1B_ACQUIRED: run compare.py for the verdict")
    except Exception as exc:
        print(f"DOE_R1B FAIL: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
