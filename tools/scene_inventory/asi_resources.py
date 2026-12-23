"""Canonical resource records, Merkle digests and the MaterialCpu observation view.

RESOURCE_AND_INSTANCING_CONTRACT.md sections 1-4; contract section 4.4.

R1 capability profile (review N-02): `Curve` is UNSUPPORTED everywhere. No Curve text layout is parsed or
guessed; a Curve sub_resource in a source, or a Curve record in a hand-authored inventory, is refused with
UNSUPPORTED_RESOURCE even when the inventory is schema-valid. Support needs a separately authorized step
that first freezes a real Godot-saved golden fixture.
"""
import copy

from asi_cj1 import D, Refusal
from asi_classes import TypeMismatch, type_value

CAPABILITIES = {
    "curve_resource": "unsupported",
    "external_raw_resource": "unsupported",
    "text_tres_ext_resource": "unsupported",
    "legacy_projection": "not_computable_offline",
    "effective_digests": "never_emitted",
}

_F, _I, _B, _V3, _C, _R = ("float", "int", "bool", "Vector3", "Color", "resource")
MESH_CLASSES = frozenset({"BoxMesh", "SphereMesh", "TorusMesh"})
SHAPE_CLASSES = frozenset({"BoxShape3D", "SphereShape3D"})
MATERIAL_CLASSES = frozenset({"StandardMaterial3D"})

# Closed per-class property tables with declared types (resource contract section 2).
RES_TYPES = {
    "BoxShape3D": {"size": {"type": _V3}},
    "SphereShape3D": {"radius": {"type": _F}},
    "BoxMesh": {"size": {"type": _V3}, "subdivide_width": {"type": _I}, "subdivide_height": {"type": _I},
                "subdivide_depth": {"type": _I}, "material": {"type": _R, "classes": MATERIAL_CLASSES}},
    "SphereMesh": {"radius": {"type": _F}, "height": {"type": _F}, "radial_segments": {"type": _I},
                   "rings": {"type": _I}, "is_hemisphere": {"type": _B},
                   "material": {"type": _R, "classes": MATERIAL_CLASSES}},
    "TorusMesh": {"inner_radius": {"type": _F}, "outer_radius": {"type": _F}, "rings": {"type": _I},
                  "ring_segments": {"type": _I}, "material": {"type": _R, "classes": MATERIAL_CLASSES}},
    "StandardMaterial3D": {
        "albedo_color": {"type": _C}, "roughness": {"type": _F}, "metallic": {"type": _F},
        "metallic_specular": {"type": _F}, "emission_enabled": {"type": _B}, "emission": {"type": _C},
        "emission_energy_multiplier": {"type": _F}, "vertex_color_use_as_albedo": {"type": _B},
        "detail_enabled": {"type": _B},
        "transparency": {"type": "enum", "enum": "BaseMaterial3D.Transparency"},
        "shading_mode": {"type": "enum", "enum": "BaseMaterial3D.ShadingMode"}},
}
# Resource-valued node properties: which record classes they may reference.
NODE_RESOURCE_CLASSES = {"shape": SHAPE_CLASSES, "mesh": MESH_CLASSES, "material_override": MATERIAL_CLASSES,
                         "material_overlay": MATERIAL_CLASSES, "surface_material_override/0": MATERIAL_CLASSES,
                         "CustomCurve": frozenset({"Curve"})}

OBS_VIEW_INPUTS = {
    "BoxMesh": ["material", "size"], "SphereMesh": ["material"], "TorusMesh": ["material"],
    "StandardMaterial3D": ["albedo_color", "albedo_texture", "detail_albedo", "detail_enabled",
                           "emission_enabled", "next_pass", "transparency", "vertex_color_use_as_albedo"],
}


def refuse_unsupported_class(cls, where):
    if cls == "Curve":
        raise Refusal("UNSUPPORTED_RESOURCE", f"{where}: Curve (R1 capability curve_resource=unsupported; no Godot-saved "
                                              "golden fixture has been frozen, so no Curve layout is parsed)", rule="V-20")
    if cls == "external_raw":
        raise Refusal("UNSUPPORTED_RESOURCE", f"{where}: external_raw records are not produced or accepted by this R1 "
                                              "implementation", rule="V-17")
    raise Refusal("UNSUPPORTED_RESOURCE", f"{where}: resource class {cls} is outside the R1 profile", rule="V-20")


