"""Corpus, snapshot-bound unit loading, instancing expansion and inventory generation.

Contract sections 2.2, 3, 5, 6; resource contract section 5. The corpus manifest (asi.corpus) is an R1
tool input, not an evidence document: it names each scene unit's source, sidecar, inventory file name,
res:// path (for PackedScene resolution) and legacy labels. Resolution is by path, never by UID.
"""
import copy
import json
import os
import re

from asi_cj1 import (CONTRACT_REVISION, D, Refusal, check_authoritative_nfc, cj1_parse, sha256_hex, xid_decode)
from asi_classes import (CANDIDATE_TABLE, DRAFT_TABLE, HIER, INTEG, RESEARCH_TRANSPORT_MODELS, TEMPORAL_SCRIPTS,
                         TypeMismatch, builtin_profile_for, check_script_pins, classes_of, profile,
                         script_profile_for, table, type_value)
from asi_resources import NODE_RESOURCE_CLASSES, build_resources, merge_entries
from asi_roles import derive, entity_authored_preimage, resolve_node_path
from asi_tscn import PARSER_PROFILE, parse_tscn

MAX_INSTANCE_DEPTH = 16
INSTANCE_NODE_TYPE = "PackedSceneInstance"
UNIT_SYSTEM = {"length": "godot_unit", "metres_per_unit": None, "frame": "godot_right_handed_y_up_negative_z_forward"}
LEGACY_DOMAINS = ["legacy.FrozenBoundarySnapshot-v1-le.content", "legacy.FrozenBoundarySnapshot-v1-le.execution",
                  "legacy.FrozenGeometrySnapshot-v2-le", "legacy.FrozenGeometrySnapshot-v3-mixed-le",
                  "legacy.field_source_content.v1"]
ROLE_SCENES = ("transport", "contact", "instrument", "observation", "presentation")
PIN_KEYS = ("scene_scientific_sha256", "scene_observation_sha256", "scene_presentation_sha256",
            "scene_hierarchy_sha256", "scene_integration_sha256")
_REPO_PATH = re.compile(r"(res://)?[A-Za-z0-9_][A-Za-z0-9_./ -]*")
_SCENE_ID = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)*")
PARTIAL_SUFFIX = ".asi-partial"


# ---------------------------------------------------------------------------
# Corpus manifest
# ---------------------------------------------------------------------------
class Corpus:
    def __init__(self, manifest_path):
        self.manifest_path = os.path.abspath(manifest_path)
        with open(self.manifest_path, "rb") as fh:
            raw = fh.read()
        m = cj1_parse(raw)
        _closed(m, {"document_type", "schema", "classification_table", "root", "project_root", "units"}, "corpus")
        if m["document_type"] != "asi.corpus" or m["schema"] != "xprimeray.asi.corpus.r1":
            raise Refusal("UNSUPPORTED_CONSTRUCT", "corpus manifest document_type/schema")
        if m["classification_table"] not in (DRAFT_TABLE, CANDIDATE_TABLE):
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"unknown classification table {m['classification_table']}")
        base = os.path.dirname(self.manifest_path)
        self.root = os.path.normpath(os.path.join(base, m["root"]))
        self.project_root = os.path.normpath(os.path.join(base, m["project_root"]))
        self.table_id = m["classification_table"]
        self.units = {}
        self.by_res = {}
        for u in m["units"]:
            _closed(u, {"scene_unit_id", "source", "sidecar", "inventory", "res_path", "legacy_scene_labels"}, "unit")
            if not _SCENE_ID.fullmatch(u["scene_unit_id"]):
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"scene_unit_id {u['scene_unit_id']!r} violates SceneId grammar")
            for k in ("source", "sidecar", "inventory"):
                _check_rel(u[k], k)
            if u["scene_unit_id"] in self.units:
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"duplicate scene_unit_id {u['scene_unit_id']} in corpus")
            self.units[u["scene_unit_id"]] = u
            if u["res_path"] is not None:
                if u["res_path"] in self.by_res:
                    raise Refusal("UNSUPPORTED_CONSTRUCT", f"duplicate res_path {u['res_path']} in corpus")
                self.by_res[u["res_path"]] = u["scene_unit_id"]

    def unit(self, unit_id):
        u = self.units.get(unit_id)
        if u is None:
            raise Refusal("MISSING_SCENE_UNIT", unit_id, rule="V-31")
        return u

    def abspath(self, rel):
        return os.path.join(self.root, *rel.split("/"))


