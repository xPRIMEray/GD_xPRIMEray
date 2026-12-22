"""HUD registry S0 test suite (Python stdlib unittest; no Godot).

Positive tests run against the real tree. Every negative control (NC) mutates a temporary mirror of the
closure sources (never the worktree) and asserts that the targeted check fails; each NC also asserts that its
mutation actually changed the input, so a no-op control cannot pass silently.

Runtime-dependent tests read a recorded runtime conformance JSON (HUD_RUNTIME_JSON) and skip if it is absent.

Usage: python -m unittest discover -s tools/hud_registry/tests -v      (from the repo root)
   or: python tools/hud_registry/tests/test_hud_registry.py [-v]
Environment: HUD_REPO_ROOT (default: three levels up), HUD_RUNTIME_JSON, HUD_R03_PATCH_DIR, HUD_S4_PATCH
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.abspath(os.environ.get("HUD_REPO_ROOT", os.path.join(TOOLS, "..", "..")))
sys.path.insert(0, TOOLS)
import analyze_identity  # noqa: E402
import build_registry  # noqa: E402
import closure  # noqa: E402
import conformance  # noqa: E402
import crosscheck  # noqa: E402
import extract  # noqa: E402
import literal_only  # noqa: E402
import passivity  # noqa: E402
import runtime_check  # noqa: E402
import validate  # noqa: E402

ANN_PATH = os.path.join(TOOLS, "annotations.json")
REG_PATH = os.path.join(TOOLS, "generated", "control_registry.json")
SURF_PATH = os.path.join(TOOLS, "help_surfaces.json")
SCHEMA_PATH = os.path.join(TOOLS, "registry_schema.json")

_FACTS = None
_REG = None


def facts_doc():
    global _FACTS
    if _FACTS is None:
        _FACTS = extract.extract(ROOT)
    return _FACTS


def registry():
    global _REG
    if _REG is None:
        _REG = json.load(open(REG_PATH, encoding="utf-8"))
    return _REG


def annotations():
    return json.load(open(ANN_PATH, encoding="utf-8"))


class Mirror:
    """Temporary copy of every source the registry was generated from, plus project.godot."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="hudreg_nc_")
        for rel in registry()["generated_from"]["sources"]:
            dst = os.path.join(self.dir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(ROOT, rel), dst)
        return self

    def edit(self, rel, old, new, count=1):
        p = os.path.join(self.dir, rel)
        text = open(p, encoding="utf-8").read().replace("\r\n", "\n")
        assert text.count(old) >= 1, f"NC fixture: {old!r} not found in {rel}"
        out = text.replace(old, new, count)
        assert out != text, "NC fixture made no change"
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(out)

    def write(self, rel, text):
        p = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def __exit__(self, *a):
        shutil.rmtree(self.dir, ignore_errors=True)


def fact(doc, script, code, **kw):
    out = [f for f in doc["facts"] if f["script"] == script and f["input"]["code"] == code and build_registry.effective(f)
           and all(f.get(k) == v for k, v in kw.items())]
    return out


def control(reg, cid):
    return next(e for e in reg["controls"] if e["control_id"] == cid)


def kinds(findings):
    return {f["kind"] for f in findings}


# ------------------------------------------------------------------ closure / scene isolation

class TestClosure(unittest.TestCase):
    def test_scene_closures_and_isolation(self):
        cl = closure.compute(ROOT)["closure"]
        wb, gal = cl["workbench"], cl["gallery"]
        for s in ["UI/ObservatoryWorkbench.gd", "Transport/FilmController.gd", "GrinFilmCamera.cs", "RayBeamRenderer.cs",
                  "Transport/TransportChamberOrchestrator.gd", "Transport/FieldDialController.gd", "FreeFlyCamera.cs"]:
            self.assertTrue(wb[s]["eager"], s)
        self.assertFalse(wb["UI/PixelLifeInspector.gd"]["eager"], "Pixel Life must be lazy")
        for s in ["UI/ObservatoryWorkbench.gd", "Transport/TransportChamberOrchestrator.gd", "Transport/FieldDialController.gd",
                  "UI/PixelLifeInspector.gd", "FreeFlyCamera.cs"]:
            self.assertNotIn(s, gal, f"scene isolation: {s} must not be in the Gallery closure")
        self.assertIn(["UI/SceneNavigator.gd", "ObservatoryWorkbench.tscn"], closure.compute(ROOT)["navigates"]["gallery"])

    def test_nc_preload_enters_closure(self):
        with Mirror() as m:
            m.edit("Experiences/SuspendedPortalGalleryController.gd", 'const SCENE_NAVIGATOR := preload("res://UI/SceneNavigator.gd")',
                   'const SCENE_NAVIGATOR := preload("res://UI/SceneNavigator.gd")\nconst _NC := preload("res://UI/PixelLifeInspector.tscn")')
            gal = closure.compute(m.dir)["closure"]["gallery"]
            self.assertIn("UI/PixelLifeInspector.gd", gal)

    def test_inherited_handler_is_extracted(self):
        with Mirror() as m:
            m.write("UI/ZncBase.gd", "extends Node\n\nfunc _unhandled_input(event: InputEvent) -> void:\n"
                    "\tif event is InputEventKey and event.pressed and event.keycode == KEY_J:\n"
                    "\t\tget_viewport().set_input_as_handled()\n")
            m.write("UI/ZncChild.gd", 'extends "res://UI/ZncBase.gd"\n')
            m.edit("Experiences/SuspendedPortalGalleryController.gd", 'const SCENE_NAVIGATOR := preload("res://UI/SceneNavigator.gd")',
                   'const SCENE_NAVIGATOR := preload("res://UI/SceneNavigator.gd")\nconst _NC := preload("res://UI/ZncChild.gd")')
            doc = extract.extract(m.dir)
            self.assertIn("UI/ZncBase.gd", doc["closure"]["gallery"])
            self.assertTrue(fact(doc, "UI/ZncBase.gd", "KEY_J"))


