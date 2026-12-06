#!/usr/bin/env python3
"""Create a lean (sparse) xPRIMEray worktree, or preview one.

Rules: AGENTS.md ("Worktrees", "Disk preflight"). Default is a dry run: it reads Git metadata and disk
space and prints what it would do. Nothing is created unless --execute is given.

    python -I tools/worktree/lean_worktree.py --name claude-reach-r2-capture \
        --base a98f5874fbb54c08cb0f53c13281e8378db1b2d5 --profile runtime \
        --owner claude --purpose "REACH-R2 capture harness"          # dry run
    ... --execute                                                     # create it

Safety limits (immutable; REPO-HYGIENE-P1A):
  - free space left after the checkout and build reserve   >= 10 GiB
  - build reserve                                          >= 1.5 GiB
  - active worktrees under the root                         < 6
  The command line (--min-free-gb, --build-reserve-gb, --max-active) and the environment (XPRIME_MIN_FREE_GB,
  XPRIME_BUILD_RESERVE_GB, XPRIME_MAX_ACTIVE_WORKTREES) can only make a limit stricter. Each supplied value
  is checked on its own: a negative, non-finite, malformed or out-of-range value, or one that would weaken a
  floor, is refused, even if another source supplies a valid value. The effective limit is the strictest of
  the floor and every supplied value. These checks run before any Git command and before anything is written.
  The only exception is --campaign-exception "<reason>", which lets the active-worktree count reach or pass
  the limit. It is recorded and never affects the disk checks.

What --execute does, in order:
  1. Preflight (refuses with exit 2, writes nothing):
     - the safety limits above;
     - name is <owner>-<milestone>-<slug> and its prefix equals --owner;
     - the name was never used before (no registry record, no admin entry, no directory);
     - the worktree root is outside the primary and outside every registered worktree;
     - base is a full 40-hex commit SHA that exists;
     - extensions.worktreeConfig=true (so sparse config stays per worktree);
     - free space after checkout + build reserve stays >= the effective floor;
     - active worktrees under the root < the effective limit, unless --campaign-exception "<reason>";
     - profile 'full' only with --operator-approved-full "<reason>".
  2. Claims <root>/_registry/<name>.json exclusively (status "creating"); it is never overwritten by another run.
  3. git worktree add --no-checkout --detach <path> <base>   (no files written yet)
  4. Per-worktree config: core.autocrlf=false, core.eol=lf, core.sparseCheckout=true, cone=false.
  5. Writes the profile's patterns to <gitdir>/info/sparse-checkout and checks out.
  6. Verifies: clean status, checked-out file count equals the estimate, HEAD equals the base.
  7. Rewrites its own registry record with status "active", "verify_failed" or "failed".
     A failure after step 2 is recorded with the stage, the error, and whether the directory and the Git
     admin entry exist. Nothing is deleted: inspect it and retire it through the operator procedure.

Exit codes: 0 ok, 2 refused by preflight, 3 git failure, 4 post-checkout verification failed,
5 other failure after the registry claim (recorded).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

LF = ["-c", "core.autocrlf=false", "-c", "core.eol=lf"]

# Non-cone sparse patterns (gitignore syntax, matched against full paths).
# Every excluded top-level directory except the venvs and .appdata carries a .gdignore in the repository,
# so Godot never scans them. .venv*/ and .appdata/ have no .gdignore: a full checkout exposes them to the
# editor's filesystem scan and a lean one does not. Compare like with like (AGENTS.md, Worktrees 5).
_EXCLUDE_ALWAYS = [
    "!/logs/", "!/.venv/", "!/.venv_image_compare/", "!/site/", "!/screenshots/", "!/_content/",
    "!/reports/", "!/.appdata/", "!/research/", "!/_Wormhole_figures/",
    "!/src/**/bin/", "!/src/**/obj/",
    # output/: keep only the marker files so Godot keeps ignoring anything a run writes there.
    "!/output/*", "/output/.gdignore", "/output/README.md",
]
PROFILES = {
    # engine / Formal / harness work
    "runtime": ["/*"] + _EXCLUDE_ALWAYS + ["!/Docs/", "!/misterylabs/", "!/misterylabs_artifacts/"],
    # documentation and site work (MkDocs builds from Docs/)
    "docs": ["/*"] + _EXCLUDE_ALWAYS + ["!/misterylabs/"],
    # runtime + public research library
    "library": ["/*"] + _EXCLUDE_ALWAYS,
    # everything tracked (only with operator approval)
    "full": ["/*"],
}

NAME_RE = re.compile(r"^(claude|codex|operator)-[a-z0-9]+(?:[.-][a-z0-9]+)*$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")

# --- safety limits (immutable) --------------------------------------------------------------------------
FLOOR_MIN_FREE_GIB = 10.0       # operational floor recorded by STORAGE-R1D (10 GB); AGENTS.md "Disk preflight"
FLOOR_BUILD_RESERVE_GIB = 1.5   # .godot import + .NET build + one run's output
CEILING_MAX_ACTIVE = 6          # AGENTS.md "Worktree lifecycle"
# Upper bounds on tightened values, so a typo cannot overflow or silently disable creation forever.
MAX_MIN_FREE_GIB = 4096.0
MAX_BUILD_RESERVE_GIB = 1024.0
MIN_MAX_ACTIVE = 1
DEFAULT_MIN_FREE_GIB = FLOOR_MIN_FREE_GIB  # kept for callers of the P1 name

ENV_MIN_FREE = "XPRIME_MIN_FREE_GB"
ENV_RESERVE = "XPRIME_BUILD_RESERVE_GB"
ENV_MAX_ACTIVE = "XPRIME_MAX_ACTIVE_WORKTREES"

_DECIMAL_RE = re.compile(r"^[+-]?[0-9]{1,12}(?:\.[0-9]{1,12})?$")  # ASCII only: no exponent, inf, nan, hex, spaces
_INTEGER_RE = re.compile(r"^[+-]?[0-9]{1,6}$")


def git(repo: Path, *args: str, check: bool = True) -> str:
    cmd = ["git", "--no-optional-locks", *LF, "-C", str(repo), *args]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if check and p.returncode != 0:
        raise GitError(f"{' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


class GitError(RuntimeError):
    pass


class Refused(RuntimeError):
    pass


class VerifyFailed(RuntimeError):
    pass


class ExecuteFailed(RuntimeError):
    """A failure after the registry claim; the registry record already says 'failed'."""


def _parse_decimal(raw: str, label: str) -> float:
    if not isinstance(raw, str) or not _DECIMAL_RE.match(raw):
        raise Refused(f"{label}={raw!r} is malformed (plain decimal number required)")
    v = float(raw)
    if not math.isfinite(v):
        raise Refused(f"{label}={raw!r} is not finite")
    if v < 0:
        raise Refused(f"{label}={raw!r} is negative")
    return v


def _parse_integer(raw: str, label: str) -> int:
    if not isinstance(raw, str) or not _INTEGER_RE.match(raw):
        raise Refused(f"{label}={raw!r} is malformed (whole number required)")
    v = int(raw)
    if v < 0:
        raise Refused(f"{label}={raw!r} is negative")
    return v


def resolve_limits(cli_min_free, cli_reserve, cli_max_active, env=None) -> dict:
    """Validate every supplied limit and return the strictest effective values. Pure: no I/O besides `env`."""
    env = os.environ if env is None else env
    sources = {
        "min_free_gib": [("cli --min-free-gb", cli_min_free), (f"env {ENV_MIN_FREE}", env.get(ENV_MIN_FREE))],
        "build_reserve_gib": [("cli --build-reserve-gb", cli_reserve), (f"env {ENV_RESERVE}", env.get(ENV_RESERVE))],
        "max_active": [("cli --max-active", cli_max_active), (f"env {ENV_MAX_ACTIVE}", env.get(ENV_MAX_ACTIVE))],
    }
    eff = {"min_free_gib": FLOOR_MIN_FREE_GIB, "build_reserve_gib": FLOOR_BUILD_RESERVE_GIB,
           "max_active": CEILING_MAX_ACTIVE}
    used = {k: ["floor"] for k in eff}
    for label, raw in sources["min_free_gib"]:
        if raw is None:
            continue
        v = _parse_decimal(raw, label)
        if v < FLOOR_MIN_FREE_GIB:
            raise Refused(f"{label}={raw} would lower the free-space floor {FLOOR_MIN_FREE_GIB} GiB; "
                          f"limits can only be made stricter")
        if v > MAX_MIN_FREE_GIB:
            raise Refused(f"{label}={raw} is out of range (max {MAX_MIN_FREE_GIB} GiB)")
        if v > eff["min_free_gib"]:
            eff["min_free_gib"], used["min_free_gib"] = v, [label]
    for label, raw in sources["build_reserve_gib"]:
        if raw is None:
            continue
        v = _parse_decimal(raw, label)
        if v < FLOOR_BUILD_RESERVE_GIB:
            raise Refused(f"{label}={raw} would lower the build-reserve floor {FLOOR_BUILD_RESERVE_GIB} GiB; "
                          f"limits can only be made stricter")
        if v > MAX_BUILD_RESERVE_GIB:
            raise Refused(f"{label}={raw} is out of range (max {MAX_BUILD_RESERVE_GIB} GiB)")
        if v > eff["build_reserve_gib"]:
            eff["build_reserve_gib"], used["build_reserve_gib"] = v, [label]
    for label, raw in sources["max_active"]:
        if raw is None:
            continue
        v = _parse_integer(raw, label)
        if v > CEILING_MAX_ACTIVE:
            raise Refused(f"{label}={raw} would raise the active-worktree limit {CEILING_MAX_ACTIVE}; limits can only "
                          f"be made stricter (an operator-approved --campaign-exception \"<reason>\" is the only "
                          f"way past the limit)")
        if v < MIN_MAX_ACTIVE:
            raise Refused(f"{label}={raw} is out of range (min {MIN_MAX_ACTIVE})")
        if v < eff["max_active"]:
            eff["max_active"], used["max_active"] = v, [label]
    eff["sources"] = used
    eff["floors"] = {"min_free_gib": FLOOR_MIN_FREE_GIB, "build_reserve_gib": FLOOR_BUILD_RESERVE_GIB,
                     "max_active": CEILING_MAX_ACTIVE}
    return eff


def free_bytes(path: Path) -> int:
    """Free bytes on the volume holding `path` (tests replace this; the CLI cannot)."""
    return shutil.disk_usage(path).free


def _match(pattern: str, path: str) -> bool:
    """Minimal gitignore-style matcher for the patterns used in PROFILES (anchored, '*', '**', dir '/')."""
    pat = pattern.lstrip("/")
    if pat.endswith("/"):  # directory pattern: matches everything below it
        pat = pat + "**"
    if "**" in pat:
        rx = re.escape(pat).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
        return re.fullmatch(rx, path) is not None
    if pat.endswith("*") and "/" in pat:  # e.g. output/*  -> any path under output/
        return path.startswith(pat[:-1]) and len(path) > len(pat) - 1
    if pat == "*":
        return True
    return fnmatch.fnmatchcase(path, pat) or path.startswith(pat + "/")


def selected(patterns: list[str], path: str) -> bool:
    """Last matching pattern wins, as in git's non-cone sparse checkout."""
    keep = False
    for raw in patterns:
        neg = raw.startswith("!")
        if _match(raw[1:] if neg else raw, path):
            keep = not neg
    return keep


