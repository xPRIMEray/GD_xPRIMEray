# AGENTS.md: rules for coding agents in xPRIMEray

Claude reads this file through `CLAUDE.md` (`@AGENTS.md`); Codex reads it directly. It is the single rule set for
every agent session. An operator brief can tighten these rules; only the operator can relax them, in writing, for
named paths or commits. If a brief and this file disagree, follow the stricter one and report the conflict.

## Where things are

| | Path | Override |
|---|---|---|
| Primary repository (operator-owned) | `C:\godot\godot_xPRIMEray` | `XPRIME_PRIMARY_REPO` |
| Worktrees | `C:\godot\_xPRIMEray_worktrees\<owner>-<milestone>-<slug>` | `XPRIME_WORKTREE_ROOT` |
| Worktree registry | `<worktree root>\_registry\<name>.json` | |
| Frozen references and harness | `C:\godot\_xPRIMEray_worktrees\_r0_harness\` | |
| Current evidence records | `C:\godot\xPRIMEray_archive\<YYYY-MM-DD>_<milestone>_<purpose>_<YYYYMMDD_HHMMSS>\` | `XPRIME_EVIDENCE_ROOT` |
| Historical evidence archive | `W:\xPRIMEray_archive\` | |
| Retained deltas of retired worktrees | `W:\xPRIMEray_retention\` | |
| Public site source (MkDocs, built by CI for GitHub Pages) | `Docs/`, `mkdocs.yml`, `.github/workflows/docs.yml` | |
| Curated research library | `misterylabs_artifacts/` | |

## The primary repository

- **Read-only for agents.** Run every git command there with `--no-optional-locks`.
- **No edits, builds or Godot runs** in the primary.
- **No reset, stash, clean, checkout of other commits, worktree remove or prune, or force-push**, anywhere.
- **Never delete or move** `backup/windows-old-main`, another agent's refs, or evidence.

## Worktree lifecycle

1. **Create lean.** `python -I tools/worktree/lean_worktree.py --name <owner>-<milestone>-<slug> --base <40-hex SHA>
   --owner <claude|codex|operator> --purpose "<text>" [--profile runtime|docs|library]`.
   - The default is a dry run. Read it, then add `--execute`.
   - The helper refuses reused names, roots inside another worktree, abbreviated bases, low disk and a seventh
     active worktree. Exceeding the limit needs `--campaign-exception "<reason>"` and an operator approval named
     in the brief; the reason is recorded.
   - Its safety limits are fixed: at least 10 GiB left free, at least 1.5 GiB build reserve, at most 6 active
     worktrees. Options and `XPRIME_*` environment values can only make them stricter; any value that would
     loosen them, or is negative, non-finite or malformed, is refused before anything is written.
   - A `full` checkout (about 1.4 GiB) needs operator approval: `--operator-approved-full "<reason>"`, which is
     recorded.
   - A failure after the helper claims the name is recorded in the registry (`failed`, with the stage). Nothing
     is deleted; the operator retires it.
2. **Owner-only writes.** Never edit, build in, run in, convert or clean another owner's worktree. The owner is the
   name prefix and the registry record.
3. **Git settings.** Use `-c core.autocrlf=false -c core.eol=lf`. Worktrees made by the helper set this in their own
   config. Verify exported or committed bytes, not the status line.
4. **Same profile for comparisons.** A lean checkout omits `.venv*/` and `.appdata/`, which have no `.gdignore` and
   are scanned by Godot in a full checkout. Identity comparisons (K2/K3) must use the same checkout profile on both
   sides.
5. **Retire** (the operator or an operator-authorized storage brief runs `git worktree remove`, never with
   `--force`) only after:
   - its evidence is in a verified record;
   - its tracked, untracked and ignored deltas are retained with checksums;
   - its registry entry says `retired` (registry names are never reused).

## Disk preflight (drive holding the worktree root)

| Free space | Rule |
|---|---|
| < 10 GiB after the new checkout and its build reserve | no new worktrees (the helper refuses) |
| < 10 GB | no new Godot runs or captures |
| < 5 GiB | stop writing; report to the operator |

## Evidence preservation

- **Run output** goes to `output/<milestone>_<exp>_<YYYYMMDD_HHMMSS>/` in your worktree, or to an `--output` you pass.
  Never write into the project root or any directory without a `.gdignore`; Godot imports it.
- **Every evidence record** contains:
  - `README.md` (it names its reader);
  - the commands run;
  - an identity or candidate manifest: base commit, blob SHAs, DLL SHA-256, Godot version, host, source-state
    fingerprint;
  - the evidence itself;
  - `SHA256SUMS.txt`, verified with `sha256sum -c`.
- **Records are immutable.** Fix one by writing a new record that names the old one.
- **Failed and aborted runs stay**, labelled.
- **Moving a record:** verify its checksums at the destination before the source is touched. Removing the source
  needs operator approval.
- **Report unexpected changes.** If evidence you didn't touch changes or disappears, report it. Do not repair or
  re-create it.
- **Frozen references** under `_r0_harness` are never regenerated, overwritten or rebuilt without operator approval.
- **Never rewrite Git history** (no `filter-repo`, BFG, amend of shared commits, or rebase of shared branches).
  Commit SHAs are cited by evidence.

## Scientific qualification

- **State the scope of every claim:** the gate (K1/K2/K3 as defined in the brief), the frozen reference it compares
  against, the exact command, the base commit and the result. "Not run" is a result; never imply a gate passed.
- **Tooling must be passive.** Instrumentation that runs inside Godot must be shown not to change what it measures
  (`tools/hud_registry/passivity.py`).
- **DLL identity claims** need a deterministic build (`PathMap`, no SourceLink) and the DLL SHA-256 in the record.
- **Identity epochs shift with allocation.** Any earlier allocation, an import-cache rebuild or a different checkout
  profile can move later instance IDs. Do not claim identity neutrality for a change without a targeted run.
- **Active identity campaigns have priority.** No cache, UID, worktree or shared-state action touches a campaign's
  paths until its owner declares it complete or unaffected.

## Tracking rules

- **Never newly tracked** (`tools/hygiene/check_tracking.py --staged` reports them): `.godot/`, venvs, `src/**/bin`,
  `src/**/obj`, `*.pyc`, `site/` (CI builds it), `logs/`.
- **Already-tracked files of those classes** leave Git only through a reviewed migration slice with an exact path
  list, no source changes and a rollback ref. Ignore rules never untrack anything.
- **UID sidecars (`*.uid`):** never ignored, never deleted, never regenerated. Agents do not commit new
  Godot-generated `.uid` files; the project-wide UID policy is an open operator decision.
- **Root `thread-sample-*.csv` files** are raw measurements. Preserve them byte-for-byte; their status is an open
  operator decision. New samples go under a `.gdignore` directory.
- **Do not add new `output/` files over 1 MiB.** Bulk run data belongs in an evidence record.
- **Site assets** go into `Docs/` (≤ 2 MB PNG, ≤ 500 KB CSV) through `scripts/export_to_misterylabs.sh`.
- **No blanket ignores** of `*.json`, `*.csv`, `*.png`, `*.uid`, `output/` or `Docs/`.

The open decisions referred to above are listed in
`W:\xPRIMEray_archive\2026-11-30_workspace_preservation_policy_r0_20261130_221239\OPERATOR_DECISION_REGISTER.md`.

## Promotion

| Action | Who may do it |
|---|---|
| Commit in your own worktree, on your own branch | when the brief allows; end the message with your attribution line |
| Promote to `main`, merge or push | the operator, or an agent holding explicit written approval for that specific action |

Every promotion needs:
1. independent review by the other agent;
2. an exact file list with blob SHAs;
3. re-qualification on the promoted tree;
4. the K1/K2/K3 gates the brief names.

## Python and tools

- Research scripts use `$ROOT/.venv/bin/python3` or a `*_PYTHON` variable. Create a local venv from
  `requirements-research.txt`; never commit it.
- On Windows, run helper Python with `python -I`.
- Offline tests: `python -I tools/worktree/test_lean_worktree.py`, `python -I tools/hygiene/test_check_tracking.py`.