# ------------------------------------------------------------------ extraction semantics

class TestExtraction(unittest.TestCase):
    def test_phases(self):
        d = facts_doc()
        self.assertEqual({f["phase"] for f in fact(d, "UI/ObservatoryWorkbench.gd", "KEY_I")}, {"input"})
        self.assertEqual({f["phase"] for f in fact(d, "UI/PixelLifeInspector.gd", "KEY_U")}, {"unhandled_key_input"})
        self.assertEqual({f["phase"] for f in fact(d, "GrinFilmCamera.cs", "KEY_P")}, {"unhandled_input"})
        self.assertEqual({f["phase"] for f in fact(d, "Transport/TransportChamberPlayer.gd", "move_forward")}, {"poll:_physics_process"})
        self.assertEqual({f["phase"] for f in fact(d, "FreeFlyCamera.cs", "move_sprint")}, {"poll:_PhysicsProcess"})
        self.assertEqual({f["phase"] for f in fact(d, "UI/PixelLifeInspector.gd", "MOUSE_BUTTON_LEFT")}, {"gui_input(signal)"})
        po = d["phase_order"]
        self.assertLess(po.index("unhandled_key_input"), po.index("unhandled_input"))
        self.assertLess(po.index("input"), po.index("gui_input"))

    def test_modifiers(self):
        d = facts_doc()
        q = [f for f in fact(d, "GrinFilmCamera.cs", "KEY_Q") if "HandleProbeViewKeyInput" in " ".join(f["calls"])]
        self.assertTrue(q)
        self.assertEqual((q[0]["modifiers"]["shift"], q[0]["modifiers"]["ctrl"], q[0]["modifiers"]["alt"]), ("alters", "alters", "forbidden"))
        p = [f for f in fact(d, "GrinFilmCamera.cs", "KEY_P") if f["propagation"] == "consumed"][0]
        self.assertEqual((p["modifiers"]["shift"], p["modifiers"]["ctrl"], p["modifiers"]["alt"]), ("ignored", "forbidden", "forbidden"))
        self.assertTrue([f for f in fact(d, "GrinFilmCamera.cs", "KEY_P") if f["modifiers"]["ctrl"] == "required"
                         and f["propagation"] == "not_consumed"], "Ctrl+P must be extracted as not handled")
        ctrl_left = [f for f in fact(d, "UI/PixelLifeInspector.gd", "KEY_LEFT") if f["modifiers"]["ctrl"] == "required"]
        self.assertTrue(ctrl_left and "_move_focused_pixel" in ctrl_left[0]["calls"])
        plain_left = [f for f in fact(d, "UI/PixelLifeInspector.gd", "KEY_LEFT") if f["modifiers"]["ctrl"] == "forbidden"]
        self.assertEqual(plain_left[0]["modifiers"]["shift"], "alters")
        self.assertEqual(fact(d, "Experiences/SuspendedPortalGalleryController.gd", "KEY_F10")[0]["modifiers"]["shift"], "alters")

    def test_press_release_echo(self):
        d = facts_doc()
        self.assertEqual({f["press"] for f in fact(d, "Transport/FieldDialController.gd", "KEY_COMMA")}, {"press", "release"})
        self.assertEqual({f["echo"] for f in fact(d, "UI/PixelLifeInspector.gd", "KEY_UP")}, {"accepted"})
        self.assertEqual({f["echo"] for f in fact(d, "UI/PixelLifeInspector.gd", "KEY_U")}, {"rejected"})
        self.assertEqual({f["echo"] for f in fact(d, "Transport/FilmController.gd", "KEY_G")}, {"rejected"})
        u_echo = [f for f in d["facts"] if f["script"] == "UI/PixelLifeInspector.gd" and f["input"]["code"] == "KEY_U" and f["echo"] == "only"]
        self.assertTrue(u_echo and u_echo[0]["propagation"] == "not_consumed", "U key repeat is not consumed")

    def test_propagation(self):
        d = facts_doc()
        self.assertEqual({f["propagation"] for f in fact(d, "Transport/FilmController.gd", "KEY_G")}, {"consumed"})
        self.assertEqual({f["propagation"] for f in fact(d, "RayBeamRenderer.cs", "KEY_F1")}, {"not_consumed"})
        self.assertEqual({f["propagation"] for f in fact(d, "GrinFilmCamera.cs", "KEY_F6")}, {"consumed", "not_consumed"})
        esc = fact(d, "Experiences/SuspendedPortalGalleryController.gd", "KEY_ESCAPE")
        self.assertTrue(all(f["propagation"] == "consumed" for f in esc
                            if {"atom": "get_tree().current_scene == self", "polarity": True} in f["state_conditions"]))
        noop = [f for f in d["facts"] if f["script"] == "Experiences/SuspendedPortalGalleryController.gd" and f["input"]["code"] == "KEY_ESCAPE"
                and {"atom": "get_tree().current_scene == self", "polarity": False} in f["state_conditions"]]
        self.assertTrue(noop and noop[0]["propagation"] == "not_consumed")

    def test_ui_cancel_and_freefly(self):
        d = facts_doc()
        uc = fact(d, "FreeFlyCamera.cs", "ui_cancel")
        self.assertTrue(uc)
        self.assertEqual({(f["input"]["kind"], f["press"], f["echo"], f["propagation"]) for f in uc},
                         {("action_event", "press", "rejected", "not_consumed")})
        self.assertTrue(all({"atom": "InputEnabled", "polarity": True} in f["state_conditions"] for f in uc))
        polls = {f["input"]["code"] for f in d["facts"] if f["script"] == "FreeFlyCamera.cs" and f["phase"] == "poll:_PhysicsProcess"}
        self.assertEqual(polls, {"move_forward", "move_backward", "move_left", "move_right", "move_up", "move_down", "move_sprint"})

    def test_effect_gates_follow_dynamic_calls(self):
        d = facts_doc()
        q = [f for f in fact(d, "GrinFilmCamera.cs", "KEY_Q") if "dyn:HandleProbeViewKeyInput" in f["calls"]][0]
        gates = {(g.get("resolved"), gg["condition"]) for g in q["effect_gates"] if g.get("resolved") for gg in g["guards"]}
        self.assertIn(("Transport/FilmController.gd::HandleProbeViewInput", "not _input_enabled"), gates)

    def test_no_complex_and_no_unresolved(self):
        s = facts_doc()["summary"]
        self.assertEqual(s["complex_conditions"], 0)
        self.assertEqual(s["unresolved_dynamic_calls"], [])


