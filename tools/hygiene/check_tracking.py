#!/usr/bin/env python3
"""Report tracked files that break the tracking rules in AGENTS.md ("Tracking rules"). REPO-HYGIENE-P1.

Read-only. Inspects a commit's tree (default HEAD) or the staged index (--staged). Exit 1 if violations exist.
Each violation names, in brackets, the migration slice that handles already-tracked files of its class.

    python -I tools/hygiene/check_tracking.py                  # whole tree at HEAD (report mode)
    python -I tools/hygiene/check_tracking.py --staged         # pre-commit: only files being added/changed
    python -I tools/hygiene/check_tracking.py --max-output-bytes 1048576

Rules:
  never_tracked   .venv*/, src/**/bin|obj/, *.pyc, site/, logs/, .godot/
  output_size     a file under output/ larger than --max-output-bytes, unless listed in output/TRACKED_EXCEPTIONS.txt
  uid_ignored     a *.uid path matched by the repository's .gitignore files (UID sidecars must never be
                  ignored). The .gitignore files are read from the inspected source itself: the tree of --rev,
                  or the index with --staged. Personal excludes (.git/info/exclude, core.excludesFile) are not
                  repository rules and are not consulted.

Deliberately not rules (open operator decisions): root thread-sample-*.csv measurements (D04) and UID
adoption (D03). This tool neither flags nor ignores them.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

NEVER = [  # (pattern, why, slice that migrates files of this class that are already tracked)
    (re.compile(r"^\.venv[^/]*/"), "python venv; recreate from requirements-research.txt", "P1-M2"),
    (re.compile(r"^src/.+/(bin|obj)/"), ".NET build output", "P1-M1"),
    (re.compile(r"\.pyc(\.\d+)?$"), "python bytecode", "P1-M1"),
    (re.compile(r"^site/"), "mkdocs build output (CI builds it)", "P1-M3"),
    (re.compile(r"^logs/"), "log (archive it in an evidence record)", "P2"),
    (re.compile(r"^\.godot/"), "godot cache", "-"),
]


def git(repo, *args, binary=False):
    p = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], capture_output=True, check=True)
    return p.stdout if binary else p.stdout.decode("utf-8", "replace")


def tree_entries(repo, rev):
    out = git(repo, "ls-tree", "-r", "-l", "-z", rev, binary=True)
    for rec in out.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        parts = meta.split()
        if parts[1] == b"blob":
            yield path.decode("utf-8", "replace"), int(parts[3]) if parts[3] != b"-" else 0


def staged_entries(repo):
    names = git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", binary=True).split(b"\0")
    for n in names:
        if not n:
            continue
        p = n.decode("utf-8", "replace")
        size = int(git(repo, "cat-file", "-s", f":{p}").strip())
        yield p, size


def exceptions(repo, rev, staged):
    spec = ":output/TRACKED_EXCEPTIONS.txt" if staged else f"{rev}:output/TRACKED_EXCEPTIONS.txt"
    try:
        txt = git(repo, "show", spec)
    except subprocess.CalledProcessError:
        return set()
    return {ln.strip() for ln in txt.splitlines() if ln.strip() and not ln.startswith("#")}


def check(repo, rev="HEAD", staged=False, max_output=1 << 20):
    entries = list(staged_entries(repo) if staged else tree_entries(repo, rev))
    exc = exceptions(repo, rev, staged)
    v = []
    for p, s in entries:
        for rx, why, sl in NEVER:
            if rx.search(p):
                v.append(("never_tracked", p, s, f"{why} [{sl}]"))
                break
        else:
            if p.startswith("output/") and s > max_output and p not in exc:
                v.append(("output_size", p, s, f"> {max_output} bytes; evidence record or exception list [P2]"))
    uids = [p for p, _ in entries if p.endswith(".uid")]
    if uids:
        for p in ignored_by_source(repo, rev, staged, uids):
            v.append(("uid_ignored", p, 0, "UID sidecar matched by .gitignore"))
    return entries, v


def gitignore_blobs(repo, rev, staged):
    """{path: blob} of every .gitignore in the inspected source (the tree of rev, or the index)."""
    if staged:
        out = git(repo, "ls-files", "-s", "-z", binary=True)
        recs = [r.split(b"\t", 1) for r in out.split(b"\0") if r]
        pairs = [(p.decode("utf-8", "replace"), m.split()[1].decode()) for m, p in recs]
    else:
        out = git(repo, "ls-tree", "-r", "-z", rev, binary=True)
        recs = [r.split(b"\t", 1) for r in out.split(b"\0") if r]
        pairs = [(p.decode("utf-8", "replace"), m.split()[2].decode()) for m, p in recs if m.split()[1] == b"blob"]
    return {p: b for p, b in pairs if p == ".gitignore" or p.endswith("/.gitignore")}


def ignored_by_source(repo, rev, staged, paths):
    """Paths matched by the inspected source's own .gitignore files, evaluated in a scratch repository."""
    blobs = gitignore_blobs(repo, rev, staged)
    if not blobs:
        return []
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        subprocess.run(["git", "init", "-q", str(t / "r")], check=True, capture_output=True)
        for p, b in blobs.items():
            f = t / "r" / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(git(repo, "cat-file", "blob", b, binary=True))
        none = t / "no-excludes"
        none.write_bytes(b"")
        r = subprocess.run(["git", "-c", f"core.excludesFile={none.as_posix()}", "-C", str(t / "r"), "check-ignore",
                            "--no-index", "-z", "--stdin"], input=("\0".join(paths) + "\0").encode("utf-8"),
                           capture_output=True)
        if r.returncode not in (0, 1):
            raise subprocess.CalledProcessError(r.returncode, "git check-ignore", r.stdout, r.stderr)
        return [x for x in r.stdout.decode("utf-8").split("\0") if x]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--max-output-bytes", type=int, default=1 << 20)
    ap.add_argument("--limit", type=int, default=20, help="violations to print per rule")
    a = ap.parse_args(argv)
    entries, v = check(Path(a.repo), a.rev, a.staged, a.max_output_bytes)
    by = {}
    for rule, p, s, why in v:
        by.setdefault(rule, []).append((p, s, why))
    print(f"checked {len(entries)} files ({'staged' if a.staged else a.rev}); violations {len(v)}")
    for rule, items in sorted(by.items()):
        tot = sum(s for _, s, _ in items)
        print(f"  {rule}: {len(items)} files, {tot/2**20:.1f} MiB")
        for p, s, why in sorted(items, key=lambda t: -t[1])[: a.limit]:
            print(f"    {s/2**20:8.2f} MiB  {p}  ({why})")
    return 1 if v else 0


if __name__ == "__main__":
    sys.exit(main())
