"""T-CLS-1..3 and the N-03 table gate: frozen tables equal mechanical re-extraction from pinned blobs."""
import json
import os
import shutil
import unittest

from asi_test_support import (REPO, TOOL, Corpus, ScratchCase, generate, make_corpus, mint_into, read,
                              schema_validator, sha256_hex, write)
import asi_classes as C
from asi_cj1 import git_blob_id
from asi_validate import validate_inventory_bytes

HEAD = '[gd_scene format=3]\n\n[ext_resource type="Script" path="res://FieldSource3D.cs" id="1"]\n' \
       '[ext_resource type="Script" path="res://RayBeamRenderer.cs" id="2"]\n\n[node name="Root" type="Node3D"]\n\n'
FS = '[node name="F" type="Node3D" parent="."]\nscript = ExtResource("1")\n'
RBR = '[node name="R" type="Node3D" parent="."]\nscript = ExtResource("2")\n'

# The class sets published with SCENE-ID-R0.1 (validation/r0_1_offline_check.py TABLE), restated for the gate.
PUBLISHED_DRAFT = {
    "godot45.Node3D": {"transform": ["hierarchy"], "position": ["hierarchy"], "rotation": ["hierarchy"],
                       "scale": ["hierarchy"], "rotation_order": ["hierarchy"], "rotation_edit_mode": ["hierarchy"],
                       "visible": ["integration"]},
    "godot45.StaticBody3D+": {"collision_layer": ["contact", "transport"], "collision_mask": ["transport"]},
    "godot45.CollisionShape3D+": {"shape": ["contact", "transport"], "disabled": ["contact", "transport"]},
    "godot45.MeshInstance3D+": {"visible": ["integration", "presentation"], "mesh": ["observation", "presentation"],
                                "material_override": ["observation", "presentation"],
                                "material_overlay": ["observation", "presentation"],
                                "surface_material_override/0": ["observation", "presentation"],
                                "cast_shadow": ["presentation"]},
    "godot45.Camera3D+": {k: ["instrument"] for k in ("current", "fov", "near", "far", "projection", "keep_aspect")},
}


