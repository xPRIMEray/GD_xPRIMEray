"""T-SC-1..13 (snapshot binding and explicit reconciliation), mint, T-ATOM-1..3 and output location policy."""
import os
import re
import unittest
from unittest import mock

from asi_test_support import (REPO, TOOL, UNIT_B, UNIT_G, Corpus, Refusal, ScratchCase, changed, cj1_parse,
                              copy_real_corpus, digests_of, generate, pretty, read, rebind, schema_validator,
                              sha256_hex, write)
import asi_sidecar as S
from asi_units import PARTIAL_SUFFIX, read_bytes
from asi_validate import validate_inventory_bytes, validate_inventory_file

SRC = "Fixtures/fixture_grin_basic_visual.tscn"


def dot_block(text, name):
    """The three sections of one dot body (body, mesh, shape) as they appear in the fixture."""
    m = re.search(r'\[node name="%s" type="StaticBody3D"[\s\S]*?(?=\n\[node name="(?!MeshInstance3D|CollisionShape3D)|\Z)'
                  % re.escape(name), text)
    return m.group(0)


class Real(ScratchCase):
    def setUp(self):
        super().setUp()
        self.corpus = copy_real_corpus(self.sub())
        self.c = Corpus(self.corpus)
        self.src_path = self.c.abspath(SRC)
        self.text = read(self.src_path).decode("utf-8")
        self.sc_path = self.c.abspath(self.c.unit(UNIT_G)["sidecar"])
        self.sc_bytes = read(self.sc_path)
        self.sc = cj1_parse(self.sc_bytes)

    def ids_by_path(self):
        return {m["locator"]["node_path"]: m["asi_id"] for m in self.sc["mappings"]}

    def build_map(self, new_text, path_map=None, retire=(), mint=(), basis="operator: same entity", drop=()):
        new_bytes = new_text.encode("utf-8")
        new = {n["locator"]["node_path"]: n["locator"] for n in S.scan_source(self.c, new_bytes, SRC)}
        disp = []
        for m in self.sc["mappings"]:
            p = m["locator"]["node_path"]
            if p in drop:
                continue
            if p in retire:
                disp.append({"asi_id": m["asi_id"], "action": "retire", "retire_reason": "deleted"})
                continue
            np_ = (path_map or {}).get(p, p)
            d = {"asi_id": m["asi_id"], "action": "retain", "new_locator": new[np_]}
            if new[np_] != m["locator"] and basis:
                d["continuity_basis"] = basis
            disp.append(d)
        ids = S.mint_ids(len(mint))
        acts = [{"locator": new[p], "action": "mint", "asi_id": i} for p, i in zip(mint, ids)]
        return {"document_type": "asi.reconciliation_map", "schema": "xprimeray.asi.reconciliation-map.r0.1",
                "scene_unit_id": UNIT_G, "old_sidecar_raw_sha256": sha256_hex(self.sc_bytes),
                "old_source_raw_sha256": self.sc["source_binding"]["raw_sha256"],
                "new_source_raw_sha256": sha256_hex(new_bytes), "dispositions": disp, "new_node_actions": acts,
                "operator_label": "test", "rationale": "test"}

    def apply(self, new_text, mp):
        write(self.src_path, new_text)
        return S.reconcile_apply(self.c, UNIT_G, pretty(mp), new_text.encode("utf-8"), SRC, schema_validator())


