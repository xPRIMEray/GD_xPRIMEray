"""Classification tables (contract section 4.2) and declared-type value typing.

The tables live in asi_class_tables.json, which is pinned by SHA-256 below. Two table revisions exist:

  asi-class-r0.1-draft       exactly the class sets published with SCENE-ID-R0.1 (used to regenerate the
                             R0.1 examples byte-for-byte, test G-EX-1). Status: frozen as published.
  asi-class-r1.0-candidate   the N-03 candidate: complete Camera3D table, all 77 RayBeamRenderer exports,
                             per-property FieldSource3D citations. Status: UNREVIEWED. Every inventory made
                             with it is UNQUALIFIED until independent review approves the table.

Mechanical facts (export names, C# types, initializer text, declaration lines, enum ordinals) are
re-extracted from the pinned script blobs at test time and must match the frozen table exactly.
Script and enum source blobs are pinned; any drift is TYPE_PROFILE_STALE.
"""
import json
import os
import re
import subprocess

from asi_cj1 import Refusal, f32, git_blob_id, sha256_hex

HERE = os.path.dirname(os.path.abspath(__file__))
TABLES_FILE = os.path.join(HERE, "asi_class_tables.json")
# Pin of asi_class_tables.json. Changing a class assignment changes this pin and needs review.
TABLES_SHA256 = "a193c802340b72aea456741686eca0195abc7d988bb30b9b15b613117c2bba21"

DRAFT_TABLE = "asi-class-r0.1-draft"
CANDIDATE_TABLE = "asi-class-r1.0-candidate"
ENGINE = "godot-4.5"

HIER, INTEG, TRN, CON, OBS, INS, PRE = ("hierarchy", "integration", "transport", "contact", "observation",
                                        "instrument", "presentation")
DERIVED, EDITOR, ALIAS = "derived_noncanonical", "editor_action", "alias"
ROLES = (TRN, CON, OBS, INS, PRE)
TRANSFORM_PROPS = ("transform", "position", "rotation", "scale", "rotation_order", "rotation_edit_mode")
TRS_PROPS = ("position", "rotation", "scale")

SCIENTIFIC_GROUPS = frozenset({"field_sources", "boundary_layer_volumes", "raytrace_geometry", "fixture_geometry",
                               "fixture_source", "fixture_background", "spatial_kernel_excluded",
                               "hermetic_receiver"})
TRANSPORT_GROUPS = frozenset({"field_sources", "raytrace_geometry", "fixture_geometry"})
CONTACT_OWNER_GROUPS = frozenset({"fixture_source", "fixture_background", "spatial_kernel_excluded"})

# Script paths with special refusals (V-27). Matched on the res:// path's basename.
TEMPORAL_SCRIPTS = frozenset({"AtomicEigenmodeFieldSource3D.cs"})
# V-28: research transport models are reported, never upgraded to authority.
RESEARCH_TRANSPORT_MODELS = frozenset({"Metric_NullGeodesic", "Hybrid_Research"})

_cache = {}


def load_tables(verify_pin=True):
    if "t" in _cache:
        return _cache["t"]
    with open(TABLES_FILE, "rb") as fh:
        data = fh.read()
    if verify_pin and sha256_hex(data) != TABLES_SHA256:
        raise Refusal("TYPE_PROFILE_STALE", f"asi_class_tables.json SHA-256 {sha256_hex(data)} != pinned "
                                            f"{TABLES_SHA256}")
    t = json.loads(data.decode("utf-8"))
    _cache["t"] = t
    return t


def table(table_id):
    t = load_tables()
    if table_id not in t["tables"]:
        raise Refusal("UNSUPPORTED_CONSTRUCT", f"unknown classification table {table_id!r}", rule="V-13")
    return t["tables"][table_id]


def table_status(table_id):
    return table(table_id)["status"]


def profile(table_id, profile_id):
    p = table(table_id)["profiles"].get(profile_id)
    if p is None:
        raise Refusal("UNSUPPORTED_CONSTRUCT", f"type profile {profile_id} is not in table {table_id}", rule="V-12")
    return p


