"""Builder-side role predicates, placements and role projections (contract sections 4 and 5).

This is the generating path. The validator does NOT trust it: asi_validate.derive_expected_roles is a
separately written derivation over the inventory document's own entity graph (review N-01), and the
validator also regenerates the whole inventory from source.
"""
from asi_cj1 import D, Refusal
from asi_classes import (ALIAS, CON, CONTACT_OWNER_GROUPS, DERIVED, EDITOR, INS, OBS, PRE, SCIENTIFIC_GROUPS,
                         TRANSFORM_PROPS, TRN, TRANSPORT_GROUPS, TRS_PROPS, alias_target, classes_of, profile,
                         role_inputs)
from asi_resources import SHAPE_CLASSES, obs_view

PREDICATES = {"T-FIELD-1", "P-FIELD-1", "T-BODY-1", "T-PRIM-1", "C-PRIM-1", "O-BODY-1", "O-VIS-1", "P-VIS-1",
              "P-GROUP-1", "I-CAM-1", "I-RBR-1"}


def local_transform(props):
    lt = {k: v for k, v in props.items() if k in TRANSFORM_PROPS}
    if "transform" in lt and any(k in lt for k in TRS_PROPS):
        raise Refusal("UNSUPPORTED_CONSTRUCT", "Transform3D and TRS properties stored on one node", rule="V-12")
    return lt or None


def classify(table_id, rec):
    """V-13..V-15 on one flattened record. Returns {prop: classes}."""
    table = classes_of(table_id, rec["profile"])
    for k in rec["props"]:
        if k not in table:
            raise Refusal("UNCLASSIFIED_PROPERTY", f"{rec['profile']}.{k}", rule="V-13")
        if EDITOR in table[k]:
            raise Refusal("EDITOR_ACTION_STORED", f"{rec['profile']}.{k}", rule="V-14")
        if ALIAS in table[k]:
            tgt = alias_target(table_id, rec["profile"], k)
            if tgt in rec["props"]:
                raise Refusal("ALIAS_CONFLICT", f"{k} and {tgt} both stored", rule="V-15")
    return table


def projection(table_id, rec, role, predicate, placement, related=None, groups=(), view=None):
    inputs = role_inputs(table_id, rec["profile"], role)
    stored = {}
    for k in inputs:
        if k in rec["props"]:
            v = rec["props"][k]
            stored[k] = view(v) if (view and v["t"] == "resource") else v
    body = {"predicate": predicate, "stored": stored, "defaulted": sorted(k for k in inputs if k not in stored),
            "groups": sorted(groups), "related": related or {}}
    pre = {"role": role, "kind": rec["kind"], "type_profile": rec["profile"], "placement": placement, **body}
    body["sha256"] = D("role." + role, pre)
    return body


def role_preimage(entity, role, body, placement):
    return {"role": role, "kind": entity["kind"], "type_profile": entity["type_profile"], "placement": placement,
            **{k: v for k, v in body.items() if k != "sha256"}}


def entity_authored_preimage(table_id, e, placement):
    table = classes_of(table_id, e["type_profile"])
    props = {k: v for k, v in e["properties"].items() if DERIVED not in table.get(k, set())}
    return {"kind": e["kind"], "type_profile": e["type_profile"], "placement": placement, "properties": props,
            "groups": e["groups"], "implied_groups": e["implied_groups"]}


def _layer_nonzero(body):
    v = body["props"].get("collision_layer")
    return True if v is None else v["v"] != 0


