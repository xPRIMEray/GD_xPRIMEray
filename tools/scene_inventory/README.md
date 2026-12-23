# Authoritative Scene Inventory: offline tools (SCENE-ID-R1)

This tooling implements the SCENE-ID-R0.1 contract offline, with the two normative corrections from the independent delta review:

- **N-01:** the validator derives the complete role set independently.
- **N-02:** `Curve` is explicitly refused.

It is **declared-state tooling only** and is `not_measurement_authority`. It never runs or builds Godot, and never touches the network.

- `tools/` carries a `.gdignore`, so Godot neither imports nor scans this directory. Nothing in the game references it.
- The tool never writes `.tscn`, `.tres`, `.uid`, `.import` or project files. Writing commands write atomically, and only under `inventories/` or a caller-named directory **outside** the repository.
- Inventory equality never establishes effective transport equality, legacy-digest equality, world-transform identity, runtime binding, K3 equivalence or scientific correctness. It never waives K1/K2/K3, epoch, Formal or seal gates.

## Files

| File | Role |
|---|---|
| `asi.py` | CLI |
| `asi_cj1.py` | ASI-CJ1 canonical bytes, f32, `xid1_`, domain-tagged digests, Unicode 14 pin |
| `asi_tscn.py` | read-only parser for `asi-tscn-profile-r0.1`; refuses every construct outside the profile |
| `asi_classes.py` + `asi_class_tables.json` | classification tables (pinned by SHA-256), declared-type typing, mechanical C# extraction |
| `asi_resources.py` | resource records, Merkle digests, the observation view, and the capability profile (Curve refused) |
| `asi_roles.py` | generating-path role predicates and projections |
| `asi_units.py` | corpus manifest, snapshot-bound loading, instancing expansion, inventory generation |
| `asi_validate.py` | schema, V-01 to V-40, the **independent** role derivation (N-01), scene-digest recomputation and full regeneration |
| `asi_sidecar.py` | `mint`, `reconcile report` / `reconcile apply`, atomic writes, output-location policy |
| `asi_schema_r0_1.json` | byte copy of the R0.1 normative schema (SHA-256 `15e1841e…f134`, pinned) |
| `inventories/` | the real corpus: `corpus.json`, sidecars and inventories for the scientific fixture and the AUTHOR-R1 rings |
| `tests/` | `unittest` suite and fixtures (R0.1 golden vectors, examples and negative controls as byte copies) |

## Classification tables and qualification

| Table | Status | Use |
|---|---|---|
| `asi-class-r0.1-draft` | `frozen_as_published_r0_1` | Regenerates the published R0.1 examples byte-for-byte (G-EX-1). Not for real fixtures. |
| `asi-class-r1.0-candidate` | `candidate_unreviewed_n03` | The N-03 candidate: the complete Camera3D table, all 77 `RayBeamRenderer` exports, and per-property `FieldSource3D` rows with read-site citations, declared types, initializer text and pinned blobs. |

Every inventory made with the candidate table reports **`UNQUALIFIED_PENDING_N03_REVIEW`**. Its digests are declared-state results and are not qualified scientific-fixture digests until an independent review approves the table. `python -B asi.py classes` prints the table for review.

The script and enum-source blobs are pinned. A changed blob refuses with `TYPE_PROFILE_STALE`.

## Usage

Always run with `-B` (or `PYTHONDONTWRITEBYTECODE=1`), so that no `__pycache__` appears in the tree.

```sh
cd tools/scene_inventory
python -B asi.py capabilities
python -B asi.py inspect   --corpus inventories/corpus.json --unit xprimeray.fixtures.grin_basic_visual
python -B asi.py validate  --corpus inventories/corpus.json --inventory inventories/fixture_grin_basic_visual.inventory.json
python -B asi.py generate  --corpus inventories/corpus.json --unit xprimeray.fixtures.grin_basic_visual --out-dir <dir outside the repo>
python -B asi.py generate  --corpus inventories/corpus.json --unit xprimeray.fixtures.grin_basic_visual \
                           --precondition-sha256 <current file sha256>     # replace in place, guarded
python -B asi.py mint --count 3                                            # fresh CSPRNG IDs for a map
python -B asi.py mint --corpus C --unit U --out-dir inventories            # initial sidecar of an unbound source
python -B asi.py reconcile report --corpus C --unit U --old-source <old bytes file> --new-source <corpus-relative path>
python -B asi.py reconcile apply  --corpus C --unit U --map map.json --new-source <path> --out-dir <dir>
python -B asi.py corpus-check --corpus inventories/corpus.json
python -B asi.py compare <digest> <digest>                                  # refuses across domains
python -B asi.py canon some.json --domain resource
```

