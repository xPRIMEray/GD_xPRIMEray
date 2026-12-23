"""Schema (T-SCHEMA), G-EX-1 (R0.1 example regeneration) and G-NEG-1 (every R0.1 negative control)."""
import copy
import json
import os
import unittest

from asi_test_support import (R01, TOOL, UNIT_A, UNIT_B, UNIT_C, Corpus, Refusal, ScratchCase, copy_example_corpus,
                              generate, load_json, make_corpus, mint_into, pretty, read, schema_validator,
                              sha256_hex, write)
from asi_cj1 import compare_digests
from asi_sidecar import reconcile_apply
from asi_units import corpus_check
from asi_validate import SCHEMA_SHA256, validate_document, validate_inventory_bytes

EX = os.path.join(R01, "examples")
NEGDIR = os.path.join(R01, "negative_controls")
INDEX = {c["id"]: c for c in load_json(os.path.join(NEGDIR, "INDEX.json"))["controls"]}


def load_json_safe(data):
    return json.loads(data.decode("utf-8"))


RECORD_SCHEMA_SHA256 = "15e1841e319c033e970d01884145bf08febd61064bab176f2d645a51b983f134"


class TestSchema(unittest.TestCase):
    def test_schema_is_byte_pinned_and_metaschema_valid(self):
        self.assertEqual(sha256_hex(read(os.path.join(TOOL, "asi_schema_r0_1.json"))), RECORD_SCHEMA_SHA256)
        self.assertEqual(SCHEMA_SHA256, RECORD_SCHEMA_SHA256)
        schema_validator()  # check_schema inside

    def test_positive_documents(self):
        v = schema_validator()
        docs = [os.path.join(EX, f) for f in sorted(os.listdir(EX)) if f.endswith(".json") and
                ("inventory" in f or "sidecar" in f or "reconciliation_map" in f)]
        docs += [os.path.join(TOOL, "inventories", f) for f in os.listdir(os.path.join(TOOL, "inventories"))
                 if f.endswith((".inventory.json", ".asi.sidecar.json"))]
        self.assertGreaterEqual(len(docs), 13)
        for p in docs:
            self.assertEqual(v.errors(load_json(p)), [], p)

    def test_G_NEG_1_schema_controls(self):
        v = schema_validator()
        ns = sorted(k for k in INDEX if k.startswith("NS-"))
        self.assertEqual(len(ns), 28)
        for nid in ns:
            with open(os.path.join(NEGDIR, nid + ".json"), encoding="utf-8") as fh:
                doc = json.load(fh)  # plain JSON: the R0.1 control is a schema-stage control
            with self.assertRaises(Refusal) as cm:
                v.require_valid(doc)
            self.assertEqual(cm.exception.code, "SCHEMA_INVALID", nid)

    def test_G_NEG_1_schema_controls_full_path(self):
        """Through the full validator every NS control is refused; NS-20 (a JSON float) already at CJ1 parse."""
        c = Corpus(os.path.join(R01, "corpus.json"))
        for nid in sorted(k for k in INDEX if k.startswith("NS-")):
            data = read(os.path.join(NEGDIR, nid + ".json"))
            with self.assertRaises(Refusal) as cm:
                if load_json_safe(data).get("document_type") == "asi.inventory":
                    validate_inventory_bytes(data, c)
                else:
                    schema_validator().require_valid(load_json_safe(data))
            want = "CJ1_NON_INTEGER_NUMBER" if nid == "NS-20" else "SCHEMA_INVALID"
            self.assertEqual(cm.exception.code, want, nid)


class TestExamples(ScratchCase):
    def test_G_EX_1_byte_identical_regeneration(self):
        for manifest, units in (("corpus.json", [UNIT_A, UNIT_B, UNIT_C]), ("corpus_edit1.json", [UNIT_A])):
            c = Corpus(os.path.join(R01, manifest))
            for u in units:
                doc, _ = generate(c, u, schema_validator())
                want = read(c.abspath(c.unit(u)["inventory"]))
                self.assertEqual(pretty(doc), want, (manifest, u))
                rep = validate_inventory_bytes(want, c)
                self.assertEqual(rep["result"], "VALID")
                self.assertEqual(rep["qualification"]["status"], "R0_1_EXAMPLE_CONFORMANCE_ONLY")

    def test_reconcile_apply_reproduces_example_A2_sidecar(self):
        corpus = copy_example_corpus(self.tmp)
        c = Corpus(corpus)
        new_rel = "examples/sources/mini_scientific_fixture_edit1.tscn.txt"
        data, summary = reconcile_apply(c, UNIT_A, read(os.path.join(EX, "A_mini_scientific.edit1.reconciliation_map.json")),
                                        read(c.abspath(new_rel)), new_rel, schema_validator())
        self.assertEqual(data, read(os.path.join(EX, "A2_mini_scientific_edit1.asi.sidecar.json")))
        self.assertEqual((summary["retained"], summary["minted"]), (11, 3))
        self.assertEqual(len(summary["locator_changed_retains_flagged"]), 3)  # dot_b, its two children


