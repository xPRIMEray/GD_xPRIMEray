"""T-INST-1..5 (instancing), T-EDIT E1..E10 and T-AUTH-2 real-fixture equivalents."""
import copy
import os

from asi_test_support import (FIX, R01, UNIT_A, UNIT_B, UNIT_C, UNIT_G, Corpus, ScratchCase, changed,
                              copy_example_corpus, copy_real_corpus, digests_of, generate, load_json, make_corpus,
                              mint_into, pretty, read, rebind, schema_validator, write)
from asi_validate import document_graph, validate_inventory_bytes

RINGS = read(os.path.join(FIX, "author_r1", "DecorativeFieldRings.tscn.txt")).decode("utf-8")
RINGS_RES = "res://Experiences/Authoring/DecorativeFieldRings.tscn"


def parent_scene(res, n=1, extra=""):
    s = f'[gd_scene format=3]\n\n[ext_resource type="PackedScene" path="{res}" id="1"]\n\n[node name="Root" type="Node3D"]\n'
    for i in range(n):
        s += f'\n[node name="I{i}" parent="." instance=ExtResource("1")]\nposition = Vector3({i}, 0, 0)\n'
    return s + extra


class Instancing(ScratchCase):
    def build(self, units, texts):
        """units: [(id, rel, res_path)], texts: {rel: text}. Mints every sidecar (inner units first)."""
        d = self.sub()
        corpus = make_corpus(d, [(u, rel, rel + ".asi.sidecar.json", res) for u, rel, res in units])
        for rel, t in texts.items():
            write(os.path.join(d, *rel.split("/")), t)
        for u, _, _ in units:
            mint_into(corpus, u)
        return corpus

    def three_level(self, extra_top=""):
        return self.build([("t.rings", "r.tscn.txt", RINGS_RES), ("t.mid", "m.tscn.txt", "res://m.tscn"),
                           ("t.top", "t.tscn.txt", None)],
                          {"r.tscn.txt": RINGS, "m.tscn.txt": parent_scene(RINGS_RES),
                           "t.tscn.txt": parent_scene("res://m.tscn", 2, extra_top)})

    def test_T_INST_2_nested_keys_and_placement(self):
        corpus = self.three_level()
        doc, _ = generate(Corpus(corpus), "t.top", schema_validator())
        validate_inventory_bytes(pretty(doc), Corpus(corpus))
        rings = [x for x in doc["expanded_entities"] if x["unit"] == "t.rings"]
        self.assertEqual(len(rings), 8)
        self.assertTrue(all(x["key"].count("/") == 2 for x in rings))
        reg = {}

        def ud(u):
            if u not in reg:
                reg[u], _ = generate(Corpus(corpus), u, schema_validator())
            return reg[u]
        g = {n["key"]: n for n in document_graph(doc, ud)}
        leaf = next(x for x in rings if x["kind"] == "visual")
        chain, cur = [], g[leaf["key"]]
        while cur:
            chain.append(cur["unit"])
            cur = g.get(cur["parent"])
        self.assertEqual(chain, ["t.rings", "t.rings", "t.mid", "t.top"])

    def test_T_INST_3_repeated_instances_and_override_isolation(self):
        base_corpus = self.three_level()
        base, _ = generate(Corpus(base_corpus), "t.top", schema_validator())
        ov = '\n[node name="FieldRing01" parent="I1/I0"]\nrotation = Vector3(1, 2, 3)\n'
        # editable-child path through a nested instance is outside the R1 profile
        self.assertRefuses("UNSUPPORTED_CONSTRUCT", lambda: generate(Corpus(self.three_level(ov)), "t.top", schema_validator()))
        corpus = self.build([("t.rings", "r.tscn.txt", RINGS_RES), ("t.top", "t.tscn.txt", None)],
                            {"r.tscn.txt": RINGS, "t.tscn.txt": parent_scene(RINGS_RES, 2)})
        a, _ = generate(Corpus(corpus), "t.top", schema_validator())
        keys = [x["key"] for x in a["expanded_entities"]]
        self.assertEqual(len(keys), len(set(keys)))
        top = os.path.join(os.path.dirname(corpus), "t.tscn.txt")
        rebind(corpus, "t.top", read(top).decode() + '\n[node name="FieldRing01" parent="I1"]\nrotation = Vector3(1, 2, 3)\n')
        b, _ = generate(Corpus(corpus), "t.top", schema_validator())
        diff = {x["key"] for x, y in zip(a["expanded_entities"], b["expanded_entities"]) if x["roles"] != y["roles"]}
        over = [y for y in b["expanded_entities"] if y["overridden"] == ["rotation"]]
        self.assertEqual(diff, {over[0]["key"]})
        self.assertEqual(a["instances"][0]["unit"]["pins"], b["instances"][1]["unit"]["pins"])
        self.assertEqual(changed(a["digests"], b["digests"]), {"scene_presentation_sha256", "scene_hierarchy_sha256"})
        del base

    def test_T_INST_4_pins_missing_cycle_depth(self):
        corpus = self.build([("t.rings", "r.tscn.txt", RINGS_RES), ("t.top", "t.tscn.txt", None)],
                            {"r.tscn.txt": RINGS, "t.tscn.txt": parent_scene(RINGS_RES, 1)})
        doc, _ = generate(Corpus(corpus), "t.top", schema_validator())
        pins = doc["instances"][0]["unit"]["pins"]
        self.assertEqual(len(pins), 8)
        for k in pins:
            f = copy.deepcopy(doc)
            v = f["instances"][0]["unit"]["pins"][k]
            f["instances"][0]["unit"]["pins"][k] = v[:-1] + ("0" if v[-1] != "0" else "1")
            self.assertRefuses("STALE_DEPENDENCY_PIN", validate_inventory_bytes, pretty(f), Corpus(corpus))
        m = load_json(corpus)
        m["units"] = [u for u in m["units"] if u["scene_unit_id"] != "t.rings"]
        write(corpus, pretty(m))
        self.assertRefuses("MISSING_SCENE_UNIT", generate, Corpus(corpus), "t.top", schema_validator())
        cyc = self.build([("t.x", "x.tscn.txt", "res://x.tscn"), ("t.y", "y.tscn.txt", "res://y.tscn")],
                         {"x.tscn.txt": parent_scene("res://y.tscn"), "y.tscn.txt": parent_scene("res://x.tscn")})
        self.assertRefuses("INSTANCE_CYCLE", generate, Corpus(cyc), "t.x", schema_validator())
        self.assertRefuses("INSTANCE_CYCLE", generate, Corpus(self.build(
            [("t.s", "s.tscn.txt", "res://s.tscn")], {"s.tscn.txt": parent_scene("res://s.tscn")})), "t.s")

        def chain(n):
            units = [(f"t.u{i}", f"u{i}.tscn.txt", f"res://u{i}.tscn") for i in range(n)]
            texts = {f"u{i}.tscn.txt": parent_scene(f"res://u{i + 1}.tscn") for i in range(n - 1)}
            texts[f"u{n - 1}.tscn.txt"] = '[gd_scene format=3]\n\n[node name="Leaf" type="Node3D"]\n'
            return self.build(units, texts)
        generate(Corpus(chain(16)), "t.u0", schema_validator())  # 16 units deep: accepted
        self.assertRefuses("INSTANCE_DEPTH_EXCEEDED", generate, Corpus(chain(17)), "t.u0", schema_validator())

    def test_T_INST_5_override_refusals(self):
        def top(extra):
            return self.build([("t.rings", "r.tscn.txt", RINGS_RES), ("t.top", "t.tscn.txt", None)],
                              {"r.tscn.txt": RINGS, "t.tscn.txt": parent_scene(RINGS_RES, 1, extra)})
        cases = {
            "UNKNOWN_OVERRIDE_PROPERTY": '\n[node name="FieldRing00" parent="I0"]\ncollision_layer = 1\n',
            "OVERRIDE_TYPE_MISMATCH": '\n[node name="FieldRing00" parent="I0"]\nrotation = 1.0\n',
            "DANGLING_OVERRIDE_TARGET": '\n[node name="Nope" parent="I0"]\nvisible = false\n',
        }
        for code, extra in cases.items():
            self.assertRefuses(code, generate, Corpus(top(extra)), "t.top", schema_validator())
        self.assertRefuses("UNSUPPORTED_CONSTRUCT", top, '\n[node name="New" type="Node3D" parent="I0"]\n')


