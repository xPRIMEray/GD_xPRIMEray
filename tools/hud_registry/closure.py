"""HUD registry S0: static scene closure.

Computes, for each root scene, the set of project scripts that can participate in that
scene's input handling:
  * scripts and sub-scenes referenced by the scene's ext_resources (eager);
  * scripts and scenes that closure scripts preload (eager) or load at run time (lazy);
  * base scripts reached through GDScript ``extends`` and C# class inheritance (inherited);
  * project classes that closure scripts construct (``Foo.new()`` / ``new Foo(``) (constructed).

The closure over-approximates on purpose: a script that is reachable but never instanced only
adds facts. Nothing is executed and no Godot API is used.

Usage: python closure.py <repo_root> [--json out.json]
"""
from __future__ import annotations

import json
import os
import re
import sys

ROOT_SCENES = {
    "workbench": "res://ObservatoryWorkbench.tscn",
    "gallery": "res://Experiences/SuspendedPortalGallery.tscn",
}

EXT_RE = re.compile(r'^\[ext_resource[^\]]*?type="(Script|PackedScene)"[^\]]*?path="(res://[^"]+)"', re.M)
EXT_RE2 = re.compile(r'^\[ext_resource[^\]]*?path="(res://[^"]+)"[^\]]*?type="(Script|PackedScene)"', re.M)
GD_PRELOAD = re.compile(r'\bpreload\(\s*"(res://[^"]+\.(?:gd|cs|tscn))"\s*\)')
GD_LOAD = re.compile(r'\b(?:load|ResourceLoader\.load)\(\s*"(res://[^"]+\.(?:gd|cs|tscn))"')
CS_LOAD = re.compile(r'\b(?:GD\.Load|ResourceLoader\.Load)(?:<[^>]+>)?\(\s*"(res://[^"]+\.(?:gd|cs|tscn))"')
GD_EXTENDS_PATH = re.compile(r'^extends\s+"(res://[^"]+)"', re.M)
GD_EXTENDS_NAME = re.compile(r'^extends\s+([A-Z]\w*)\s*$', re.M)
GD_CLASS_NAME = re.compile(r'^class_name\s+(\w+)', re.M)
CS_CLASS = re.compile(r'\b(?:public|internal)?\s*(?:sealed\s+|abstract\s+|static\s+)*(?:partial\s+)?class\s+(\w+)\s*(?::\s*([\w.]+))?')
GD_NEW = re.compile(r'\b([A-Z]\w*)\.new\(')
CS_NEW = re.compile(r'\bnew\s+([A-Z]\w*)\s*[({]')
# Any res:// string literal that names a script or scene (catches const PATH := "res://..." followed by load(PATH)).
RES_LITERAL = re.compile(r'"(res://[^"]+\.(?:gd|cs|tscn))"')


def res_to_rel(res: str) -> str:
    return res[len("res://"):]


def read(root: str, rel: str) -> str:
    with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
        return fh.read().replace("\r\n", "\n")


def project_sources(root: str):
    """All tracked-looking .gd/.cs files outside gdignored directories."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
        if rel_dir == ".":
            rel_dir = ""
        if os.path.exists(os.path.join(dirpath, ".gdignore")) or rel_dir.startswith((".godot", ".git")) \
                or "/bin" in "/" + rel_dir or "/obj" in "/" + rel_dir:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for f in filenames:
            if f.endswith((".gd", ".cs")):
                out.append((rel_dir + "/" + f).lstrip("/"))
    return sorted(out)


def class_index(root: str, sources):
    """Map class names to defining files: GDScript class_name and C# classes."""
    idx = {}
    cs_bases = {}
    for rel in sources:
        text = read(root, rel)
        if rel.endswith(".gd"):
            for m in GD_CLASS_NAME.finditer(text):
                idx.setdefault(m.group(1), set()).add(rel)
        else:
            for m in CS_CLASS.finditer(text):
                idx.setdefault(m.group(1), set()).add(rel)
                if m.group(2):
                    cs_bases.setdefault(rel, set()).add(m.group(2).split(".")[-1])
    return idx, cs_bases