# ------------------------------------------------------------------ independent cross-check

class TestCrosscheck(unittest.TestCase):
    def run_cc(self, doc):
        with tempfile.TemporaryDirectory() as td:
            fp = os.path.join(td, "facts.json")
            json.dump(doc, open(fp, "w", encoding="utf-8"))
            out = os.path.join(td, "cc.json")
            rc = crosscheck.main(["crosscheck.py", ROOT, fp, "--json", out])
            return rc, json.load(open(out, encoding="utf-8"))

    def test_pass_on_tree(self):
        rc, rep = self.run_cc(facts_doc())
        self.assertEqual(rc, 0)
        self.assertEqual({f["kind"] for f in rep["findings"]}, {"UNBOUND_ACTION"})

    def test_nc_missing_literal(self):
        doc = copy.deepcopy(facts_doc())
        before = len(doc["facts"])
        doc["facts"] = [f for f in doc["facts"] if not (f["script"] == "Transport/FilmController.gd" and f["input"]["code"] == "KEY_N")]
        self.assertLess(len(doc["facts"]), before)
        rc, rep = self.run_cc(doc)
        self.assertEqual(rc, 1)
        self.assertIn(("MISSING_LITERAL", "KEY_N"), {(f["kind"], f.get("literal")) for f in rep["findings"]})

    def test_nc_missing_function(self):
        doc = copy.deepcopy(facts_doc())
        before = len(doc["facts"])
        doc["facts"] = [f for f in doc["facts"] if f["function"] != "_on_ledger_input"]
        self.assertLess(len(doc["facts"]), before)
        rc, rep = self.run_cc(doc)
        self.assertIn("MISSING_FUNCTION", {f["kind"] for f in rep["findings"]})

    def test_nc_missing_route(self):
        doc = copy.deepcopy(facts_doc())
        before = len(doc["gui_routes"])
        doc["gui_routes"] = [r for r in doc["gui_routes"] if r["source"] != "_probe_profile_option"]
        self.assertLess(len(doc["gui_routes"]), before)
        rc, rep = self.run_cc(doc)
        self.assertIn("MISSING_ROUTE", {f["kind"] for f in rep["findings"]})

    def test_nc_const_key_not_dispatched(self):
        doc = copy.deepcopy(facts_doc())
        before = len(doc["facts"])
        doc["facts"] = [f for f in doc["facts"] if not (f["script"] == "GrinFilmCamera.cs" and f["input"]["code"] == "KEY_F8")]
        self.assertLess(len(doc["facts"]), before)
        rc, rep = self.run_cc(doc)
        self.assertIn(("MISSING_LITERAL", "KEY_F8"), {(f["kind"], f.get("literal")) for f in rep["findings"]})


# ------------------------------------------------------------------ registry builder