def _closed(obj, keys, what):
    if not isinstance(obj, dict) or set(obj) != set(keys):
        raise Refusal("UNSUPPORTED_CONSTRUCT", f"{what} must have exactly {sorted(keys)}")


def _check_rel(p, what):
    if not isinstance(p, str) or not _REPO_PATH.fullmatch(p) or ".." in p.split("/") or p.startswith("res://"):
        raise Refusal("UNSUPPORTED_CONSTRUCT", f"{what} path {p!r} must be a relative repo path without '..'")


def read_bytes(path):
    if path.endswith(PARTIAL_SUFFIX):
        raise Refusal("PARTIAL_OUTPUT_REFUSED", f"{path}: temporary partial-output files are never accepted as input",
                      rule="V-40")
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as e:
        raise Refusal("MISSING_SCENE_UNIT" if path.endswith((".tscn", ".txt")) else "UNSUPPORTED_CONSTRUCT",
                      f"{path}: {e}")


def _validate_external_uid(corpus, rid, ext):
    """Validate the only external UID binding R1 can establish offline.

    Tracked C# Script resources have a tracked ``.cs.uid`` sidecar. PackedScene
    UID resolution is deliberately not implemented in R1 and therefore remains
    fail-closed.
    """
    uid = ext.get("uid")
    if not uid:
        return
    if ext["type"] != "Script" or not ext["path"].startswith("res://"):
        raise Refusal("UNSUPPORTED_RESOURCE", f"ext_resource {rid} declares unsupported uid {uid}; "
                                                "R1 validates only Script UID sidecars", rule="V-20")
    rel = ext["path"][len("res://"):]
    if not _REPO_PATH.fullmatch(rel) or ".." in rel.split("/"):
        raise Refusal("UNSUPPORTED_RESOURCE", f"ext_resource {rid} has invalid Script path {ext['path']!r}",
                      rule="V-20")
    uid_path = os.path.join(corpus.project_root, *rel.split("/")) + ".uid"
    try:
        raw = read_bytes(uid_path)
        bound_uid = raw.decode("utf-8", errors="strict").strip()
    except (UnicodeDecodeError, Refusal) as e:
        raise Refusal("UNSUPPORTED_RESOURCE", f"ext_resource {rid} UID binding is unavailable: {e}", rule="V-20")
    if not bound_uid.startswith("uid://") or "\n" in bound_uid or bound_uid != uid:
        raise Refusal("UNSUPPORTED_RESOURCE", f"ext_resource {rid} UID {uid} does not match {uid_path}", rule="V-20")


# ---------------------------------------------------------------------------
# Sidecar (contract section 3)
# ---------------------------------------------------------------------------
def load_sidecar(sidecar_bytes, validator=None):
    sc = cj1_parse(sidecar_bytes)
    if validator is not None:
        validator.require_valid(sc, "asi.sidecar")
    elif not isinstance(sc, dict) or sc.get("document_type") != "asi.sidecar":
        raise Refusal("SCHEMA_INVALID", "not an asi.sidecar document")
    return sc


def check_sidecar_intrinsic(sc):
    retired = set()
    for r in sc["retired_ids"]:
        xid_decode(r["asi_id"])
        retired.add(r["asi_id"])
    seen = set()
    for m in sc["mappings"]:
        xid_decode(m["asi_id"])
        if m["asi_id"] in retired:
            raise Refusal("RETIRED_ID_REUSED", m["asi_id"], rule="V-06")
        if m["asi_id"] in seen:
            raise Refusal("DUPLICATE_ID", m["asi_id"], rule="V-02")
        seen.add(m["asi_id"])