def edges_of(root: str, rel: str, idx, cs_bases):
    """Return [(target_rel, kind)] for one file."""
    text = read(root, rel)
    out = []
    if rel.endswith(".tscn"):
        seen = set()
        for m in EXT_RE.finditer(text):
            seen.add((m.group(2), m.group(1)))
        for m in EXT_RE2.finditer(text):
            seen.add((m.group(1), m.group(2)))
        for path, _typ in sorted(seen):
            out.append((res_to_rel(path), "ext_resource"))
        return out
    code = "\n".join(l for l in text.split("\n") if not l.lstrip().startswith(("#", "//")))
    if rel.endswith(".gd"):
        for m in GD_PRELOAD.finditer(code):
            out.append((res_to_rel(m.group(1)), "preload"))
        for m in GD_LOAD.finditer(code):
            out.append((res_to_rel(m.group(1)), "load"))
        for m in GD_EXTENDS_PATH.finditer(code):
            out.append((res_to_rel(m.group(1)), "extends"))
        for m in GD_EXTENDS_NAME.finditer(code):
            for target in sorted(idx.get(m.group(1), ())):
                out.append((target, "extends"))
        for m in GD_NEW.finditer(code):
            for target in sorted(idx.get(m.group(1), ())):
                if target != rel:
                    out.append((target, "constructs"))
    else:
        for m in CS_LOAD.finditer(code):
            out.append((res_to_rel(m.group(1)), "load"))
        for base in sorted(cs_bases.get(rel, ())):
            for target in sorted(idx.get(base, ())):
                if target != rel and target.endswith(".cs"):
                    out.append((target, "inherits"))
        for m in CS_NEW.finditer(code):
            for target in sorted(idx.get(m.group(1), ())):
                if target != rel and target.endswith(".cs"):
                    out.append((target, "constructs"))
    listed = {t for t, _ in out}
    for m in RES_LITERAL.finditer(code):
        target = res_to_rel(m.group(1))
        if target not in listed:
            out.append((target, "navigates" if "res://" + target in ROOT_SCENES.values() else "path_literal"))
            listed.add(target)
    return out


EAGER = {"ext_resource", "preload", "extends", "inherits"}


def compute(root: str):
    sources = project_sources(root)
    idx, cs_bases = class_index(root, sources)
    result, nav = {}, {}
    for scene, res in ROOT_SCENES.items():
        start = res_to_rel(res)
        reach = {start: {"via": None, "kind": "root", "eager": True}}
        stack = [start]
        navigates = set()
        while stack:
            cur = stack.pop()
            if not os.path.exists(os.path.join(root, cur)):
                reach[cur]["missing"] = True
                continue
            for target, kind in edges_of(root, cur, idx, cs_bases):
                if not target.endswith((".gd", ".cs", ".tscn")):
                    continue
                if kind == "navigates":
                    # Another root scene: navigation replaces the current scene, so it is not part of this closure.
                    navigates.add((cur, target))
                    continue
                eager = reach[cur]["eager"] and kind in EAGER
                if target in reach:
                    if eager and not reach[target]["eager"]:
                        reach[target].update({"via": cur, "kind": kind, "eager": True})
                        stack.append(target)
                    continue
                reach[target] = {"via": cur, "kind": kind, "eager": eager}
                stack.append(target)
        result[scene] = {k: reach[k] for k in sorted(reach)}
        nav[scene] = sorted([list(e) for e in navigates])
    return {"root_scenes": ROOT_SCENES, "closure": result, "navigates": nav, "project_sources": sources}


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    root = argv[1]
    doc = compute(root)
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
            fh.write("\n")
    for scene, reach in doc["closure"].items():
        scripts = [k for k in reach if k.endswith((".gd", ".cs"))]
        print(f"{scene}: {len(reach)} files, {len(scripts)} scripts, eager scripts "
              f"{sum(1 for k in scripts if reach[k]['eager'])}")
        for k in reach:
            r = reach[k]
            print(f"  {'E' if r['eager'] else 'L'} {r['kind']:<12} {k}  <- {r['via']}{'  MISSING' if r.get('missing') else ''}")


if __name__ == "__main__":
    main(sys.argv)
