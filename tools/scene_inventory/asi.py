#!/usr/bin/env python3
"""xPRIMEray Authoritative Scene Inventory, SCENE-ID-R1 offline CLI.

Declared-state tooling only: not measurement authority. No Godot, no build, no network. It never writes
.tscn/.tres/.uid/.import/project files; writing commands write only under tools/scene_inventory/inventories/
or a caller-named directory outside the repository, atomically.

Exit status: 0 success, 3 refused (a stable code is printed), 2 usage error, 1 internal error,
4 `compare` found two same-domain digests unequal.
Run `python -B asi.py --help`, and README.md for examples.
"""
import argparse
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from asi_cj1 import (Refusal, cj1, cj1_parse, compare_digests, D, prov_id, require_unicode_14, sha256_hex,  # noqa: E402
                     xid_decode, pretty)
from asi_classes import table, table_status  # noqa: E402
from asi_resources import CAPABILITIES  # noqa: E402
from asi_sidecar import (atomic_write, mint_ids, mint_sidecar, reconcile_apply, reconcile_report,  # noqa: E402
                         scan_source)
from asi_units import Corpus, corpus_check, generate, load_corpus_sidecars, read_bytes  # noqa: E402
from asi_validate import schema_validator, validate_inventory_bytes  # noqa: E402

EXIT_OK, EXIT_INTERNAL, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3


def out(line=""):
    sys.stdout.write(line + "\n")


def _write_json_report(path, obj):
    if path:
        atomic_write(os.path.abspath(path), pretty(obj))
        out(f"report written: {path}")


def cmd_capabilities(a):
    out(json.dumps({"tool": "asi.py", "contract_revision": "SCENE-ID-R0.1", "implementation": "SCENE-ID-R1",
                    "parser_profile": "asi-tscn-profile-r0.1", "capabilities": CAPABILITIES,
                    "classification_tables": {t: table_status(t) for t in ("asi-class-r0.1-draft",
                                                                            "asi-class-r1.0-candidate")},
                    "not_measurement_authority": True}, indent=2, sort_keys=True))
    return EXIT_OK


def cmd_canon(a):
    data = read_bytes(a.file)
    v = cj1_parse(data)
    changes = []
    b = cj1(v, changes)
    if a.authoritative:
        from asi_cj1 import check_authoritative_nfc
        check_authoritative_nfc(v)
    out(f"canonical_utf8_hex: {b.hex()}")
    out(f"canonical_sha256:   {sha256_hex(b)}")
    out(f"nfc_changed_paths:  {changes}")
    if a.domain:
        out(f"digest:             {D(a.domain, v)}")
    return EXIT_OK


def cmd_compare(a):
    eq = compare_digests(a.a, a.b)
    out("EQUAL" if eq else "NOT_EQUAL (same domain)")
    return EXIT_OK if eq else 4


def cmd_xid(a):
    for s in a.ids:
        out(f"{s}  OK  uint128={xid_decode(s):032x}")
    return EXIT_OK


def cmd_inspect(a):
    """Diagnostic view without a sidecar: provisional IDs, kinds, types. Never written to a file."""
    c = Corpus(a.corpus)
    entry = c.unit(a.unit)
    src = read_bytes(c.abspath(entry["source"]))
    nodes = scan_source(c, src, entry["source"])
    out(f"DIAGNOSTIC ONLY (prov1_ IDs are path-derived, never evidence). source {entry['source']} "
        f"sha256 {sha256_hex(src)}")
    for n in nodes:
        loc = n["locator"]
        out(f"  {prov_id(a.unit, loc['node_path'])}  #{loc['section_ordinal']:<3} {loc['node_type']:<20} "
            f"{loc['node_path']}")
    return EXIT_OK


def cmd_mint(a):
    v = schema_validator()
    if a.count is not None:
        if a.corpus or a.unit or a.out_dir:
            raise SystemExit("mint --count prints IDs only; it takes no --corpus/--unit/--out-dir")
        exclude = set()
        if a.exclude_corpus:
            exclude = set(corpus_check(load_corpus_sidecars(Corpus(a.exclude_corpus), v)))
        for x in mint_ids(a.count, exclude):
            out(x)
        return EXIT_OK
    if not (a.corpus and a.unit and a.out_dir):
        raise SystemExit("mint needs --count N, or --corpus, --unit and --out-dir")
    c = Corpus(a.corpus)
    data, sc = mint_sidecar(c, a.unit, v)
    target = os.path.join(os.path.abspath(a.out_dir), os.path.basename(c.unit(a.unit)["sidecar"]))
    atomic_write(target, data, validate=lambda b: v.require_valid(cj1_parse(b), "asi.sidecar"))
    out(f"MINTED {len(sc['mappings'])} IDs -> {target}  sha256 {sha256_hex(data)}")
    return EXIT_OK


