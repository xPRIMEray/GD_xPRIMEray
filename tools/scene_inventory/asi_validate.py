"""Validation: schema, V-01..V-40, independent role derivation (N-01) and full regeneration.

Order of stages (each fail-closed; the first refusal wins):

  1. ASI-CJ1 strict parse (CJ1_*) and authoritative NFC check
  2. JSON Schema (pinned asi_schema_r0_1.json)                         SCHEMA_INVALID
  3. R1 capability profile (Curve, external_raw, effective/legacy)    UNSUPPORTED_RESOURCE, DIGEST_DOMAIN_MISMATCH
  4. snapshot binding against the corpus source and sidecar           V-08..V-12, V-16
  5. intrinsic document rules (resources, IDs, keys, parents, classes, links, presentation, role, entity and
     instance pins, overrides, cycles)                                 V-01..V-39
  6. independent document-level derivation (review N-01): the complete expected role set and predicate of
     every native and expanded entity, expanded-entity identity, scene digests      AUTHORITY_PROJECTION_INCONSISTENT,
                                                                       DIGEST_RECOMPUTE_MISMATCH
  7. document digest                                                   DIGEST_RECOMPUTE_MISMATCH
  8. full regeneration from source and sidecar; byte equality under CJ1               AUTHORITY_PROJECTION_INCONSISTENT

Stage 6 is written separately from the generating path in asi_roles.py and reads only the document (plus
regenerated inner-unit documents for instances), so a generator defect cannot validate itself.
"""
import copy
import json
import os

from asi_cj1 import (D, FORBIDDEN_R1_PREFIXES, Refusal, check_authoritative_nfc, cj1, cj1_parse, sha256_hex,
                     xid_decode)
from asi_classes import (ALIAS, CANDIDATE_TABLE, DRAFT_TABLE, EDITOR, INTEG, SCIENTIFIC_GROUPS, TRANSFORM_PROPS,
                         TRS_PROPS, alias_target, check_script_pins, classes_of, profile, table, table_status,
                         value_matches_type)
from asi_resources import RES_TYPES, check_document_resources
from asi_roles import entity_authored_preimage, role_preimage
from asi_units import (MAX_INSTANCE_DEPTH, generate, load_unit, read_bytes, scene_digests,
                       unit_pins_from_doc)

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_FILE = os.path.join(HERE, "asi_schema_r0_1.json")
# Byte pin of the R0.1 normative schema (SCENE_INVENTORY_SCHEMA_R0_1.json in the R0.1 record).
SCHEMA_SHA256 = "15e1841e319c033e970d01884145bf08febd61064bab176f2d645a51b983f134"
UNDER_REVIEW_PROFILES = ("godot45.Camera3D", "script.FieldSource3D", "script.RayBeamRenderer")


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
class SchemaValidator:
    def __init__(self):
        import jsonschema
        with open(SCHEMA_FILE, "rb") as fh:
            data = fh.read()
        if sha256_hex(data) != SCHEMA_SHA256:
            raise Refusal("SCHEMA_INVALID", f"asi_schema_r0_1.json SHA-256 {sha256_hex(data)} != pinned {SCHEMA_SHA256}")
        self.schema = json.loads(data.decode("utf-8"))
        jsonschema.Draft202012Validator.check_schema(self.schema)
        self._js = jsonschema
        self.full = jsonschema.Draft202012Validator(self.schema)
        self.sub = {t: jsonschema.Draft202012Validator({"$ref": f"#/$defs/{n}", "$defs": self.schema["$defs"]})
                    for t, n in (("asi.inventory", "inventory"), ("asi.sidecar", "sidecar"),
                                 ("asi.reconciliation_map", "reconciliation_map"))}

    def errors(self, doc):
        return list(self.full.iter_errors(doc))

    def require_valid(self, doc, doc_type=None):
        if not self.errors(doc):
            if doc_type is not None and doc.get("document_type") != doc_type:
                raise Refusal("SCHEMA_INVALID", f"document_type {doc.get('document_type')!r}, expected {doc_type}")
            return
        dt = doc.get("document_type") if isinstance(doc, dict) else None
        v = self.sub.get(dt, self.full)
        best = self._js.exceptions.best_match(v.iter_errors(doc)) or self._js.exceptions.best_match(self.full.iter_errors(doc))
        raise Refusal("SCHEMA_INVALID", f"{best.json_path}: {best.message[:300]}")