def estimate(repo: Path, base: str, profile: str) -> dict:
    out = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), "ls-tree", "-r", "-l", "-z", base],
                         capture_output=True, check=True).stdout
    n = s = tn = ts = 0
    for rec in out.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        parts = meta.split()
        if parts[1] != b"blob":
            continue
        size = int(parts[3]) if parts[3] != b"-" else 0
        p = path.decode("utf-8", "replace")
        tn += 1
        ts += size
        if selected(PROFILES[profile], p):
            n += 1
            s += size
    return {"files": n, "bytes": s, "full_files": tn, "full_bytes": ts}


def _norm(p) -> str:
    return str(Path(p).resolve()).replace("\\", "/").lower().rstrip("/")


def _inside(child, parent) -> bool:
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p + "/")


def registered_worktrees(repo: Path) -> list[str]:
    """All worktree paths git knows about, the primary first."""
    out = git(repo, "worktree", "list", "--porcelain")
    return [ln[9:].strip() for ln in out.splitlines() if ln.startswith("worktree ")]


def active_worktrees(repo: Path, root: Path) -> list[str]:
    return [p for p in registered_worktrees(repo) if _inside(p, root) and _norm(p) != _norm(root)]


def admin_names(repo: Path) -> set[str]:
    common = Path(git(repo, "rev-parse", "--git-common-dir").strip())
    if not common.is_absolute():
        common = repo / common
    d = common / "worktrees"
    return {p.name for p in d.iterdir()} if d.is_dir() else set()


