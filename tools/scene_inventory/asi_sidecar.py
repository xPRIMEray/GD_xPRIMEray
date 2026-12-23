"""Snapshot-bound sidecars: mint, reconcile report, reconcile apply; atomic output (contract 3 and 10).

Continuity is never inferred. `reconcile report` is display-only: it computes candidate sets and ambiguity
for the operator and never selects, ranks or defaults a disposition. `reconcile apply` accepts only an
explicit, complete, one-to-one operator map pinned to the old sidecar and both sources.
"""
import os
import secrets

from asi_cj1 import Refusal, cj1, cj1_parse, mint_xid, pretty, sha256_hex, xid_decode
from asi_resources import build_resources
from asi_tscn import PARSER_PROFILE, parse_tscn
from asi_units import (INSTANCE_NODE_TYPE, PARTIAL_SUFFIX, check_sidecar_intrinsic, corpus_check,
                       load_corpus_sidecars, load_sidecar, node_profile, read_bytes, subres_lookup,
                       type_node_props)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
INVENTORIES_DIR = os.path.join(HERE, "inventories")
FORBIDDEN_OUTPUT_SUFFIXES = (".tscn", ".tres", ".uid", ".import", ".godot", ".cs", ".gd", ".res", ".scn")


# ---------------------------------------------------------------------------
# Output location policy and atomic writes (contract section 10)
# ---------------------------------------------------------------------------
def _norm(p):
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _within(p, root):
    p, root = _norm(p), _norm(root)
    return p == root or p.startswith(root.rstrip("\\/") + os.sep)


def check_output_location(path, repo_root=None, inventories_dir=None):
    """Writes only under tools/scene_inventory/inventories/ or a caller-named directory outside the repository."""
    repo_root = repo_root or REPO_ROOT
    inventories_dir = inventories_dir or INVENTORIES_DIR
    name = os.path.basename(path)
    if name.lower().endswith(FORBIDDEN_OUTPUT_SUFFIXES) or name == "project.godot" or name.endswith(PARTIAL_SUFFIX):
        raise Refusal("OUTPUT_LOCATION_REFUSED", f"{name}: R1 never writes Godot, source or partial-output names")
    if _within(path, inventories_dir):
        return
    if _within(path, repo_root):
        raise Refusal("OUTPUT_LOCATION_REFUSED", f"{path}: inside the repository but outside "
                                                 "tools/scene_inventory/inventories/")


def atomic_write(target, data, validate=None, precondition_sha256=None, repo_root=None, inventories_dir=None,
                 _write=None):
    """Temp file in the same directory -> fsync -> re-read -> re-validate -> precondition -> os.replace.

    precondition_sha256=None means the target must not exist. Any refusal or I/O fault leaves no file at the
    target and no partially written authoritative document (PARTIAL_OUTPUT_REFUSED for I/O faults).
    """
    check_output_location(target, repo_root, inventories_dir)

    def precondition():
        if precondition_sha256 is None:
            if os.path.exists(target):
                raise Refusal("OUTPUT_PRECONDITION_FAILED", f"{target} exists and no precondition hash was given")
        else:
            try:
                cur = sha256_hex(read_bytes(target))
            except Refusal:
                cur = None
            if cur != precondition_sha256:
                raise Refusal("OUTPUT_PRECONDITION_FAILED", f"{target}: current SHA-256 {cur} != precondition "
                                                            f"{precondition_sha256}")
    precondition()
    d = os.path.dirname(os.path.abspath(target))
    if not os.path.isdir(d):
        raise Refusal("OUTPUT_LOCATION_REFUSED", f"{d} does not exist (R1 never creates directories implicitly)")
    tmp = os.path.join(d, f".{os.path.basename(target)}.{secrets.token_hex(6)}{PARTIAL_SUFFIX}")
    try:
        with open(tmp, "xb") as fh:
            (_write or (lambda f, b: f.write(b)))(fh, data)
            fh.flush()
            os.fsync(fh.fileno())
        with open(tmp, "rb") as fh:
            back = fh.read()
        if back != data:
            raise OSError("re-read bytes differ from written bytes")
        if validate is not None:
            validate(back)
        precondition()
        os.replace(tmp, target)
    except Refusal:
        _discard(tmp)
        raise
    except OSError as e:
        _discard(tmp)
        raise Refusal("PARTIAL_OUTPUT_REFUSED", f"I/O fault writing {target}: {e}", rule="V-40")
    return sha256_hex(data)