class TestRegistry(unittest.TestCase):
    def build(self, root, ann=None):
        return build_registry.build(root, ann if ann is not None else annotations())

    def test_build_pass_and_deterministic(self):
        reg1, f1, _, _ = self.build(ROOT)
        reg2, f2, _, _ = self.build(ROOT)
        self.assertEqual(f1, [])
        self.assertEqual(build_registry.canon(reg1), build_registry.canon(reg2))
        self.assertEqual(build_registry.canon(reg1), open(REG_PATH, encoding="utf-8").read(), "REG-GEN: committed registry is stale")

    def test_every_effective_fact_registered(self):
        reg = registry()
        eff = [f for f in facts_doc()["facts"] if build_registry.effective(f)]
        self.assertEqual(reg["summary"]["facts_registered"], len({f["anchor_sha256"] for f in eff}))
        self.assertEqual(len({f["anchor_sha256"] for f in eff}), len(eff), "anchors must be unique per effective fact")

    def test_status_matrix(self):
        reg = registry()
        st = lambda cid, ctx: control(reg, cid)["status_by_context"][ctx]["status"]
        for cid in ["film.profile.cycle", "film.field_structure.toggle", "chamber.telemetry.tab", "chamber.optical_only.o",
                    "renderer.debug.f1", "renderer.debug.f2", "workbench.pixel_life.toggle"]:
            for ctx in ["workbench.inspect", "workbench.pixel_life"]:
                self.assertEqual(st(cid, ctx), "ACTIVE", (cid, ctx))
        for cid in ["film.live.toggle", "film.probe_view.q", "film.shading.cycle", "film.opacity.down", "film.opacity.up",
                    "workbench.presentation.h", "player.locomotion.v", "player.move.wasd", "player.move.sprint", "player.look.mouse",
                    "field.dial.step", "field.dial.preset"]:
            for ctx in ["workbench.inspect", "workbench.pixel_life"]:
                self.assertEqual(st(cid, ctx), "SUSPENDED", (cid, ctx))
        for cid in ["film.macro.f6", "film.macro.f10", "legacy_camera.mouse_toggle", "legacy_camera.move"]:
            self.assertEqual(st(cid, "workbench.explore"), "DISABLED", cid)
        self.assertEqual(st("legacy_camera.move_vertical", "workbench.explore"), "UNBOUND")
        self.assertEqual(st("renderer.debug.f1", "gallery.instrument"), "DISABLED")
        self.assertEqual(st("pixel_life.row.up_down", "workbench.explore"), "ABSENT")
        self.assertEqual(st("pixel_life.row.up_down", "workbench.pixel_life"), "ACTIVE")
        self.assertEqual(st("workbench.pixel_life.toggle", "workbench.text_focus"), "SUSPENDED")

    def test_nc_anchor_stale_after_source_edit(self):
        with Mirror() as m:
            m.edit("Transport/FilmController.gd", "\t\t\t\tcycle_shading_mode()\n", "\t\t\t\tcycle_shading_mode()\n\t\t\t\t_update_status()\n")
            _, findings, _, _ = self.build(m.dir)
            self.assertIn(("REG-ANCHOR", "film.shading.cycle"), {(f["kind"], f["control"]) for f in findings})

    def test_nc_setter_mismatch(self):
        ann = annotations()
        c = next(c for c in ann["controls"] if c["control_id"] == "film.shading.cycle")
        c["invoked_setter"] = "set_opacity"
        _, findings, _, _ = self.build(ROOT, ann)
        self.assertIn(("REG-CONSIST", "film.shading.cycle"), {(f["kind"], f["control"]) for f in findings})

    def test_nc_unregistered_new_handler(self):
        with Mirror() as m:
            m.edit("Transport/FilmController.gd", "\t\t\tKEY_N:\n", "\t\t\tKEY_J:\n\t\t\t\tcycle_shading_mode()\n"
                   "\t\t\t\tget_viewport().set_input_as_handled()\n\t\t\tKEY_N:\n")
            _, findings, _, _ = self.build(m.dir)
            self.assertTrue(any(f["kind"] == "REG-COVER" and "KEY_J" in f["detail"] for f in findings))

    def test_nc_missing_state_atom(self):
        ann = annotations()
        del ann["state_atoms"]["Transport/FilmController.gd::_input_enabled"]
        _, findings, _, _ = self.build(ROOT, ann)
        self.assertTrue(any(f["kind"] == "REG-COVER" and "FilmController.gd::_input_enabled" in f["detail"] for f in findings))

    def test_nc_unacknowledged_unbound_action(self):
        ann = annotations()
        ann["acknowledged_findings"] = [a for a in ann["acknowledged_findings"] if a.get("action") != "move_up"]
        _, findings, _, _ = self.build(ROOT, ann)
        self.assertTrue(any(f["kind"] == "REG-COVER" and "move_up" in f["detail"] for f in findings))

    def test_nc_gate_no_longer_extracted(self):
        with Mirror() as m:
            m.edit("Transport/FilmController.gd", "func HandleProbeViewInput(reverse: bool, replace_completed: bool) -> bool:\n\tif not _input_enabled:",
                   "func HandleProbeViewInput(reverse: bool, replace_completed: bool) -> bool:\n\tif false and not _input_enabled:")
            _, findings, _, _ = self.build(m.dir)
            self.assertTrue(any(f["kind"] == "REG-ANCHOR" and "effect gate not extracted" in f["detail"] for f in findings))

    def test_nc_reg_gen_detects_stale_file(self):
        with tempfile.TemporaryDirectory() as td:
            stale = os.path.join(td, "reg.json")
            text = open(REG_PATH, encoding="utf-8").read()
            mutated = text.replace('"ACTIVE"', '"SUSPENDED"', 1)
            self.assertNotEqual(mutated, text)
            open(stale, "w", encoding="utf-8", newline="\n").write(mutated)
            reg, _, _, _ = self.build(ROOT)
            self.assertNotEqual(build_registry.canon(reg), open(stale, encoding="utf-8").read())