_SCHEMA = {}


def schema_validator():
    if "v" not in _SCHEMA:
        _SCHEMA["v"] = SchemaValidator()
    return _SCHEMA["v"]


# ---------------------------------------------------------------------------
# Stage 3: R1 capability profile
# ---------------------------------------------------------------------------
def check_capabilities(doc):
    for e in doc.get("resources", []):
        if e["record"]["class"] not in RES_TYPES:
            check_document_resources({"resources": [e], "entities": [], "instances": []})

    def scan(v, path):
        if isinstance(v, str):
            if v.startswith(FORBIDDEN_R1_PREFIXES) and not path.startswith("$.legacy_projection.domains"):
                raise Refusal("DIGEST_DOMAIN_MISMATCH", f"{path}: {v[:40]}... (R1 never emits effective or legacy "
                                                        "digests)", rule="V-40")
        elif isinstance(v, dict):
            for k, x in v.items():
                scan(x, f"{path}.{k}")
        elif isinstance(v, list):
            for i, x in enumerate(v):
                scan(x, f"{path}[{i}]")
    scan(doc, "$")


# ---------------------------------------------------------------------------
# Stage 5: intrinsic document rules (order fixed by the R0.1 negative controls)
# ---------------------------------------------------------------------------
def _table_of(doc, default_table):
    tids = {tp["classification_table"] for tp in doc["type_profiles"]}
    if len(tids) > 1:
        raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"mixed classification tables {sorted(tids)}", rule="V-23")
    tid = tids.pop() if tids else default_table
    table(tid)
    return tid


def _placement(e, keys):
    chain, cur = [], e
    while cur is not None:
        chain.append([cur["key"], cur["local_transform"]])
        cur = keys.get(cur["parent"]) if cur["parent"] else None
    return chain