def corpus_check(sidecars):
    """V-05: every asi_id (mapped or retired) belongs to exactly one scene unit across the corpus."""
    owner = {}
    for sc in sidecars:
        for a in [m["asi_id"] for m in sc["mappings"]] + [r["asi_id"] for r in sc["retired_ids"]]:
            if a in owner and owner[a] != sc["scene_unit_id"]:
                raise Refusal("CORPUS_ID_COLLISION", f"{a} in {owner[a]} and {sc['scene_unit_id']}", rule="V-05")
            owner[a] = sc["scene_unit_id"]
    return owner


def load_corpus_sidecars(corpus, validator=None):
    out = []
    for uid, u in sorted(corpus.units.items()):
        p = corpus.abspath(u["sidecar"])
        if os.path.exists(p):
            out.append(load_sidecar(read_bytes(p), validator))
    return out


# ---------------------------------------------------------------------------
# Unit loading
# ---------------------------------------------------------------------------
class Unit:
    pass


def node_profile(table_id, ps, n):
    """Resolve a native node's type profile (script pin or built-in type)."""
    if n["script"] is not None:
        raw, line = n["script"]
        if raw[0] != "ctor" or raw[1] != "ExtResource" or len(raw[2]) != 1 or raw[2][0][0] != "str":
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {line}: script must be ExtResource(\"id\")", rule="V-12")
        ext = ps.ext.get(raw[2][0][1])
        if ext is None or ext["type"] != "Script":
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {line}: script ext_resource missing or not a Script")
        if ext["path"].rsplit("/", 1)[-1] in TEMPORAL_SCRIPTS:
            raise Refusal("TEMPORAL_UNSUPPORTED", f"{ext['path']}: time-varying scientific state (E-11)", rule="V-27")
        pid = script_profile_for(table_id, ext["path"])
        if pid is None:
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {line}: script {ext['path']} has no type profile in "
                                                   f"{table_id}", rule="V-12")
        if profile(table_id, pid)["node_type"] != n["type"]:
            raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {line}: script {ext['path']} on a {n['type']} node")
        return pid
    pid = builtin_profile_for(table_id, n["type"])
    if pid is None:
        raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {n['line']}: node type {n['type']} is outside the R1 profile",
                      rule="V-12")
    return pid


def type_node_props(table_id, pid, props, where, subres_digest, records, mismatch_code="UNSUPPORTED_CONSTRUCT",
                    unknown_code="UNCLASSIFIED_PROPERTY"):
    specs = profile(table_id, pid)["properties"]
    out = {}
    for key, raw, line in props:
        spec = specs.get(key)
        if spec is None:
            raise Refusal(unknown_code, f"{pid}.{key} ({where} line {line})",
                          rule="V-39" if unknown_code == "UNKNOWN_OVERRIDE_PROPERTY" else "V-13")
        try:
            val = type_value(raw, spec, f"{pid}.{key} ({where} line {line})", subres_digest=subres_digest)
        except TypeMismatch as e:
            raise Refusal(mismatch_code, str(e), rule="V-39" if mismatch_code == "OVERRIDE_TYPE_MISMATCH" else "V-12")
        if val["t"] == "resource":
            allowed = NODE_RESOURCE_CLASSES.get(key)
            cls = records[val["v"]]["class"]
            if allowed is None or cls not in allowed:
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"{pid}.{key} references a {cls}", rule="V-12")
        out[key] = val
    return out