def classes_of(table_id, profile_id):
    """{property: set(classes)} for one profile."""
    return {k: set(v["classes"]) for k, v in profile(table_id, profile_id)["properties"].items()}


def alias_target(table_id, profile_id, prop):
    return profile(table_id, profile_id)["properties"][prop].get("alias_of")


def role_inputs(table_id, profile_id, role):
    """Sorted role input names; an alias belongs to every role of its target."""
    props = profile(table_id, profile_id)["properties"]
    out = []
    for name, spec in props.items():
        cls = set(spec["classes"])
        if role in cls or (ALIAS in cls and role in props[spec["alias_of"]]["classes"]):
            out.append(name)
    return sorted(out)


def script_profile_for(table_id, script_res_path):
    for pid, p in table(table_id)["profiles"].items():
        if p.get("script_path") == script_res_path:
            return pid
    return None


def builtin_profile_for(table_id, node_type):
    pid = "godot45." + node_type
    return pid if pid in table(table_id)["profiles"] else None


def enum_names(enum_id):
    e = load_tables()["enums"].get(enum_id)
    if e is None:
        raise Refusal("UNSUPPORTED_CONSTRUCT", f"no enum name table {enum_id!r}")
    return e


def enum_name_for(enum_id, ordinal):
    e = enum_names(enum_id)
    return e["names"].get(str(ordinal))


# ---------------------------------------------------------------------------
# Script pins (TYPE_PROFILE_STALE)
# ---------------------------------------------------------------------------
def check_script_pins(table_id, profile_id, project_root):
    """Verify the script blob and every pinned enum-source blob on disk. Returns the type_profile record."""
    p = profile(table_id, profile_id)
    rec = {"profile_id": profile_id, "engine": ENGINE, "script_path": p.get("script_path"),
           "script_git_blob": None, "script_blob_sha256": None, "classification_table": table_id}
    if not p.get("script_path"):
        return rec
    for pin in [p["script_pin"]] + list(p.get("dependency_pins", [])):
        fp = os.path.join(project_root, pin["path"])
        try:
            with open(fp, "rb") as fh:
                data = fh.read()
        except OSError as e:
            raise Refusal("TYPE_PROFILE_STALE", f"{pin['path']}: unreadable ({e})", rule="V-16")
        if git_blob_id(data) != pin["git_blob"] or sha256_hex(data) != pin["sha256"]:
            raise Refusal("TYPE_PROFILE_STALE", f"{pin['path']}: blob {git_blob_id(data)} != pinned {pin['git_blob']}",
                          rule="V-16")
    rec["script_git_blob"] = p["script_pin"]["git_blob"]
    rec["script_blob_sha256"] = p["script_pin"]["sha256"]
    return rec


# ---------------------------------------------------------------------------
# Typing raw .tscn values by declared type (canonical spec section 5: never by lexical form)
# ---------------------------------------------------------------------------
_INT_RE = re.compile(r"[+-]?[0-9]+")
_INT_RANGES = {"int": (-2 ** 31, 2 ** 31 - 1), "uint": (0, 2 ** 32 - 1), "long": (-2 ** 63, 2 ** 63 - 1),
               "ulong": (0, 2 ** 64 - 1), "short": (-2 ** 15, 2 ** 15 - 1), "ushort": (0, 2 ** 16 - 1),
               "byte": (0, 255), "sbyte": (-128, 127), "engine_int": (-2 ** 63, 2 ** 63 - 1)}


def _num_to_f32(raw, where):
    if raw[0] == "num":
        return f32(raw[1])
    if raw[0] == "ident":
        return f32(raw[1])  # raises NON_FINITE for inf/nan spellings, DECIMAL_SYNTAX otherwise
    raise _mismatch(where, "float", raw)


class TypeMismatch(Exception):
    pass


def _mismatch(where, want, raw):
    return TypeMismatch(f"{where}: declared {want}, found {raw[0]}{'' if raw[0] != 'ctor' else ' ' + raw[1]}")


