"""Shared helpers for the SCENE-ID-R1 tests. Standard library plus jsonschema only.

Every test write goes to a scratch directory OUTSIDE the repository (ASI_SCRATCH, default: the system temp
directory). Tests never write inside the worktree.
"""
import copy
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.dirname(TESTS)
REPO = os.path.dirname(os.path.dirname(TOOL))
FIX = os.path.join(TESTS, "fixtures")
R01 = os.path.join(FIX, "r0_1")
NEG = os.path.join(FIX, "neg")
if TOOL not in sys.path:
    sys.path.insert(0, TOOL)

from asi_cj1 import D, Refusal, cj1_parse, pretty, sha256_hex  # noqa: E402
from asi_roles import role_preimage  # noqa: E402
from asi_units import Corpus, generate, scene_digests  # noqa: E402
from asi_validate import document_graph, schema_validator  # noqa: E402
from asi_classes import INTEG, classes_of  # noqa: E402

UNIT_A = "xprimeray.examples.mini_scientific"
UNIT_B = "xprimeray.authoring.decorative_field_rings"
UNIT_C = "xprimeray.examples.mini_parent"
UNIT_G = "xprimeray.fixtures.grin_basic_visual"
SCENE_KEYS = ("scene_transport_sha256", "scene_contact_sha256", "scene_instrument_sha256", "scene_scientific_sha256",
              "scene_observation_sha256", "scene_presentation_sha256", "scene_hierarchy_sha256",
              "scene_integration_sha256")


def scratch_root():
    root = os.environ.get("ASI_SCRATCH") or tempfile.gettempdir()
    root = os.path.abspath(root)
    if os.path.normcase(root).startswith(os.path.normcase(REPO) + os.sep):
        raise RuntimeError("ASI_SCRATCH must be outside the repository")
    return root


class ScratchCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="asi_r1_", dir=scratch_root())
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def sub(self):
        """A fresh, empty sub-directory of this test's scratch directory."""
        return tempfile.mkdtemp(dir=self.tmp)

    def assertRefuses(self, code, fn, *a, **kw):
        with self.assertRaises(Refusal) as cm:
            fn(*a, **kw)
        self.assertEqual(cm.exception.code, code, f"expected {code}, got {cm.exception.code}: {cm.exception.detail}")
        return cm.exception


def read(p):
    with open(p, "rb") as fh:
        return fh.read()


def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def load_json(p):
    return cj1_parse(read(p))


# ---------------------------------------------------------------------------
# Scratch corpora
# ---------------------------------------------------------------------------
def copy_example_corpus(dst, manifest="corpus.json"):
    """Copy the R0.1 example corpus into dst; the manifest keeps root '.', project_root -> the worktree."""
    shutil.copytree(os.path.join(R01, "examples"), os.path.join(dst, "examples"))
    m = load_json(os.path.join(R01, manifest))
    m["project_root"] = REPO
    write(os.path.join(dst, "corpus.json"), pretty(m))
    return os.path.join(dst, "corpus.json")


def copy_real_corpus(dst):
    """Mirror the repository layout for the two real fixtures (scientific fixture + AUTHOR-R1 rings)."""
    m = load_json(os.path.join(TOOL, "inventories", "corpus.json"))
    for u in m["units"]:
        for k in ("source", "sidecar", "inventory"):
            src = os.path.join(REPO, *u[k].split("/"))
            write(os.path.join(dst, *u[k].split("/")), read(src))
    m["root"] = "."
    m["project_root"] = REPO
    write(os.path.join(dst, "corpus.json"), pretty(m))
    return os.path.join(dst, "corpus.json")


def make_corpus(dst, units, table="asi-class-r1.0-candidate"):
    """units: [(scene_unit_id, source_rel, sidecar_rel, res_path)]."""
    m = {"document_type": "asi.corpus", "schema": "xprimeray.asi.corpus.r1", "classification_table": table,
         "root": ".", "project_root": REPO,
         "units": [{"scene_unit_id": u, "source": s, "sidecar": sc, "inventory": s.rsplit("/", 1)[-1] + ".inventory.json",
                    "res_path": rp, "legacy_scene_labels": []} for u, s, sc, rp in units]}
    write(os.path.join(dst, "corpus.json"), pretty(m))
    return os.path.join(dst, "corpus.json")


def mint_into(corpus_path, unit_id):
    """Mint a sidecar for an unbound source directly at its corpus path (scratch only)."""
    from asi_sidecar import mint_sidecar
    c = Corpus(corpus_path)
    data, _ = mint_sidecar(c, unit_id, schema_validator())
    write(c.abspath(c.unit(unit_id)["sidecar"]), data)
    return data


