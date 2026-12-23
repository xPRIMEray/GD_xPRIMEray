"""CLI behaviour, T-DET-1 (two fresh invocations), T-DOM-2 (no effective/legacy emission path), passivity of runs."""
import ast
import hashlib
import os
import re

from asi_test_support import (R01, TOOL, UNIT_B, UNIT_G, ScratchCase, cj1_parse, copy_real_corpus, load_json, pretty,
                              read, run_cli, write)

REAL = os.path.join(TOOL, "inventories", "corpus.json")


def tree_digest(root):
    h = hashlib.sha256()
    for dp, dns, fns in sorted(os.walk(root)):
        dns.sort()
        for f in sorted(fns):
            p = os.path.join(dp, f)
            h.update(os.path.relpath(p, root).replace(os.sep, "/").encode() + b"\0" + read(p) + b"\0")
    return h.hexdigest()


class TestCLI(ScratchCase):
    def test_T_DET_1_two_fresh_invocations_byte_identical(self):
        before = tree_digest(TOOL)
        outs = []
        for i in range(2):
            d = self.sub()
            rc, so, se = run_cli("generate", "--corpus", REAL, "--unit", UNIT_G, "--out-dir", d,
                                 "--report-json", os.path.join(d, "report.json"))
            self.assertEqual(rc, 0, so + se)
            rc, so2, se = run_cli("generate", "--corpus", REAL, "--unit", UNIT_B, "--out-dir", d)
            self.assertEqual(rc, 0, so2 + se)
            outs.append({f: read(os.path.join(d, f)) for f in sorted(os.listdir(d))})
            self.assertIn("UNQUALIFIED_PENDING_N03_REVIEW", so)
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(sorted(outs[0]), ["decorative_field_rings.inventory.json",
                                           "fixture_grin_basic_visual.inventory.json", "report.json"])
        self.assertEqual(outs[0]["fixture_grin_basic_visual.inventory.json"],
                         read(os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json")))
        self.assertEqual(tree_digest(TOOL), before, "a CLI run wrote inside tools/scene_inventory")

    def test_validate_and_refusal_exit_codes(self):
        rc, so, _ = run_cli("validate", "--corpus", REAL, "--inventory",
                            os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json"))
        self.assertEqual(rc, 0, so)
        self.assertIn("VALID", so)
        rc, so, _ = run_cli("validate", "--corpus", os.path.join(R01, "corpus.json"), "--inventory",
                            os.path.join(R01, "negative_controls", "NV-05.json"))
        self.assertEqual(rc, 3)
        self.assertIn("REFUSED RESOURCE_HASH_MISMATCH [V-18]", so)
        rc, so, _ = run_cli("validate", "--corpus", REAL, "--inventory",
                            os.path.join(R01, "examples", "A_mini_scientific.inventory.json"))
        self.assertEqual(rc, 3)
        rc, so, _ = run_cli("compare", "asi1.scene.transport:" + "0" * 64, "legacy.field_source_content.v1:" + "0" * 64)
        self.assertEqual(rc, 3)
        self.assertIn("DIGEST_DOMAIN_MISMATCH", so)
        rc, so, _ = run_cli("generate", "--corpus", REAL, "--unit", UNIT_G)  # target exists, no precondition
        self.assertEqual(rc, 3)
        self.assertIn("OUTPUT_PRECONDITION_FAILED", so)
        rc, so, _ = run_cli("generate", "--corpus", REAL, "--unit", UNIT_G, "--out-dir", TOOL)
        self.assertEqual(rc, 3)
        self.assertIn("OUTPUT_LOCATION_REFUSED", so)

    def test_reconcile_and_corpus_check_via_cli(self):
        d = self.sub()
        corpus = copy_real_corpus(d)
        src = os.path.join(d, "Fixtures", "fixture_grin_basic_visual.tscn")
        old = os.path.join(self.sub(), "old.tscn")
        write(old, read(src))
        write(src, read(src).replace(b'name="dot_r1c1"', b'name="dot_x"').replace(b'parent="dot_r1c1"', b'parent="dot_x"'))
        rc, so, se = run_cli("reconcile", "report", "--corpus", corpus, "--unit", UNIT_G, "--old-source", old,
                             "--new-source", "Fixtures/fixture_grin_basic_visual.tscn",
                             "--report-json", os.path.join(d, "rep.json"))
        self.assertEqual(rc, 0, so + se)
        self.assertIn("AMBIGUOUS", so)
        rep = load_json(os.path.join(d, "rep.json"))
        self.assertTrue(rep["display_only"])
        sc_rel = os.path.join(d, "tools", "scene_inventory", "inventories", "fixture_grin_basic_visual.asi.sidecar.json")
        sc_bytes = read(sc_rel)
        sc = cj1_parse(sc_bytes)
        disp = []
        for m in sc["mappings"]:
            loc = dict(m["locator"])
            entry = {"asi_id": m["asi_id"], "action": "retain", "new_locator": loc}
            if loc["node_path"].startswith("dot_r1c1"):
                loc["node_path"] = loc["node_path"].replace("dot_r1c1", "dot_x", 1)
                entry["continuity_basis"] = "operator renamed dot_r1c1 to dot_x"
            disp.append(entry)
        mp = {"document_type": "asi.reconciliation_map", "schema": "xprimeray.asi.reconciliation-map.r0.1",
              "scene_unit_id": UNIT_G, "old_sidecar_raw_sha256": hashlib.sha256(sc_bytes).hexdigest(),
              "old_source_raw_sha256": hashlib.sha256(read(old)).hexdigest(),
              "new_source_raw_sha256": hashlib.sha256(read(src)).hexdigest(), "dispositions": disp,
              "new_node_actions": [], "operator_label": "cli-test", "rationale": "rename"}
        write(os.path.join(d, "map.json"), pretty(mp))
        out = self.sub()
        rc, so, se = run_cli("reconcile", "apply", "--corpus", corpus, "--unit", UNIT_G, "--map", os.path.join(d, "map.json"),
                             "--new-source", "Fixtures/fixture_grin_basic_visual.tscn", "--out-dir", out)
        self.assertEqual(rc, 0, so + se)
        self.assertEqual(so.count("FLAG retained across a locator change"), 3)
        rc, so, _ = run_cli("corpus-check", "--corpus", corpus, "--extra-sidecar", os.path.join(R01, "examples",
                                                                                                "B_decorative_field_rings.asi.sidecar.json"))
        self.assertEqual(rc, 0, so)
        rc, so, _ = run_cli("mint", "--count", "3")
        self.assertEqual(rc, 0)
        self.assertEqual(len([l for l in so.splitlines() if re.fullmatch(r"xid1_[0-7][0-9a-hjkmnp-tv-z]{25}", l)]), 3)
        rc, so, _ = run_cli("capabilities")
        self.assertEqual(rc, 0)
        self.assertEqual(load_json_text(so)["capabilities"]["curve_resource"], "unsupported")
        rc, so, _ = run_cli("inspect", "--corpus", REAL, "--unit", UNIT_G)
        self.assertEqual(rc, 0)
        self.assertIn("DIAGNOSTIC ONLY", so)
        self.assertEqual(so.count("prov1_"), 53)  # header mention + 52 nodes


def load_json_text(s):
    import json
    return json.loads(s)


class TestStatic(ScratchCase):
    def _code(self, name):
        src = read(os.path.join(TOOL, name)).decode("utf-8")
        tree = ast.parse(src)
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        return src, strings

    def test_T_DOM_2_no_effective_or_legacy_emission_path(self):
        for f in sorted(os.listdir(TOOL)):
            if not (f.startswith("asi") and f.endswith(".py")):
                continue
            src, strings = self._code(f)
            for s in strings:
                if s.startswith("asi1.effective") or s.startswith("legacy."):
                    self.assertTrue(f in ("asi_units.py", "asi_cj1.py"), (f, s))
            self.assertNotIn('D("effective', src)
            self.assertNotIn("D('effective", src)
        _, units_strings = self._code("asi_units.py")
        self.assertIn("not_computable_offline", units_strings)
        for p in (os.path.join(TOOL, "inventories", f) for f in os.listdir(os.path.join(TOOL, "inventories"))):
            if p.endswith(".inventory.json"):
                d = load_json(p)
                self.assertEqual(d["legacy_projection"]["status"], "not_computable_offline")

    def test_no_godot_or_network_imports(self):
        banned = {"socket", "urllib", "http", "requests", "ctypes"}
        for f in os.listdir(TOOL):
            if f.endswith(".py"):
                tree = ast.parse(read(os.path.join(TOOL, f)).decode("utf-8"))
                mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
                mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
                self.assertFalse(mods & banned, (f, mods & banned))
                src = read(os.path.join(TOOL, f)).decode("utf-8")
                self.assertNotRegex(src, r"subprocess\.(run|Popen|call)\(\s*\[\s*['\"]godot", f)