class TestSnapshotBinding(Real):
    def test_T_SC_1_unchanged_source_is_deterministic(self):
        a, _ = generate(self.c, UNIT_G, schema_validator())
        b, _ = generate(Corpus(self.corpus), UNIT_G, schema_validator())
        self.assertEqual(pretty(a), pretty(b))
        self.assertEqual(pretty(a), read(os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json")))
        self.assertEqual({e["asi_id"] for e in a["entities"]}, {m["asi_id"] for m in self.sc["mappings"]})

    def test_T_SC_2_one_whitespace_byte(self):
        write(self.src_path, self.text + "\n")
        self.assertRefuses("SOURCE_CHANGED_RECONCILIATION_REQUIRED", generate, Corpus(self.corpus), UNIT_G)
        inv = read(os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json"))
        self.assertRefuses("SOURCE_CHANGED_RECONCILIATION_REQUIRED", validate_inventory_bytes, inv, Corpus(self.corpus))

    def test_T_SC_3_crlf_copy(self):
        write(self.src_path, self.text.replace("\n", "\r\n"))
        self.assertRefuses("SOURCE_CRLF_UNSUPPORTED", generate, Corpus(self.corpus), UNIT_G)

    def test_missing_and_unknown_locators(self):
        sc = cj1_parse(self.sc_bytes)
        sc["mappings"].pop(7)
        write(self.sc_path, pretty(sc))
        self.assertRefuses("MISSING_ID", generate, Corpus(self.corpus), UNIT_G)
        sc = cj1_parse(self.sc_bytes)
        sc["mappings"][7]["locator"]["section_ordinal"] += 1
        write(self.sc_path, pretty(sc))
        self.assertRefuses("UNKNOWN_LOCATOR", generate, Corpus(self.corpus), UNIT_G)

    def test_sidecar_pin_mismatch(self):
        inv = cj1_parse(read(os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json")))
        sc = cj1_parse(self.sc_bytes)
        sc["retired_ids"] = []
        write(self.sc_path, self.sc_bytes + b"\n")  # same content, different raw bytes
        self.assertRefuses("SIDECAR_PIN_MISMATCH", validate_inventory_bytes, pretty(inv), Corpus(self.corpus))


class TestReconciliation(Real):
    def renamed(self):
        return self.text.replace('name="dot_r1c1"', 'name="dot_x"').replace('parent="dot_r1c1"', 'parent="dot_x"')

    def test_T_SC_4_rename_without_basis(self):
        new = self.renamed()
        pm = {"dot_r1c1": "dot_x", "dot_r1c1/MeshInstance3D": "dot_x/MeshInstance3D",
              "dot_r1c1/CollisionShape3D": "dot_x/CollisionShape3D"}
        self.assertRefuses("CONTINUITY_BASIS_REQUIRED", self.apply, new, self.build_map(new, pm, basis=None))
        data, summary = self.apply(new, self.build_map(new, pm))
        self.assertEqual(len(summary["locator_changed_retains_flagged"]), 3)
        nsc = cj1_parse(data)
        self.assertEqual({m["locator"]["node_path"]: m["asi_id"] for m in nsc["mappings"]}["dot_x"],
                         self.ids_by_path()["dot_r1c1"])
        self.assertEqual(len(nsc["reconciliation_history"]), 1)

    def test_T_SC_5_and_T_SC_13_reparent_changes_authored_digests(self):
        before = digests_of(self.corpus, UNIT_G)
        new = self.text.replace('[node name="dot_r0c0" type="StaticBody3D" parent="."',
                                '[node name="dot_r0c0" type="StaticBody3D" parent="background_screen"').replace(
            'parent="dot_r0c0"', 'parent="background_screen/dot_r0c0"')
        pm = {"dot_r0c0": "background_screen/dot_r0c0",
              "dot_r0c0/MeshInstance3D": "background_screen/dot_r0c0/MeshInstance3D",
              "dot_r0c0/CollisionShape3D": "background_screen/dot_r0c0/CollisionShape3D"}
        data, _ = self.apply(new, self.build_map(new, pm))
        write(self.sc_path, data)
        after = digests_of(self.corpus, UNIT_G)
        self.assertEqual(changed(before, after), {"scene_transport_sha256", "scene_contact_sha256",
                                                  "scene_scientific_sha256", "scene_observation_sha256",
                                                  "scene_presentation_sha256", "scene_hierarchy_sha256"})
        # T-SC-13: the withdrawn R0 expectation "reparent changes no digest" must not hold.
        self.assertFalse(changed(before, after) <= {"inventory_document_sha256"})

    def test_T_SC_6_duplicate_dot_ambiguity_report(self):
        block = dot_block(self.text, "dot_r2c4")
        new = self.text.rstrip("\n") + "\n\n" + block.replace('name="dot_r2c4"', 'name="dot_r2c5"').replace(
            'parent="dot_r2c4"', 'parent="dot_r2c5"').rstrip("\n") + "\n"
        rel = "Fixtures/fixture_grin_basic_visual_dup.tscn"
        write(self.c.abspath(rel), new)
        rep = S.reconcile_report(self.c, UNIT_G, self.text.encode(), new.encode(), rel, schema_validator())
        e = {x["old_locator"]["node_path"]: x for x in rep["old_ids"]}
        self.assertEqual(e["dot_r2c4"]["ambiguity_set_size"], 2)
        self.assertEqual(e["dot_r0c0/MeshInstance3D"]["ambiguity_set_size"], 16)
        self.assertTrue(all("action" not in x and "disposition" not in x for x in rep["old_ids"]))
        self.assertTrue(rep["display_only"])
        self.assertRefuses("STALE_RECONCILIATION_MAP", S.reconcile_report, self.c, UNIT_G, new.encode(), new.encode(),
                           rel, schema_validator())

    def test_T_SC_7_two_ids_one_node_and_one_id_two_dispositions(self):
        new = self.renamed()
        pm = {"dot_r1c1": "dot_x", "dot_r1c1/MeshInstance3D": "dot_x/MeshInstance3D",
              "dot_r1c1/CollisionShape3D": "dot_x/CollisionShape3D"}
        mp = self.build_map(new, pm)
        a = next(d for d in mp["dispositions"] if d["new_locator"]["node_path"] == "dot_r0c0")
        b = next(d for d in mp["dispositions"] if d["new_locator"]["node_path"] == "dot_r0c1")
        b["new_locator"] = a["new_locator"]
        b["continuity_basis"] = "x"
        self.assertRefuses("RECONCILIATION_AMBIGUOUS", self.apply, new, mp)
        mp = self.build_map(new, pm)
        mp["dispositions"].append(dict(mp["dispositions"][5]))
        self.assertRefuses("RECONCILIATION_AMBIGUOUS", self.apply, new, mp)

    def test_T_SC_7_unknown_old_id_uses_normative_v34_code(self):
        new = self.renamed()
        pm = {"dot_r1c1": "dot_x", "dot_r1c1/MeshInstance3D": "dot_x/MeshInstance3D",
              "dot_r1c1/CollisionShape3D": "dot_x/CollisionShape3D"}
        mp = self.build_map(new, pm)
        mp["dispositions"][0]["asi_id"] = "xid1_00000000000000000000000000"
        e = self.assertRefuses("RECONCILIATION_INCOMPLETE", self.apply, new, mp)
        self.assertEqual(e.rule, "V-34")
        self.assertIn("unknown old ID", e.detail)

    def test_T_SC_8_delete_without_retire(self):
        block = dot_block(self.text, "dot_r1c1")
        new = self.text.replace(block, "").replace("\n\n\n", "\n\n")
        drop = ("dot_r1c1", "dot_r1c1/MeshInstance3D", "dot_r1c1/CollisionShape3D")
        idx = {p: i for i, p in enumerate(n["locator"]["node_path"] for n in S.scan_source(self.c, new.encode(), SRC))}
        pm = {m["locator"]["node_path"]: m["locator"]["node_path"] for m in self.sc["mappings"] if m["locator"]["node_path"] in idx}
        self.assertRefuses("RECONCILIATION_INCOMPLETE", self.apply, new, self.build_map(new, pm, drop=drop))
        data, s = self.apply(new, self.build_map(new, pm, retire=drop))
        nsc = cj1_parse(data)
        self.assertEqual(len(nsc["retired_ids"]), 3)
        self.assertEqual(s["retired"], 3)

    def test_T_SC_9_delete_and_recreate(self):
        block = dot_block(self.text, "dot_r1c1")
        new = self.text.replace(block, "").replace("\n\n\n", "\n\n").rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n"
        self.assertRefuses("CONTINUITY_BASIS_REQUIRED", self.apply, new, self.build_map(new, basis=None))
        data, s = self.apply(new, self.build_map(new, basis="operator: recreated node is the same logical dot"))
        self.assertTrue(any(f["old_locator"]["node_path"] == "dot_r1c1" for f in s["locator_changed_retains_flagged"]))

    def test_T_SC_10_kind_change(self):
        new = self.renamed()
        pm = {"dot_r1c1": "dot_x/MeshInstance3D", "dot_r1c1/MeshInstance3D": "dot_x",
              "dot_r1c1/CollisionShape3D": "dot_x/CollisionShape3D"}
        self.assertRefuses("RECONCILE_KIND_CHANGE", self.apply, new, self.build_map(new, pm))

    def test_T_SC_11_stale_map(self):
        new = self.renamed()
        pm = {"dot_r1c1": "dot_x", "dot_r1c1/MeshInstance3D": "dot_x/MeshInstance3D",
              "dot_r1c1/CollisionShape3D": "dot_x/CollisionShape3D"}
        for k in ("old_sidecar_raw_sha256", "old_source_raw_sha256", "new_source_raw_sha256"):
            mp = self.build_map(new, pm)
            mp[k] = "0" * 64
            self.assertRefuses("STALE_RECONCILIATION_MAP", self.apply, new, mp)

    def test_T_SC_12_retired_reuse_and_corpus_collision(self):
        block = dot_block(self.text, "dot_r1c1")
        new = self.text.replace(block, "").replace("\n\n\n", "\n\n")
        drop = ("dot_r1c1", "dot_r1c1/MeshInstance3D", "dot_r1c1/CollisionShape3D")
        data, _ = self.apply(new, self.build_map(new, retire=drop))
        write(self.sc_path, data)
        self.sc_bytes, self.sc = data, cj1_parse(data)
        old_id = self.sc["retired_ids"][0]["asi_id"]
        new2 = new.rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n"
        mp = self.build_map(new2, mint=drop)
        mp["new_node_actions"][0]["asi_id"] = old_id
        self.assertRefuses("RETIRED_ID_REUSED", self.apply, new2, mp)
        # same ID in two scene units
        rings_sc_path = self.c.abspath(self.c.unit(UNIT_B)["sidecar"])
        rs = cj1_parse(read(rings_sc_path))
        rs["mappings"][0]["asi_id"] = self.sc["mappings"][0]["asi_id"]
        write(rings_sc_path, pretty(rs))
        write(self.src_path, new)
        self.assertRefuses("CORPUS_ID_COLLISION", generate, Corpus(self.corpus), UNIT_G, schema_validator())

    def test_rebind_helper_is_reconcile_apply(self):
        new = self.text.replace("fov = 42.0", "fov = 40.0")
        mp = rebind(self.corpus, UNIT_G, new)
        self.assertEqual(mp["new_node_actions"], [])
        self.assertEqual(changed(digests_of(self.corpus, UNIT_G),
                                 cj1_parse(read(os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json")))["digests"]),
                         {"scene_instrument_sha256", "scene_scientific_sha256"})


class TestMint(Real):
    def test_mint_refuses_bound_source_and_produces_valid_sidecar(self):
        self.assertRefuses("OUTPUT_PRECONDITION_FAILED", S.mint_sidecar, self.c, UNIT_G, schema_validator())
        os.remove(self.sc_path)
        data, sc = S.mint_sidecar(Corpus(self.corpus), UNIT_G, schema_validator())
        self.assertEqual(len(sc["mappings"]), 52)
        self.assertEqual(schema_validator().errors(sc), [])
        self.assertTrue(set(m["asi_id"] for m in sc["mappings"]).isdisjoint(m["asi_id"] for m in self.sc["mappings"]))


class TestAtomic(ScratchCase):
    def test_T_ATOM_1_io_fault_leaves_no_authoritative_file(self):
        target = os.path.join(self.tmp, "x.inventory.json")

        def half(fh, data):
            fh.write(data[: len(data) // 2])
            raise OSError("injected fault")
        with mock.patch("asi_sidecar.os.remove", side_effect=OSError("cannot remove")):
            e = self.assertRefuses("PARTIAL_OUTPUT_REFUSED", S.atomic_write, target, b'{"a":1}\n' * 50, _write=half)
        self.assertIn("injected fault", e.detail)
        self.assertFalse(os.path.exists(target))
        left = [f for f in os.listdir(self.tmp) if f.endswith(PARTIAL_SUFFIX)]
        self.assertEqual(len(left), 1)
        self.assertRefuses("PARTIAL_OUTPUT_REFUSED", read_bytes, os.path.join(self.tmp, left[0]))
        self.assertRefuses("PARTIAL_OUTPUT_REFUSED", validate_inventory_file, os.path.join(self.tmp, left[0]))

    def test_T_ATOM_2_precondition(self):
        target = os.path.join(self.tmp, "x.json")
        S.atomic_write(target, b"one\n")
        self.assertRefuses("OUTPUT_PRECONDITION_FAILED", S.atomic_write, target, b"two\n")
        self.assertRefuses("OUTPUT_PRECONDITION_FAILED", S.atomic_write, target, b"two\n", precondition_sha256="0" * 64)
        self.assertEqual(read(target), b"one\n")
        S.atomic_write(target, b"two\n", precondition_sha256=sha256_hex(b"one\n"))
        self.assertEqual(read(target), b"two\n")
        self.assertEqual([f for f in os.listdir(self.tmp) if f.endswith(PARTIAL_SUFFIX)], [])

    def test_T_ATOM_3_validation_failure_writes_nothing(self):
        target = os.path.join(self.tmp, "x.json")

        def bad(_):
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", "injected")
        self.assertRefuses("AUTHORITY_PROJECTION_INCONSISTENT", S.atomic_write, target, b"{}\n", validate=bad)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_output_location_policy(self):
        inv = os.path.join(TOOL, "inventories", "probe.inventory.json")
        S.check_output_location(inv)  # allowed (not written)
        for bad in (os.path.join(REPO, "probe.json"), os.path.join(TOOL, "probe.json"),
                    os.path.join(TOOL, "tests", "fixtures", "probe.json"), os.path.join(self.tmp, "scene.tscn"),
                    os.path.join(self.tmp, "x.uid"), os.path.join(self.tmp, "project.godot"),
                    os.path.join(TOOL, "inventories", "x.tres")):
            self.assertRefuses("OUTPUT_LOCATION_REFUSED", S.check_output_location, bad)
        S.check_output_location(os.path.join(self.tmp, "fine.json"))


if __name__ == "__main__":
    unittest.main()