def load_unit(corpus, unit_id, ancestors=(), validator=None, notices=None):
    if unit_id in ancestors:
        raise Refusal("INSTANCE_CYCLE", " -> ".join(list(ancestors) + [unit_id]), rule="V-38")
    if len(ancestors) >= MAX_INSTANCE_DEPTH:
        raise Refusal("INSTANCE_DEPTH_EXCEEDED", f"{' -> '.join(list(ancestors) + [unit_id])} (limit "
                                                 f"{MAX_INSTANCE_DEPTH})", rule="V-38")
    entry = corpus.unit(unit_id)
    table_id = corpus.table_id
    U = Unit()
    U.scene_unit_id = unit_id
    U.entry = entry
    U.table_id = table_id
    U.source_rel, U.sidecar_rel = entry["source"], entry["sidecar"]
    U.notices = notices if notices is not None else []
    src = read_bytes(corpus.abspath(entry["source"]))
    if b"\r" in src:
        raise Refusal("SOURCE_CRLF_UNSUPPORTED", entry["source"], rule="V-11")
    sc_bytes = read_bytes(corpus.abspath(entry["sidecar"]))
    sc = load_sidecar(sc_bytes, validator)
    if sc["scene_unit_id"] != unit_id or sc["source_binding"]["path"] != entry["source"]:
        raise Refusal("SIDECAR_PIN_MISMATCH", f"sidecar {entry['sidecar']} binds {sc['scene_unit_id']} "
                                              f"{sc['source_binding']['path']}", rule="V-10")
    if sha256_hex(src) != sc["source_binding"]["raw_sha256"]:
        raise Refusal("SOURCE_CHANGED_RECONCILIATION_REQUIRED",
                      f"{entry['source']}: SHA-256 {sha256_hex(src)} != sidecar pin {sc['source_binding']['raw_sha256']}",
                      rule="V-09")
    check_sidecar_intrinsic(sc)
    U.source_bytes, U.sidecar_bytes, U.sidecar = src, sc_bytes, sc
    ps = parse_tscn(src)
    U.parsed = ps
    for rid, ext in ps.ext.items():
        if ext["type"] not in ("Script", "PackedScene"):
            raise Refusal("UNSUPPORTED_RESOURCE", f"ext_resource {rid} type {ext['type']} (R1 supports only Script "
                                                  "and PackedScene ext_resources)", rule="V-20")
        _validate_external_uid(corpus, rid, ext)
    U.sub_digests, U.records, U.entries = build_resources(ps.sub, entry["source"])
    # coverage (V-08)
    identity_nodes = [n for n in ps.nodes if n["override_of"] is None]
    by_path = {n["path"]: n for n in identity_nodes}
    U.ids = {}
    for m in sc["mappings"]:
        loc = m["locator"]
        n = by_path.get(loc["node_path"])
        ntype = None if n is None else (INSTANCE_NODE_TYPE if n["instance"] else n["type"])
        if n is None or loc["section_ordinal"] != n["ordinal"] or loc["node_type"] != ntype:
            raise Refusal("UNKNOWN_LOCATOR", json.dumps(loc, sort_keys=True), rule="V-08")
        if loc["node_path"] in U.ids:
            raise Refusal("UNKNOWN_LOCATOR", f"two mappings for {loc['node_path']}", rule="V-08")
        U.ids[loc["node_path"]] = m["asi_id"]
    for n in identity_nodes:
        if n["path"] not in U.ids:
            raise Refusal("MISSING_ID", f"{n['path']} (line {n['line']})", rule="V-08")
    # nodes and instances
    U.nodes, U.instances = [], {}
    for n in identity_nodes:
        if n["instance"] is not None:
            ext = ps.ext.get(n["instance"])
            if ext is None or ext["type"] != "PackedScene":
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {n['line']}: instance ext_resource missing or not "
                                                       "PackedScene")
            inner_id = corpus.by_res.get(ext["path"])
            if inner_id is None:
                raise Refusal("MISSING_SCENE_UNIT", f"{ext['path']} (instanced by {unit_id} {n['path']})", rule="V-31")
            inner = load_unit(corpus, inner_id, tuple(ancestors) + (unit_id,), validator, U.notices)
            ovs = [(".", n["props"], n["line"])] if n["props"] else []
            for o in ps.nodes:
                if o["override_of"] and o["override_of"][0] == n["path"]:
                    if any(t == o["override_of"][1] for t, _, _ in ovs):
                        raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {o['line']}: second override section for "
                                                               f"{o['override_of'][1]}")
                    ovs.append((o["override_of"][1], o["props"], o["line"]))
            U.instances[n["path"]] = {"unit": inner, "overrides": ovs}
            U.nodes.append({"name": n["name"], "type": INSTANCE_NODE_TYPE, "profile": None, "path": n["path"],
                            "parent": n["parent"], "groups": [], "props": {}, "ordinal": n["ordinal"]})
            continue
        pid = node_profile(table_id, ps, n)
        props = type_node_props(table_id, pid, n["props"], f"node {n['path']}",
                                lambda rid: _subres(U, rid), U.records)
        if pid == "script.FieldSource3D" and props.get("TransportModel", {}).get("v") in RESEARCH_TRANSPORT_MODELS:
            U.notices.append({"code": "RESEARCH_MODEL", "rule": "V-28", "unit": unit_id, "node": n["path"],
                              "detail": f"TransportModel={props['TransportModel']['v']} is a research model; labelled, "
                                        "never upgraded to authority"})
        U.nodes.append({"name": n["name"], "type": n["type"], "profile": pid, "path": n["path"],
                        "parent": n["parent"], "groups": sorted(n["groups"]), "props": props, "ordinal": n["ordinal"]})
    return U