class TestTables(unittest.TestCase):
    def test_table_file_pin(self):
        data = read(C.TABLES_FILE)
        self.assertNotEqual(C.TABLES_SHA256, "__PIN_PENDING__", "asi_class_tables.json must be pinned")
        self.assertEqual(sha256_hex(data), C.TABLES_SHA256)

    def test_T_CLS_2_mechanical_facts_match_pinned_blobs(self):
        t = C.load_tables()
        counts = {"script.FieldSource3D": 85, "script.RayBeamRenderer": 77}
        for tid in (C.DRAFT_TABLE, C.CANDIDATE_TABLE):
            for pid, p in t["tables"][tid]["profiles"].items():
                if not p.get("script_path"):
                    continue
                for pin in [p["script_pin"]] + p["dependency_pins"]:
                    data = read(os.path.join(REPO, *pin["path"].split("/")))
                    self.assertEqual((git_blob_id(data), sha256_hex(data)), (pin["git_blob"], pin["sha256"]), pin["path"])
                text = read(os.path.join(REPO, p["script_pin"]["path"])).decode("utf-8")
                ex = C.extract_exports(text)
                self.assertEqual(len(ex), counts[pid], pid)
                self.assertEqual(p["export_count"], counts[pid])
                for name, typ, attr, default, line in ex:
                    s = p["properties"][name]
                    self.assertEqual((s["declared_type"], s["export_attr"], s["default_text"], s["decl"]),
                                     (typ, attr, default, f"{p['script_pin']['path']}:{line}"), (pid, name))
                    self.assertTrue(s["classes"] and s["basis"], (pid, name))
                    if s["type"] == "enum":
                        self.assertIn(s["enum"], t["enums"])
                names = {e[0] for e in ex} | set(C.TRANSFORM_PROPS) | {"visible"}
                self.assertEqual(set(p["properties"]), names, pid)
        self.assertEqual(sorted(C.script_profile_for(C.CANDIDATE_TABLE, s) for s in
                                ("res://FieldSource3D.cs", "res://RayBeamRenderer.cs")),
                         ["script.FieldSource3D", "script.RayBeamRenderer"])
        self.assertIsNone(C.script_profile_for(C.DRAFT_TABLE, "res://RayBeamRenderer.cs"))

    def test_enum_tables_match_sources(self):
        t = C.load_tables()
        for src, ns in (("RendererCore/Fields/FieldModels.cs", "RendererCore.Fields"),
                        ("RendererCore/Config/ResearchModeConfig.cs", "RendererCore.Config"),
                        ("FieldSource3D.cs", "FieldSource3D"), ("RayBeamRenderer.cs", "RayBeamRenderer")):
            for name, members in C.extract_enums(read(os.path.join(REPO, src)).decode("utf-8")).items():
                e = t["enums"][f"{ns}.{name}"]
                for m, v in members:
                    self.assertTrue(e["names"].get(str(v)) == m or e["aliases"].get(m) == e["names"][str(v)], (ns, name, m))
        self.assertEqual(t["enums"]["RendererCore.Config.TransportModel"]["aliases"],
                         {"Metric_Adapter_EffectiveMedium": "Hybrid_Research"})

    def test_draft_table_equals_published_class_sets(self):
        base = PUBLISHED_DRAFT["godot45.Node3D"]
        for pid, extra in PUBLISHED_DRAFT.items():
            p = pid.rstrip("+")
            want = dict(base, **extra) if pid.endswith("+") else base
            got = {k: v["classes"] for k, v in C.table(C.DRAFT_TABLE)["profiles"][p]["properties"].items()}
            self.assertEqual(got, want, p)
        fs = C.table(C.DRAFT_TABLE)["profiles"]["script.FieldSource3D"]["properties"]
        by_class = {}
        for k, v in fs.items():
            by_class.setdefault(tuple(v["classes"]), set()).add(k)
        self.assertEqual(len(by_class[("transport",)]), 33)
        self.assertEqual(len(by_class[("presentation",)]), 42)
        self.assertEqual(by_class[("derived_noncanonical",)], set(C.FS_DERIVED))
        self.assertEqual(by_class[("alias",)], set(C.FS_ALIASES))
        self.assertEqual(by_class[("editor_action",)], {"ApplyAcademicDefaults"})
        self.assertEqual(by_class[("integration",)], {"ShowLegacyControls", "visible"})
        self.assertEqual(fs, C.table(C.CANDIDATE_TABLE)["profiles"]["script.FieldSource3D"]["properties"])

    def test_candidate_rbr_and_camera_tables(self):
        r = C.table(C.CANDIDATE_TABLE)["profiles"]["script.RayBeamRenderer"]["properties"]
        exports = {k: v for k, v in r.items() if v["decl"]}
        self.assertEqual(len(exports), 77)
        self.assertEqual({k for k, v in exports.items() if v["classes"] == ["alias"]}, {"UpdateRayDebugEveryFrame"})
        integration = {"DebugEveryNRays", "DebugHotkeysEnabled", "DebugMaxRejectPrints", "DebugRender",
                       "DebugSetBillboardRejects", "DerivativeAwareLogMetrics", "DiagnosticsTransportTraceOptIn",
                       "DiagnosticsVerbosity", "DiagnosticsVerbosityPreference"}
        self.assertEqual({k for k, v in exports.items() if v["classes"] == ["integration"]}, integration)
        self.assertTrue(all(not exports[k]["conservative"] for k in integration))
        self.assertTrue(all(v["classes"] == ["instrument"] and v["conservative"] for k, v in exports.items()
                            if k not in integration | {"UpdateRayDebugEveryFrame"}))
        self.assertFalse([k for k, v in r.items() if v["type"].startswith("unsupported")])
        cam = C.table(C.CANDIDATE_TABLE)["profiles"]["godot45.Camera3D"]["properties"]
        self.assertEqual(len(cam), 7 + 15)
        self.assertEqual(cam["doppler_tracking"]["classes"], ["integration"])
        self.assertFalse(cam["doppler_tracking"]["conservative"])
        self.assertEqual(C.table_status(C.CANDIDATE_TABLE), "candidate_unreviewed_n03")
        self.assertEqual(C.table_status(C.DRAFT_TABLE), "frozen_as_published_r0_1")