def build_resources(subres, file_rel):
    """subres: parsed [{"type","id","props":[(k, raw, line)],"line"}] in file order.

    Returns (digest_of_id, records{digest: record}, entries[sorted by digest]). Visit order (file order,
    depth-first through references) fixes locator order, exactly as the R0.1 examples.
    """
    by_id = {s["id"]: s for s in subres}
    digests, records, locs, stack = {}, {}, {}, []

    def visit(rid):
        if rid in digests:
            return digests[rid]
        if rid in stack:
            raise Refusal("DEPENDENCY_CYCLE", " -> ".join(stack + [rid]), rule="V-21")
        if rid not in by_id:
            raise Refusal("DANGLING_RESOURCE", f"SubResource({rid!r}) has no [sub_resource] section", rule="V-21")
        s = by_id[rid]
        cls = s["type"]
        if cls not in RES_TYPES:
            refuse_unsupported_class(cls, f"[sub_resource id={rid!r}] line {s['line']}")
        stack.append(rid)
        out = {}
        for k, raw, line in s["props"]:
            spec = RES_TYPES[cls].get(k)
            if spec is None:
                raise Refusal("UNSUPPORTED_RESOURCE_PROPERTY", f"{cls}.{k} (line {line})", rule="V-20")
            spec = dict(spec, _unknown_enum_code="UNSUPPORTED_RESOURCE_PROPERTY")
            try:
                val = type_value(raw, spec, f"{cls}.{k} line {line}", subres_digest=visit)
            except TypeMismatch as e:
                raise Refusal("UNSUPPORTED_RESOURCE_PROPERTY", str(e), rule="V-20")
            if spec["type"] == "resource":
                child = records[val["v"]]["class"]
                if child not in spec["classes"]:
                    raise Refusal("UNSUPPORTED_RESOURCE_PROPERTY", f"{cls}.{k} references a {child}", rule="V-20")
            out[k] = val
        stack.pop()
        rec = {"class": cls, "props": out}
        d = D("resource", rec)
        digests[rid] = d
        records[d] = rec
        locs.setdefault(d, []).append({"kind": "sub_resource", "file": file_rel, "id": rid})
        return d

    for s in subres:
        visit(s["id"])
    entries = [{"digest": d, "record": records[d], "locators": locs[d]} for d in sorted(records)]
    return digests, records, entries


def merge_entries(a, b):
    m = {e["digest"]: copy.deepcopy(e) for e in a}
    for e in b:
        if e["digest"] in m:
            for loc in e["locators"]:
                if loc not in m[e["digest"]]["locators"]:
                    m[e["digest"]]["locators"].append(loc)
        else:
            m[e["digest"]] = copy.deepcopy(e)
    return [m[d] for d in sorted(m)]


def obs_view(records, digest):
    """Restricted observation view (observation.v1): only MaterialCpu inputs, computed from records."""
    rec = records[digest]
    cls = rec["class"]
    inputs = OBS_VIEW_INPUTS[cls]
    stored = {}
    for k in inputs:
        if k in rec["props"]:
            v = rec["props"][k]
            stored[k] = obs_view(records, v["v"]) if v["t"] == "resource" else v
    return {"t": "resource_view", "view": "observation.v1", "class": cls, "stored": stored,
            "defaulted": sorted(k for k in inputs if k not in stored)}


def check_document_resources(doc):
    """V-17..V-21 over a document's own resources[] (no source needed). Order matches the R0.1 controls."""
    for e in doc["resources"]:
        cls = e["record"]["class"]
        if cls not in RES_TYPES:
            refuse_unsupported_class(cls, f"resources[{e['digest']}]")
    res = {e["digest"]: e["record"] for e in doc["resources"]}
    for d, rec in res.items():
        if D("resource", rec) != d:
            raise Refusal("RESOURCE_HASH_MISMATCH", d, rule="V-18")

    def refs(v, where):
        if isinstance(v, dict):
            if v.get("t") == "resource" and v.get("v") not in res:
                raise Refusal("RESOURCE_HASH_UNVERIFIABLE", f"{where}: {v.get('v')}", rule="V-19")
            for k, x in v.items():
                refs(x, where)
        elif isinstance(v, list):
            for x in v:
                refs(x, where)
    refs(doc["entities"], "entities")
    refs([e["record"] for e in doc["resources"]], "resources")
    refs([i["overrides"] for i in doc["instances"]], "instances")
    # graph shape: every nested reference resolves and the graph is acyclic
    state = {}

    def dfs(d, path):
        if state.get(d) == 2:
            return
        if state.get(d) == 1:
            raise Refusal("DEPENDENCY_CYCLE", " -> ".join(path + [d]), rule="V-21")
        state[d] = 1
        for v in res[d]["props"].values():
            if isinstance(v, dict) and v.get("t") == "resource":
                dfs(v["v"], path + [d])
        state[d] = 2
    for d in sorted(res):
        dfs(d, [])
    return res