def subres_lookup(sub_digests):
    def look(rid):
        if rid not in sub_digests:
            raise Refusal("DANGLING_RESOURCE", f"SubResource({rid!r}) has no [sub_resource] section", rule="V-21")
        return sub_digests[rid]
    return look


def _subres(U, rid):
    return subres_lookup(U.sub_digests)(rid)


# ---------------------------------------------------------------------------
# Flattening and instancing (resource contract 5.3, 5.4)
# ---------------------------------------------------------------------------
def flatten(U, prefix=""):
    records = dict(U.records)
    entries = list(U.entries)
    flat, inst_records = [], []
    for n in U.nodes:
        if n["path"] in U.instances:
            continue
        aid = U.ids[n["path"]]
        flat.append({"path": n["path"], "name": n["name"], "type": n["type"], "profile": n["profile"],
                     "ordinal": n["ordinal"], "key": (prefix + "/" if prefix else "") + aid, "asi_id": aid,
                     "groups": list(n["groups"]), "props": copy.deepcopy(n["props"]), "parent_path": n["parent"],
                     "unit": U.scene_unit_id, "inner_key": aid, "instance": prefix or None, "overridden": []})
    for n in U.nodes:
        if n["path"] not in U.instances:
            continue
        spec = U.instances[n["path"]]
        inner_U = spec["unit"]
        aid = U.ids[n["path"]]
        ikey = (prefix + "/" if prefix else "") + aid
        inner_flat, inner_records, inner_entries = flatten(inner_U, ikey)
        records.update(inner_records)
        entries = merge_entries(entries, inner_entries)
        inner_by_path = {r["path"]: r for r in inner_flat if r["instance"] == ikey}
        nested = [p for p in inner_U.instances]
        root = inner_by_path["."]
        root["parent_path_outer"] = n["parent"]
        root["outer_ordinal"] = n["ordinal"]
        overrides = []
        for inner_path, props, line in spec["overrides"]:
            if any(inner_path == p or inner_path.startswith(p + "/") for p in nested):
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"line {line}: override into a nested instance ({inner_path})",
                              rule="V-12")
            tgt = inner_by_path.get(inner_path)
            if tgt is None:
                raise Refusal("DANGLING_OVERRIDE_TARGET", f"{n['path']}/{inner_path} (line {line})", rule="V-39")
            typed = type_node_props(U.table_id, tgt["profile"], props, f"override {n['path']}->{inner_path}",
                                    lambda rid: _subres(U, rid), records, mismatch_code="OVERRIDE_TYPE_MISMATCH",
                                    unknown_code="UNKNOWN_OVERRIDE_PROPERTY")
            table = classes_of(U.table_id, tgt["profile"])
            for prop, val in typed.items():
                if HIER in table[prop] and "transform" in tgt["props"] and prop != "transform":
                    raise Refusal("UNSUPPORTED_CONSTRUCT", f"TRS override {prop} on a Transform3D-authored node",
                                  rule="V-12")
                tgt["props"][prop] = val
                tgt["overridden"] = sorted(set(tgt["overridden"]) | {prop})
                overrides.append({"target": tgt["inner_key"], "property": prop, "value": val})
        inst_records.append({"path": n["path"], "name": n["name"], "key": ikey, "asi_id": aid, "ordinal": n["ordinal"],
                             "parent_path": n["parent"], "unit": inner_U, "overrides": overrides,
                             "inner_root_key": root["key"]})
        flat.extend(inner_flat)
    U._inst_records = inst_records
    return flat, records, entries