class TestClassificationRefusals(ScratchCase):
    def _gen(self, body, table="asi-class-r1.0-candidate", project_root=None):
        d = self.sub()
        corpus = make_corpus(d, [("xprimeray.tests.cls", "src/c.tscn.txt", "src/c.asi.sidecar.json", None)], table=table)
        if project_root:
            m = json.loads(read(corpus))
            m["project_root"] = project_root
            write(corpus, json.dumps(m))
        write(os.path.join(d, "src", "c.tscn.txt"), HEAD + body)

        def run():
            mint_into(corpus, "xprimeray.tests.cls")
            return generate(Corpus(corpus), "xprimeray.tests.cls", schema_validator())
        return run

    def test_T_CLS_1_unknown_property_levels(self):
        self.assertRefuses("UNCLASSIFIED_PROPERTY", self._gen(FS + "NewExport = 1\n"))
        self.assertRefuses("UNCLASSIFIED_PROPERTY", self._gen('[node name="M" type="MeshInstance3D" parent="."]\n'
                                                              'skeleton = NodePath("..")\n'))
        self.assertRefuses("UNCLASSIFIED_PROPERTY", self._gen('[node name="C" type="Camera3D" parent="."]\n'
                                                              'cull_mask = 3\n', table="asi-class-r0.1-draft"))
        self._gen('[node name="C" type="Camera3D" parent="."]\ncull_mask = 3\n')()  # classified in the candidate

    def test_T_CLS_3_editor_action_and_aliases(self):
        self.assertRefuses("EDITOR_ACTION_STORED", self._gen(FS + "ApplyAcademicDefaults = true\n"))
        self.assertRefuses("ALIAS_CONFLICT", self._gen(FS + "DebugLineWidth = 2.0\nDebugVizLineWidth = 3.0\n"))
        self.assertRefuses("ALIAS_CONFLICT", self._gen(RBR + "UpdateEveryFrame = false\nUpdateRayDebugEveryFrame = true\n"))

    def test_declared_types_not_lexical(self):
        doc, _ = self._gen(FS + "Amp = 2\nModeFlags = 3\nTransportModel = 0\n" + RBR + "StepsPerRay = 64\nBendScale = 1\n")()
        f = next(e for e in doc["entities"] if e["label"] == "F")["properties"]
        self.assertEqual(f["Amp"], {"t": "float", "v": "f32:40000000"})
        self.assertEqual(f["ModeFlags"], {"t": "int", "v": 3})
        self.assertEqual(f["TransportModel"], {"t": "enum", "enum": "RendererCore.Config.TransportModel", "v": "GRIN_Optical"})
        self.assertRefuses("UNSUPPORTED_CONSTRUCT", self._gen(RBR + "StepsPerRay = 64.5\n"))
        self.assertRefuses("UNSUPPORTED_CONSTRUCT", self._gen(FS + "ModeFlags = -1\n"))  # uint range
        self.assertRefuses("UNSUPPORTED_CONSTRUCT", self._gen(FS + "ShapeType = 7\n"))  # no enum name

    def test_unsupported_types_and_research_and_temporal(self):
        self.assertRefuses("UNSUPPORTED_CONSTRUCT", self._gen('[node name="C" type="Camera3D" parent="."]\n'
                                                              'frustum_offset = Vector2(0, 0)\n'))
        rep_notices = []
        d = self.sub()
        corpus = make_corpus(d, [("xprimeray.tests.cls", "src/c.tscn.txt", "src/c.asi.sidecar.json", None)])
        write(os.path.join(d, "src", "c.tscn.txt"), HEAD + FS + "TransportModel = 1\n")
        mint_into(corpus, "xprimeray.tests.cls")
        generate(Corpus(corpus), "xprimeray.tests.cls", schema_validator(), rep_notices)
        self.assertEqual([n["code"] for n in rep_notices], ["RESEARCH_MODEL"])
        txt = '[gd_scene format=3]\n\n[ext_resource type="Script" path="res://Fixtures/AtomicEigenmodeFieldSource3D.cs" ' \
              'id="1"]\n\n[node name="Root" type="Node3D"]\n\n' + FS
        d = self.sub()
        corpus = make_corpus(d, [("xprimeray.tests.cls", "src/c.tscn.txt", "src/c.asi.sidecar.json", None)])
        write(os.path.join(d, "src", "c.tscn.txt"), txt)
        self.assertRefuses("TEMPORAL_UNSUPPORTED", mint_into, corpus, "xprimeray.tests.cls")
        self.assertRefuses("UNSUPPORTED_CONSTRUCT", self._gen(RBR, table="asi-class-r0.1-draft"))

    def test_T_CLS_2_stale_script_blob(self):
        proj = self.sub()
        for rel in ("FieldSource3D.cs", "RendererCore/Fields/FieldModels.cs", "RendererCore/Config/ResearchModeConfig.cs"):
            write(os.path.join(proj, *rel.split("/")), read(os.path.join(REPO, *rel.split("/"))))
        run = self._gen(FS + "Amp = 2.0\n", project_root=proj)
        run()  # fresh copy: pins hold
        fp = os.path.join(proj, "FieldSource3D.cs")
        write(fp, read(fp).replace(b"public float Amp { get; set; } = 1.00f;", b"public float Amp { get; set; } = 1.50f;"))
        self.assertRefuses("TYPE_PROFILE_STALE", self._gen(FS + "Amp = 2.0\n", project_root=proj))
        dep = os.path.join(proj, "RendererCore", "Config", "ResearchModeConfig.cs")
        shutil.copyfile(os.path.join(REPO, "FieldSource3D.cs"), fp)
        write(dep, read(dep) + b"\n")
        self.assertRefuses("TYPE_PROFILE_STALE", self._gen(FS + "Amp = 2.0\n", project_root=proj))

    def test_validate_refuses_stale_profile_for_existing_inventory(self):
        """A committed inventory stops validating when the script blob it pins changes."""
        proj = self.sub()
        for rel in ("FieldSource3D.cs", "RendererCore/Fields/FieldModels.cs", "RendererCore/Config/ResearchModeConfig.cs",
                    "RayBeamRenderer.cs", "src/XPrimeRay.Diagnostics/DiagnosticVerbosity.cs",
                    "src/XPrimeRay.Diagnostics/DiagnosticVerbosityPreference.cs"):
            write(os.path.join(proj, *rel.split("/")), read(os.path.join(REPO, *rel.split("/"))))
        for rel in ("FieldSource3D.cs.uid", "RayBeamRenderer.cs.uid"):
            write(os.path.join(proj, rel), read(os.path.join(REPO, rel)))
        from asi_test_support import copy_real_corpus
        corpus = copy_real_corpus(self.sub())
        m = json.loads(read(corpus))
        m["project_root"] = proj
        write(corpus, json.dumps(m))
        inv = os.path.join(TOOL, "inventories", "fixture_grin_basic_visual.inventory.json")
        validate_inventory_bytes(read(inv), Corpus(corpus))
        rb = os.path.join(proj, "RayBeamRenderer.cs")
        write(rb, read(rb) + b"// drift\n")
        self.assertRefuses("TYPE_PROFILE_STALE", validate_inventory_bytes, read(inv), Corpus(corpus))


if __name__ == "__main__":
    unittest.main()