def rebind(corpus_path, unit_id, new_text, path_map=None, basis="test edit: same logical entity"):
    """Write an edited source and rebind its sidecar via an explicit all-retain reconciliation map.

    path_map: {old_node_path: new_node_path} for renames/reparents. Returns the map dict.
    """
    from asi_sidecar import reconcile_apply, scan_source
    c = Corpus(corpus_path)
    e = c.unit(unit_id)
    sc_path = c.abspath(e["sidecar"])
    src_path = c.abspath(e["source"])
    old_sc_bytes = read(sc_path)
    old_sc = cj1_parse(old_sc_bytes)
    new_bytes = new_text.encode("utf-8") if isinstance(new_text, str) else new_text
    write(src_path, new_bytes)
    new_nodes = {n["locator"]["node_path"]: n["locator"] for n in scan_source(c, new_bytes, e["source"])}
    disp = []
    for m in old_sc["mappings"]:
        p = m["locator"]["node_path"]
        np_ = (path_map or {}).get(p, p)
        nl = new_nodes[np_]
        d = {"asi_id": m["asi_id"], "action": "retain", "new_locator": nl}
        if nl != m["locator"]:
            d["continuity_basis"] = basis
        disp.append(d)
    mp = {"document_type": "asi.reconciliation_map", "schema": "xprimeray.asi.reconciliation-map.r0.1",
          "scene_unit_id": unit_id, "old_sidecar_raw_sha256": sha256_hex(old_sc_bytes),
          "old_source_raw_sha256": old_sc["source_binding"]["raw_sha256"],
          "new_source_raw_sha256": sha256_hex(new_bytes), "dispositions": disp, "new_node_actions": [],
          "operator_label": "test", "rationale": "test rebind"}
    data, _ = reconcile_apply(c, unit_id, pretty(mp), new_bytes, e["source"], schema_validator())
    write(sc_path, data)
    return mp


def digests_of(corpus_path, unit_id):
    doc, _ = generate(Corpus(corpus_path), unit_id, schema_validator())
    return doc["digests"]


def changed(a, b):
    return {k for k in SCENE_KEYS if a[k] != b[k]}


# ---------------------------------------------------------------------------
# Forgery helpers (adversarial negative controls recompute every digest they can)
# ---------------------------------------------------------------------------
def placement_of(doc, key):
    keys = {e["key"]: e for e in doc["entities"]}
    chain, cur = [], keys[key]
    while cur is not None:
        chain.append([cur["key"], cur["local_transform"]])
        cur = keys.get(cur["parent"]) if cur["parent"] else None
    return chain


def forge_role(doc, entity, role, predicate, like=None):
    """A role body with a correctly recomputed digest; `like` copies stored/defaulted/groups/related."""
    body = {"predicate": predicate, "stored": {}, "defaulted": [], "groups": [], "related": {}}
    if like is not None:
        body.update({k: copy.deepcopy(like[k]) for k in ("stored", "defaulted", "groups", "related")})
    body["sha256"] = D("role." + role, role_preimage(entity, role, body, placement_of(doc, entity["key"])))
    return body


def reseal(doc, unit_doc=None, table_id="asi-class-r0.1-draft"):
    """Recompute scene digests and the document digest after a mutation (what a careful forger would do)."""
    def ud(uid):
        if unit_doc is None:
            raise Refusal("MISSING_SCENE_UNIT", uid)
        return unit_doc(uid)
    nodes = document_graph(doc, ud)
    rows = [(e["key"], {r: b["sha256"] for r, b in e["roles"].items()}) for e in doc["entities"]]
    rows += [(x["key"], dict(x["roles"])) for x in doc["expanded_entities"]]
    hier = [[n["key"], n["parent"], n["sibling_ordinal"], n["lt"]] for n in nodes]
    integ = [[n["key"], n["kind"], n["node_type"], n["type_profile"], n["groups"], n["implied"],
              {k: v for k, v in n["props"].items() if INTEG in classes_of(table_id, n["type_profile"]).get(k, set())}]
             for n in nodes]
    dg = scene_digests(rows, hier, integ)
    body = {k: v for k, v in doc.items() if k != "digests"}
    dg["inventory_document_sha256"] = D("document", body)
    doc["digests"] = dg
    return doc


def run_cli(*args, cwd=None):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, "-B", os.path.join(TOOL, "asi.py"), *args], capture_output=True,
                       cwd=cwd or scratch_root(), env=env)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def deep(x):
    return copy.deepcopy(x)