def resolve_parents(flat):
    idx = {(r["instance"], r["path"]): r for r in flat}
    for r in flat:
        if r["instance"] and r["path"] == ".":
            outer = r["instance"].rsplit("/", 1)[0] if "/" in r["instance"] else None
            r["parent"] = idx[(outer, r["parent_path_outer"])]["key"]
        elif r["parent_path"] is None:
            r["parent"] = None
        else:
            r["parent"] = idx[(r["instance"], r["parent_path"])]["key"]
    children = {}
    for r in flat:
        if r["parent"] is None:
            r["sibling_ordinal"] = 0
        else:
            children.setdefault(r["parent"], []).append(r)
    for plist in children.values():
        plist.sort(key=lambda x: x["outer_ordinal"] if (x["instance"] and x["path"] == ".") else x["ordinal"])
        for i, r in enumerate(plist):
            r["sibling_ordinal"] = i


def scene_digests(entity_rows, hierarchy_rows, integration_rows):
    out = {}
    for role in ROLE_SCENES:
        rows = sorted([[k, roles[role]] for k, roles in entity_rows if role in roles], key=lambda x: x[0].encode())
        out[f"scene_{role}_sha256"] = D(f"scene.{role}", rows)
    out["scene_scientific_sha256"] = D("scene.scientific", {
        "contact": out["scene_contact_sha256"], "instrument": out["scene_instrument_sha256"],
        "transport": out["scene_transport_sha256"]})
    out["scene_hierarchy_sha256"] = D("scene.hierarchy", sorted(hierarchy_rows, key=lambda x: x[0].encode()))
    out["scene_integration_sha256"] = D("scene.integration", sorted(integration_rows, key=lambda x: x[0].encode()))
    return out


def unit_pins_from_doc(d):
    return {"source_raw_sha256": d["source"]["raw_sha256"], "sidecar_raw_sha256": d["sidecar"]["raw_sha256"],
            "inventory_document_sha256": d["digests"]["inventory_document_sha256"],
            **{k: d["digests"][k] for k in PIN_KEYS}}


def _links(table_id, flat):
    by_key = {r["key"]: r for r in flat}
    by_ns_path = {(r["instance"], r["path"]): r for r in flat}
    links = []
    for r in flat:
        if r["kind"] == "visual" and r["parent"] and by_key[r["parent"]]["kind"] == "geometry_body":
            links.append({"kind": "visual_association", "from": r["key"], "to": r["parent"],
                          "basis": "MeshInstance3D is a direct child of the body (visual association only)"})
        if r["kind"] == "renderer_instrument" and r["props"].get("CameraPath", {}).get("v"):
            np = r["props"]["CameraPath"]["v"]
            tp = resolve_node_path(r["path"], np)
            tgt = by_ns_path.get((r["instance"], tp)) if tp else None
            if tgt is None:
                raise Refusal("DANGLING_LINK", f"{r['path']}: CameraPath {np!r} does not resolve inside the unit",
                              rule="V-30")
            if tgt["kind"] != "camera_instrument":
                raise Refusal("UNSUPPORTED_CONSTRUCT", f"{r['path']}: CameraPath targets a {tgt['kind']}", rule="V-12")
            links.append({"kind": "camera_path", "from": r["key"], "to": tgt["key"],
                          "basis": "RayBeamRenderer.CameraPath (stored NodePath, resolved within the unit)"})
    links.sort(key=lambda l: (l["kind"], l["from"].encode(), l["to"].encode()))
    return links


