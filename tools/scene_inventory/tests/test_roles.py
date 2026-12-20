"""Mandatory condition A / review N-01: complete role derivation; T-AUTH-1, T-AUTH-3, T-PRES-1..3.

The validator must derive the complete expected role set independently and refuse both missing and
unexpected roles. The forgeries below recompute every digest a forger can (role digests, scene digests,
document digest), so only the independent derivation can catch them; each test also proves that the
intrinsic digest checks alone accept the forgery.
"""
import copy
import os
import re

from asi_test_support import (FIX, R01, TOOL, UNIT_B, Corpus, D, Refusal, ScratchCase, forge_role,
                              generate, load_json, make_corpus, mint_into, read, reseal, schema_validator, write)
from asi_validate import check_intrinsic, validate_document

MIXED = os.path.join(FIX, "roles", "mixed_roles.tscn.txt")
# Hand-derived from contract section 4.3 (independent of both code paths).
MIXED_EXPECTED = {
    ".": {}, "Camera3D": {"instrument": "I-CAM-1"}, "Renderer": {"instrument": "I-RBR-1"},
    "Field": {"transport": "T-FIELD-1", "presentation": "P-FIELD-1"},
    "body_normal": {"transport": "T-BODY-1", "observation": "O-BODY-1"},
    "body_normal/Shape": {"transport": "T-PRIM-1", "contact": "C-PRIM-1"},
    "body_normal/Visual": {"presentation": "P-VIS-1", "observation": "O-VIS-1"},
    "body_layer0": {"observation": "O-BODY-1"}, "body_layer0/Shape": {},
    "body_layer0/Visual": {"presentation": "P-VIS-1", "observation": "O-VIS-1"},
    "body_excluded": {"transport": "T-BODY-1", "observation": "O-BODY-1"},
    "body_excluded/Shape": {"transport": "T-PRIM-1"},
    "body_disabled": {"observation": "O-BODY-1"}, "body_disabled/Shape": {"contact": "C-PRIM-1"},
    "body_noshape": {"observation": "O-BODY-1"}, "body_noshape/Shape": {},
    "body_two_visuals": {"transport": "T-BODY-1", "observation": "O-BODY-1"},
    "body_two_visuals/Shape": {"transport": "T-PRIM-1", "contact": "C-PRIM-1"},
    "body_two_visuals/VisualA": {"presentation": "P-VIS-1"}, "body_two_visuals/VisualB": {"presentation": "P-VIS-1"},
    "plain_group": {}, "plain_group/LooseVisual": {"presentation": "P-VIS-1"},
    "pres_group": {"presentation": "P-GROUP-1"}, "pres_group/PresVisual": {"presentation": "P-VIS-1"},
    "pres_group/PresSubGroup": {"presentation": "P-GROUP-1"},
}
# Schema kind/role matrix (SCENE_INVENTORY_SCHEMA_R0_1.json entity.allOf) and the predicate a forger would use.
ALLOWED = {"group": ["presentation"], "field_source": ["transport", "presentation"],
           "geometry_body": ["transport", "observation"], "collision_primitive": ["transport", "contact"],
           "visual": ["presentation", "observation"], "camera_instrument": ["instrument"],
           "renderer_instrument": ["instrument"]}
FORGE_PRED = {("group", "presentation"): "P-GROUP-1", ("geometry_body", "transport"): "T-BODY-1",
              ("collision_primitive", "transport"): "T-PRIM-1", ("collision_primitive", "contact"): "C-PRIM-1",
              ("visual", "observation"): "O-VIS-1"}


def mixed_doc(test):
    d = test.sub()
    corpus = make_corpus(d, [("xprimeray.tests.mixed_roles", "src/mixed.tscn.txt", "src/mixed.asi.sidecar.json", None)])
    write(os.path.join(d, "src", "mixed.tscn.txt"), read(MIXED))
    mint_into(corpus, "xprimeray.tests.mixed_roles")
    doc, _ = generate(Corpus(corpus), "xprimeray.tests.mixed_roles", schema_validator())
    return doc


def no_units(uid):
    raise Refusal("MISSING_SCENE_UNIT", uid)