# ------------------------------------------------------------------ schema and source hashes

class TestValidate(unittest.TestCase):
    def schema(self):
        return json.load(open(SCHEMA_PATH, encoding="utf-8"))

    def test_schema_and_hashes_pass(self):
        reg = registry()
        self.assertEqual(validate.validate(reg, self.schema(), self.schema()), [])
        self.assertEqual(validate.source_hash_errors(ROOT, reg), [])

    def test_git_blob_ids_match_git(self):
        import subprocess
        reg = registry()
        for rel in ["UI/ObservatoryWorkbench.gd", "GrinFilmCamera.cs", "project.godot"]:
            git = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD:" + rel], capture_output=True, text=True).stdout.strip()
            self.assertEqual(reg["generated_from"]["sources"][rel]["git_blob_sha1"], git, rel)

    def test_nc_schema(self):
        reg = copy.deepcopy(registry())
        reg["controls"][0]["status_by_context"]["workbench.explore"]["status"] = "MAYBE"
        del reg["controls"][1]["authoritative_state_owner"]
        errs = validate.validate(reg, self.schema(), self.schema())
        self.assertTrue(any("MAYBE" in e for e in errs) and any("authoritative_state_owner" in e for e in errs))

    def test_nc_source_hash(self):
        with Mirror() as m:
            m.edit("Transport/FilmController.gd", "extends", "# nc\nextends")
            errs = validate.source_hash_errors(m.dir, registry())
            self.assertTrue(any("Transport/FilmController.gd" in e for e in errs))


# ------------------------------------------------------------------ help conformance

R03 = os.environ.get("HUD_R03_PATCH_DIR", "")
S4R = os.environ.get("HUD_S4_PATCH", "")


class TestConformance(unittest.TestCase):
    def spec(self):
        return json.load(open(SURF_PATH, encoding="utf-8"))

    def codes(self, results, sid):
        return {f[0] for r in results if r["surface"] == sid for f in r["findings"]}

    def test_baseline_fails_on_known_defects(self):
        res = conformance.run(ROOT, registry(), self.spec())
        self.assertEqual(self.codes(res, "wb.card.inspect"), {"CONF-COMPLETE", "CONF-REQUIRE"})
        self.assertIn("CONF-TRUTH", self.codes(res, "gal.truth.full"))
        self.assertEqual(self.codes(res, "pl.title"), {"CONF-COMPLETE", "CONF-REQUIRE"})
        self.assertEqual(self.codes(res, "wb.card.normal"), set())

    @unittest.skipUnless(R03 and S4R, "HUD_R03_PATCH_DIR / HUD_S4_PATCH not set")
    def test_r1_slices_pass(self):
        patches = [os.path.join(R03, p) for p in sorted(os.listdir(R03)) if p.startswith(("R1_S1", "R1_S2", "R1_S3"))] + [S4R]
        res = conformance.run(ROOT, registry(), self.spec(), patches)
        self.assertEqual([f for r in res for f in r["findings"]], [])

    @unittest.skipUnless(R03, "HUD_R03_PATCH_DIR not set")
    def test_r03_s4_fails_revised_requirement(self):
        res = conformance.run(ROOT, registry(), self.spec(), [os.path.join(R03, "R1_S4_PixelLifeInspector.gd.patch")])
        self.assertEqual(self.codes(res, "pl.title"), {"CONF-COMPLETE", "CONF-REQUIRE"})

    def _card(self, text):
        s = next(x for x in self.spec()["surfaces"] if x["id"] == "wb.card.inspect")
        return {f[0] for f in conformance.check_surface(s, text, registry(), self.spec())[0]}

    def test_nc_pixel_life_title(self):
        s = next(x for x in self.spec()["surfaces"] if x["id"] == "pl.title")
        good = ("PIXEL LIFE · INSPECT · recorded transport events (provisional observation) · I / Esc close\n"
                "Scene shortcuts stay active: P F Tab O L F1/F2\nP: selected profile for LIVE + next acquisition · this seal unchanged")
        chk = lambda t: {f[0] for f in conformance.check_surface(s, t, registry(), self.spec())[0]}
        self.assertEqual(chk(good), set())
        self.assertIn("CONF-COMPLETE", chk(good.replace(" Tab", "")))
        self.assertIn("CONF-REQUIRE", chk(good.replace("Scene shortcuts stay active", "Shortcuts")))
        self.assertIn("CONF-REQUIRE", chk(good.replace(" · this seal unchanged", "")))
        self.assertIn("CONF-TRUTH", chk(good.replace("F1/F2", "F1/F2 G")))

    def test_nc_card(self):
        good = ("Inspect · still active: P Profile · F Field · Tab · O · L · F1/F2\nI Pixel Life · P: LIVE + next acquisition · seal kept\n"
                "Suspended until Esc: G · Q · N · [ / ] · H · V · WASD · Mouse\nShift · , . 0 1")
        self.assertEqual(self._card(good), set())
        self.assertIn("CONF-COMPLETE", self._card(good.replace(" · Tab", "")))
        self.assertIn("CONF-TRUTH", self._card(good.replace("Suspended until Esc: G · ", "G · Suspended until Esc: ")))
        self.assertIn("CONF-TRUTH", self._card(good.replace("Mouse\n", "Mouse · P\n")))
        self.assertIn("CONF-REQUIRE", self._card(good.replace(" · seal kept", "")))


