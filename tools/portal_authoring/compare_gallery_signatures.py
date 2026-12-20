"""Compares two GalleryWorldSignature.gd outputs (baseline vs authored).

usage: python -I compare_gallery_signatures.py <baseline.json> <authored.json>

Exit 0 only when every node, group, script export and nested resource value
matches. The only structural differences allowed are declared below: the two
holder nodes that the authored scenes add, and an unset shader uniform (null on
the procedural side) versus the same uniform serialized at the shader default.
Signatures must be produced windowed (see GalleryWorldSignature.gd).
"""
import json, sys
base = json.load(open(sys.argv[1], encoding="utf-8"))
auth = json.load(open(sys.argv[2], encoding="utf-8"))
# Declared structural differences (the only ones allowed):
HOLDERS = {"Lighting", "PortalBoundaries"}          # new holder nodes in authored scenes
STRIP = ("Lighting/", "PortalBoundaries/")         # their children keep the baseline path
def mp(path):
    for s in STRIP:
        if path.startswith(s):
            return path[len(s):]
    return path
b = {n["path"]: n for n in base["nodes"]}
a = {}
for n in auth["nodes"]:
    if n["path"] in HOLDERS:
        continue
    a[mp(n["path"])] = n
only_b = sorted(set(b) - set(a)); only_a = sorted(set(a) - set(b))
diffs = []
def walk(x, y, path):
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y)):
            if k not in x: diffs.append((path + "/" + k, "<missing>", y[k]))
            elif k not in y: diffs.append((path + "/" + k, x[k], "<missing>"))
            else: walk(x[k], y[k], path + "/" + k)
    elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        for i, (p, q) in enumerate(zip(x, y)): walk(p, q, "%s[%d]" % (path, i))
    elif x != y:
        diffs.append((path, x, y))
# An unset shader uniform reads as null on the procedural side; an authored scene
# serializes the uniform at the shader default. Both render the default.
SHADER_DEFAULTS = {"shader_parameter/roughness_value": 0.72, "shader_parameter/metallic_value": 0.0}
for p in sorted(set(a) & set(b)):
    nb, na = dict(b[p]), dict(a[p])
    nb.pop("path"); na.pop("path")
    walk(nb, na, p)
def is_default_only(d):
    key = d[0].rsplit("/", 1)[-1]
    return ("shader_parameter/" + key.split("shader_parameter/")[-1]) in SHADER_DEFAULTS and d[1] is None and d[2] == SHADER_DEFAULTS["shader_parameter/" + key]
diffs = [d for d in diffs if not is_default_only(d)]
print("baseline_nodes=%d authored_nodes=%d(+%d holders) only_in_baseline=%d only_in_authored=%d prop_diffs=%d" % (len(b), len(a), len(HOLDERS), len(only_b), len(only_a), len(diffs)))
for p in only_b[:20]: print("ONLY_BASELINE", p)
for p in only_a[:20]: print("ONLY_AUTHORED", p)
for d in diffs[:40]: print("DIFF", d)
sys.exit(1 if (only_b or only_a or diffs) else 0)