class TestRoleDerivation(ScratchCase):
    def test_mixed_fixture_matches_hand_expectations(self):
        doc = mixed_doc(self)
        got = {e["locator"]["node_path"]: {r: b["predicate"] for r, b in e["roles"].items()} for e in doc["entities"]}
        self.assertEqual(got, MIXED_EXPECTED)
        rep = validate_document(doc, None, no_units, regenerate=False)
        derived = {e["locator"]["node_path"]: rep["roles"][e["key"]] for e in doc["entities"]}
        self.assertEqual(derived, {k: sorted(v) for k, v in MIXED_EXPECTED.items()})
        two = next(e for e in doc["entities"] if e["label"] == "body_two_visuals")
        self.assertEqual(two["roles"]["observation"]["related"]["resolution"], "none_multiple_children")

    def test_T_AUTH_1_dot_aggregate(self):
        doc = load_json(os.path.join(R01, "examples", "A_mini_scientific.inventory.json"))
        by_path = {e["locator"]["node_path"]: set(e["roles"]) for e in doc["entities"]}
        self.assertEqual(by_path["dot_a"], {"transport", "observation"})
        self.assertEqual(by_path["dot_a/CollisionShape3D"], {"transport", "contact"})
        self.assertEqual(by_path["dot_a/MeshInstance3D"], {"presentation", "observation"})

    def _forgeries(self, doc, unit_doc, table_id):
        """Yield (label, forged doc) for every removable required role and every addable inapplicable role."""
        for i, e in enumerate(doc["entities"]):
            for role in ALLOWED[e["kind"]]:
                f = copy.deepcopy(doc)
                fe = f["entities"][i]
                if role in fe["roles"]:
                    del fe["roles"][role]
                    yield f"{e['label']} -{role}", reseal(f, unit_doc, table_id)
                elif not fe["presentation_subtree"] or role == "presentation":
                    fe["roles"][role] = forge_role(f, fe, role, FORGE_PRED.get((e["kind"], role), "P-VIS-1"))
                    yield f"{e['label']} +{role}", reseal(f, unit_doc, table_id)
            for role, body in e["roles"].items():  # wrong predicate, digest recomputed
                f = copy.deepcopy(doc)
                fe = f["entities"][i]
                other = next(p for p in ("T-PRIM-1", "T-BODY-1") if p != body["predicate"])
                fe["roles"][role] = forge_role(f, fe, role, other, like=body)
                yield f"{e['label']} {role}~{other}", reseal(f, unit_doc, table_id)

    def _run_forgeries(self, doc, unit_doc, table_id, min_n01):
        v = schema_validator()
        n01 = schema = 0
        for label, f in self._forgeries(doc, unit_doc, table_id):
            if v.errors(f):
                schema += 1
                continue
            check_intrinsic(f, table_id, unit_doc)  # the forgery is digest-consistent ...
            with self.assertRaises(Refusal, msg=label) as cm:  # ... and only N-01 refuses it
                validate_document(f, None, unit_doc, regenerate=False)
            self.assertEqual(cm.exception.code, "AUTHORITY_PROJECTION_INCONSISTENT", (label, cm.exception.detail))
            self.assertRegex(cm.exception.detail, r"missing roles|unexpected roles|wrong predicates", label)
            n01 += 1
        self.assertGreaterEqual(n01, min_n01)
        return n01, schema

    def test_N01_forgeries_mixed_fixture(self):
        n01, schema = self._run_forgeries(mixed_doc(self), no_units, "asi-class-r1.0-candidate", 30)
        self.assertGreater(schema, 0)

    def test_N01_forgeries_examples_and_real_fixture(self):
        for doc, tid in ((load_json(os.path.join(R01, "examples", "A_mini_scientific.inventory.json")), "asi-class-r0.1-draft"),
                         (load_json(os.path.join(R01, "examples", "B_decorative_field_rings.inventory.json")), "asi-class-r0.1-draft"),
                         (load_json(os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json")),
                          "asi-class-r1.0-candidate")):
            self._run_forgeries(doc, no_units, tid, 4)

    def test_N01_field_source_without_presentation_is_refused(self):
        """The exact case named in the review: schema requires only transport for field_source."""
        doc = load_json(os.path.join(R01, "examples", "A_mini_scientific.inventory.json"))
        e = next(x for x in doc["entities"] if x["kind"] == "field_source")
        del e["roles"]["presentation"]
        reseal(doc)
        self.assertEqual(schema_validator().errors(doc), [])
        with self.assertRaises(Refusal) as cm:
            validate_document(doc, None, no_units, regenerate=False)
        self.assertEqual(cm.exception.code, "AUTHORITY_PROJECTION_INCONSISTENT")
        self.assertIn("missing roles ['presentation']", cm.exception.detail)

    def test_N01_expanded_entity_role_removed(self):
        reg = {UNIT_B: load_json(os.path.join(R01, "examples", "B_decorative_field_rings.inventory.json"))}
        ud = lambda u: reg[u]  # noqa: E731
        doc = load_json(os.path.join(R01, "examples", "C_mini_parent.inventory.json"))
        doc["expanded_entities"][0]["roles"] = {}
        reseal(doc, ud)
        self.assertEqual(schema_validator().errors(doc), [])
        with self.assertRaises(Refusal) as cm:
            validate_document(doc, None, ud, regenerate=False)
        self.assertEqual(cm.exception.code, "AUTHORITY_PROJECTION_INCONSISTENT")

    def test_T_AUTH_3_scalar_authority_and_wrong_kind_rejected_by_schema(self):
        doc = load_json(os.path.join(R01, "examples", "A_mini_scientific.inventory.json"))
        f = copy.deepcopy(doc)
        f["entities"][0]["authority"] = "scientific"
        self.assertTrue(schema_validator().errors(f))
        f = copy.deepcopy(doc)
        cam = next(e for e in f["entities"] if e["kind"] == "camera_instrument")
        cam["roles"]["transport"] = forge_role(f, cam, "transport", "T-BODY-1")
        self.assertTrue(schema_validator().errors(reseal(f)))


class TestPresentation(ScratchCase):
    def test_T_PRES_1_rings_scientific_digests_are_empty_sets(self):
        doc = load_json(os.path.join(TOOL, "inventories", "decorative_field_rings.inventory.json"))
        for role in ("transport", "contact", "instrument", "observation"):
            self.assertEqual(doc["digests"][f"scene_{role}_sha256"], D(f"scene.{role}", []), role)
        self.assertTrue(all(set(e["roles"]) <= {"presentation"} for e in doc["entities"]))
        self.assertEqual(len([r for r in doc["resources"] if r["record"]["class"] == "TorusMesh"]), 3)

    def _scene(self, text):
        d = self.sub()
        corpus = make_corpus(d, [("xprimeray.tests.pres", "src/p.tscn.txt", "src/p.asi.sidecar.json", None)])
        write(os.path.join(d, "src", "p.tscn.txt"), text)

        def run():
            mint_into(corpus, "xprimeray.tests.pres")
            generate(Corpus(corpus), "xprimeray.tests.pres", schema_validator())
        return run

    def test_T_PRES_2_leakage_and_scientific_groups(self):
        head = '[gd_scene format=3]\n\n[ext_resource type="Script" path="res://FieldSource3D.cs" id="1"]\n\n' \
               '[node name="Root" type="Node3D" groups=["presentation_only"]]\n\n'
        self.assertRefuses("PRESENTATION_IN_SCIENTIFIC_GROUP", self._scene(
            head + '[node name="F" type="Node3D" parent="."]\nscript = ExtResource("1")\n'))
        self.assertRefuses("SCIENTIFIC_AUTHORITY_LEAKAGE", self._scene(head + '[node name="Cam" type="Camera3D" parent="."]\n'))
        self.assertRefuses("PRESENTATION_IN_SCIENTIFIC_GROUP", self._scene(
            head + '[node name="M" type="MeshInstance3D" parent="." groups=["fixture_geometry"]]\n'))

    def test_T_PRES_3_visual_association_never_in_role_preimages(self):
        for p in (os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json"),
                  os.path.join(R01, "examples", "A_mini_scientific.inventory.json")):
            doc = load_json(p)
            self.assertTrue(any(l["kind"] == "visual_association" for l in doc["links"]))
            for e in doc["entities"]:
                for body in e["roles"].values():
                    self.assertNotIn("visual_association", repr(body))
                    self.assertFalse(set(body["related"]) & {"kind", "from", "to", "basis", "links"})
        src = read(os.path.join(TOOL, "asi_roles.py")).decode("utf-8")
        code = re.sub(r'"""[\s\S]*?"""', "", src)
        self.assertNotIn("visual_association", code)
        self.assertNotIn("links", code)