def type_value(raw, spec, where, subres_digest=None):
    """Convert a raw value AST to a typed value. Raises TypeMismatch (caller maps it to a code) or Refusal."""
    t = spec["type"]
    if t.startswith("unsupported"):
        code = "UNSUPPORTED_RESOURCE" if t == "unsupported_resource" else "UNSUPPORTED_CONSTRUCT"
        raise Refusal(code, f"{where}: stored property has a type outside the R1 profile ({t}: "
                            f"{spec.get('declared_type')})")
    if t == "float":
        return {"t": "float", "v": _num_to_f32(raw, where)}
    if t == "int":
        if raw[0] != "num" or not _INT_RE.fullmatch(raw[1]):
            raise _mismatch(where, "int", raw)
        v = int(raw[1])
        lo, hi = _INT_RANGES.get(spec.get("declared_type") or "engine_int", _INT_RANGES["engine_int"])
        if not lo <= v <= hi or abs(v) > 2 ** 53 - 1:
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"{where}: integer {v} outside the declared range")
        return {"t": "int", "v": v}
    if t == "bool":
        if raw[0] != "bool":
            raise _mismatch(where, "bool", raw)
        return {"t": "bool", "v": raw[1]}
    if t == "string":
        if raw[0] != "str":
            raise _mismatch(where, "string", raw)
        return {"t": "string", "v": raw[1]}
    if t == "NodePath":
        if raw[0] != "ctor" or raw[1] != "NodePath" or len(raw[2]) != 1 or raw[2][0][0] != "str":
            raise _mismatch(where, "NodePath", raw)
        return {"t": "NodePath", "v": raw[2][0][1]}
    if t in ("Vector3", "Color", "Transform3D"):
        n = {"Vector3": 3, "Color": 4, "Transform3D": 12}[t]
        if raw[0] != "ctor" or raw[1] != t:
            raise _mismatch(where, t, raw)
        if len(raw[2]) != n:
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"{where}: {t}(...) with {len(raw[2])} components (R1 needs {n})")
        return {"t": t, "v": [_num_to_f32(a, where) for a in raw[2]]}
    if t == "enum":
        if raw[0] != "num" or not _INT_RE.fullmatch(raw[1]):
            raise _mismatch(where, "enum", raw)
        name = enum_name_for(spec["enum"], int(raw[1]))
        if name is None:
            raise Refusal(spec.get("_unknown_enum_code", "UNSUPPORTED_CONSTRUCT"),
                          f"{where}: ordinal {raw[1]} has no name in {spec['enum']}")
        return {"t": "enum", "enum": spec["enum"], "v": name}
    if t == "resource":
        if raw[0] == "ctor" and raw[1] == "SubResource" and len(raw[2]) == 1 and raw[2][0][0] == "str":
            if subres_digest is None:
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"{where}: SubResource not resolvable here")
            return {"t": "resource", "v": subres_digest(raw[2][0][1])}
        if raw[0] == "ctor" and raw[1] == "ExtResource":
            raise Refusal("UNSUPPORTED_RESOURCE", f"{where}: external resources as property values are outside "
                                                  "the R1 implementation (only Script and PackedScene ext_resources)")
        raise _mismatch(where, "resource", raw)
    raise Refusal("UNSUPPORTED_CONSTRUCT", f"{where}: unknown declared type {t}")


def value_matches_type(value, spec):
    """For overrides recorded in documents: does a typed value have the property's declared type?"""
    t = spec["type"]
    if t.startswith("unsupported"):
        return False
    if value.get("t") != t:
        return False
    if t == "enum":
        return value.get("enum") == spec["enum"] and value.get("v") in enum_names(spec["enum"])["names"].values()
    return True


# ---------------------------------------------------------------------------
# Mechanical C# extraction (used by the table builder and by test T-CLS-2)
# ---------------------------------------------------------------------------
_EXPORT_ATTR = re.compile(r"^\s*\[(Export(?:\([^\]]*\))?)\]\s*(.*)$")
_DECL = re.compile(r"^\s*public\s+(?:override\s+|virtual\s+|new\s+)?([A-Za-z_][\w.<>\[\],]*)\s+([A-Za-z_]\w*)\s*(.*)$")