def check_intrinsic(doc, table_id, unit_doc):
    """unit_doc(scene_unit_id) -> regenerated inventory of an instanced unit (raises MISSING_SCENE_UNIT)."""
    res = check_document_resources(doc)                                               # V-17..V-21
    ids = [e["asi_id"] for e in doc["entities"]] + [i["asi_id"] for i in doc["instances"]]
    seen = set()
    for a in ids:                                                                     # V-01..V-03
        if a in seen:
            raise Refusal("DUPLICATE_ID", a, rule="V-02")
        seen.add(a)
        if a.startswith("xid1_"):
            xid_decode(a)
        elif doc["mode"] == "authoritative":
            raise Refusal("PROVISIONAL_ID_IN_EVIDENCE", a, rule="V-07")
    keys = {e["key"]: e for e in doc["entities"]}
    for e in doc["entities"] + doc["instances"]:                                      # V-04, V-29
        if e["key"].rsplit("/", 1)[-1] != e["asi_id"]:
            raise Refusal("KEY_ID_MISMATCH", e["key"], rule="V-04")
        if "/" in e["key"]:
            raise Refusal("PARENT_SCOPE_VIOLATION", e["key"], rule="V-29")
    for e in doc["entities"]:
        if e["parent"] is not None and e["parent"] not in keys:
            raise Refusal("DANGLING_PARENT" if "/" not in e["parent"] else "PARENT_SCOPE_VIOLATION", e["parent"],
                          rule="V-29")
        props = classes_of(table_id, e["type_profile"])                               # V-13..V-15
        specs = profile(table_id, e["type_profile"])["properties"]
        for p, v in e["properties"].items():
            if p not in props:
                raise Refusal("UNCLASSIFIED_PROPERTY", f"{e['type_profile']}.{p}", rule="V-13")
            if EDITOR in props[p]:
                raise Refusal("EDITOR_ACTION_STORED", p, rule="V-14")
            if ALIAS in props[p] and alias_target(table_id, e["type_profile"], p) in e["properties"]:
                raise Refusal("ALIAS_CONFLICT", p, rule="V-15")
            if not value_matches_type(v, specs[p]):
                raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"{e['key']} {p}: value type differs from the "
                                                                   "declared type", rule="V-23")
    for i in doc["instances"]:
        if i["parent"] not in keys:
            raise Refusal("DANGLING_PARENT", i["parent"], rule="V-29")
    all_keys = set(keys) | {x["key"] for x in doc["expanded_entities"]}
    for l in doc["links"]:                                                            # V-30
        if l["from"] not in all_keys or l["to"] not in all_keys:
            raise Refusal("DANGLING_LINK", f"{l['from']} -> {l['to']}", rule="V-30")

    def pres(e):
        cur = e
        while cur is not None:
            if "presentation_only" in cur["groups"]:
                return True
            cur = keys.get(cur["parent"]) if cur["parent"] else None
        return False
    for e in doc["entities"]:                                                         # V-24, V-23, V-40
        p = pres(e)
        if p != e["presentation_subtree"] or (p and any(r != "presentation" for r in e["roles"])):
            raise Refusal("SCIENTIFIC_AUTHORITY_LEAKAGE", e["key"], rule="V-24")
        if p and (set(e["groups"]) | set(e["implied_groups"])) & SCIENTIFIC_GROUPS:
            raise Refusal("PRESENTATION_IN_SCIENTIFIC_GROUP", e["key"], rule="V-24")
        pl = _placement(e, keys)
        for role, body in e["roles"].items():
            if D("role." + role, role_preimage(e, role, body, pl)) != body["sha256"]:
                raise Refusal("DIGEST_RECOMPUTE_MISMATCH", f"{e['key']} {role}", rule="V-40")
            blob = json.dumps(body, sort_keys=True)
            if "visual_association" in blob:                                          # N-02 / T-PRES-3
                raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"{e['key']} {role}: visual association inside a "
                                                                   "role projection", rule="V-30")
        if D("entity.authored", entity_authored_preimage(table_id, e, pl)) != e["authored_entity_sha256"]:
            raise Refusal("DIGEST_RECOMPUTE_MISMATCH", f"{e['key']} entity", rule="V-40")
    for inst in doc["instances"]:                                                     # V-31, V-32, V-39
        uid = inst["unit"]["scene_unit_id"]
        inner = unit_doc(uid)
        if inst["unit"]["pins"] != unit_pins_from_doc(inner):
            bad = sorted(k for k, v in unit_pins_from_doc(inner).items() if inst["unit"]["pins"].get(k) != v)
            raise Refusal("STALE_DEPENDENCY_PIN", f"{uid}: {bad}", rule="V-32")
        if inst["unit"]["source_path"] != inner["source"]["path"]:
            raise Refusal("STALE_DEPENDENCY_PIN", f"{uid}: source_path", rule="V-32")
        inner_keys = {x["key"]: x for x in inner["entities"]}
        for ov in inst["overrides"]:
            tgt = inner_keys.get(ov["target"])
            if tgt is None:
                raise Refusal("DANGLING_OVERRIDE_TARGET", ov["target"], rule="V-39")
            specs = profile(table_id, tgt["type_profile"])["properties"]
            if ov["property"] not in specs:
                raise Refusal("UNKNOWN_OVERRIDE_PROPERTY", f"{tgt['type_profile']}.{ov['property']}", rule="V-39")
            if not value_matches_type(ov["value"], specs[ov["property"]]):
                raise Refusal("OVERRIDE_TYPE_MISMATCH", f"{tgt['type_profile']}.{ov['property']}", rule="V-39")
    detect_unit_cycles(doc, unit_doc)                                                 # V-38
    return res


def detect_unit_cycles(doc, unit_doc):
    def visit(d, stack):
        uid = d["scene_unit_id"]
        if uid in stack:
            raise Refusal("INSTANCE_CYCLE", " -> ".join(stack + [uid]), rule="V-38")
        if len(stack) >= MAX_INSTANCE_DEPTH:
            raise Refusal("INSTANCE_DEPTH_EXCEEDED", " -> ".join(stack + [uid]), rule="V-38")
        for i in d["instances"]:
            visit(doc if i["unit"]["scene_unit_id"] == doc["scene_unit_id"] else unit_doc(i["unit"]["scene_unit_id"]),
                  stack + [uid])
    visit(doc, [])