**Exit status:**

- `0`: success.
- `3`: refused. The stable code and rule are printed, and nothing is written to an authoritative path.
- `4`: `compare` found two same-domain digests unequal.
- `2`: usage error.
- `1`: internal error (fail-closed).

**Corpus manifest** (`asi.corpus`, a tool input, not evidence): `classification_table`, then `root` and `project_root` (both relative to the manifest), then `units[]` with `scene_unit_id`, `source`, `sidecar`, `inventory`, `res_path` and `legacy_scene_labels`. PackedScene instances resolve through `res_path`, by path, never by UID.

## Workflow when a source changes

1. Any byte change refuses with `SOURCE_CHANGED_RECONCILIATION_REQUIRED`. Nothing is reassigned.
2. Run `reconcile report`. It is display-only, and shows candidate sets and ambiguity without proposing anything.
3. The operator writes a map that gives:
   - every old ID a `retain` (with `continuity_basis` when its locator changed) or a `retire`;
   - every new node a retained ID or a `mint` (IDs from `mint --count`).
4. `reconcile apply` writes a new sidecar with a history entry. Then `generate`.

## Tests

```sh
cd tools/scene_inventory/tests
ASI_SCRATCH=<dir outside the repo> python -B -m unittest discover -s . -p "test_*.py"
```

Only the standard library and `jsonschema` (4.25.1 was used) are needed. Python's `unicodedata` must be 14.0.0 (Python 3.11); any other version is refused.

## Refusal codes

- **Contract:** all `V-01` to `V-40` codes of `IDENTITY_AND_HASH_CONTRACT_R0_1.md` §9 and all `CJ1_*` codes of `ASI_CANONICAL_BYTES_SPEC.md`.
- **R1 additions:**
  - `SCHEMA_INVALID`
  - `UNICODE_VERSION_UNSUPPORTED`
  - `OUTPUT_LOCATION_REFUSED`
  - `OUTPUT_PRECONDITION_FAILED`
  - `RESEARCH_MODEL` (a V-28 notice; never a refusal)

## Known unsupported cases (all refused, never skipped)

- **Curve** in any form: R1 capability `curve_resource = unsupported`, code `UNSUPPORTED_RESOURCE`.
- **External resources** other than `Script` and `PackedScene`: text `.tres`, images, meshes, shaders, `external_raw`.
  Script declarations with a nonempty `uid` are accepted only when the project-local `<script>.uid` sidecar matches;
  Git tracked status is not part of this offline binding check. Mismatches and unavailable bindings are refused.
  PackedScene declarations with a nonempty `uid` remain refused.
- **Value forms and types:**
  - arrays, dictionaries, `StringName`, `Vector2` and every `Packed*Array`;
  - `double` properties;
  - Environment, CameraAttributes and Compositor resources on Camera3D.
- **Scene sections:** `[connection]`, `[editable]`, `[gd_resource]`; inherited scenes (instanced root); node attributes other than `name/type/parent/instance/groups`; `metadata/*`.
- **Node types** other than `Node3D`, `StaticBody3D`, `CollisionShape3D`, `MeshInstance3D` and `Camera3D`, plus the `FieldSource3D` and `RayBeamRenderer` scripts.
- **Time-varying fields:** `AtomicEigenmodeFieldSource3D` refuses with `TEMPORAL_UNSUPPORTED`.
- **Instance structure:** overrides reaching into a nested instance, children added under an instance, and more than 16 nested scene units.
- **CRLF sources.**
- **The procedural Gallery:** its world is built in `_ready()`, so it is invisible offline (D-03).
- **Blender and glTF:** deferred (D-09).

## Scientific-authority limitations

- The tool records declared values only.
  - Defaults are named in `defaulted` and bound to the pinned type profile, but never evaluated.
  - The decimal → binary64 → binary32 path is not verified against Godot (R2).
  - Engine enum name tables and Camera3D defaults come from the Godot 4.5 class reference and were not inspected offline.
- Roles mirror the contract's predicates for this narrow profile.
  - The collision owner must be the direct parent body.
  - Properties read by transport or observation remain classed `instrument` conservatively. The independently reviewed diagnostic/input-only RayBeamRenderer properties and Camera3D `doppler_tracking` are classed `integration`; this does not establish runtime identity neutrality.
  - All other RayBeamRenderer and Camera3D properties, including raster and debug controls, stay instrument conservatively; a scientific-digest change may be caused only by raster/debug state and does not establish changed effective transport.
- R1 emits no legacy projection: `legacy_projection.status` is always `not_computable_offline`, and no `asi1.effective.*` digest is ever produced.