class TestEditMatrix(ScratchCase):
    """E1..E10 on the R0.1 example sources, through explicit reconciliation; expectations from the R0.1 record."""
    MATRIX = {c["case"]: set(c["changed"]) for c in load_json(os.path.join(R01, "examples", "EDIT_SENSITIVITY_MATRIX.json"))["cases"]}

    def run_case(self, case, unit, edit, path_map=None):
        corpus = copy_example_corpus(self.sub())
        c = Corpus(corpus)
        before = digests_of(corpus, unit)
        text = read(c.abspath(c.unit(unit)["source"])).decode("utf-8")
        new = edit(text)
        self.assertNotEqual(new, text, case)
        rebind(corpus, unit, new, path_map)
        after = digests_of(corpus, unit)
        self.assertEqual(changed(before, after), self.MATRIX[case], case)
        self.assertNotEqual(before["inventory_document_sha256"], after["inventory_document_sha256"], case)

    def test_E1_to_E10(self):
        dotb = {"dot_b": "background_screen/dot_b", "dot_b/MeshInstance3D": "background_screen/dot_b/MeshInstance3D",
                "dot_b/CollisionShape3D": "background_screen/dot_b/CollisionShape3D"}
        ren = {"dot_b": "dot_c", "dot_b/MeshInstance3D": "dot_c/MeshInstance3D", "dot_b/CollisionShape3D": "dot_c/CollisionShape3D"}
        self.run_case("E1", UNIT_A, lambda t: t.replace("Amp = 1.25", "Amp = 1.5"))
        self.run_case("E2", UNIT_A, lambda t: t.replace("albedo_color = Color(0.9,", "albedo_color = Color(0.8,"))
        self.run_case("E3", UNIT_A, lambda t: t.replace("roughness = 0.6", "roughness = 0.7"))
        self.run_case("E4", UNIT_A, lambda t: t.replace('[node name="dot_b" type="StaticBody3D" parent="."',
                                                        '[node name="dot_b" type="StaticBody3D" parent="background_screen"')
                      .replace('parent="dot_b"', 'parent="background_screen/dot_b"'), dotb)
        self.run_case("E5", UNIT_A, lambda t: t.replace('name="dot_b"', 'name="dot_c"').replace('parent="dot_b"', 'parent="dot_c"'), ren)
        self.run_case("E6", UNIT_A, lambda t: t.replace("fov = 42.0", "fov = 40.0"))
        self.run_case("E7", UNIT_A, lambda t: t.replace("1.4, 3, 0, -18)\n", "1.4, 3, 0, -18)\ncollision_layer = 0\n"))
        self.run_case("E8", UNIT_B, lambda t: t.replace("Color(0.207843, 0.847059, 1, 1)", "Color(0.9, 0.2, 0.1, 1)"))
        self.run_case("E9", UNIT_B, lambda t: t.replace("position = Vector3(0, 2.5, -1)", "position = Vector3(0, 3, -1)"))
        self.run_case("E10", UNIT_C, lambda t: t.replace("Vector3(1.5707964, 0.5, 0.18)", "Vector3(1.5707964, 0.6, 0.18)"))


