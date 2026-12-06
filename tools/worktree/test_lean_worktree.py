#!/usr/bin/env python3
"""Offline tests for lean_worktree.py (REPO-HYGIENE-P1, corrected in P1A).

Every test builds a tiny throwaway repository in a temporary directory. Nothing touches the
xPRIMEray primary repository or its worktrees. Run:  python -I test_lean_worktree.py

Free space is simulated by replacing lean_worktree.free_bytes (a module seam, not a CLI or environment input),
so the tests never need to lower a safety limit.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lean_worktree as lw  # noqa: E402

GIB = 2**30
PLENTY = 10_000 * GIB

FILES = {
    ".gitattributes": "* text=auto\n",
    "project.godot": "config_version=5\n",
    "GrinFilmCamera.cs": "class A {}\r\n// crlf-in-source must come out LF\n",
    "GrinFilmCamera.cs.uid": "uid://abc\n",
    "scripts/test_x.gd": "extends SceneTree\n",
    "scripts/.gdignore": "",
    "src/Lib/Lib.cs": "class L {}\n",
    "src/Lib/obj/Debug/x.json": "{}\n",
    "src/Lib/bin/Debug/x.deps.json": "{}\n",
    "Fixtures/f.tscn": "[gd_scene]\n",
    "output/.gdignore": "",
    "output/README.md": "# output\n",
    "output/run_a/README.md": "# a\n",
    "output/run_a/data.json": "{}\n",
    "logs/big.log": "x\n",
    "logs/.gdignore": "",
    ".venv/lib/a.py": "x=1\n",
    ".venv_image_compare/lib/a.py": "x=1\n",
    "site/index.html": "<html></html>\n",
    "Docs/index.md": "# docs\n",
    "Docs/.gdignore": "",
    "misterylabs_artifacts/manifest.json": "{}\n",
    "misterylabs/README.md": "# m\n",
    "reports/r.md": "# r\n",
}
RUNTIME_EXPECT = {
    ".gitattributes", "project.godot", "GrinFilmCamera.cs", "GrinFilmCamera.cs.uid", "scripts/test_x.gd",
    "scripts/.gdignore", "src/Lib/Lib.cs", "Fixtures/f.tscn", "output/.gdignore", "output/README.md",
}
ENV_KEYS = (lw.ENV_MIN_FREE, lw.ENV_RESERVE, lw.ENV_MAX_ACTIVE)


def sh(cwd, *args):
    return subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", *args], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout


class Base(unittest.TestCase):
    free = PLENTY

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.repo = t / "primary"
        self.root = t / "worktrees"
        self.repo.mkdir()
        self.root.mkdir()
        sh(self.repo, "init", "-q", "-b", "main")
        sh(self.repo, "config", "user.email", "test@example.invalid")
        sh(self.repo, "config", "user.name", "test")
        sh(self.repo, "config", "extensions.worktreeConfig", "true")
        for rel, body in FILES.items():
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(body.encode())
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-q", "-m", "fixture")
        self.base = sh(self.repo, "rev-parse", "HEAD").strip()
        # simulated disk; and an environment without any XPRIME_* limit from the developer's shell
        self._free = mock.patch.object(lw, "free_bytes", lambda _p: self.free)
        self._free.start()
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        for k in ENV_KEYS:
            os.environ.pop(k, None)

    def tearDown(self):
        self._env.stop()
        self._free.stop()
        self.tmp.cleanup()

    def run_main(self, *extra, name="claude-test-r0-lean", owner="claude", profile="runtime", base=None):
        argv = ["--repo", str(self.repo), "--root", str(self.root), "--name", name, "--owner", owner,
                "--purpose", "unit test", "--profile", profile, "--base", base or self.base, *extra]
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lw.main(argv)
        return rc, buf.getvalue()

    def snapshot(self):
        """Everything a refused run must leave untouched."""
        common = self.repo / ".git"
        return {
            "root_tree": sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")),
            "worktree_list": sh(self.repo, "worktree", "list", "--porcelain"),
            "admin_entries": sorted(p.name for p in (common / "worktrees").iterdir())
            if (common / "worktrees").is_dir() else [],
            "refs": sh(self.repo, "for-each-ref", "--format=%(objectname) %(refname)"),
            "primary_status": sh(self.repo, "status", "--porcelain=v1", "--untracked-files=all"),
            "config": (common / "config").read_bytes(),
        }


class TestMatcher(unittest.TestCase):
    def test_profile_selection_matches_expectation(self):
        got = {p for p in FILES if lw.selected(lw.PROFILES["runtime"], p)}
        self.assertEqual(got, RUNTIME_EXPECT)

    def test_docs_profile_adds_docs_and_library_only(self):
        got = {p for p in FILES if lw.selected(lw.PROFILES["docs"], p)}
        self.assertEqual(got - RUNTIME_EXPECT, {"Docs/index.md", "Docs/.gdignore", "misterylabs_artifacts/manifest.json"})

    def test_uid_sidecars_never_excluded(self):
        for prof in lw.PROFILES:
            self.assertTrue(lw.selected(lw.PROFILES[prof], "GrinFilmCamera.cs.uid"), prof)
            self.assertTrue(lw.selected(lw.PROFILES[prof], "Tests/A/B.cs.uid"), prof)


class TestPreflight(Base):
    def test_dry_run_writes_nothing(self):
        before = self.snapshot()
        rc, out = self.run_main()
        self.assertEqual(rc, 0, out)
        self.assertIn("DRY RUN", out)
        self.assertEqual(self.snapshot(), before)

    def test_rejects_abbreviated_or_branch_base(self):
        self.assertEqual(self.run_main(base=self.base[:8])[0], 2)
        self.assertEqual(self.run_main(base="main")[0], 2)

    def test_rejects_unknown_commit(self):
        rc, out = self.run_main(base="0" * 40)
        self.assertEqual(rc, 2)
        self.assertIn("not a commit", out)

    def test_rejects_bad_name_and_owner_mismatch(self):
        self.assertEqual(self.run_main(name="My_Worktree")[0], 2)
        self.assertEqual(self.run_main(name="codex-x-y", owner="claude")[0], 2)

    def test_full_profile_needs_recorded_operator_reason(self):
        self.assertEqual(self.run_main(profile="full")[0], 2)
        self.assertEqual(self.run_main("--operator-approved-full", "  ", profile="full")[0], 2)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):  # the bare P1 flag form is gone
            self.run_main("--operator-approved-full", profile="full")
        rc, out = self.run_main("--operator-approved-full", "operator brief X approves", "--execute", profile="full")
        self.assertEqual(rc, 0, out)
        rec = json.loads((self.root / "_registry" / "claude-test-r0-lean.json").read_text())
        self.assertEqual(rec["operator_approved_full"], "operator brief X approves")

    def test_disk_stop_threshold_raised_by_operator(self):
        self.free = 100 * GIB
        self.assertEqual(self.run_main("--min-free-gb", "50")[0], 0)
        rc, out = self.run_main("--min-free-gb", "4000")
        self.assertEqual(rc, 2)
        self.assertIn("disk:", out)

    def test_requires_worktree_config_extension(self):
        sh(self.repo, "config", "--unset", "extensions.worktreeConfig")
        rc, out = self.run_main()
        self.assertEqual(rc, 2)
        self.assertIn("worktreeConfig", out)

    def test_active_limit_and_campaign_exception(self):
        self.assertEqual(self.run_main("--execute", name="claude-a-one")[0], 0)
        rc, out = self.run_main("--max-active", "1", name="claude-a-two")
        self.assertEqual(rc, 2)
        self.assertIn("active worktrees", out)
        self.assertEqual(self.run_main("--max-active", "1", "--campaign-exception", "   ", name="claude-a-two")[0], 2)
        self.assertEqual(self.run_main("--max-active", "1", "--campaign-exception", "unit campaign",
                                       "--execute", name="claude-a-two")[0], 0)
        rec = json.loads((self.root / "_registry" / "claude-a-two.json").read_text())
        self.assertEqual(rec["campaign_exception"], "unit campaign")
        self.assertEqual(rec["limits"]["max_active"], 1)

    def test_existing_path_refused(self):
        (self.root / "claude-test-r0-lean").mkdir()
        self.assertEqual(self.run_main()[0], 2)

    def test_floors_are_the_documented_values(self):
        self.assertEqual(lw.FLOOR_MIN_FREE_GIB, 10.0)
        self.assertEqual(lw.DEFAULT_MIN_FREE_GIB, 10.0)
        self.assertEqual(lw.FLOOR_BUILD_RESERVE_GIB, 1.5)
        self.assertEqual(lw.CEILING_MAX_ACTIVE, 6)


class TestSafetyFloors(Base):
    """P1A: user-supplied limits can only tighten. Each refused case must leave no trace."""

    def assertRefusedClean(self, *extra, env=None, expect=None):
        before = self.snapshot()
        with mock.patch.dict(os.environ, env or {}):
            rc, out = self.run_main(*extra, "--execute")
        self.assertEqual(rc, 2, out)
        self.assertIn("REFUSED", out)
        if expect:
            self.assertIn(expect, out)
        self.assertEqual(self.snapshot(), before)  # no registry, no worktree, no admin entry, no ref, no config
        self.assertFalse((self.root / "_registry").exists())
        return out

    def test_codex_exact_bypass_refused_without_side_effects(self):
        self.assertRefusedClean("--min-free-gb", "-1", "--build-reserve-gb", "-100", "--max-active", "999")

    def test_codex_exact_bypass_refused_even_with_campaign_exception(self):
        self.assertRefusedClean("--min-free-gb", "-1", "--build-reserve-gb", "-100", "--max-active", "999",
                                "--campaign-exception", "operator approved campaign")

    def test_negative_min_free_alone(self):
        self.assertRefusedClean("--min-free-gb", "-1", expect="negative")

    def test_negative_build_reserve_alone(self):
        self.assertRefusedClean("--build-reserve-gb", "-100", expect="negative")

    def test_raised_max_active_alone(self):
        self.assertRefusedClean("--max-active", "999", expect="can only")

    def test_non_negative_weakening_refused(self):
        self.assertRefusedClean("--min-free-gb", "9.99", expect="lower the free-space floor")
        self.assertRefusedClean("--min-free-gb", "0", expect="lower the free-space floor")
        self.assertRefusedClean("--build-reserve-gb", "0", expect="lower the build-reserve floor")
        self.assertRefusedClean("--build-reserve-gb", "1.49", expect="lower the build-reserve floor")
        self.assertRefusedClean("--max-active", "7", expect="raise the active-worktree limit")

    def test_malformed_and_nonfinite_values_refused(self):
        for bad in ["nan", "NaN", "inf", "-inf", "+inf", "Infinity", "1e3", "1e-3", "abc", "", " 10", "10 ", "0x10",
                    "10,5", "1_000", "+-1", "10.", ".5", "١٠", "9" * 13]:
            with self.subTest(min_free=bad):
                self.assertRefusedClean(f"--min-free-gb={bad}")
            with self.subTest(reserve=bad):
                self.assertRefusedClean(f"--build-reserve-gb={bad}")
        for bad in ["6.0", "nan", "inf", "-6", "x", "", "1e1", "٣"]:
            with self.subTest(max_active=bad):
                self.assertRefusedClean(f"--max-active={bad}")

    def test_out_of_range_tightening_refused(self):
        self.assertRefusedClean("--min-free-gb", "4097", expect="out of range")
        self.assertRefusedClean("--build-reserve-gb", "1025", expect="out of range")
        self.assertRefusedClean("--max-active", "0", expect="out of range")

    def test_argparse_level_rejection_also_has_no_side_effects(self):
        before = self.snapshot()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            self.run_main("--min-free-gb", "-inf", "--execute")  # argparse reads -inf as an option
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(self.snapshot(), before)

    def test_environment_cannot_lower_limits(self):
        self.assertRefusedClean(env={lw.ENV_MIN_FREE: "-1"}, expect=lw.ENV_MIN_FREE)
        self.assertRefusedClean(env={lw.ENV_RESERVE: "-100"}, expect=lw.ENV_RESERVE)
        self.assertRefusedClean(env={lw.ENV_MAX_ACTIVE: "999"}, expect=lw.ENV_MAX_ACTIVE)
        self.assertRefusedClean(env={lw.ENV_MIN_FREE: "-1", lw.ENV_RESERVE: "-100", lw.ENV_MAX_ACTIVE: "999"})
        self.assertRefusedClean(env={lw.ENV_MIN_FREE: "nan"})
        self.assertRefusedClean(env={lw.ENV_MAX_ACTIVE: "inf"})

    def test_valid_cli_does_not_rescue_invalid_environment(self):
        self.assertRefusedClean("--min-free-gb", "20", env={lw.ENV_MIN_FREE: "-1"})
        self.assertRefusedClean("--max-active", "3", env={lw.ENV_MAX_ACTIVE: "999"})

    def test_reserve_floor_applies_when_not_given(self):
        # tiny checkout, 11.4 GiB free: 11.4 - 1.5 reserve < 10 floor -> refused although no limit was passed
        self.free = int(11.4 * GIB)
        out = self.assertRefusedClean(expect="disk:")
        self.assertIn("1.5 GiB reserve", out)
        self.free = int(11.6 * GIB)
        self.assertEqual(self.run_main()[0], 0)

    def test_disk_floor_not_lowered_by_bypass_at_the_boundary(self):
        self.free = int(11.6 * GIB)  # passes with the floors ...
        self.assertEqual(self.run_main()[0], 0)
        self.free = int(5 * GIB)     # ... and 5 GiB free is refused, whatever is passed
        self.assertRefusedClean("--min-free-gb", "-1", "--build-reserve-gb", "-100")

    def test_tightening_is_accepted_and_strictest_source_wins(self):
        r = lw.resolve_limits("20", "2", "3", env={lw.ENV_MIN_FREE: "15", lw.ENV_MAX_ACTIVE: "4"})
        self.assertEqual((r["min_free_gib"], r["build_reserve_gib"], r["max_active"]), (20.0, 2.0, 3))
        r = lw.resolve_limits("12", None, "5", env={lw.ENV_MIN_FREE: "15", lw.ENV_MAX_ACTIVE: "2"})
        self.assertEqual((r["min_free_gib"], r["max_active"]), (15.0, 2))
        self.assertEqual(r["sources"]["min_free_gib"], [f"env {lw.ENV_MIN_FREE}"])
        r = lw.resolve_limits(None, None, None, env={})
        self.assertEqual((r["min_free_gib"], r["build_reserve_gib"], r["max_active"]), (10.0, 1.5, 6))

    def test_tightened_limits_are_recorded(self):
        rc, out = self.run_main("--min-free-gb", "12.5", "--build-reserve-gb", "2", "--max-active", "4", "--execute")
        self.assertEqual(rc, 0, out)
        rec = json.loads((self.root / "_registry" / "claude-test-r0-lean.json").read_text())
        self.assertEqual(rec["limits"]["min_free_gib"], 12.5)
        self.assertEqual(rec["limits"]["build_reserve_gib"], 2.0)
        self.assertEqual(rec["limits"]["max_active"], 4)
        self.assertEqual(rec["limits"]["floors"], {"min_free_gib": 10.0, "build_reserve_gib": 1.5, "max_active": 6})

    def test_limits_are_checked_before_any_git_command(self):
        with mock.patch.object(lw, "git", side_effect=AssertionError("git called")), \
             mock.patch.object(lw.subprocess, "run", side_effect=AssertionError("subprocess called")):
            rc, out = self.run_main("--min-free-gb", "-1")
        self.assertEqual(rc, 2, out)


class TestPostClaimFailures(Base):
    """P1A (Codex A-02): every failure after the registry claim is recorded; nothing is deleted."""

    def record(self):
        return json.loads((self.root / "_registry" / "claude-test-r0-lean.json").read_text())

    def test_checkout_failure_after_worktree_add(self):
        real = lw.git

        def failing(repo, *args, check=True):
            if args and args[0] == "read-tree":
                raise lw.GitError("read-tree: injected")
            return real(repo, *args, check=check)

        with mock.patch.object(lw, "git", failing):
            rc, out = self.run_main("--execute")
        self.assertEqual(rc, 3, out)
        rec = self.record()
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["failed_stage"], "checkout")
        self.assertIn("injected", rec["error"])
        self.assertTrue(rec["path_exists"])
        self.assertIs(rec["admin_entry_exists"], True)
        self.assertTrue((self.root / "claude-test-r0-lean").exists())  # not deleted
        # and the name stays burned
        self.assertEqual(self.run_main("--execute")[0], 2)

    def test_sparse_pattern_write_failure(self):
        with mock.patch.object(lw, "write_patterns", side_effect=OSError("disk full (injected)")):
            rc, out = self.run_main("--execute")
        self.assertEqual(rc, 5, out)
        self.assertIn("FAILED (recorded)", out)
        rec = self.record()
        self.assertEqual((rec["status"], rec["failed_stage"], rec["error_type"]), ("failed", "sparse patterns", "OSError"))
        self.assertIs(rec["admin_entry_exists"], True)

    def test_config_failure(self):
        real = lw.git

        def failing(repo, *args, check=True):
            if args[:2] == ("config", "--worktree"):
                raise lw.GitError("config: injected")
            return real(repo, *args, check=check)

        with mock.patch.object(lw, "git", failing):
            self.assertEqual(self.run_main("--execute")[0], 3)
        self.assertEqual(self.record()["failed_stage"], "per-worktree config")

    def test_worktree_add_failure(self):
        real = lw.git

        def failing(repo, *args, check=True):
            if args[:2] == ("worktree", "add"):
                raise lw.GitError("worktree add: injected")
            return real(repo, *args, check=check)

        with mock.patch.object(lw, "git", failing):
            self.assertEqual(self.run_main("--execute")[0], 3)
        rec = self.record()
        self.assertEqual((rec["status"], rec["failed_stage"]), ("failed", "worktree add"))
        self.assertFalse(rec["path_exists"])
        self.assertIs(rec["admin_entry_exists"], False)

    def test_verification_failure_is_not_active(self):
        with mock.patch.object(lw, "estimate", return_value={"files": 999, "bytes": 1, "full_files": 999,
                                                              "full_bytes": 1}):
            self.assertEqual(self.run_main("--execute")[0], 4)
        rec = self.record()
        self.assertEqual(rec["status"], "verify_failed")
        self.assertIsInstance(rec["verification"], list)


class TestOwnership(Base):
    def test_registry_name_never_reused_even_after_directory_is_gone(self):
        reg = self.root / "_registry"
        reg.mkdir()
        (reg / "claude-test-r0-lean.json").write_text(json.dumps({"owner": "claude", "status": "retired"}))
        rc, out = self.run_main()
        self.assertEqual(rc, 2)
        self.assertIn("never reused", out)

    def test_other_owners_registry_record_blocks_name(self):
        reg = self.root / "_registry"
        reg.mkdir()
        (reg / "codex-test-r0-lean.json").write_text(json.dumps({"owner": "codex", "status": "active"}))
        rc, out = self.run_main(name="codex-test-r0-lean", owner="codex")
        self.assertEqual(rc, 2)
        self.assertIn("owner codex", out)

    def test_existing_git_admin_entry_refused(self):
        other = Path(self.tmp.name) / "elsewhere" / "claude-test-r0-lean"
        sh(self.repo, "worktree", "add", "-q", "--detach", str(other), self.base)
        rc, out = self.run_main()
        self.assertEqual(rc, 2)
        self.assertIn("admin entry", out)

    def test_root_inside_primary_refused(self):
        rc, out = self.run_main("--root", str(self.repo / "nested"))
        self.assertEqual(rc, 2)
        self.assertIn("inside the registered worktree", out)

    def test_root_inside_another_worktree_refused(self):
        wt = Path(self.tmp.name) / "someone-elses"
        sh(self.repo, "worktree", "add", "-q", "--detach", str(wt), self.base)
        rc, out = self.run_main("--root", str(wt / "sub"))
        self.assertEqual(rc, 2)
        self.assertIn("inside the registered worktree", out)

    def test_execute_claims_registry_exclusively(self):
        self.assertEqual(self.run_main("--execute")[0], 0)
        before = (self.root / "_registry" / "claude-test-r0-lean.json").read_bytes()
        # a second agent using the same name is refused and the first record is untouched
        self.assertEqual(self.run_main("--execute")[0], 2)
        self.assertEqual((self.root / "_registry" / "claude-test-r0-lean.json").read_bytes(), before)


class TestExecute(Base):
    def test_sparse_checkout_contents_lf_registry_and_primary_untouched(self):
        primary_status_before = sh(self.repo, "status", "--porcelain")
        primary_cfg_before = (self.repo / ".git" / "config").read_bytes()
        rc, out = self.run_main("--execute")
        self.assertEqual(rc, 0, out)
        wt = self.root / "claude-test-r0-lean"
        files = {str(p.relative_to(wt)).replace("\\", "/") for p in wt.rglob("*") if p.is_file() and ".git" not in p.parts}
        files.discard(".git")
        self.assertEqual(files, RUNTIME_EXPECT)
        # line endings: LF on disk regardless of the user's global autocrlf
        self.assertNotIn(b"\r\n", (wt / "project.godot").read_bytes())
        # per-worktree config, shared config untouched
        self.assertEqual(sh(wt, "config", "--worktree", "--get", "core.autocrlf").strip(), "false")
        self.assertEqual((self.repo / ".git" / "config").read_bytes(), primary_cfg_before)
        self.assertEqual(sh(self.repo, "status", "--porcelain"), primary_status_before)
        # registry record outside the repository
        rec = json.loads((self.root / "_registry" / "claude-test-r0-lean.json").read_text())
        self.assertEqual(rec["base"], self.base)
        self.assertEqual(rec["status"], "active")
        self.assertEqual(rec["verification"], "ok")
        self.assertEqual(rec["checked_out_files"], len(RUNTIME_EXPECT))
        self.assertEqual(rec["limits"]["min_free_gib"], 10.0)
        # a run that writes into output/ stays ignored by Godot (marker present) and untracked by git
        (wt / "output" / "new_run").mkdir()
        (wt / "output" / "new_run" / "film.png").write_bytes(b"\x89PNG")
        self.assertTrue((wt / "output" / ".gdignore").exists())

    def test_in_place_conversion_keeps_untracked_and_modified_then_disable_restores(self):
        """M0-a safety: converting an existing FULL worktree removes only tracked, unmodified files."""
        wt = self.root / "codex-full-r0-old"
        sh(self.repo, "worktree", "add", "-q", "--detach", str(wt), self.base)
        (wt / "output" / "run_b").mkdir(parents=True)
        (wt / "output" / "run_b" / "film.png").write_bytes(b"evidence")       # untracked run output
        (wt / "logs" / "big.log").write_bytes(b"locally modified\n")          # modified tracked file, excluded dir
        (wt / ".venv" / "local_only.txt").write_bytes(b"untracked in excluded dir\n")
        patterns = "\n".join(lw.PROFILES["runtime"]) + "\n"
        subprocess.run(["git", "-C", str(wt), "sparse-checkout", "set", "--no-cone", "--stdin"], input=patterns,
                       text=True, capture_output=True, check=True)
        self.assertEqual((wt / "output" / "run_b" / "film.png").read_bytes(), b"evidence")
        self.assertEqual((wt / "logs" / "big.log").read_bytes(), b"locally modified\n")
        self.assertTrue((wt / ".venv" / "local_only.txt").exists())
        self.assertFalse((wt / "site" / "index.html").exists())
        self.assertFalse((wt / "Docs" / "index.md").exists())
        self.assertFalse((wt / ".venv" / "lib" / "a.py").exists())
        self.assertTrue((wt / "output" / ".gdignore").exists())
        self.assertTrue((wt / "GrinFilmCamera.cs.uid").exists())
        # primary unaffected
        self.assertTrue((self.repo / "site" / "index.html").exists())
        subprocess.run(["git", "-C", str(wt), "sparse-checkout", "disable"], capture_output=True, check=True)
        for rel in FILES:
            self.assertTrue((wt / rel).exists(), rel)
        self.assertEqual((wt / "logs" / "big.log").read_bytes(), b"locally modified\n")

    def test_primary_sparse_flag_not_set(self):
        self.run_main("--execute")
        p = subprocess.run(["git", "-C", str(self.repo), "config", "--get", "core.sparseCheckout"],
                           capture_output=True, text=True)
        self.assertNotEqual(p.stdout.strip(), "true")


if __name__ == "__main__":
    unittest.main(verbosity=2)
