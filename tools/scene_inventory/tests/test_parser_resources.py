"""Parser profile (V-11, V-12), resources T-RES-1..4 including the explicit Curve refusal (condition B / N-02)."""
import copy
import os
import unittest

from asi_test_support import (R01, TOOL, Corpus, Refusal, ScratchCase, generate, load_json, make_corpus, mint_into,
                              schema_validator, write)
from asi_tscn import parse_tscn
from asi_resources import CAPABILITIES, build_resources
from asi_validate import validate_document

HEAD = '[gd_scene format=3]\n\n'
ROOT = '[node name="Root" type="Node3D"]\n'


def U(code_holder, text):
    with code_holder.assertRaises(Refusal) as cm:
        parse_tscn(text.encode("utf-8") if isinstance(text, str) else text)
    return cm.exception


class TestParser(unittest.TestCase):
    def test_refused_constructs(self):
        cases = {
            "connection": HEAD + ROOT + '\n[connection signal="a" from="." to="." method="b"]\n',
            "editable": HEAD + ROOT + '\n[editable path="X"]\n',
            "resource section": '[gd_resource type="Curve" format=3]\n',
            "array value": HEAD + ROOT + 'x = [1, 2]\n',
            "dictionary value": HEAD + ROOT + 'x = {}\n',
            "StringName": HEAD + ROOT + 'x = &"a"\n',
            "Vector2 ctor": HEAD + ROOT + 'x = Vector2(1, 2)\n',
            "PackedFloat32Array": HEAD + ROOT + 'x = PackedFloat32Array(1)\n',
            "comment": HEAD + '; hello\n' + ROOT,
            "duplicate property": HEAD + ROOT + 'visible = true\nvisible = false\n',
            "metadata": HEAD + ROOT + 'metadata/xpr_presentation_mesh = NodePath("A")\n',
            "inherited root": HEAD + '[ext_resource type="PackedScene" path="res://a.tscn" id="1"]\n\n'
                                     '[node name="Root" instance=ExtResource("1")]\n',
            "format 2": '[gd_scene format=2]\n\n' + ROOT,
            "unknown node attribute": HEAD + '[node name="Root" type="Node3D" index="0"]\n',
            "sub_resource after node": HEAD + ROOT + '\n[sub_resource type="BoxShape3D" id="a"]\n',
            "second root": HEAD + ROOT + '\n[node name="R2" type="Node3D"]\n',
            "unknown parent": HEAD + ROOT + '\n[node name="A" type="Node3D" parent="Missing"]\n',
            "child added under instance": HEAD + '[ext_resource type="PackedScene" path="res://a.tscn" id="1"]\n\n' + ROOT +
                '\n[node name="I" parent="." instance=ExtResource("1")]\n\n[node name="New" type="Node3D" parent="I"]\n',
            "bad escape": HEAD + '[node name="Root" type="Node3D"]\nx = "a\\qb"\n',
            "bom": "﻿" + HEAD + ROOT,
            "trailing garbage": HEAD + ROOT + 'visible = true false\n',
        }
        for name, text in cases.items():
            e = U(self, text)
            self.assertEqual(e.code, "UNSUPPORTED_CONSTRUCT", name)

    def test_crlf_refused(self):
        self.assertEqual(U(self, (HEAD + ROOT).replace("\n", "\r\n").encode()).code, "SOURCE_CRLF_UNSUPPORTED")

    def test_multiline_string_and_groups(self):
        ps = parse_tscn((HEAD + '[node name="Root" type="Node3D" groups=["b", "a"]]\n'
                         'x = "line1\nline2 \\"q\\" \\\\"\n').encode())
        n = ps.nodes[0]
        self.assertEqual(n["groups"], ["b", "a"])
        self.assertEqual(n["props"][0][1], ("str", 'line1\nline2 "q" \\'))

    def test_override_sections(self):
        ps = parse_tscn(load_text(os.path.join(R01, "examples", "sources", "mini_parent_with_instances.tscn.txt")))
        ov = [n for n in ps.nodes if n["override_of"]]
        self.assertEqual([(n["ordinal"], n["override_of"]) for n in ov], [(3, ("RingsB", "FieldRing01"))])


