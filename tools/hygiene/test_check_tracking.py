#!/usr/bin/env python3
"""Offline tests for check_tracking.py; each builds a throwaway repository in a temp dir."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_tracking as ct  # noqa: E402


def sh(cwd, *args):
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, text=True,
                          check=True).stdout


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)
        sh(self.r, "init", "-q", "-b", "main")
        sh(self.r, "config", "user.email", "t@example.invalid")
        sh(self.r, "config", "user.name", "t")

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, data=b"x\n"):
        p = self.r / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def commit(self):
        sh(self.r, "add", "-A", "-f")
        sh(self.r, "commit", "-q", "-m", "c")

    def rules(self, **kw):
        return sorted((rule, p) for rule, p, _, _ in ct.check(self.r, **kw)[1])

    def test_clean_tree_passes(self):
        self.put("a.cs"); self.put("a.cs.uid"); self.put("output/run/README.md"); self.put("output/.gdignore", b"")
        self.commit()
        self.assertEqual(self.rules(), [])

    def test_never_tracked_paths(self):
        for p in ["site/index.html", ".venv/x.py", ".venv_image_compare/y.py", "src/L/obj/a.json",
                  "src/L/bin/Debug/a.dll.json", "tools/__pycache__/m.pyc", "tools/__pycache__/m.pyc.1334314291120",
                  "logs/a.log"]:
            self.put(p)
        self.put("src/L/L.cs")
        self.put("tools/binder.py")
        self.commit()
        got = {p for rule, p in self.rules() if rule == "never_tracked"}
        self.assertEqual(len(got), 8)
        self.assertNotIn("src/L/L.cs", got)
        self.assertNotIn("tools/binder.py", got)

    def test_open_decisions_and_protected_classes_are_not_flagged(self):
        """Root thread-sample CSVs (D04), UID sidecars (D03), fixtures, Docs and the library stay unflagged."""
        for p in ["thread-sample-A-1.csv", "Scenes/s.tscn.uid", "Docs/library/fig.csv",
                  "misterylabs_artifacts/manifest.json", "output/fixture_001/expected.json", "Fixtures/f.tscn"]:
            self.put(p)
        self.commit()
        self.assertEqual(self.rules(), [])

    def test_violation_names_its_migration_slice(self):
        self.put(".venv/a.py"); self.put("site/i.html"); self.put("src/L/obj/x.json"); self.put("logs/l.log")
        self.commit()
        why = {p: w for _, p, _, w in ct.check(self.r)[1]}
        self.assertIn("[P1-M2]", why[".venv/a.py"])
        self.assertIn("[P1-M1]", why["src/L/obj/x.json"])
        self.assertIn("[P1-M3]", why["site/i.html"])
        self.assertIn("[P2]", why["logs/l.log"])

    def test_output_size_and_exception(self):
        self.put("output/big/data.json", b"0" * 2048)
        self.put("output/big/ok.json", b"0" * 2048)
        self.put("output/TRACKED_EXCEPTIONS.txt", b"# reviewed\noutput/big/ok.json\n")
        self.commit()
        self.assertEqual(self.rules(max_output=1024), [("output_size", "output/big/data.json")])

    def test_staged_mode_only_sees_new_files(self):
        self.put("site/old.html"); self.commit()
        self.put("output/new.csv", b"0" * 4096)
        sh(self.r, "add", "output/new.csv")
        self.assertEqual(self.rules(staged=True, max_output=1024), [("output_size", "output/new.csv")])

    def test_uid_ignored_detected(self):
        self.put("a.cs.uid"); self.put(".gitignore", b"*.uid\n"); self.commit()
        self.assertIn(("uid_ignored", "a.cs.uid"), self.rules())


if __name__ == "__main__":
    unittest.main(verbosity=2)