def _discard(tmp):
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except OSError:
        pass  # a leftover keeps the PARTIAL_SUFFIX, which every reader refuses


# ---------------------------------------------------------------------------
# Local content (display and reconciliation support; never identity)
# ---------------------------------------------------------------------------
def scan_source(corpus, source_bytes, source_rel):
    """Parse a source and type its nodes without any sidecar. Returns [{locator, content_sha256, content}]."""
    if b"\r" in source_bytes:
        raise Refusal("SOURCE_CRLF_UNSUPPORTED", source_rel, rule="V-11")
    ps = parse_tscn(source_bytes)
    sub_digests, records, _ = build_resources(ps.sub, source_rel)
    out = []
    for n in ps.nodes:
        if n["override_of"] is not None:
            continue
        if n["instance"] is not None:
            ext = ps.ext.get(n["instance"]) or {}
            content = {"node_type": INSTANCE_NODE_TYPE, "scene": ext.get("path"),
                       "props": [[k, repr(v)] for k, v, _ in n["props"]]}
            ntype = INSTANCE_NODE_TYPE
        else:
            pid = node_profile(corpus.table_id, ps, n)
            props = type_node_props(corpus.table_id, pid, n["props"], f"node {n['path']}",
                                    subres_lookup(sub_digests), records)
            content = {"node_type": n["type"], "type_profile": pid, "groups": sorted(n["groups"]), "props": props}
            ntype = n["type"]
        out.append({"locator": {"node_path": n["path"], "section_ordinal": n["ordinal"], "node_type": ntype},
                    "content_sha256": sha256_hex(cj1(content)), "label": n["name"]})
    return out


# ---------------------------------------------------------------------------
# mint
# ---------------------------------------------------------------------------
def mint_ids(count, exclude=()):
    exclude = set(exclude)
    out = []
    while len(out) < count:
        x = mint_xid()
        if x not in exclude and x not in out:
            out.append(x)
    return out


def mint_sidecar(corpus, unit_id, validator):
    """Initial sidecar for an unbound source: one fresh CSPRNG ID per identity node, in section order."""
    entry = corpus.unit(unit_id)
    if os.path.exists(corpus.abspath(entry["sidecar"])):
        raise Refusal("OUTPUT_PRECONDITION_FAILED", f"{entry['sidecar']} already exists; a bound source changes only "
                                                    "through `reconcile apply`")
    src = read_bytes(corpus.abspath(entry["source"]))
    nodes = scan_source(corpus, src, entry["source"])
    used = set(corpus_check(load_corpus_sidecars(corpus, validator)))
    ids = mint_ids(len(nodes), used)
    sc = {"document_type": "asi.sidecar", "schema": "xprimeray.asi.sidecar.r0.1", "scene_unit_id": unit_id,
          "source_binding": {"path": entry["source"], "raw_sha256": sha256_hex(src), "parser_profile": PARSER_PROFILE},
          "mappings": [{"asi_id": i, "locator": n["locator"]} for i, n in zip(ids, nodes)],
          "retired_ids": [], "reconciliation_history": []}
    validator.require_valid(sc, "asi.sidecar")
    check_sidecar_intrinsic(sc)
    corpus_check(load_corpus_sidecars(corpus, validator) + [sc])
    return pretty(sc), sc