def _summary(rep):
    out(f"  scene_unit_id      {rep['scene_unit_id']}")
    for k in ("entities", "expanded_entities", "instances", "resources"):
        out(f"  {k:<18} {rep[k]}")
    for k, v in sorted(rep["digests"].items()):
        out(f"  {k:<28} {v}")
    q = rep["qualification"]
    out(f"  QUALIFICATION      {q['status']}  (table {q['classification_table']})")
    if q.get("profiles_under_review"):
        out(f"                     profiles under review: {', '.join(q['profiles_under_review'])}")
    for n in rep["notices"]:
        out(f"  NOTICE {n['code']} [{n['rule']}] {n['node']}: {n['detail']}")


def cmd_generate(a):
    c = Corpus(a.corpus)
    v = schema_validator()
    notices = []
    doc, _ = generate(c, a.unit, v, notices)
    data = pretty(doc)
    name = os.path.basename(c.unit(a.unit)["inventory"])
    target = os.path.join(os.path.abspath(a.out_dir), name) if a.out_dir else c.abspath(c.unit(a.unit)["inventory"])
    reps = []
    atomic_write(target, data, validate=lambda b: reps.append(validate_inventory_bytes(b, c)),
                 precondition_sha256=a.precondition_sha256)
    out(f"GENERATED {target}")
    out(f"  file_sha256        {sha256_hex(data)}")
    _summary(reps[-1])
    _write_json_report(a.report_json, reps[-1])
    return EXIT_OK


def cmd_validate(a):
    c = Corpus(a.corpus) if a.corpus else None
    rep = validate_inventory_bytes(read_bytes(a.inventory), c, regenerate=not a.no_regenerate)
    out(f"VALID {a.inventory}")
    _summary(rep)
    if not rep["regenerated"]:
        out("  NOTE               no corpus given or --no-regenerate: source binding and regeneration were not checked")
    _write_json_report(a.report_json, rep)
    return EXIT_OK


def cmd_reconcile_report(a):
    c = Corpus(a.corpus)
    rep = reconcile_report(c, a.unit, read_bytes(a.old_source), read_bytes(c.abspath(a.new_source)), a.new_source,
                           schema_validator())
    out("RECONCILIATION REPORT (display only; selects nothing)")
    for e in rep["old_ids"]:
        tag = "AMBIGUOUS" if e["ambiguous"] else ("NO-EQUAL-CONTENT" if e["no_equal_content_candidate"] else "single")
        cands = ", ".join(f"{x['node_path']}#{x['section_ordinal']}" for x in e["same_local_content_candidates"])
        out(f"  {e['asi_id']}  {e['old_locator']['node_path']:<36} {tag:<16} candidates: {cands or '-'}")
    for n in rep["new_nodes"]:
        if not n["old_ids_with_equal_local_content"]:
            out(f"  NEW  {n['locator']['node_path']}#{n['locator']['section_ordinal']} has no old ID with equal content")
    _write_json_report(a.report_json, rep)
    return EXIT_OK


def cmd_reconcile_apply(a):
    c = Corpus(a.corpus)
    v = schema_validator()
    data, summary = reconcile_apply(c, a.unit, read_bytes(a.map), read_bytes(c.abspath(a.new_source)), a.new_source, v)
    name = a.out_name or os.path.basename(c.unit(a.unit)["sidecar"])
    target = os.path.join(os.path.abspath(a.out_dir), name)
    atomic_write(target, data, validate=lambda b: v.require_valid(cj1_parse(b), "asi.sidecar"),
                 precondition_sha256=a.precondition_sha256)
    out(f"APPLIED -> {target}  sha256 {sha256_hex(data)}")
    out(f"  retained {summary['retained']}, retired {summary['retired']}, minted {summary['minted']}")
    for f in summary["locator_changed_retains_flagged"]:
        out(f"  FLAG retained across a locator change: {f['asi_id']} {f['old_locator']['node_path']} -> "
            f"{f['new_locator']['node_path']} basis: {f['continuity_basis']}")
    return EXIT_OK


def cmd_corpus_check(a):
    c = Corpus(a.corpus)
    v = schema_validator()
    scs = load_corpus_sidecars(c, v)
    for p in a.extra_sidecar or []:
        from asi_units import load_sidecar
        scs.append(load_sidecar(read_bytes(p), v))
    owner = corpus_check(scs)
    out(f"CORPUS OK: {len(owner)} IDs (mapped and retired) across {len(scs)} sidecars, no collision")
    return EXIT_OK