# ------------------------------------------------------------------ literal-only boundary

class TestLiteralOnly(unittest.TestCase):
    SRC = 'extends Node\n\nfunc a() -> String:\n\treturn "x"\n\nfunc b() -> String:\n\treturn "y"\n'

    def test_rules(self):
        lo = literal_only.literal_only
        self.assertTrue(lo(self.SRC, self.SRC.replace('"x"', '"x2"'), "a")[0])
        self.assertFalse(lo(self.SRC, self.SRC, "a")[0], "no change is not a slice")
        self.assertFalse(lo(self.SRC, self.SRC.replace('"y"', '"y2"'), "a")[0], "string in another function")
        self.assertFalse(lo(self.SRC, self.SRC.replace("\nfunc a", '\nconst _U: Array[Dictionary] = [{"id": "x"}]\n\nfunc a'), "a")[0],
                         "never-read const (the F-1 construct)")
        self.assertFalse(lo(self.SRC, self.SRC + "\nstatic func h() -> String:\n\treturn \"\"\n", "a")[0], "added func")
        self.assertFalse(lo(self.SRC, self.SRC.replace("func a(", "func a2("), "a")[0], "identifier")
        self.assertFalse(lo(self.SRC, self.SRC.replace("extends Node", "extends Node # c"), "a")[0], "comment")

    @unittest.skipUnless(R03 and S4R, "HUD_R03_PATCH_DIR / HUD_S4_PATCH not set")
    def test_slices_are_literal_only(self):
        for name, rel, fn in [("R1_S1_InstrumentStatusCard.gd.patch", "UI/InstrumentStatusCard.gd", "_secondary_control_reference"),
                              ("R1_S2_TransportChamberOrchestrator.gd.patch", "Transport/TransportChamberOrchestrator.gd", "_on_locomotion_mode_changed"),
                              ("R1_S3_SuspendedPortalGalleryController.gd.patch", "Experiences/SuspendedPortalGalleryController.gd", "_update_presentation_hud")]:
            ok, why = literal_only.check(ROOT, os.path.join(R03, name), rel, fn)
            self.assertTrue(ok, (name, why))
        ok, why = literal_only.check(ROOT, S4R, "UI/PixelLifeInspector.gd", "_render")
        self.assertTrue(ok, why)

    def test_nc_patch_touching_two_files(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "two.patch")
            open(p, "w", encoding="utf-8").write("--- a/UI/A.gd\n+++ b/UI/A.gd\n@@ -1 +1 @@\n-x\n+y\n--- a/UI/B.gd\n+++ b/UI/B.gd\n@@ -1 +1 @@\n-x\n+y\n")
            ok, why = literal_only.check(ROOT, p, "UI/A.gd", "f")
            self.assertFalse(ok)
            self.assertIn("BND-1", why)


# ------------------------------------------------------------------ runtime conformance comparison

RT = os.environ.get("HUD_RUNTIME_JSON", "")