def derive(table_id, flat, records):
    """Attach kind, placement, presentation flag and roles to every flattened record (generating path)."""
    by_key = {r["key"]: r for r in flat}
    children = {}
    for r in flat:
        if r["parent"]:
            children.setdefault(r["parent"], []).append(r)
    for r in flat:
        p = profile(table_id, r["profile"])
        r["kind"] = p["kind"]
        r["implied"] = sorted(p["implied_groups"])
        r["lt"] = local_transform(r["props"])
    for r in flat:
        chain, cur, pres = [], r, False
        while cur is not None:
            chain.append([cur["key"], cur["lt"]])
            if "presentation_only" in cur["groups"]:
                pres = True
            cur = by_key.get(cur["parent"]) if cur["parent"] else None
        r["placement"], r["pres"] = chain, pres

    for r in flat:
        classify(table_id, r)
        roles = {}
        k = r["kind"]
        allg = set(r["groups"]) | set(r["implied"])
        if r["pres"] and (allg & SCIENTIFIC_GROUPS):
            raise Refusal("PRESENTATION_IN_SCIENTIFIC_GROUP", r["path"], rule="V-24")
        if k == "field_source":
            roles[TRN] = projection(table_id, r, TRN, "T-FIELD-1", r["placement"], groups=allg & TRANSPORT_GROUPS)
            roles[PRE] = projection(table_id, r, PRE, "P-FIELD-1", r["placement"])
        elif k == "geometry_body":
            kids = children.get(r["key"], [])
            shapes = [c for c in kids if c["kind"] == "collision_primitive"]
            meshes = [c for c in kids if c["kind"] == "visual"]
            enabled = [s for s in shapes if "shape" in s["props"] and
                       not s["props"].get("disabled", {"v": False})["v"]]
            if _layer_nonzero(r) and enabled:
                roles[TRN] = projection(table_id, r, TRN, "T-BODY-1", r["placement"],
                                        related={"shape_children": sorted(s["key"] for s in shapes)},
                                        groups=allg & TRANSPORT_GROUPS)
            pm = meshes[0]["key"] if len(meshes) == 1 else None
            res = "single_direct_child" if len(meshes) == 1 else (
                "none_no_child" if not meshes else "none_multiple_children")
            roles[OBS] = projection(table_id, r, OBS, "O-BODY-1", r["placement"],
                                    related={"presentation_mesh": pm, "resolution": res,
                                             "shape_children": sorted(s["key"] for s in shapes)})
        elif k == "collision_primitive":
            owner = by_key.get(r["parent"])
            if owner is None or owner["kind"] != "geometry_body":
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"{r['path']}: collision shape owner must be the direct parent "
                                                       "StaticBody3D (R1 owner rule)", rule="V-12")
            ostored = {p: owner["props"][p] for p in ("collision_layer",) if p in owner["props"]}
            odef = sorted({"collision_layer"} - set(ostored))
            rel = {"owner": owner["key"], "owner_stored": ostored, "owner_defaulted": odef}
            enabled = "shape" in r["props"] and not r["props"].get("disabled", {"v": False})["v"]
            if _layer_nonzero(owner) and enabled:
                roles[TRN] = projection(table_id, r, TRN, "T-PRIM-1", r["placement"], related=dict(rel))
            if "shape" in r["props"] and _layer_nonzero(owner) and "spatial_kernel_excluded" not in owner["groups"]:
                cls = records[r["props"]["shape"]["v"]]["class"]
                if cls not in SHAPE_CLASSES:
                    raise Refusal("UNSUPPORTED_SCIENTIFIC_MODEL", f"contact shape {cls}", rule="V-26")
                rel_c = dict(rel, owner_groups=sorted(set(owner["groups"]) & CONTACT_OWNER_GROUPS))
                roles[CON] = projection(table_id, r, CON, "C-PRIM-1", r["placement"], related=rel_c)
        elif k == "visual":
            roles[PRE] = projection(table_id, r, PRE, "P-VIS-1", r["placement"])
            owner = by_key.get(r["parent"])
            if owner is not None and owner["kind"] == "geometry_body":
                sib = [c for c in children.get(owner["key"], []) if c["kind"] == "visual"]
                if len(sib) == 1:
                    roles[OBS] = projection(table_id, r, OBS, "O-VIS-1", r["placement"],
                                            related={"owner": owner["key"]},
                                            view=lambda v: obs_view(records, v["v"]))
        elif k == "group":
            if r["pres"]:
                roles[PRE] = projection(table_id, r, PRE, "P-GROUP-1", r["placement"])
        elif k == "camera_instrument":
            roles[INS] = projection(table_id, r, INS, "I-CAM-1", r["placement"])
        elif k == "renderer_instrument":
            roles[INS] = projection(table_id, r, INS, "I-RBR-1", r["placement"])
        else:
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"kind {k}", rule="V-12")
        if r["pres"] and any(x != PRE for x in roles):
            raise Refusal("SCIENTIFIC_AUTHORITY_LEAKAGE", r["path"], rule="V-24")
        r["roles"] = roles
    return flat


def resolve_node_path(base_path, np):
    """Resolve a relative Godot NodePath against a node path inside one unit. None if it leaves the unit."""
    if not np or np.startswith("/") or ":" in np:
        return None
    parts = [] if base_path == "." else base_path.split("/")
    for seg in np.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts) if parts else "."