class TestRealFixtureEdits(ScratchCase):
    """T-AUTH-2 on the real scientific fixture: only the classified domains change."""
    CASES = [
        ("field Amp stored", lambda t: t.replace('script = ExtResource("1_field")\n', 'script = ExtResource("1_field")\nAmp = 1.5\n'),
         {"scene_transport_sha256", "scene_scientific_sha256"}),
        ("camera fov", lambda t: t.replace("fov = 42.0", "fov = 40.0"), {"scene_instrument_sha256", "scene_scientific_sha256"}),
        ("camera near", lambda t: t.replace("near = 0.01", "near = 0.02"), {"scene_instrument_sha256", "scene_scientific_sha256"}),
        ("backdrop BoxMesh size (observation-view input)", lambda t: t.replace(
            '[sub_resource type="BoxMesh" id="BoxMesh_backdrop"]\nsize = Vector3(28, 18, 0.25)',
            '[sub_resource type="BoxMesh" id="BoxMesh_backdrop"]\nsize = Vector3(28, 18, 0.5)'),
         {"scene_observation_sha256", "scene_presentation_sha256"}),
        ("dot SphereMesh radius (not an observation input)", lambda t: t.replace(
            '[sub_resource type="SphereMesh" id="SphereMesh_dot"]\nradius = 0.55', '[sub_resource type="SphereMesh" id="SphereMesh_dot"]\nradius = 0.6'),
         {"scene_presentation_sha256"}),
        ("dot collision_layer 0", lambda t: t.replace("1.4, 0, 0, -18)\n", "1.4, 0, 0, -18)\ncollision_layer = 0\n"),
         {"scene_transport_sha256", "scene_contact_sha256", "scene_scientific_sha256"}),
        ("renderer StepsPerRay", lambda t: t.replace("StepsPerRay = 350", "StepsPerRay = 300"),
         {"scene_instrument_sha256", "scene_scientific_sha256"}),
        ("renderer visible (integration)", lambda t: t.replace("visible = false\n", "visible = true\n"),
         {"scene_integration_sha256"}),
        ("field derived string (document only)", lambda t: t.replace("edge_ramp=1 (disabled)", "edge_ramp=1 (off)"), set()),
        ("field debug viz (presentation)", lambda t: t.replace('script = ExtResource("1_field")\n',
                                                              'script = ExtResource("1_field")\nDebugVizEnabled = false\n'),
         {"scene_presentation_sha256"}),
    ]

    def test_T_AUTH_2_real_fixture(self):
        for name, edit, want in self.CASES:
            corpus = copy_real_corpus(self.sub())
            c = Corpus(corpus)
            before = digests_of(corpus, UNIT_G)
            text = read(c.abspath(c.unit(UNIT_G)["source"])).decode("utf-8")
            new = edit(text)
            self.assertNotEqual(new, text, name)
            rebind(corpus, UNIT_G, new)
            after = digests_of(corpus, UNIT_G)
            self.assertEqual(changed(before, after), want, name)
            self.assertNotEqual(before["inventory_document_sha256"], after["inventory_document_sha256"], name)

    def test_rings_edits_never_introduce_scientific_roles(self):
        for edit in (lambda t: t.replace("Color(0.207843, 0.847059, 1, 1)", "Color(0.9, 0.2, 0.1, 1)"),
                     lambda t: t.replace("rotation = Vector3(1.5707964, 0.35, 0.18)", "rotation = Vector3(1.2, 0.35, 0.18)")):
            corpus = copy_real_corpus(self.sub())
            c = Corpus(corpus)
            before = digests_of(corpus, UNIT_B)
            rebind(corpus, UNIT_B, edit(read(c.abspath(c.unit(UNIT_B)["source"])).decode("utf-8")))
            after = digests_of(corpus, UNIT_B)
            self.assertTrue(changed(before, after) <= {"scene_presentation_sha256", "scene_hierarchy_sha256",
                                                       "scene_integration_sha256"})
            doc, _ = generate(Corpus(corpus), UNIT_B, schema_validator())
            self.assertTrue(all(set(e["roles"]) <= {"presentation"} for e in doc["entities"]))