@unittest.skipUnless(RT and os.path.exists(RT), "HUD_RUNTIME_JSON not set")
class TestRuntimeCheck(unittest.TestCase):
    def run_rc(self, reg=None, ann=None, rt=None):
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for name, obj, default in [("reg", reg, REG_PATH), ("ann", ann, ANN_PATH), ("rt", rt, RT)]:
                if obj is None:
                    paths.append(default)
                else:
                    p = os.path.join(td, name + ".json")
                    json.dump(obj, open(p, "w", encoding="utf-8"))
                    paths.append(p)
            ccp = os.path.join(td, "cc.json")
            fp = os.path.join(td, "facts.json")
            json.dump(facts_doc(), open(fp, "w", encoding="utf-8"))
            crosscheck.main(["crosscheck.py", ROOT, fp, "--json", ccp])
            out = os.path.join(td, "out.json")
            rc = runtime_check.main(["runtime_check.py", *paths, ccp, "--json", out])
            return rc, json.load(open(out, encoding="utf-8"))

    def test_pass(self):
        rc, rep = self.run_rc()
        self.assertEqual(rc, 0, rep["findings"])
        self.assertGreater(rep["checks"], 200)

    def test_nc_status_claims_suspended_but_acts(self):
        reg = copy.deepcopy(registry())
        control(reg, "film.field_structure.toggle")["status_by_context"]["workbench.inspect"]["status"] = "SUSPENDED"
        rc, rep = self.run_rc(reg=reg)
        self.assertIn("RB-1", {f["check"] for f in rep["findings"]})

    def test_nc_propagation(self):
        reg = copy.deepcopy(registry())
        control(reg, "renderer.debug.f1")["propagation"] = "consumed"
        rc, rep = self.run_rc(reg=reg)
        self.assertIn("RB-3", {f["check"] for f in rep["findings"]})

    def test_nc_gate_variable(self):
        ann = annotations()
        ann["state_atoms"]["Transport/FilmController.gd::_input_enabled"]["values"]["workbench.inspect"] = True
        rc, rep = self.run_rc(ann=ann)
        self.assertIn("RC-2", {f["check"] for f in rep["findings"]})

    def test_nc_missing_phase_handler(self):
        reg = copy.deepcopy(registry())
        for e in reg["controls"]:
            e["handlers"] = [h for h in e["handlers"] if h["script"] != "Transport/TransportChamberOrchestrator.gd"]
        rc, rep = self.run_rc(reg=reg)
        self.assertIn("RC-1", {f["check"] for f in rep["findings"]})

    def test_nc_out_of_closure_script_live(self):
        rt = json.load(open(RT, encoding="utf-8"))
        rt["contexts"]["workbench.explore"]["census"].append({"path": "/root/X", "script": "res://GrinObserveDemoHud.cs", "input": False,
            "unhandled_input": True, "unhandled_key_input": False, "shortcut_input": False, "physics_process": False,
            "process": False, "visible_in_tree": None, "vars": {}, "signals": []})
        rc, rep = self.run_rc(rt=rt)
        self.assertTrue({"RC-1", "RC-3"} <= {f["check"] for f in rep["findings"]})


# ------------------------------------------------------------------ identity analyzer

def synth_run(ids, epoch, k1="film", scene="res://S.tscn", cps=None):
    return {"failed": False, "pre_formal": {"scene": scene, "field_epoch": epoch, "field_digest": "d",
            "groups": {"g": [{"path": f"/root/n{i}", "instance_id": x} for i, x in enumerate(ids)]}},
            "formal": {"complete": True, "film_image_sha256": k1, "field_epoch": epoch}, "final_scene": scene,
            "checkpoints": cps or []}


def synth_history(b_runs, c_runs):
    grp = {"B": [], "C": []}
    for g, runs in (("B", b_runs), ("C", c_runs)):
        for i, d in enumerate(runs):
            grp[g].append({"meta": {"run_id": f"X_{g}{i}"}, "doc": d})
    return analyze_identity.analyze_history("HX", grp)


class TestIdentityAnalyzer(unittest.TestCase):
    V = 1 << 24

    def ids(self, v0, slots=(5, 6, 7)):
        return [((v0 + k) << 24) | s for k, s in enumerate(slots)]

    def test_repeatable_pass(self):
        r = synth_history([synth_run(self.ids(100), 1)] * 3, [synth_run(self.ids(100), 1)] * 3)
        self.assertEqual(r["verdict"], "PASS-STRICT")

    def test_nc_repeatable_shift_fails(self):
        r = synth_history([synth_run(self.ids(100), 1)] * 3, [synth_run(self.ids(99), 2)] * 3)
        self.assertEqual(r["verdict"], "FAIL")

    def test_nc_k1_difference_fails(self):
        r = synth_history([synth_run(self.ids(100), 1)] * 3, [synth_run(self.ids(100), 1, k1="other")] * 3)
        self.assertEqual(r["verdict"], "FAIL")

    def test_nonrepeatable_is_unqualified_not_pass(self):
        b = [synth_run(self.ids(100), 1), synth_run(self.ids(101), 2), synth_run(self.ids(100), 1)]
        r = synth_history(b, [synth_run(self.ids(100), 1)] * 3)
        self.assertEqual(r["baseline_class"], "NR-OFFSET")
        self.assertEqual(r["verdict"], "UNQUALIFIED")

    def test_nc_relative_invariant_drift(self):
        b = [synth_run(self.ids(100), 1), synth_run(self.ids(101), 2)]
        c = [synth_run([(100 << 24) | 5, (102 << 24) | 6, (103 << 24) | 7], 3)] * 2
        r = synth_history(b, c)
        self.assertEqual(r["verdict"], "DRIFT-SUSPECT")


# ------------------------------------------------------------------ static passivity / isolation