def extract_exports(text):
    """[(name, declared_type, export_attr, default_text|None, decl_line)] in declaration order."""
    lines = text.split("\n")
    out = []
    i = 0
    while i < len(lines):
        m = _EXPORT_ATTR.match(lines[i])
        if not m:
            i += 1
            continue
        attr, rest = m.group(1), m.group(2)
        j = i
        if not rest.strip():
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            rest = lines[j]
        d = _DECL.match(rest if rest.lstrip().startswith("public") else "    " + rest)
        if not d:
            raise ValueError(f"line {i + 1}: [Export] not followed by a public declaration: {rest!r}")
        typ, name, tail = d.group(1), d.group(2), d.group(3)
        default = None
        tail = tail.strip()
        if tail.startswith("{"):
            close = tail.find("}")
            after = tail[close + 1:].strip() if close >= 0 else ""
            if after.startswith("="):
                default = after[1:].strip().rstrip(";").strip()
        elif tail.startswith("="):
            default = tail[1:].strip().rstrip(";").strip()
        out.append((name, typ, attr, default, j + 1))
        i = j + 1
    return out


_ENUM_HEAD = re.compile(r"^\s*(?:public\s+|internal\s+)?enum\s+([A-Za-z_]\w*)")


def extract_enums(text):
    """{EnumName: [(member, ordinal)]} with implicit increments and alias references resolved."""
    text = text.lstrip("﻿")
    out = {}
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = _ENUM_HEAD.match(lines[i])
        if not m:
            i += 1
            continue
        name = m.group(1)
        body = []
        j = i
        while "{" not in lines[j]:
            j += 1
        j += 1
        while "}" not in lines[j]:
            body.append(lines[j])
            j += 1
        members, nxt, known = [], 0, {}
        for raw in " ".join(re.sub(r"//.*", "", b) for b in body).split(","):
            s = raw.strip()
            if not s:
                continue
            if "=" in s:
                mname, expr = [x.strip() for x in s.split("=", 1)]
                if re.fullmatch(r"-?[0-9]+", expr):
                    val = int(expr)
                elif re.fullmatch(r"1\s*<<\s*([0-9]+)", expr):
                    val = 1 << int(re.fullmatch(r"1\s*<<\s*([0-9]+)", expr).group(1))
                elif expr in known:
                    val = known[expr]
                elif all(p.strip() in known for p in expr.split("|")):
                    val = 0
                    for p in expr.split("|"):
                        val |= known[p.strip()]
                else:
                    raise ValueError(f"enum {name}: unsupported member expression {expr!r}")
            else:
                mname, val = s, nxt
            members.append((mname, val))
            known[mname] = val
            nxt = val + 1
        out[name] = members
        i = j + 1
    return out


def map_csharp_type(declared, enum_lookup):
    """C# declared type -> (asi type, enum id or None)."""
    base = declared.split(".")[-1]
    simple = {"float": "float", "bool": "bool", "string": "string", "NodePath": "NodePath", "Vector3": "Vector3",
              "Color": "Color", "Transform3D": "Transform3D"}
    if declared in simple:
        return simple[declared], None
    if declared in _INT_RANGES:
        return "int", None
    if declared == "Curve":
        return "resource", None
    if base in enum_lookup:
        return "enum", enum_lookup[base]
    return f"unsupported:{declared}", None