# ---------------------------------------------------------------------------
# Stage 6: independent document-level derivation (N-01)
# ---------------------------------------------------------------------------
def _lt_from(props):
    lt = {k: v for k, v in props.items() if k in TRANSFORM_PROPS}
    if "transform" in lt and any(k in lt for k in TRS_PROPS):
        raise Refusal("UNSUPPORTED_CONSTRUCT", "Transform3D and TRS on one node after overrides", rule="V-12")
    return lt or None


def document_graph(doc, unit_doc, prefix="", depth=0):
    """Flattened entity graph built only from inventory documents and their recorded overrides."""
    if depth > MAX_INSTANCE_DEPTH:
        raise Refusal("INSTANCE_DEPTH_EXCEEDED", doc["scene_unit_id"], rule="V-38")
    pk = (lambda k: (prefix + "/" + k) if prefix else k)
    nodes = []
    for e in doc["entities"]:
        nodes.append({"key": pk(e["key"]), "inner_key": e["key"], "instance": prefix or None,
                      "unit": doc["scene_unit_id"], "kind": e["kind"], "node_type": e["node_type"],
                      "type_profile": e["type_profile"], "parent": pk(e["parent"]) if e["parent"] else None,
                      "sibling_ordinal": e["sibling_ordinal"], "lt": copy.deepcopy(e["local_transform"]),
                      "groups": list(e["groups"]), "implied": list(e["implied_groups"]),
                      "props": copy.deepcopy(e["properties"]), "overridden": [], "declared_roles": e["roles"]})
    for inst in doc["instances"]:
        ikey = pk(inst["key"])
        inner = unit_doc(inst["unit"]["scene_unit_id"])
        sub = document_graph(inner, unit_doc, ikey, depth + 1)
        native_inner = {n["inner_key"]: n for n in sub if n["instance"] == ikey}
        for ov in inst["overrides"]:
            t = native_inner[ov["target"]]
            t["props"][ov["property"]] = copy.deepcopy(ov["value"])
            t["overridden"] = sorted(set(t["overridden"]) | {ov["property"]})
            if ov["property"] in TRANSFORM_PROPS:
                t["lt"] = _lt_from(t["props"])
        roots = [n for n in sub if n["instance"] == ikey and n["parent"] is None]
        if len(roots) != 1:
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"{ikey}: instanced unit has {len(roots)} roots")
        roots[0]["parent"] = pk(inst["parent"])
        roots[0]["sibling_ordinal"] = inst["sibling_ordinal"]
        nodes.extend(sub)
    return nodes


def _layer(body_node):
    v = body_node["props"].get("collision_layer")
    return 1 if v is None else v["v"]  # Godot default collision_layer = 1


def derive_expected_roles(table_id, nodes):
    """Contract 4.3 predicates, re-derived from the flattened document graph. {key: {role: predicate}}."""
    by_key = {n["key"]: n for n in nodes}
    kids = {}
    for n in nodes:
        kids.setdefault(n["parent"], []).append(n)

    def in_presentation_subtree(n):
        while n is not None:
            if "presentation_only" in n["groups"]:
                return True
            n = by_key.get(n["parent"])
        return False

    def shape_enabled(s):
        return "shape" in s["props"] and not (s["props"].get("disabled") or {}).get("v", False)

    expected = {}
    for n in nodes:
        want_kind = profile(table_id, n["type_profile"])["kind"]
        if want_kind != n["kind"]:
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"{n['key']}: kind {n['kind']} but profile "
                                                               f"{n['type_profile']} is {want_kind}", rule="V-23")
        parent = by_key.get(n["parent"])
        exp = {}
        if n["kind"] == "field_source":
            exp = {"transport": "T-FIELD-1", "presentation": "P-FIELD-1"}
        elif n["kind"] == "geometry_body":
            exp["observation"] = "O-BODY-1"
            direct_shapes = [c for c in kids.get(n["key"], []) if c["kind"] == "collision_primitive"]
            if _layer(n) != 0 and any(shape_enabled(s) for s in direct_shapes):
                exp["transport"] = "T-BODY-1"
        elif n["kind"] == "collision_primitive":
            if parent is not None and parent["kind"] == "geometry_body" and _layer(parent) != 0:
                if shape_enabled(n):
                    exp["transport"] = "T-PRIM-1"
                if "shape" in n["props"] and "spatial_kernel_excluded" not in parent["groups"]:
                    exp["contact"] = "C-PRIM-1"
        elif n["kind"] == "visual":
            exp["presentation"] = "P-VIS-1"
            if parent is not None and parent["kind"] == "geometry_body":
                if sum(1 for c in kids.get(parent["key"], []) if c["kind"] == "visual") == 1:
                    exp["observation"] = "O-VIS-1"
        elif n["kind"] == "group":
            if in_presentation_subtree(n):
                exp["presentation"] = "P-GROUP-1"
        elif n["kind"] == "camera_instrument":
            exp["instrument"] = "I-CAM-1"
        elif n["kind"] == "renderer_instrument":
            exp["instrument"] = "I-RBR-1"
        else:
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"{n['key']}: kind {n['kind']} outside the R1 profile")
        expected[n["key"]] = exp
    return expected


