"""HUD registry S0: schema validation and source-hash conformance (stdlib only, no Godot).

  SCHEMA    the registry validates against registry_schema.json (draft-07 subset: type, enum, pattern, required,
            properties, additionalProperties, items, minItems, minLength, $ref)
  SRC-HASH  every source recorded in generated_from.sources, and every handler / route script hash, equals the
            sha256 (LF-normalized) and git blob id of the file in the working tree

Usage: python validate.py <repo_root> <registry.json> [--schema registry_schema.json]
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _type_ok(value, t):
    if isinstance(t, list):
        return any(_type_ok(value, x) for x in t)
    return {"object": isinstance(value, dict), "array": isinstance(value, list), "string": isinstance(value, str),
            "integer": isinstance(value, int) and not isinstance(value, bool), "boolean": isinstance(value, bool),
            "null": value is None, "number": isinstance(value, (int, float)) and not isinstance(value, bool)}[t]


def validate(value, schema, root, path="$", errors=None):
    errors = [] if errors is None else errors
    if "$ref" in schema:
        ref = schema["$ref"]
        node = root
        for part in ref.lstrip("#/").split("/"):
            node = node[part]
        return validate(value, node, root, path, errors)
    if "type" in schema and not _type_ok(value, schema["type"]):
        errors.append(f"{path}: expected {schema['type']}, got {type(value).__name__}")
        return errors
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for i, v in enumerate(value):
                validate(v, schema["items"], root, f"{path}[{i}]", errors)
    if isinstance(value, dict):
        for req in schema.get("required", []):
            if req not in value:
                errors.append(f"{path}: missing required property {req}")
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                validate(v, props[k], root, f"{path}.{k}", errors)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {k}")
            elif isinstance(schema.get("additionalProperties"), dict):
                validate(v, schema["additionalProperties"], root, f"{path}.{k}", errors)
    return errors


def file_hashes(root, rel):
    with open(os.path.join(root, rel), "rb") as fh:
        data = fh.read().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest(), hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest(), len(data)


def source_hash_errors(root, reg):
    errors = []
    for rel, rec in sorted(reg["generated_from"]["sources"].items()):
        if not os.path.exists(os.path.join(root, rel)):
            errors.append(f"SRC-HASH {rel}: missing in working tree")
            continue
        sha, blob, n = file_hashes(root, rel)
        if (sha, blob, n) != (rec["sha256"], rec["git_blob_sha1"], rec["bytes"]):
            errors.append(f"SRC-HASH {rel}: recorded {rec['sha256'][:12]} / blob {rec['git_blob_sha1'][:12]}, "
                          f"working tree {sha[:12]} / blob {blob[:12]}")
    for e in reg["controls"]:
        for hd in e["handlers"]:
            rec = reg["generated_from"]["sources"].get(hd["script"])
            if rec is None or rec["sha256"] != hd["script_sha256"]:
                errors.append(f"SRC-HASH {e['control_id']}: handler hash for {hd['script']} disagrees with generated_from")
    for e in reg["gui_routes"]:
        for r in e["routes"]:
            rec = reg["generated_from"]["sources"].get(r["script"])
            if rec is None or rec["sha256"] != r["script_sha256"]:
                errors.append(f"SRC-HASH {e['control_id']}: route hash for {r['script']} disagrees with generated_from")
    return errors


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    root, reg_path = argv[1], argv[2]
    schema_path = argv[argv.index("--schema") + 1] if "--schema" in argv else os.path.join(HERE, "registry_schema.json")
    reg = json.load(open(reg_path, encoding="utf-8"))
    schema = json.load(open(schema_path, encoding="utf-8"))
    errs = ["SCHEMA " + e for e in validate(reg, schema, schema)]
    errs += source_hash_errors(root, reg)
    for e in errs:
        print(e)
    print(f"VALIDATE schema+source-hash errors={len(errs)} -> {'PASS' if not errs else 'FAIL'}")
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
