#!/usr/bin/env python3
"""Offline tests for lean_worktree.py (REPO-HYGIENE-P1).

Every test builds a tiny throwaway repository in a temporary directory. Nothing touches the
xPRIMEray primary repository or its worktrees. Run:  python -I test_lean_worktree.py
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lean_worktree as lw  # noqa: E402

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


def sh(cwd, *args):
    return subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", *args], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout


class Base(unittest.TestCase):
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

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *extra, name="claude-test-r0-lean", owner="claude", profile="runtime", base=None):
        argv = ["--repo", str(self.repo), "--root", str(self.root), "--name", name, "--owner", owner,
                "--purpose", "unit test", "--profile", profile, "--base", base or self.base,
                "--min-free-gb", "0", "--build-reserve-gb", "0", *extra]
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lw.main(argv)
        return rc, buf.getvalue()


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
        rc, out = self.run_main()
        self.assertEqual(rc, 0, out)
        self.assertIn("DRY RUN", out)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(sh(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)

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

    def test_full_profile_needs_operator_flag(self):
        self.assertEqual(self.run_main(profile="full")[0], 2)
        self.assertEqual(self.run_main("--operator-approved-full", profile="full")[0], 0)

    def test_disk_stop_threshold(self):
        rc, out = self.run_main("--min-free-gb", "1000000")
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

    def test_existing_path_refused(self):
        (self.root / "claude-test-r0-lean").mkdir()
        self.assertEqual(self.run_main()[0], 2)

    def test_default_floor_is_ten_gib(self):
        self.assertEqual(lw.DEFAULT_MIN_FREE_GIB, 10.0)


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
        self.assertEqual(rec["verification"], "ok")
        self.assertEqual(rec["checked_out_files"], len(RUNTIME_EXPECT))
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