def _reason(value, flag: str):
    if value is not None and not value.strip():
        raise Refused(f"{flag} needs a non-empty reason")
    return value.strip() if value is not None else None


def preflight(a) -> dict:
    # --- safety limits and reasons first: pure checks, before any Git command or filesystem access ----------
    lim = resolve_limits(a.min_free_gb, a.build_reserve_gb, a.max_active)
    campaign = _reason(a.campaign_exception, "--campaign-exception")
    full_reason = _reason(a.operator_approved_full, "--operator-approved-full")
    repo = Path(a.repo)
    root = Path(a.root)
    # --- identity and ownership -------------------------------------------------------------------
    if not NAME_RE.match(a.name):
        raise Refused(f"name {a.name!r} must be <owner>-<milestone>-<slug>, lowercase, owner in claude|codex|operator")
    if a.name.split("-", 1)[0] != a.owner:
        raise Refused(f"name prefix must equal --owner ({a.owner})")
    if a.profile not in PROFILES:
        raise Refused(f"unknown profile {a.profile}")
    if a.profile == "full" and not full_reason:
        raise Refused("profile 'full' needs --operator-approved-full \"<reason naming the operator approval>\"")
    path = root / a.name
    if path.exists():
        raise Refused(f"{path} already exists")
    reg = root / "_registry" / f"{a.name}.json"
    if reg.exists():
        try:
            prev = json.loads(reg.read_text(encoding="utf-8"))
            who = f"owner {prev.get('owner')}, status {prev.get('status')}"
        except (OSError, ValueError):
            who = "unreadable record"
        raise Refused(f"name {a.name} is already in the registry ({who}); names are never reused")
    if a.name in admin_names(repo):
        raise Refused(f"git already has a worktree admin entry named {a.name}")
    worktrees = registered_worktrees(repo)
    for wt in worktrees:
        if _inside(root, wt):
            raise Refused(f"worktree root {root} is inside the registered worktree {wt}")
    # --- base and configuration --------------------------------------------------------------------
    if not SHA_RE.match(a.base):
        raise Refused("--base must be a full 40-character commit SHA (no branch names, no abbreviations)")
    if git(repo, "cat-file", "-t", a.base, check=False).strip() != "commit":
        raise Refused(f"base {a.base} is not a commit in this repository")
    if git(repo, "config", "--get", "extensions.worktreeConfig", check=False).strip() != "true":
        raise Refused("extensions.worktreeConfig is not true; per-worktree sparse config would leak into the primary")
    # --- capacity --------------------------------------------------------------------------------
    est = estimate(repo, a.base, a.profile)
    free = free_bytes(root if root.exists() else Path(root.anchor))
    need = est["bytes"] + int(lim["build_reserve_gib"] * 2**30)
    stop = int(lim["min_free_gib"] * 2**30)
    if free - need < stop:
        raise Refused(f"disk: free {free/2**30:.2f} GiB - needed {need/2**30:.2f} GiB "
                      f"(checkout + {lim['build_reserve_gib']} GiB reserve) < floor {lim['min_free_gib']} GiB")
    act = active_worktrees(repo, root)
    if len(act) >= lim["max_active"] and not campaign:
        raise Refused(f"{len(act)} active worktrees under {root} (limit {lim['max_active']}); retire one or pass "
                      f"--campaign-exception \"<operator-approved reason>\"")
    return {"path": str(path), "estimate": est, "free_bytes": free, "needed_bytes": need,
            "active_worktrees": len(act), "limits": lim, "campaign_exception": campaign,
            "operator_approved_full": full_reason, "patterns": PROFILES[a.profile]}