def build_inventory(corpus, U, session=None):
    """Generate the authoritative inventory document of one loaded unit (deterministic)."""
    session = {} if session is None else session
    if U.scene_unit_id in session:
        return session[U.scene_unit_id]
    table_id = U.table_id
    flat, records, entries = flatten(U)
    resolve_parents(flat)
    derive(table_id, flat, records)
    native = [r for r in flat if r["instance"] is None]
    entities = []
    for r in sorted(native, key=lambda x: x["key"].encode()):
        e = {"key": r["key"], "asi_id": r["asi_id"], "identity_class": "persistent", "kind": r["kind"],
             "node_type": r["type"], "type_profile": r["profile"], "label": r["name"],
             "locator": {"node_path": r["path"], "section_ordinal": r["ordinal"], "node_type": r["type"]},
             "parent": r["parent"], "sibling_ordinal": r["sibling_ordinal"], "local_transform": r["lt"],
             "groups": r["groups"], "implied_groups": r["implied"], "presentation_subtree": r["pres"],
             "properties": r["props"], "roles": r["roles"]}
        e["authored_entity_sha256"] = D("entity.authored", entity_authored_preimage(table_id, e, r["placement"]))
        entities.append(e)
    instances, expanded = [], []
    for ir in U._inst_records:
        inner_doc = build_inventory(corpus, ir["unit"], session)
        instances.append({"key": ir["key"], "asi_id": ir["asi_id"], "identity_class": "persistent",
                          "label": ir["name"],
                          "locator": {"node_path": ir["path"], "section_ordinal": ir["ordinal"],
                                      "node_type": INSTANCE_NODE_TYPE},
                          "parent": next(r["key"] for r in flat if r["instance"] is None and
                                         r["path"] == ir["parent_path"]),
                          "sibling_ordinal": next(r["sibling_ordinal"] for r in flat if r["key"] == ir["inner_root_key"]),
                          "unit": {"scene_unit_id": ir["unit"].scene_unit_id, "source_path": ir["unit"].source_rel,
                                   "pins": unit_pins_from_doc(inner_doc)},
                          "overrides": ir["overrides"]})
    for r in sorted([r for r in flat if r["instance"] is not None], key=lambda x: x["key"].encode()):
        expanded.append({"key": r["key"], "instance": r["instance"], "unit": r["unit"], "inner_key": r["inner_key"],
                         "kind": r["kind"], "overridden": r["overridden"],
                         "roles": {k: v["sha256"] for k, v in r["roles"].items()}})
    links = _links(table_id, flat)
    ent_rows = [(r["key"], {k: v["sha256"] for k, v in r["roles"].items()}) for r in flat]
    hier_rows = [[r["key"], r["parent"], r["sibling_ordinal"], r["lt"]] for r in flat]
    integ_rows = [[r["key"], r["kind"], r["type"], r["profile"], r["groups"], r["implied"],
                   {k: v for k, v in r["props"].items() if INTEG in classes_of(table_id, r["profile"]).get(k, set())}]
                  for r in flat]
    digests = scene_digests(ent_rows, hier_rows, integ_rows)
    profiles = sorted({r["profile"] for r in native})
    doc = {
        "document_type": "asi.inventory", "schema": "xprimeray.asi.inventory.r0.1",
        "contract_revision": CONTRACT_REVISION, "mode": "authoritative", "not_measurement_authority": True,
        "scene_unit_id": U.scene_unit_id, "legacy_scene_labels": list(U.entry["legacy_scene_labels"]),
        "source": {"kind": "tscn_text", "path": U.source_rel, "raw_sha256": sha256_hex(U.source_bytes)},
        "sidecar": {"path": U.sidecar_rel, "raw_sha256": sha256_hex(U.sidecar_bytes)},
        "parser_profile": PARSER_PROFILE,
        "type_profiles": [check_script_pins(table_id, p, corpus.project_root) for p in profiles],
        "unit_system": dict(UNIT_SYSTEM),
        "resources": entries, "entities": entities, "instances": instances, "expanded_entities": expanded,
        "links": links,
        "legacy_projection": {"status": "not_computable_offline", "domains": list(LEGACY_DOMAINS)},
    }
    check_authoritative_nfc(doc)
    digests["inventory_document_sha256"] = D("document", doc)
    doc["digests"] = digests
    session[U.scene_unit_id] = doc
    return doc


def generate(corpus, unit_id, validator=None, notices=None):
    """Load (with all snapshot checks) and build. Returns (doc, unit)."""
    table(corpus.table_id)  # refuses an unknown classification table
    corpus_check(load_corpus_sidecars(corpus, validator))
    U = load_unit(corpus, unit_id, (), validator, notices)
    return build_inventory(corpus, U), U