def cmd_classes(a):
    t = table(a.table)
    out(f"{a.table}  status={t['status']}")
    for pid, p in sorted(t["profiles"].items()):
        if a.profile and pid != a.profile:
            continue
        out(f"[{pid}] kind={p['kind']} node_type={p['node_type']} script={p.get('script_path')} "
            f"properties={len(p['properties'])}")
        for name, s in sorted(p["properties"].items()):
            extra = f" enum={s['enum']}" if s.get("enum") else ""
            extra += f" alias_of={s['alias_of']}" if s.get("alias_of") else ""
            extra += " conservative" if s.get("conservative") else ""
            out(f"  {name:<44} {','.join(s['classes']):<24} {s['type']}{extra}")
    return EXIT_OK


def build_parser():
    p = argparse.ArgumentParser(prog="asi.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("capabilities", help="print the R1 capability profile").set_defaults(fn=cmd_capabilities)
    s = sp.add_parser("canon", help="ASI-CJ1 canonical bytes of a JSON file")
    s.add_argument("file")
    s.add_argument("--domain")
    s.add_argument("--authoritative", action="store_true")
    s.set_defaults(fn=cmd_canon)
    s = sp.add_parser("compare", help="domain-checked digest comparison")
    s.add_argument("a")
    s.add_argument("b")
    s.set_defaults(fn=cmd_compare)
    s = sp.add_parser("xid", help="check canonical xid1 IDs")
    s.add_argument("ids", nargs="+")
    s.set_defaults(fn=cmd_xid)
    s = sp.add_parser("inspect", help="diagnostic node listing with provisional IDs (never written)")
    s.add_argument("--corpus", required=True)
    s.add_argument("--unit", required=True)
    s.set_defaults(fn=cmd_inspect)
    s = sp.add_parser("mint", help="mint IDs (--count) or an initial sidecar for an unbound source")
    s.add_argument("--count", type=int)
    s.add_argument("--exclude-corpus")
    s.add_argument("--corpus")
    s.add_argument("--unit")
    s.add_argument("--out-dir")
    s.set_defaults(fn=cmd_mint)
    s = sp.add_parser("generate", help="generate, validate and atomically write one inventory")
    s.add_argument("--corpus", required=True)
    s.add_argument("--unit", required=True)
    s.add_argument("--out-dir")
    s.add_argument("--precondition-sha256")
    s.add_argument("--report-json")
    s.set_defaults(fn=cmd_generate)
    s = sp.add_parser("validate", help="validate an inventory (schema, V-rules, N-01 roles, regeneration)")
    s.add_argument("--inventory", required=True)
    s.add_argument("--corpus")
    s.add_argument("--no-regenerate", action="store_true")
    s.add_argument("--report-json")
    s.set_defaults(fn=cmd_validate)
    s = sp.add_parser("reconcile", help="explicit operator reconciliation")
    rs = s.add_subparsers(dest="sub", required=True)
    r = rs.add_parser("report", help="display-only ambiguity report")
    r.add_argument("--corpus", required=True)
    r.add_argument("--unit", required=True)
    r.add_argument("--old-source", required=True, help="file holding the old source bytes (must match the sidecar pin)")
    r.add_argument("--new-source", required=True, help="corpus-relative path of the new source")
    r.add_argument("--report-json")
    r.set_defaults(fn=cmd_reconcile_report)
    r = rs.add_parser("apply", help="apply an explicit reconciliation map, writing a new sidecar")
    r.add_argument("--corpus", required=True)
    r.add_argument("--unit", required=True)
    r.add_argument("--map", required=True)
    r.add_argument("--new-source", required=True, help="corpus-relative path of the new source")
    r.add_argument("--out-dir", required=True)
    r.add_argument("--out-name")
    r.add_argument("--precondition-sha256")
    r.set_defaults(fn=cmd_reconcile_apply)
    s = sp.add_parser("corpus-check", help="corpus-wide asi_id uniqueness including retired IDs")
    s.add_argument("--corpus", required=True)
    s.add_argument("--extra-sidecar", action="append")
    s.set_defaults(fn=cmd_corpus_check)
    s = sp.add_parser("classes", help="print a classification table for review")
    s.add_argument("--table", default="asi-class-r1.0-candidate")
    s.add_argument("--profile")
    s.set_defaults(fn=cmd_classes)
    return p


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:  # pragma: no cover
        pass
    args = build_parser().parse_args(argv)
    try:
        require_unicode_14()
        return args.fn(args)
    except Refusal as r:
        rule = f" [{r.rule}]" if r.rule else ""
        out(f"REFUSED {r.code}{rule}")
        if r.detail:
            out(f"  {r.detail}")
        out("  nothing was written to an authoritative path")
        return EXIT_REFUSED
    except SystemExit:
        raise
    except Exception:  # fail closed on anything unexpected
        out("INTERNAL_ERROR (fail-closed; nothing was written to an authoritative path)")
        traceback.print_exc()
        return EXIT_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
