#!/usr/bin/env python3
"""Create a lean (sparse) xPRIMEray worktree, or preview one.

Rules: AGENTS.md ("Worktrees", "Disk preflight"). Default is a dry run: it reads Git metadata and disk
space and prints what it would do. Nothing is created unless --execute is given.

    python -I tools/worktree/lean_worktree.py --name claude-reach-r2-capture \
        --base a98f5874fbb54c08cb0f53c13281e8378db1b2d5 --profile runtime \
        --owner claude --purpose "REACH-R2 capture harness"          # dry run
    ... --execute                                                     # create it

What --execute does, in order:
  1. Preflight (refuses with exit 2):
     - name is <owner>-<milestone>-<slug> and its prefix equals --owner;
     - the name was never used before (no registry record, no admin entry, no directory);
     - the worktree root is outside the primary and outside every registered worktree;
     - base is a full 40-hex commit SHA that exists;
     - extensions.worktreeConfig=true (so sparse config stays per worktree);
     - free space after checkout + build reserve stays >= --min-free-gb;
     - active worktrees under the root < --max-active, unless --campaign-exception "<reason>";
     - profile 'full' only with --operator-approved-full.
  2. git worktree add --no-checkout --detach <path> <base>   (no files written yet)
  3. Per-worktree config: core.autocrlf=false, core.eol=lf, core.sparseCheckout=true, cone=false.
  4. Writes the profile's patterns to <gitdir>/info/sparse-checkout and checks out.
  5. Verifies: clean status, checked-out file count equals the estimate, HEAD equals the base.
  6. Writes <root>/_registry/<name>.json (outside the repository; created exclusively, never overwritten).

Exit codes: 0 ok, 2 refused by preflight, 3 git failure, 4 post-checkout verification failed.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import json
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
DEFAULT_MIN_FREE_GIB = 10.0  # operational floor recorded by STORAGE-R1D (10 GB); see AGENTS.md "Disk preflight"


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


def preflight(a) -> dict:
    repo = Path(a.repo)
    root = Path(a.root)
    # --- identity and ownership -------------------------------------------------------------------
    if not NAME_RE.match(a.name):
        raise Refused(f"name {a.name!r} must be <owner>-<milestone>-<slug>, lowercase, owner in claude|codex|operator")
    if a.name.split("-", 1)[0] != a.owner:
        raise Refused(f"name prefix must equal --owner ({a.owner})")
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
    if a.profile not in PROFILES:
        raise Refused(f"unknown profile {a.profile}")
    if a.profile == "full" and not a.operator_approved_full:
        raise Refused("profile 'full' needs --operator-approved-full")
    if git(repo, "config", "--get", "extensions.worktreeConfig", check=False).strip() != "true":
        raise Refused("extensions.worktreeConfig is not true; per-worktree sparse config would leak into the primary")
    # --- capacity --------------------------------------------------------------------------------
    est = estimate(repo, a.base, a.profile)
    free = shutil.disk_usage(root if root.exists() else root.anchor).free
    need = est["bytes"] + int(a.build_reserve_gb * 2**30)
    stop = int(a.min_free_gb * 2**30)
    if free - need < stop:
        raise Refused(f"disk: free {free/2**30:.2f} GiB - needed {need/2**30:.2f} GiB < floor {a.min_free_gb} GiB")
    act = active_worktrees(repo, root)
    if len(act) >= a.max_active and not a.campaign_exception:
        raise Refused(f"{len(act)} active worktrees under {root} (limit {a.max_active}); retire one or pass "
                      f"--campaign-exception \"<operator-approved reason>\"")
    if a.campaign_exception is not None and not a.campaign_exception.strip():
        raise Refused("--campaign-exception needs a non-empty reason")
    return {"path": str(path), "estimate": est, "free_bytes": free, "needed_bytes": need,
            "active_worktrees": len(act), "patterns": PROFILES[a.profile]}


def execute(a, plan: dict) -> dict:
    repo = Path(a.repo)
    path = Path(plan["path"])
    reg_dir = Path(a.root) / "_registry"
    reg_dir.mkdir(parents=True, exist_ok=True)
    reg_file = reg_dir / f"{a.name}.json"
    # Claim the name first, exclusively: a concurrent agent with the same name fails here, before git runs.
    with open(reg_file, "x", encoding="utf-8", newline="\n") as fh:
        json.dump({"name": a.name, "owner": a.owner, "status": "creating"}, fh)
    try:
        git(repo, "worktree", "add", "--no-checkout", "--detach", str(path), a.base)
    except GitError as e:
        reg_file.write_text(json.dumps({"name": a.name, "owner": a.owner, "status": "failed", "error": str(e)},
                                       indent=2) + "\n", encoding="utf-8", newline="\n")
        raise
    for k, v in (("core.autocrlf", "false"), ("core.eol", "lf"), ("core.sparseCheckout", "true"),
                 ("core.sparseCheckoutCone", "false")):
        git(path, "config", "--worktree", k, v)
    gitdir = Path(git(path, "rev-parse", "--git-dir").strip())
    if not gitdir.is_absolute():
        gitdir = path / gitdir
    (gitdir / "info").mkdir(parents=True, exist_ok=True)
    (gitdir / "info" / "sparse-checkout").write_text("\n".join(plan["patterns"]) + "\n", encoding="utf-8", newline="\n")
    git(path, "read-tree", "-mu", "HEAD")  # populate index + files, honoring the sparse patterns
    # verification
    head = git(path, "rev-parse", "HEAD").strip()
    status = git(path, "status", "--porcelain=v1", "--untracked-files=all")
    listed = [p for p in git(path, "ls-files", "-t").splitlines() if p.startswith("H ")]
    problems = []
    if head != a.base:
        problems.append(f"HEAD {head} != base {a.base}")
    if status.strip():
        problems.append("worktree not clean after checkout:\n" + status)
    if len(listed) != plan["estimate"]["files"]:
        problems.append(f"checked-out files {len(listed)} != estimate {plan['estimate']['files']}")
    rec = {
        "name": a.name, "owner": a.owner, "purpose": a.purpose, "path": str(path), "base": a.base,
        "profile": a.profile, "patterns": plan["patterns"],
        "created_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "campaign_exception": a.campaign_exception,
        "checked_out_files": len(listed), "estimated_bytes": plan["estimate"]["bytes"],
        "free_bytes_before": plan["free_bytes"], "status": "active",
        "verification": "ok" if not problems else problems,
    }
    reg_file.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8", newline="\n")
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
    ap.add_argument("--min-free-gb", type=float,
                    default=float(os.environ.get("XPRIME_MIN_FREE_GB", DEFAULT_MIN_FREE_GIB)),
                    help="GiB that must remain free after checkout and build reserve (default %(default)s)")
    ap.add_argument("--build-reserve-gb", type=float, default=1.5,
                    help="space reserved for .godot import + .NET build + one run's output")
    ap.add_argument("--max-active", type=int, default=int(os.environ.get("XPRIME_MAX_ACTIVE_WORKTREES", 6)))
    ap.add_argument("--campaign-exception", metavar="REASON", default=None,
                    help="operator-approved reason to exceed --max-active; recorded in the registry")
    ap.add_argument("--operator-approved-full", action="store_true")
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
    summary = (f"{'EXECUTE' if a.execute else 'DRY RUN'} name={a.name} profile={a.profile} base={a.base[:12]} "
               f"files={est['files']}/{est['full_files']} bytes={est['bytes']/2**20:.1f}/{est['full_bytes']/2**20:.1f} MiB "
               f"free={plan['free_bytes']/2**30:.2f} GiB active={plan['active_worktrees']}/{a.max_active}")
    if not a.execute:
        print(json.dumps(plan, indent=2) if a.json else summary)
        return 0
    try:
        rec = execute(a, plan)
    except FileExistsError:
        print(f"REFUSED: registry record for {a.name} appeared concurrently; names are never reused")
        return 2
    except GitError as e:
        print(f"GIT ERROR: {e}")
        return 3
    except VerifyFailed as e:
        print(f"VERIFY FAILED: {e}")
        return 4
    print(summary + " -> created, verified")
    if a.json:
        print(json.dumps(rec, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