def write_patterns(gitdir: Path, patterns: list[str]) -> None:
    (gitdir / "info").mkdir(parents=True, exist_ok=True)
    (gitdir / "info" / "sparse-checkout").write_text("\n".join(patterns) + "\n", encoding="utf-8", newline="\n")


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def _write_record(reg_file: Path, rec: dict) -> None:
    reg_file.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8", newline="\n")


def execute(a, plan: dict) -> dict:
    repo = Path(a.repo)
    path = Path(plan["path"])
    reg_dir = Path(a.root) / "_registry"
    reg_dir.mkdir(parents=True, exist_ok=True)
    reg_file = reg_dir / f"{a.name}.json"
    base_rec = {
        "name": a.name, "owner": a.owner, "purpose": a.purpose, "path": str(path), "base": a.base,
        "profile": a.profile, "patterns": plan["patterns"], "limits": plan["limits"],
        "campaign_exception": plan["campaign_exception"], "operator_approved_full": plan["operator_approved_full"],
        "free_bytes_before": plan["free_bytes"], "estimated_bytes": plan["estimate"]["bytes"],
        "claimed_utc": _now(),
    }
    # Claim the name first, exclusively: a concurrent agent with the same name fails here, before git runs.
    with open(reg_file, "x", encoding="utf-8", newline="\n") as fh:
        json.dump({**base_rec, "status": "creating"}, fh, indent=2)
        fh.write("\n")
    stage = "worktree add"
    try:
        git(repo, "worktree", "add", "--no-checkout", "--detach", str(path), a.base)
        stage = "per-worktree config"
        for k, v in (("core.autocrlf", "false"), ("core.eol", "lf"), ("core.sparseCheckout", "true"),
                     ("core.sparseCheckoutCone", "false")):
            git(path, "config", "--worktree", k, v)
        stage = "sparse patterns"
        gitdir = Path(git(path, "rev-parse", "--git-dir").strip())
        if not gitdir.is_absolute():
            gitdir = path / gitdir
        write_patterns(gitdir, plan["patterns"])
        stage = "checkout"
        git(path, "read-tree", "-mu", "HEAD")  # populate index + files, honoring the sparse patterns
        stage = "verification"
        head = git(path, "rev-parse", "HEAD").strip()
        status = git(path, "status", "--porcelain=v1", "--untracked-files=all")
        listed = [p for p in git(path, "ls-files", "-t").splitlines() if p.startswith("H ")]
    except BaseException as e:  # record every post-claim failure, then re-raise; never delete anything
        try:
            admin = a.name in admin_names(repo)
        except Exception as e2:  # noqa: BLE001
            admin = f"unknown ({e2})"
        _write_record(reg_file, {**base_rec, "status": "failed", "failed_stage": stage, "failed_utc": _now(),
                                 "error_type": type(e).__name__, "error": str(e),
                                 "path_exists": path.exists(), "admin_entry_exists": admin,
                                 "note": "nothing was deleted; inspect and retire through the operator procedure"})
        if isinstance(e, GitError):
            raise
        if isinstance(e, Exception):
            raise ExecuteFailed(f"{stage}: {type(e).__name__}: {e}") from e
        raise
    problems = []
    if head != a.base:
        problems.append(f"HEAD {head} != base {a.base}")
    if status.strip():
        problems.append("worktree not clean after checkout:\n" + status)
    if len(listed) != plan["estimate"]["files"]:
        problems.append(f"checked-out files {len(listed)} != estimate {plan['estimate']['files']}")
    rec = {**base_rec, "created_utc": _now(), "checked_out_files": len(listed),
           "status": "active" if not problems else "verify_failed",
           "verification": "ok" if not problems else problems}
    _write_record(reg_file, rec)
    if problems:
        raise VerifyFailed("; ".join(problems))
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=os.environ.get("XPRIME_PRIMARY_REPO", r"C:\godot\godot_xPRIMEray"))
    ap.add_argument("--root", default=os.environ.get("XPRIME_WORKTREE_ROOT", r"C:\godot\_xPRIMEray_worktrees"))
    ap.add_argument("--name", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--owner", required=True, choices=["claude", "codex", "operator"])
    ap.add_argument("--purpose", required=True)
    ap.add_argument("--profile", default="runtime", choices=sorted(PROFILES))
    # Limits are read as text and validated by resolve_limits(); they can only be made stricter.
    ap.add_argument("--min-free-gb", metavar="GIB", default=None,
                    help=f"GiB that must remain free after checkout and build reserve (>= {FLOOR_MIN_FREE_GIB})")
    ap.add_argument("--build-reserve-gb", metavar="GIB", default=None,
                    help=f"space reserved for .godot import + .NET build + one run's output (>= {FLOOR_BUILD_RESERVE_GIB})")
    ap.add_argument("--max-active", metavar="N", default=None,
                    help=f"active-worktree limit ({MIN_MAX_ACTIVE}..{CEILING_MAX_ACTIVE})")
    ap.add_argument("--campaign-exception", metavar="REASON", default=None,
                    help="operator-approved reason to exceed the active-worktree limit; recorded in the registry")
    ap.add_argument("--operator-approved-full", metavar="REASON", default=None,
                    help="operator approval for the 'full' profile; recorded in the registry")
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        plan = preflight(a)
    except Refused as e:
        print(f"REFUSED: {e}")
        return 2
    except (GitError, subprocess.CalledProcessError) as e:
        print(f"GIT ERROR: {e}")
        return 3
    est = plan["estimate"]
    lim = plan["limits"]
    summary = (f"{'EXECUTE' if a.execute else 'DRY RUN'} name={a.name} profile={a.profile} base={a.base[:12]} "
               f"files={est['files']}/{est['full_files']} bytes={est['bytes']/2**20:.1f}/{est['full_bytes']/2**20:.1f} MiB "
               f"free={plan['free_bytes']/2**30:.2f} GiB floor={lim['min_free_gib']} reserve={lim['build_reserve_gib']} "
               f"active={plan['active_worktrees']}/{lim['max_active']}"
               + (" campaign-exception" if plan["campaign_exception"] else ""))
    if not a.execute:
        print(json.dumps(plan, indent=2) if a.json else summary)
        return 0
    try:
        rec = execute(a, plan)
    except FileExistsError:
        print(f"REFUSED: registry record for {a.name} appeared concurrently; names are never reused")
        return 2
    except GitError as e:
        print(f"GIT ERROR (recorded as failed): {e}")
        return 3
    except VerifyFailed as e:
        print(f"VERIFY FAILED: {e}")
        return 4
    except ExecuteFailed as e:
        print(f"FAILED (recorded): {e}")
        return 5
    print(summary + " -> created, verified")
    if a.json:
        print(json.dumps(rec, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