# ---------------------------------------------------------------------------
# reconcile report (display only)
# ---------------------------------------------------------------------------
def reconcile_report(corpus, unit_id, old_source_bytes, new_source_bytes, new_source_rel, validator):
    entry = corpus.unit(unit_id)
    sc_bytes = read_bytes(corpus.abspath(entry["sidecar"]))
    sc = load_sidecar(sc_bytes, validator)
    if sha256_hex(old_source_bytes) != sc["source_binding"]["raw_sha256"]:
        raise Refusal("STALE_RECONCILIATION_MAP", "the old source given does not hash to the sidecar pin", rule="V-36")
    old = {tuple(sorted(x["locator"].items())): x for x in scan_source(corpus, old_source_bytes, entry["source"])}
    new = scan_source(corpus, new_source_bytes, new_source_rel)
    entries = []
    for m in sc["mappings"]:
        o = old[tuple(sorted(m["locator"].items()))]
        cands = [n["locator"] for n in new
                 if n["locator"]["node_type"] == m["locator"]["node_type"] and n["content_sha256"] == o["content_sha256"]]
        entries.append({"asi_id": m["asi_id"], "old_locator": m["locator"], "old_label": o["label"],
                        "old_content_sha256": o["content_sha256"],
                        "same_locator_in_new_source": any(n["locator"] == m["locator"] for n in new),
                        "same_local_content_candidates": cands, "ambiguity_set_size": len(cands),
                        "ambiguous": len(cands) > 1, "no_equal_content_candidate": not cands})
    new_nodes = []
    for n in new:
        same = [m["asi_id"] for m in sc["mappings"]
                if m["locator"]["node_type"] == n["locator"]["node_type"] and
                old[tuple(sorted(m["locator"].items()))]["content_sha256"] == n["content_sha256"]]
        new_nodes.append({"locator": n["locator"], "label": n["label"], "content_sha256": n["content_sha256"],
                          "old_ids_with_equal_local_content": same})
    return {"document_type": "asi.reconciliation_report", "display_only": True, "scene_unit_id": unit_id,
            "old_sidecar_raw_sha256": sha256_hex(sc_bytes), "old_source_raw_sha256": sha256_hex(old_source_bytes),
            "new_source_raw_sha256": sha256_hex(new_source_bytes), "new_source_path": new_source_rel,
            "note": "Candidate sets are computed for display. They never select, rank or default a disposition. "
                    "Continuity exists only where the operator declares it in a reconciliation map.",
            "old_ids": entries, "new_nodes": new_nodes}


# ---------------------------------------------------------------------------
# reconcile apply
# ---------------------------------------------------------------------------
def _lk(loc):
    return (loc["node_path"], loc["section_ordinal"], loc["node_type"])


def validate_reconciliation(mp, old_sidecar, old_sidecar_bytes, new_source_bytes, new_locators):
    """V-33..V-37. new_locators: [locator] of the new source's identity nodes."""
    if sha256_hex(old_sidecar_bytes) != mp["old_sidecar_raw_sha256"] or \
            old_sidecar["source_binding"]["raw_sha256"] != mp["old_source_raw_sha256"] or \
            sha256_hex(new_source_bytes) != mp["new_source_raw_sha256"] or \
            mp["scene_unit_id"] != old_sidecar["scene_unit_id"]:
        raise Refusal("STALE_RECONCILIATION_MAP", "map pins do not match the old sidecar and both sources", rule="V-36")
    new_set = {_lk(l) for l in new_locators}
    old = {m["asi_id"]: m["locator"] for m in old_sidecar["mappings"]}
    retired = {r["asi_id"] for r in old_sidecar["retired_ids"]}
    disp = {}
    for d in mp["dispositions"]:
        if d["asi_id"] in disp:
            raise Refusal("RECONCILIATION_AMBIGUOUS", f"{d['asi_id']} has two dispositions", rule="V-35")
        if d["asi_id"] not in old:
            raise Refusal("RECONCILIATION_INCOMPLETE", f"unknown old ID {d['asi_id']} is not mapped by the old "
                                                       "sidecar", rule="V-34")
        disp[d["asi_id"]] = d
    if set(disp) != set(old):
        raise Refusal("RECONCILIATION_INCOMPLETE", "no disposition for " + ",".join(sorted(set(old) - set(disp))),
                      rule="V-34")
    claimed, flagged = {}, []
    for aid in [m["asi_id"] for m in old_sidecar["mappings"]]:
        d = disp[aid]
        if d["action"] != "retain":
            continue
        loc = d["new_locator"]
        if _lk(loc) not in new_set:
            raise Refusal("UNKNOWN_LOCATOR", f"retain {aid} -> {loc['node_path']}", rule="V-08")
        if _lk(loc) in claimed:
            raise Refusal("RECONCILIATION_AMBIGUOUS", f"{loc['node_path']} claimed by {claimed[_lk(loc)]} and {aid}",
                          rule="V-35")
        if loc["node_type"] != old[aid]["node_type"]:
            raise Refusal("RECONCILE_KIND_CHANGE", f"{aid}: {old[aid]['node_type']} -> {loc['node_type']}", rule="V-37")
        if loc != old[aid]:
            if not d.get("continuity_basis"):
                raise Refusal("CONTINUITY_BASIS_REQUIRED", f"{aid}: locator changed", rule="V-33")
            flagged.append({"asi_id": aid, "old_locator": old[aid], "new_locator": loc,
                            "continuity_basis": d["continuity_basis"]})
        claimed[_lk(loc)] = aid
    minted = set()
    for a in mp["new_node_actions"]:
        loc = a["locator"]
        if _lk(loc) not in new_set:
            raise Refusal("UNKNOWN_LOCATOR", f"mint at {loc['node_path']}", rule="V-08")
        if _lk(loc) in claimed:
            raise Refusal("RECONCILIATION_AMBIGUOUS", f"{loc['node_path']} has two outcomes", rule="V-35")
        xid_decode(a["asi_id"])
        if a["asi_id"] in old or a["asi_id"] in minted:
            raise Refusal("DUPLICATE_ID", a["asi_id"], rule="V-02")
        if a["asi_id"] in retired:
            raise Refusal("RETIRED_ID_REUSED", a["asi_id"], rule="V-06")
        minted.add(a["asi_id"])
        claimed[_lk(loc)] = a["asi_id"]
    if set(claimed) != new_set:
        missing = sorted(l[0] for l in new_set - set(claimed))
        raise Refusal("RECONCILIATION_INCOMPLETE", f"new nodes without an outcome: {missing}", rule="V-34")
    return claimed, flagged