def git_read_sites(repo, commit, name, limit=6):
    """Mechanical read-site citations: word matches of `name` in *.cs/*.gd at the pinned commit."""
    try:
        out = subprocess.run(["git", "--no-optional-locks", "-C", repo, "grep", "-n", "-w", "-I", name, commit,
                              "--", "*.cs", "*.gd"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", check=False).stdout
    except OSError:
        return {"count": None, "sites": []}
    sites = []
    for ln in out.splitlines():
        parts = ln.split(":", 3)
        if len(parts) >= 3:
            sites.append(f"{parts[1]}:{parts[2]}")
    return {"count": len(sites), "sites": sites[:limit]}


# ---------------------------------------------------------------------------
# Table builder (developer tool; output reviewed and frozen in asi_class_tables.json)
# ---------------------------------------------------------------------------
# Class judgments. Mechanical facts come from the pinned sources; only these assignments are judgment.
FS_TRANSPORT = ["Enabled", "MetricModel", "TransportModel", "ShapeType", "ROuter", "CurveType", "CanonicalGamma",
                "Sigma", "CurveA", "CurveB", "CurveC", "CustomCurve", "Amp", "CanonicalBetaScale", "BoxExtents",
                "CanonicalEnableInnerRadius", "RInner", "Softening", "CanonicalEdgeSoftness",
                "CanonicalOverrideBetaScale", "ModeFlags", "Attract", "Strength", "MinRadius", "MaxRadius", "Profile",
                "OverrideGamma", "Gamma", "OverrideBetaScale", "BetaScale", "InnerRadius", "OuterRadius",
                "EdgeSoftness"]
FS_PRESENTATION_PREFIXES = ("DebugViz",)
FS_PRESENTATION_EXTRA = ["DebugDrawBounds", "DebugColor"]
FS_DERIVED = ["DebugVizSummary", "AcademicReference", "EffectiveEquationCore", "EffectiveEquationIntegrated"]
FS_ALIASES = {"DebugDrawInGame": "DebugVizInGame", "DebugDrawAlwaysOnTop": "DebugVizAlwaysOnTop",
              "DebugRingSegments": "DebugVizRingSegments", "DebugLineWidth": "DebugVizLineWidth"}
FS_EDITOR = ["ApplyAcademicDefaults"]
FS_INTEGRATION = ["ShowLegacyControls"]
RBR_ALIASES = {"UpdateRayDebugEveryFrame": "UpdateEveryFrame"}

ENGINE_ENUMS = {
    "BaseMaterial3D.Transparency": ["TRANSPARENCY_DISABLED", "TRANSPARENCY_ALPHA", "TRANSPARENCY_ALPHA_SCISSOR",
                                    "TRANSPARENCY_ALPHA_HASH", "TRANSPARENCY_ALPHA_DEPTH_PRE_PASS"],
    "BaseMaterial3D.ShadingMode": ["SHADING_MODE_UNSHADED", "SHADING_MODE_PER_PIXEL", "SHADING_MODE_PER_VERTEX"],
    "GeometryInstance3D.ShadowCastingSetting": ["SHADOW_CASTING_SETTING_OFF", "SHADOW_CASTING_SETTING_ON",
                                                "SHADOW_CASTING_SETTING_DOUBLE_SIDED",
                                                "SHADOW_CASTING_SETTING_SHADOWS_ONLY"],
    "Camera3D.ProjectionType": ["PROJECTION_PERSPECTIVE", "PROJECTION_ORTHOGONAL", "PROJECTION_FRUSTUM"],
    "Camera3D.KeepAspect": ["KEEP_WIDTH", "KEEP_HEIGHT"],
    "Camera3D.DopplerTracking": ["DOPPLER_TRACKING_DISABLED", "DOPPLER_TRACKING_IDLE_STEP",
                                 "DOPPLER_TRACKING_PHYSICS_STEP"],
}
ENGINE_BASIS = "Godot 4.5 class reference (engine source not inspected offline; review item)"


def _p(classes, typ, basis, conservative=False, enum=None, alias_of=None, declared_type=None, default_text=None,
       decl=None, export_attr=None, read_sites=None):
    return {"classes": sorted(classes), "type": typ, "enum": enum, "alias_of": alias_of, "basis": basis,
            "conservative": conservative, "declared_type": declared_type, "default_text": default_text,
            "decl": decl, "export_attr": export_attr, "read_sites": read_sites}


def _node3d():
    b = "Node3D stored transform properties as written (contract section 5); no composition"
    return {
        "transform": _p([HIER], "Transform3D", b, default_text="Transform3D()"),
        "position": _p([HIER], "Vector3", b, default_text="Vector3(0, 0, 0)"),
        "rotation": _p([HIER], "Vector3", b, default_text="Vector3(0, 0, 0)"),
        "scale": _p([HIER], "Vector3", b, default_text="Vector3(1, 1, 1)"),
        "rotation_order": _p([HIER], "int", b, declared_type="engine_int", default_text="2"),
        "rotation_edit_mode": _p([HIER], "int", b, declared_type="engine_int", default_text="0"),
        "visible": _p([INTEG], "bool", "visible on a non-visual node: integration only (contract 4.2)",
                      default_text="true"),
    }


def _builtin_profiles(candidate):
    prof = {}
    prof["godot45.Node3D"] = {"kind": "group", "node_type": "Node3D", "implied_groups": [], "script_path": None,
                              "properties": _node3d()}
    sb = _node3d()
    sb["collision_layer"] = _p([TRN, CON], "int", "SpatialSnapshotBuilder.cs:97-100: contact collection requires a "
                               "nonzero layer; ray-hit candidacy via physics layer", declared_type="uint",
                               default_text="1")
    sb["collision_mask"] = _p([TRN], "int", "hashed by the geometry epoch; no transport read verified",
                              conservative=True, declared_type="uint", default_text="1")
    prof["godot45.StaticBody3D"] = {"kind": "geometry_body", "node_type": "StaticBody3D", "implied_groups": [],
                                    "script_path": None, "properties": sb}
    cs = _node3d()
    cs["shape"] = _p([TRN, CON], "resource", "SpatialSnapshotBuilder.cs:93-125 CollectShapes; physics shape",
                     default_text="null")
    cs["disabled"] = _p([TRN, CON], "bool", "physics participation; kernel does not test it (contract 4.3)",
                        default_text="false")
    prof["godot45.CollisionShape3D"] = {"kind": "collision_primitive", "node_type": "CollisionShape3D",
                                        "implied_groups": [], "script_path": None, "properties": cs}
    mi = _node3d()
    mb = "MaterialBindingSnapshotBuilder.cs:245-324 ResolveMaterial (observation view inputs)"
    mi["visible"] = _p([PRE, INTEG], "bool", "visual visibility (presentation) and integration", default_text="true")
    mi["mesh"] = _p([PRE, OBS], "resource", mb, default_text="null")
    mi["material_override"] = _p([PRE, OBS], "resource", mb, default_text="null")
    mi["material_overlay"] = _p([PRE, OBS], "resource", mb, default_text="null")
    mi["surface_material_override/0"] = _p([PRE, OBS], "resource", mb, default_text="null")
    mi["cast_shadow"] = _p([PRE], "enum", "raster shadow casting only", enum="GeometryInstance3D.ShadowCastingSetting",
                           default_text="1")
    prof["godot45.MeshInstance3D"] = {"kind": "visual", "node_type": "MeshInstance3D", "implied_groups": [],
                                      "script_path": None, "properties": mi}
    cam = _node3d()
    ib = "camera configuration enters ScientificAcquisitionKey/Formal policy (E-15, E-22); " + ENGINE_BASIS
    cam["current"] = _p([INS], "bool", ib, default_text="false")
    cam["fov"] = _p([INS], "float", ib, default_text="75.0")
    cam["near"] = _p([INS], "float", ib, default_text="0.05")
    cam["far"] = _p([INS], "float", ib, default_text="4000.0")
    cam["projection"] = _p([INS], "enum", ib, enum="Camera3D.ProjectionType", default_text="0")
    cam["keep_aspect"] = _p([INS], "enum", ib, enum="Camera3D.KeepAspect", default_text="1")
    if candidate:
        cb = "conservative: camera property that may change the rendered or acquired image; " + ENGINE_BASIS
        cam["cull_mask"] = _p([INS], "int", cb, True, declared_type="uint", default_text="1048575")
        cam["h_offset"] = _p([INS], "float", cb, True, default_text="0.0")
        cam["v_offset"] = _p([INS], "float", cb, True, default_text="0.0")
        cam["size"] = _p([INS], "float", cb, True, default_text="1.0")
        cam["doppler_tracking"] = _p([INS], "enum", cb + "; audio only per class reference, kept instrument "
                                     "conservatively", True, enum="Camera3D.DopplerTracking", default_text="0")
        cam["environment"] = _p([INS], "unsupported_resource", cb + "; Environment resources are not recomputable in "
                                "R1 and are refused when stored", True, declared_type="Environment",
                                default_text="null")
        cam["attributes"] = _p([INS], "unsupported_resource", cb + "; CameraAttributes resources refused when stored",
                               True, declared_type="CameraAttributes", default_text="null")
        cam["compositor"] = _p([INS], "unsupported_resource", cb + "; Compositor resources refused when stored", True,
                               declared_type="Compositor", default_text="null")
        cam["frustum_offset"] = _p([INS], "unsupported:Vector2", cb + "; Vector2 has no R1 typed value and is "
                                   "refused when stored", True, declared_type="Vector2", default_text="Vector2(0, 0)")
    prof["godot45.Camera3D"] = {"kind": "camera_instrument", "node_type": "Camera3D", "implied_groups": [],
                                "script_path": None, "properties": cam}
    return prof


def _read_text(repo, rel):
    with open(os.path.join(repo, rel), "rb") as fh:
        data = fh.read()
    return data, data.decode("utf-8")


def _pin(repo, rel):
    data, _ = _read_text(repo, rel)
    return {"path": rel, "git_blob": git_blob_id(data), "sha256": sha256_hex(data)}


def _script_profile(repo, commit, script_rel, deps, enum_prefix_own, dep_ns, judge, kind, implied, enums_out,
                    with_sites=True):
    data, text = _read_text(repo, script_rel)
    enum_lookup = {}
    for name, members in extract_enums(text).items():
        eid = f"{enum_prefix_own}.{name}"
        enums_out[eid] = _enum_entry(members, f"{script_rel} (pinned blob)")
        enum_lookup[name] = eid
    for dep in deps:
        _, dtext = _read_text(repo, dep)
        for name, members in extract_enums(dtext).items():
            eid = f"{dep_ns[dep]}.{name}"
            enums_out[eid] = _enum_entry(members, f"{dep} (pinned blob)")
            enum_lookup.setdefault(name, eid)
    props = _node3d()
    exports = extract_exports(text)
    for name, typ, attr, default, line in exports:
        asi_type, enum_id = map_csharp_type(typ, enum_lookup)
        classes, alias_of, basis, conservative = judge(name, attr)
        sites = git_read_sites(repo, commit, name) if with_sites else None
        props[name] = _p(classes, asi_type, basis, conservative, enum=enum_id, alias_of=alias_of, declared_type=typ,
                         default_text=default, decl=f"{script_rel}:{line}", export_attr=attr, read_sites=sites)
    return {"kind": kind, "node_type": "Node3D", "implied_groups": implied, "script_path": "res://" + script_rel,
            "script_pin": _pin(repo, script_rel), "dependency_pins": [_pin(repo, d) for d in deps],
            "export_count": len(exports), "properties": props}


def _enum_entry(members, source):
    names, aliases = {}, {}
    for m, v in members:
        if str(v) in names:
            aliases[m] = names[str(v)]
        else:
            names[str(v)] = m
    return {"source": source, "names": names, "aliases": aliases}


def _fs_judge(name, attr):
    if name in FS_TRANSPORT:
        return [TRN], None, ("FieldSource3D.cs:66-149 primary/advanced/legacy controls; ResolveEffectiveParams may "
                             "read legacy exports (E-09); legacy field digest RayBeamRenderer.cs:5454-5518"), False
    if name in FS_DERIVED:
        return [DERIVED], None, "read-only string regenerated by the script; never content (contract 4.2)", False
    if name in FS_ALIASES:
        return [ALIAS], FS_ALIASES[name], f"accessor forwarding to {FS_ALIASES[name]}", False
    if name in FS_EDITOR:
        return [EDITOR], None, "editor action button (setter resets to academic defaults); stored is refused", False
    if name in FS_INTEGRATION:
        return [INTEG], None, "inspector layout toggle; no transport or visual effect", False
    if name.startswith(FS_PRESENTATION_PREFIXES) or name in FS_PRESENTATION_EXTRA:
        return [PRE], None, "FieldSource3D debug visualization (editor/runtime debug mesh only, P-FIELD-1)", False
    raise ValueError(f"FieldSource3D export {name} has no class judgment")


def _rbr_judge_factory(text):
    group_of = {}
    cur_group, cur_sub = None, None
    for i, line in enumerate(text.split("\n"), 1):
        g = re.search(r"\[ExportGroup\(\"([^\"]*)\"", line)
        s = re.search(r"\[ExportSubgroup\(\"([^\"]*)\"", line)
        if g:
            cur_group, cur_sub = g.group(1), None
        if s:
            cur_sub = s.group(1)
        m = re.search(r"\[Export(?:\([^\]]*\))?\]\s*public\s+[\w.<>\[\]]+\s+(\w+)", line)
        if m:
            group_of[m.group(1)] = cur_group + (f" / {cur_sub}" if cur_sub else "")
    nxt = text.split("\n")
    for i, line in enumerate(nxt):
        if re.match(r"^\s*\[Export\]\s*public\s+bool\s+UpdateRayDebugEveryFrame", line):
            group_of["UpdateRayDebugEveryFrame"] = "Debug Visualization / Live Rebuild"

    def judge(name, attr):
        if name in RBR_ALIASES:
            return [ALIAS], RBR_ALIASES[name], f"accessor forwarding to {RBR_ALIASES[name]}", False
        grp = group_of.get(name, "?")
        return [INS], None, (f"RayBeamRenderer export group '{grp}'; renderer configuration is instrument (I-RBR-1). "
                             "Conservative: output neutrality is not demonstrated, so it is never classed integration"), True
    return judge


def build_tables(repo, commit, with_sites=True):
    """Build both table revisions from the sources checked out at `repo` (which must be at `commit`)."""
    enums = {eid: {"source": "engine:" + ENGINE + " " + ENGINE_BASIS, "names": {str(i): n for i, n in enumerate(ns)},
                   "aliases": {}} for eid, ns in ENGINE_ENUMS.items()}
    fs_deps = ["RendererCore/Fields/FieldModels.cs", "RendererCore/Config/ResearchModeConfig.cs"]
    rbr_deps = ["RendererCore/Config/ResearchModeConfig.cs", "src/XPrimeRay.Diagnostics/DiagnosticVerbosity.cs",
                "src/XPrimeRay.Diagnostics/DiagnosticVerbosityPreference.cs"]
    dep_ns = {"RendererCore/Fields/FieldModels.cs": "RendererCore.Fields",
              "RendererCore/Config/ResearchModeConfig.cs": "RendererCore.Config",
              "src/XPrimeRay.Diagnostics/DiagnosticVerbosity.cs": "XPrimeRay.Diagnostics",
              "src/XPrimeRay.Diagnostics/DiagnosticVerbosityPreference.cs": "XPrimeRay.Diagnostics"}
    fs = _script_profile(repo, commit, "FieldSource3D.cs", fs_deps, "FieldSource3D", dep_ns, _fs_judge,
                         "field_source", ["field_sources"], enums, with_sites)
    _, rbr_text = _read_text(repo, "RayBeamRenderer.cs")
    rbr = _script_profile(repo, commit, "RayBeamRenderer.cs", rbr_deps, "RayBeamRenderer", dep_ns,
                          _rbr_judge_factory(rbr_text), "renderer_instrument", [], enums, with_sites)
    draft = _builtin_profiles(candidate=False)
    draft["script.FieldSource3D"] = fs
    cand = _builtin_profiles(candidate=True)
    cand["script.FieldSource3D"] = fs
    cand["script.RayBeamRenderer"] = rbr
    return {
        "schema": "xprimeray.asi.classification-tables.r1",
        "built_from": {"commit": commit, "note": "mechanical facts re-extracted and compared by tests/test_classes.py"},
        "tables": {
            DRAFT_TABLE: {"status": "frozen_as_published_r0_1",
                          "note": "Class sets exactly as published in SCENE-ID-R0.1 (Camera3D six properties; no "
                                  "RayBeamRenderer). Used to regenerate the R0.1 examples (G-EX-1).",
                          "profiles": draft},
            CANDIDATE_TABLE: {"status": "candidate_unreviewed_n03",
                              "note": "N-03 candidate. Inventories using it are UNQUALIFIED until an independent "
                                      "review approves every row (classes, types, defaults, citations, pins).",
                              "profiles": cand},
        },
        "enums": dict(sorted(enums.items())),
    }


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    repo_arg, commit_arg = sys.argv[1], sys.argv[2]
    sys.stdout.write(json.dumps(build_tables(repo_arg, commit_arg), indent=2, ensure_ascii=False, sort_keys=True) + "\n")