def check_independent(doc, table_id, unit_doc):
    nodes = document_graph(doc, unit_doc)
    expected = derive_expected_roles(table_id, nodes)
    by_key = {n["key"]: n for n in nodes}
    for e in doc["entities"]:
        got = {r: b["predicate"] for r, b in e["roles"].items()}
        exp = expected[e["key"]]
        if got != exp:
            missing = sorted(set(exp) - set(got))
            extra = sorted(set(got) - set(exp))
            wrong = sorted(r for r in set(got) & set(exp) if got[r] != exp[r])
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT",
                          f"{e['label']} ({e['key']}): missing roles {missing}, unexpected roles {extra}, wrong "
                          f"predicates {wrong}", rule="V-23")
    exp_expanded = {n["key"]: n for n in nodes if n["instance"] is not None}
    got_expanded = {x["key"]: x for x in doc["expanded_entities"]}
    if set(exp_expanded) != set(got_expanded):
        raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", "expanded_entities key set differs from the expansion of "
                                                           "the recorded instances", rule="V-23")
    for k, n in exp_expanded.items():
        x = got_expanded[k]
        if (x["instance"], x["unit"], x["inner_key"], x["kind"], x["overridden"]) != (
                n["instance"], n["unit"], n["inner_key"], n["kind"], n["overridden"]):
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"expanded entity {k} identity fields", rule="V-23")
        if set(x["roles"]) != set(expected[k]):
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT",
                          f"expanded {k}: roles {sorted(x['roles'])} != expected {sorted(expected[k])}", rule="V-23")
    # scene digests recomputed from the graph (V-40)
    rows = [(e["key"], {r: b["sha256"] for r, b in e["roles"].items()}) for e in doc["entities"]]
    rows += [(x["key"], dict(x["roles"])) for x in doc["expanded_entities"]]
    hier = [[n["key"], n["parent"], n["sibling_ordinal"], n["lt"]] for n in nodes]
    integ = [[n["key"], n["kind"], n["node_type"], n["type_profile"], n["groups"], n["implied"],
              {k: v for k, v in n["props"].items() if INTEG in classes_of(table_id, n["type_profile"]).get(k, set())}]
             for n in nodes]
    want = scene_digests(rows, hier, integ)
    for k, v in want.items():
        if doc["digests"][k] != v:
            raise Refusal("DIGEST_RECOMPUTE_MISMATCH", k, rule="V-40")
    return expected