def reconcile_apply(corpus, unit_id, map_bytes, new_source_bytes, new_source_rel, validator):
    """Returns (new sidecar bytes, summary). Writes nothing; the caller writes atomically."""
    entry = corpus.unit(unit_id)
    sc_bytes = read_bytes(corpus.abspath(entry["sidecar"]))
    sc = load_sidecar(sc_bytes, validator)
    check_sidecar_intrinsic(sc)
    mp = cj1_parse(map_bytes)
    validator.require_valid(mp, "asi.reconciliation_map")
    new = scan_source(corpus, new_source_bytes, new_source_rel)
    claimed, flagged = validate_reconciliation(mp, sc, sc_bytes, new_source_bytes, [n["locator"] for n in new])
    new_hash = sha256_hex(new_source_bytes)
    retired = list(sc["retired_ids"]) + [
        {"asi_id": d["asi_id"], "retired_at_source_raw_sha256": new_hash, "reason": d["retire_reason"]}
        for d in mp["dispositions"] if d["action"] == "retire"]
    nsc = {"document_type": "asi.sidecar", "schema": "xprimeray.asi.sidecar.r0.1", "scene_unit_id": unit_id,
           "source_binding": {"path": new_source_rel, "raw_sha256": new_hash, "parser_profile": PARSER_PROFILE},
           "mappings": [{"asi_id": claimed[_lk(n["locator"])], "locator": n["locator"]} for n in new],
           "retired_ids": retired,
           "reconciliation_history": list(sc["reconciliation_history"]) + [
               {"from_source_raw_sha256": sc["source_binding"]["raw_sha256"], "to_source_raw_sha256": new_hash,
                "map_raw_sha256": sha256_hex(map_bytes)}]}
    validator.require_valid(nsc, "asi.sidecar")
    check_sidecar_intrinsic(nsc)
    others = [s for s in load_corpus_sidecars(corpus, validator) if s["scene_unit_id"] != unit_id]
    corpus_check(others + [nsc])
    summary = {"retained": sum(1 for d in mp["dispositions"] if d["action"] == "retain"),
               "retired": sum(1 for d in mp["dispositions"] if d["action"] == "retire"),
               "minted": len(mp["new_node_actions"]), "locator_changed_retains_flagged": flagged}
    return pretty(nsc), summary