class TestPassivity(unittest.TestCase):
    def s0_files(self):
        out = []
        for dp, _dn, fns in os.walk(TOOLS):
            if "__pycache__" in dp:
                continue
            out += [os.path.relpath(os.path.join(dp, f), ROOT).replace("\\", "/") for f in fns]
        return out

    def test_tools_gdignored(self):
        self.assertTrue(os.path.exists(os.path.join(ROOT, "tools", ".gdignore")))

    def test_no_production_reference(self):
        for rel in closure.project_sources(ROOT):
            text = open(os.path.join(ROOT, rel), encoding="utf-8", errors="replace").read()
            self.assertNotIn("hud_registry", text, rel)

    def test_no_class_name_autoload_or_uid(self):
        for rel in self.s0_files():
            self.assertFalse(rel.endswith(".uid"), rel)
            if rel.endswith(".gd"):
                self.assertIsNone(re.search(r"^class_name\b", open(os.path.join(ROOT, rel), encoding="utf-8").read(), re.M), rel)
        self.assertNotIn("[autoload]", open(os.path.join(ROOT, "project.godot"), encoding="utf-8").read())

    def test_only_tools_hud_registry_differs_from_head(self):
        import subprocess
        out = subprocess.run(["git", "-C", ROOT, "-c", "core.autocrlf=false", "status", "--porcelain", "--untracked-files=all"],
                             capture_output=True, text=True).stdout.splitlines()
        offending = []
        for line in out:
            path = line[3:]
            if path.startswith("tools/hud_registry/"):
                continue
            if path.endswith(".uid") and line.startswith("??"):
                continue  # editor-generated by the headless import; never committed
            if re.search(r"(^|/)(bin|obj)/", path):
                continue  # tracked build outputs rewritten by dotnet build
            offending.append(line)
        self.assertEqual(offending, [], "candidate tree differs outside tools/hud_registry")


class TestPassivityRawBytes(unittest.TestCase):
    """PAS-FILES / PAS-UID compare raw bytes; DIAG-EOL is a separate diagnostic outside the verdict."""

    SOURCES = ["project.godot", "UI/PixelLifeInspector.gd", "UI/InstrumentStatusCard.gd"]

    def mirror_pair(self):
        tmp = tempfile.mkdtemp(prefix="hud_pas_")
        self.addCleanup(shutil.rmtree, tmp, True)
        roots = []
        for side in ("baseline", "candidate"):
            r = os.path.join(tmp, side)
            for rel in self.SOURCES:
                dst = os.path.join(r, *rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(os.path.join(ROOT, *rel.split("/")), dst)
            with open(os.path.join(r, "UI", "PixelLifeInspector.gd.uid"), "wb") as fh:
                fh.write(b"uid://bhudpassivitync\n")
            os.makedirs(os.path.join(r, "tools"), exist_ok=True)
            open(os.path.join(r, "tools", ".gdignore"), "wb").close()
            roots.append(r)
        return roots

    @staticmethod
    def to_crlf(path):
        with open(path, "rb") as fh:
            raw = fh.read()
        new = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        with open(path, "wb") as fh:
            fh.write(new)
        return raw, new

    def test_identical_mirrors_pass(self):
        b, c = self.mirror_pair()
        r = passivity.compare(b, c)
        self.assertTrue(r["verdict"]["PAS-FILES"])
        self.assertTrue(r["verdict"]["PAS-UID"])
        self.assertEqual(r["DIAG-EOL"]["eol_only_differences"], [])

    def test_nc_eol_only_change_fails_raw_pas_files(self):
        b, c = self.mirror_pair()
        target = "UI/PixelLifeInspector.gd"
        raw, new = self.to_crlf(os.path.join(c, *target.split("/")))
        self.assertNotEqual(raw, new, "NC mutation did not change bytes")
        self.assertEqual(raw.replace(b"\r\n", b"\n"), new.replace(b"\r\n", b"\n"), "NC must change line endings only")
        r = passivity.compare(b, c)
        self.assertFalse(r["verdict"]["PAS-FILES"])
        self.assertEqual(r["PAS-FILES"]["content_differs"], [target])
        self.assertFalse(passivity.inputs_identical(r))
        # the normalized comparison is diagnostic only: it sees no difference, and names the eol-only file
        self.assertEqual(r["DIAG-EOL"]["normalized_files"]["content_differs"], [])
        self.assertEqual(r["DIAG-EOL"]["eol_only_differences"], [target])
        self.assertNotIn("DIAG-EOL", r["verdict"])

    def test_nc_eol_only_change_fails_raw_pas_uid(self):
        b, c = self.mirror_pair()
        target = "UI/PixelLifeInspector.gd.uid"
        raw, new = self.to_crlf(os.path.join(c, *target.split("/")))
        self.assertNotEqual(raw, new, "NC mutation did not change bytes")
        r = passivity.compare(b, c)
        self.assertTrue(r["verdict"]["PAS-FILES"])
        self.assertFalse(r["verdict"]["PAS-UID"])
        self.assertEqual(r["DIAG-EOL"]["eol_only_differences"], [target])
        self.assertFalse(passivity.inputs_identical(r))

    def test_cli_exit_code_fails_on_eol_only_change(self):
        import contextlib
        import io
        b, c = self.mirror_pair()
        self.to_crlf(os.path.join(c, "project.godot"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(passivity.main(["passivity.py", b, c]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2 if "-v" in sys.argv else 1, argv=[sys.argv[0]])