def load_text(p):
    with open(p, "rb") as fh:
        return fh.read()


class TestResources(ScratchCase):
    def _scene(self, text, unit="xprimeray.tests.res", table="asi-class-r1.0-candidate"):
        d = self.sub()
        corpus = make_corpus(d, [(unit, "src/r.tscn.txt", "src/r.asi.sidecar.json", None)], table=table)
        write(os.path.join(d, "src", "r.tscn.txt"), text)

        def run():
            mint_into(corpus, unit)
            return generate(Corpus(corpus), unit, schema_validator())[0]
        return run

    def test_T_RES_1_supported_classes_and_shared_material(self):
        rings = load_json(os.path.join(TOOL, "inventories", "decorative_field_rings.inventory.json"))
        mats = [r for r in rings["resources"] if r["record"]["class"] == "StandardMaterial3D"]
        self.assertEqual(len(mats), 1)
        holders = [r for r in rings["resources"] if r["record"]["props"].get("material", {}).get("v") == mats[0]["digest"]]
        self.assertEqual(len(holders), 3)
        g = load_json(os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json"))
        self.assertEqual(sorted(r["record"]["class"] for r in g["resources"]),
                         ["BoxMesh", "BoxShape3D", "SphereMesh", "SphereShape3D"])
        doc = self._scene(HEAD + '[sub_resource type="StandardMaterial3D" id="m"]\ntransparency = 1\nshading_mode = 0\n\n'
                          '[sub_resource type="BoxMesh" id="b"]\nmaterial = SubResource("m")\nsubdivide_width = 2\n\n'
                          '[node name="Root" type="Node3D"]\n\n[node name="M" type="MeshInstance3D" parent="."]\n'
                          'mesh = SubResource("b")\n')()
        m = next(r for r in doc["resources"] if r["record"]["class"] == "StandardMaterial3D")
        self.assertEqual(m["record"]["props"]["transparency"],
                         {"t": "enum", "enum": "BaseMaterial3D.Transparency", "v": "TRANSPARENCY_ALPHA"})

    def test_T_RES_2_edited_record_and_missing_record(self):
        doc = load_json(os.path.join(R01, "examples", "A_mini_scientific.inventory.json"))
        f = copy.deepcopy(doc)
        next(r for r in f["resources"] if r["record"]["class"] == "SphereShape3D")["record"]["props"]["radius"]["v"] = "f32:3f19999a"
        self.assertRefuses("RESOURCE_HASH_MISMATCH", validate_document, f, None, None, False)
        f = copy.deepcopy(doc)
        f["resources"] = [r for r in f["resources"] if r["record"]["class"] != "SphereShape3D"]
        self.assertRefuses("RESOURCE_HASH_UNVERIFIABLE", validate_document, f, None, None, False)

    def test_T_RES_3_resource_refusals(self):
        node = '[node name="Root" type="Node3D"]\n\n[node name="B" type="StaticBody3D" parent="."]\n\n' \
               '[node name="S" type="CollisionShape3D" parent="B"]\nshape = SubResource("s")\n'
        self.assertRefuses("DANGLING_RESOURCE", self._scene(HEAD + node))
        self.assertRefuses("DEPENDENCY_CYCLE", self._scene(
            HEAD + '[sub_resource type="BoxMesh" id="a"]\nmaterial = SubResource("a")\n\n' + ROOT))
        self.assertRefuses("UNSUPPORTED_RESOURCE", self._scene(HEAD + '[sub_resource type="CapsuleShape3D" id="s"]\n\n' + node))
        self.assertRefuses("UNSUPPORTED_RESOURCE_PROPERTY", self._scene(
            HEAD + '[sub_resource type="StandardMaterial3D" id="m"]\nalbedo_texture = SubResource("t")\n\n' + ROOT))
        self.assertRefuses("UNSUPPORTED_RESOURCE", self._scene(HEAD + '[sub_resource type="ShaderMaterial" id="m"]\n\n' + ROOT))
        self.assertRefuses("UNSUPPORTED_RESOURCE_PROPERTY", self._scene(
            HEAD + '[sub_resource type="StandardMaterial3D" id="m"]\ntransparency = 9\n\n' + ROOT))
        self.assertRefuses("UNSUPPORTED_RESOURCE_PROPERTY", self._scene(
            HEAD + '[sub_resource type="BoxShape3D" id="m"]\nresource_name = "x"\n\n' + ROOT))
        self.assertRefuses("UNSUPPORTED_RESOURCE", self._scene(
            HEAD + '[ext_resource type="Texture2D" path="res://a.png" id="1"]\n\n' + ROOT))

    def test_T_RES_3_external_uid_validation(self):
        # R1 validates tracked Script UID sidecars and refuses claims that do
        # not match. PackedScene UID resolution remains unsupported.
        script_node = ROOT + '\n[node name="F" type="Node3D" parent="."]\nscript = ExtResource("1")\n'
        src = HEAD + '[ext_resource type="Script" uid="uid://vmh5vusla1nv" path="res://FieldSource3D.cs" id="1"]\n\n'
        self._scene(src + script_node)()
        for uid in ("uid://stale_claim", "uid://mismatched_claim"):
            src = HEAD + '[ext_resource type="Script" uid="%s" path="res://FieldSource3D.cs" id="1"]\n\n' % uid
            e = self.assertRefuses("UNSUPPORTED_RESOURCE", self._scene(src + script_node))
            self.assertIn("does not match", e.detail)
        packed = HEAD + '[ext_resource type="PackedScene" uid="uid://packed_claim" path="res://a.tscn" id="1"]\n\n' + ROOT
        self.assertRefuses("UNSUPPORTED_RESOURCE", self._scene(packed))

    def test_T_RES_4_curve_refused_everywhere(self):
        self.assertEqual(CAPABILITIES["curve_resource"], "unsupported")
        curve = '[sub_resource type="Curve" id="c"]\n_data = [Vector2(0, 0), 0.0, 0.0, 0, 0]\npoint_count = 1\n\n'
        # 1. any Curve sub_resource in a source, referenced or not (parser does not read the _data layout)
        e = self.assertRefuses("UNSUPPORTED_RESOURCE", build_resources,
                               [{"type": "Curve", "id": "c", "props": [], "line": 3}], "x")
        self.assertIn("curve_resource=unsupported", e.detail)
        # 2. FieldSource3D.CustomCurve = SubResource(Curve)
        src = HEAD + '[ext_resource type="Script" path="res://FieldSource3D.cs" id="1"]\n\n' \
            '[sub_resource type="Curve" id="c"]\n\n' + ROOT + \
            '\n[node name="F" type="Node3D" parent="."]\nscript = ExtResource("1")\nCurveType = 4\n' \
            'CustomCurve = SubResource("c")\n'
        self.assertRefuses("UNSUPPORTED_RESOURCE", self._scene(src))
        # 3. a hand-authored, schema-valid inventory carrying a Curve record
        doc = load_json(os.path.join(R01, "examples", "A_mini_scientific.inventory.json"))
        rec = {"class": "Curve", "props": {"points": [{"position_x": "f32:00000000", "position_y": "f32:00000000",
                                                      "left_tangent": "f32:00000000", "right_tangent": "f32:00000000",
                                                      "left_mode": "TANGENT_FREE", "right_mode": "TANGENT_FREE"}]}}
        from asi_cj1 import D
        doc["resources"].append({"digest": D("resource", rec), "record": rec,
                                 "locators": [{"kind": "sub_resource", "file": "x", "id": "c"}]})
        self.assertEqual(schema_validator().errors(doc), [])
        e = self.assertRefuses("UNSUPPORTED_RESOURCE", validate_document, doc, None, None, False)
        self.assertIn("Curve", e.detail)
        del curve


if __name__ == "__main__":
    unittest.main()