# ---------------------------------------------------------------------------
# Whole-document validation
# ---------------------------------------------------------------------------
def first_difference(a, b, path="$"):
    if type(a) is not type(b):
        return path
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}.{k}"
            d = first_difference(a[k], b[k], f"{path}.{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path} (length {len(a)} vs {len(b)})"
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_difference(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    return None if a == b else path


def qualification(doc):
    tid = doc["type_profiles"][0]["classification_table"] if doc["type_profiles"] else None
    status = table_status(tid) if tid else None
    profs = sorted({tp["profile_id"] for tp in doc["type_profiles"]} & set(UNDER_REVIEW_PROFILES))
    if tid == DRAFT_TABLE:
        return {"status": "R0_1_EXAMPLE_CONFORMANCE_ONLY", "classification_table": tid,
                "note": "draft table reproduces the published R0.1 examples; not for real-fixture qualification"}
    if status == "candidate_unreviewed_n03":
        return {"status": "UNQUALIFIED_PENDING_N03_REVIEW", "classification_table": tid,
                "profiles_under_review": profs,
                "note": "classification table awaits independent review (review N-03); digests are declared-state "
                        "results only and are not accepted as qualified scientific-fixture digests"}
    return {"status": "QUALIFIED_TABLE", "classification_table": tid, "profiles_under_review": []}


def validate_document(doc, corpus=None, unit_doc=None, regenerate=True, validator=None):
    """Validate an in-memory inventory document. Returns a report dict; raises Refusal on the first failure."""
    validator = validator or schema_validator()
    if doc.get("mode") == "authoritative":
        check_authoritative_nfc(doc)
    validator.require_valid(doc, "asi.inventory")
    check_capabilities(doc)
    table_id = _table_of(doc, corpus.table_id if corpus else CANDIDATE_TABLE)
    notices = []
    U = None
    if corpus is not None:
        if table_id != corpus.table_id:
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", f"document table {table_id} != corpus table "
                                                               f"{corpus.table_id}", rule="V-23")
        entry = corpus.unit(doc["scene_unit_id"])
        U = load_unit(corpus, doc["scene_unit_id"], (), validator, notices)          # V-08..V-12 and V-09
        if doc["sidecar"]["raw_sha256"] != sha256_hex(U.sidecar_bytes) or doc["sidecar"]["path"] != entry["sidecar"]:
            raise Refusal("SIDECAR_PIN_MISMATCH", doc["sidecar"]["path"], rule="V-10")
        if doc["source"]["raw_sha256"] != sha256_hex(U.source_bytes):
            raise Refusal("SOURCE_CHANGED_RECONCILIATION_REQUIRED", doc["source"]["path"], rule="V-09")
        for tp in doc["type_profiles"]:                                              # V-16
            if tp != check_script_pins(table_id, tp["profile_id"], corpus.project_root):
                raise Refusal("TYPE_PROFILE_STALE", tp["profile_id"], rule="V-16")
        cache = {}

        def unit_doc(uid):
            if uid not in cache:
                cache[uid], _ = generate(corpus, uid, validator)
            return cache[uid]
    elif unit_doc is None:
        def unit_doc(uid):
            raise Refusal("MISSING_SCENE_UNIT", uid, rule="V-31")
    check_intrinsic(doc, table_id, unit_doc)
    expected = check_independent(doc, table_id, unit_doc)
    if D("document", {k: v for k, v in doc.items() if k != "digests"}) != doc["digests"]["inventory_document_sha256"]:
        raise Refusal("DIGEST_RECOMPUTE_MISMATCH", "document", rule="V-40")
    if corpus is not None and regenerate:
        regen, _ = generate(corpus, doc["scene_unit_id"], validator)
        if cj1(regen) != cj1(doc):
            raise Refusal("AUTHORITY_PROJECTION_INCONSISTENT", "inventory differs from regeneration at "
                                                               f"{first_difference(regen, doc)}", rule="V-23")
    return {"result": "VALID", "scene_unit_id": doc["scene_unit_id"], "digests": doc["digests"],
            "entities": len(doc["entities"]), "expanded_entities": len(doc["expanded_entities"]),
            "instances": len(doc["instances"]), "resources": len(doc["resources"]),
            "roles": {k: sorted(v) for k, v in sorted(expected.items())}, "notices": notices,
            "qualification": qualification(doc), "regenerated": bool(corpus is not None and regenerate)}


def validate_inventory_bytes(data, corpus=None, unit_doc=None, regenerate=True):
    doc = cj1_parse(data)
    if not isinstance(doc, dict):
        raise Refusal("SCHEMA_INVALID", "top level is not an object")
    return validate_document(doc, corpus, unit_doc, regenerate)


def validate_inventory_file(path, corpus=None, regenerate=True):
    return validate_inventory_bytes(read_bytes(path), corpus, None, regenerate)