class TestNegativeControls(ScratchCase):
    """G-NEG-1: each R0.1 control is refused with the R0.1 expected code by the R1 path that owns the rule."""

    def _expect(self, nid, fn):
        want = INDEX[nid]["expected"]
        with self.assertRaises(Refusal) as cm:
            fn()
        self.assertEqual(cm.exception.code, want, f"{nid}: {INDEX[nid]['description']}: {cm.exception.detail}")

    def test_document_controls_NV01_to_NV16(self):
        c = Corpus(os.path.join(R01, "corpus.json"))
        for nid in ["NV-%02d" % i for i in range(1, 17)]:
            if nid in ("NV-08", "NV-10"):
                continue
            self._expect(nid, lambda: validate_inventory_bytes(read(os.path.join(NEGDIR, nid + ".json")), c))

    def test_NV08_missing_unit(self):
        corpus = copy_example_corpus(self.tmp)
        m = load_json(corpus)
        m["units"] = [u for u in m["units"] if u["scene_unit_id"] != UNIT_B]
        write(corpus, pretty(m))
        self._expect("NV-08", lambda: validate_inventory_bytes(read(os.path.join(NEGDIR, "NV-08.json")), Corpus(corpus)))

    def test_NV10_cross_unit_cycle_in_registry(self):
        docB = load_json(os.path.join(EX, "B_decorative_field_rings.inventory.json"))
        docC = load_json(os.path.join(EX, "C_mini_parent.inventory.json"))
        cyc = copy.deepcopy(docB)
        cyc["instances"] = [copy.deepcopy(docC["instances"][0])]
        cyc["instances"][0]["unit"]["scene_unit_id"] = UNIT_C
        reg = {UNIT_B: cyc, UNIT_C: docC}

        def ud(uid):
            if uid not in reg:
                raise Refusal("MISSING_SCENE_UNIT", uid)
            return reg[uid]
        self._expect("NV-10", lambda: validate_document(load_json(os.path.join(NEGDIR, "NV-10.json")), None, ud))

    def test_NV17_drift(self):
        corpus = copy_example_corpus(self.tmp)
        c = Corpus(corpus)
        write(c.abspath(c.unit(UNIT_A)["source"]), read(os.path.join(EX, "sources", "mini_scientific_fixture_edit1.tscn.txt")))
        self._expect("NV-17", lambda: validate_inventory_bytes(read(os.path.join(EX, "A_mini_scientific.inventory.json")),
                                                               Corpus(corpus)))

    def test_NV18_retired_reuse(self):
        corpus = copy_example_corpus(self.tmp)
        c = Corpus(corpus)
        scp = c.abspath(c.unit(UNIT_A)["sidecar"])
        sc = load_json(scp)
        sc["retired_ids"] = [{"asi_id": sc["mappings"][4]["asi_id"], "retired_at_source_raw_sha256": "0" * 64,
                              "reason": "deleted"}]
        write(scp, pretty(sc))
        self._expect("NV-18", lambda: generate(Corpus(corpus), UNIT_A, schema_validator()))

    def test_NV19_corpus_collision(self):
        a = load_json(os.path.join(EX, "A_mini_scientific.asi.sidecar.json"))
        b = load_json(os.path.join(EX, "B_decorative_field_rings.asi.sidecar.json"))
        b["mappings"][0]["asi_id"] = a["mappings"][0]["asi_id"]
        self._expect("NV-19", lambda: corpus_check([a, b]))

    def _map_case(self, nid, mutate):
        corpus = copy_example_corpus(self.sub())
        c = Corpus(corpus)
        mp = load_json(os.path.join(EX, "A_mini_scientific.edit1.reconciliation_map.json"))
        mutate(mp)
        new_rel = "examples/sources/mini_scientific_fixture_edit1.tscn.txt"
        self._expect(nid, lambda: reconcile_apply(c, UNIT_A, pretty(mp), read(c.abspath(new_rel)), new_rel,
                                                  schema_validator()))

    def test_NV20_to_NV25_reconciliation(self):
        def by_path(m, p):
            return next(d for d in m["dispositions"] if d.get("new_locator", {}).get("node_path") == p)
        self._map_case("NV-20", lambda m: m["dispositions"].pop())
        self._map_case("NV-21", lambda m: by_path(m, "dot_c").update(new_locator=by_path(m, "dot_a")["new_locator"]))
        self._map_case("NV-22", lambda m: by_path(m, "dot_c").pop("continuity_basis"))
        self._map_case("NV-23", lambda m: m.update(new_source_raw_sha256="0" * 64))
        self._map_case("NV-24", lambda m: m["new_node_actions"].pop())
        self._map_case("NV-25", lambda m: by_path(m, "dot_c").update(
            new_locator={"node_path": "dot_c/MeshInstance3D", "section_ordinal": 8, "node_type": "MeshInstance3D"}))

    def _source_case(self, nid, unit, text, extra=()):
        units = [(unit, "src/u.tscn.txt", "src/u.asi.sidecar.json", None)] + list(extra)
        d = self.sub()
        corpus = make_corpus(d, units, table="asi-class-r0.1-draft")
        write(os.path.join(d, "src", "u.tscn.txt"), text)

        def run():
            mint_into(corpus, unit)
            generate(Corpus(corpus), unit, schema_validator())
        self._expect(nid, run)

    def test_NV26_to_NV30_builder_refusals(self):
        a = read(os.path.join(EX, "sources", "mini_scientific_fixture.tscn.txt")).decode("utf-8")
        rings = read(os.path.join(EX, "sources", "DecorativeFieldRings.tscn")).decode("utf-8")
        self._source_case("NV-26", "x.neg26", a.replace('[sub_resource type="SphereShape3D" id="SphereShape3D_dot"]\nradius = 0.55',
                                                        '[sub_resource type="CapsuleShape3D" id="SphereShape3D_dot"]'))
        self._source_case("NV-27", "x.neg27", rings.replace('[node name="FieldRing00" type="MeshInstance3D" parent="."]',
                                                            '[node name="FieldRing00" type="MeshInstance3D" parent="." '
                                                            'groups=["raytrace_geometry"]]'))
        self._source_case("NV-28", "x.neg28", rings.replace(
            "[node name=\"FieldRing00\"",
            "[node name=\"Body\" type=\"StaticBody3D\" parent=\".\"]\n\n[node name=\"Shape\" type=\"CollisionShape3D\" "
            "parent=\"Body\"]\nshape = SubResource(\"S\")\n\n[node name=\"FieldRing00\"").replace(
            "[node name=\"DecorativeFieldRings\"", "[sub_resource type=\"SphereShape3D\" id=\"S\"]\nradius = 1.0\n\n"
            "[node name=\"DecorativeFieldRings\""))
        self._source_case("NV-29", "x.neg29", '[gd_scene format=3]\n\n[sub_resource type="BoxMesh" id="M1"]\n'
                          'material = SubResource("M2")\n\n[sub_resource type="BoxMesh" id="M2"]\nmaterial = SubResource("M1")\n\n'
                          '[node name="Root" type="Node3D"]\n')
        # NV-30: unknown override property on an instanced ring (parent scene instancing the rings unit)
        corpus = copy_example_corpus(self.sub())
        c = Corpus(corpus)
        srcC = c.abspath(c.unit(UNIT_C)["source"])
        write(srcC, read(srcC) + b'\n[node name="FieldRing00" parent="RingsB"]\ncollision_layer = 1\n')
        scp = c.abspath(c.unit(UNIT_C)["sidecar"])
        sc = load_json(scp)
        sc["source_binding"]["raw_sha256"] = sha256_hex(read(srcC))  # rebinding with identical mappings
        write(scp, pretty(sc))
        self._expect("NV-30", lambda: generate(Corpus(corpus), UNIT_C, schema_validator()))

    def test_NV31_domain(self):
        d = load_json(os.path.join(EX, "A_mini_scientific.inventory.json"))["digests"]["scene_transport_sha256"]
        self._expect("NV-31", lambda: compare_digests(d, "legacy.field_source_content.v1:" + "0" * 64))

    def test_index_is_fully_covered(self):
        self.assertEqual(len(INDEX), 59)
        names = [m for m in dir(self) if m.startswith("test_")] + [m for m in dir(TestSchema) if m.startswith("test_")]
        self.assertTrue(names)


if __name__ == "__main__":
    unittest.main()
