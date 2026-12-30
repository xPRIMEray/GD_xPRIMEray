# DOE-R1B: three-run maximum-distance pilot

Reader: the experiment operator and the independent reviewer. Scientific requirements come from the DOE-R1A audit
(`W:\xPRIMEray_diag\doe_r1a_variable_endpoint_audit_20261226\`). Source baseline:
`43670561d00d53747a4dda9d533637a159f697df`.

**Status: acquisition is disabled** (`ACQUISITION_ENABLED = False` in `run_pilot.py`). No horizon, threshold,
mask or resource ceiling is approved. The REACH-R1B seven-cell campaign validator is unchanged.

| File | Purpose |
|---|---|
| `pilot_contract.py` | Manifest schema `xprimeray.doe-r1b.pilot.v1` and strict validator |
| `run_pilot.py` | `validate`, `plan`, `run` (refuses while disabled) |
| `completion.py` | Launch command, strict completion record `xprimeray.doe-r1b.completion.v2` and producer binding |
| `compare.py` | Verification, paired comparison, verdict, `result.json` and `report.md` |
| `cutsheet.py` | Optional A1 / B / A2 / abs(B-A1) image with the verdict in the pixels, PNG comment and `.json` sidecar |
| `test_doe_r1b.py` | Offline positive and adversarial tests (synthetic captures) |

Offline tests: `python -I -B experiments/doe_r1b/test_doe_r1b.py`

## Design

Three independent processes in the order **A1, B, A2**. A1 and A2 use the long `max_distance`, B the short one.
`auto_range` is false and the field enabled; field grid off, recorder on, LIVE off and film stride 1 are checked
on every capture.

The manifest has these top-level members and no others. Every one is required; there are no defaults.

| Member | Contents |
|---|---|
| `schema`, `campaign_id` | Version string and identifier |
| `approvals` | `D1`, `D2`, `D6`, each with `approved_by` and `reference` |
| `expected` | `commit`, `source_fingerprint_sha256`, `dll_sha256`, `dll_mvid`, `godot_version` |
| `identity` | `camera_pose_raw_u32` (13), `field_digest`, `geometry_snapshot_sha256`, `frozen_boundary_content_sha256`, `boundary_execution_authority_sha256` |
| `scene` | `path`, `semantic_scene_id` of the harness scene |
| `film` | `size` `[width, height]`, `resolution_scale` |
| `fixed` | `steps`, `step_length`, `min_step`, `max_step`, `auto_range`, `field` |
| `treatment` | `parameter` (`max_distance`), `long`, `short` (binary32-exact floats), `evidence` |
| `runs` | Three entries `run_id`, `role`, `settings` (all seven values, written out) |
| `analysis` | `engagement_rule`, `min_engaged_pixels`, `min_engaged_fraction`, `gate_auxiliary_repeat`, `classes` (`fault`, `absorbed`, `truncated`, `no_probe`, `contact`) |
| `resources` | `max_wall_seconds_per_run`, `max_engine_frames`, `max_output_bytes_per_run`, `max_output_bytes_total`, `min_free_bytes` |

JSON types are strict: a float setting is written `4.0`, not `4`.

## What each identity rests on

| Identity | Evidence | Kind |
|---|---|---|
| Source commit, fingerprint, clean tree | `run_pilot.sh --print-identity` before and after each run | measured by the runner |
| DLL file and its MVID | SHA-256 and Module-table `Mvid` from one read of the file | measured by the runner |
| Loaded assembly | Module version id read inside Godot equals the manifest | runtime binding, not yet observed |
| Field | `SealedFrameFieldSourceContentSha256`, the frozen digest and the consumed digest | sealed and consumed |
| Camera pose, geometry, boundaries, film stride | disposition manifest | sealed |
| Formal policy and query dataset | hashes: A1 = A2; B's policy must differ from A1's | sealed |
| Horizon and every other transport input | `formal_evidence/manifest.json`, recorded at the pass-1 dispatch | consumed |
| Terminal reason | raw termination and flags per pixel | recorder |
| Producer | execution id, command digest, child PID and lifetime, exit status, artifact hashes | runner record |

### Consumed inputs (`xprimeray.formal-consumed-transport.v1`)

`GrinFilmCamera` records them at the dispatch that uses them, for recorded Formal snapshot acquisitions only, and
seals the record with the recorder snapshot. Values are resolved values: the four settings pass 1 reads through
process-wide, command-line-resolved caches are read through the same resolvers. Each value has one canonical
encoding (`b:true|false`, `i:` decimal, `f32:` eight lower-case hex digits and finite, `s:` non-empty). A missing,
unknown or mistyped key is a refusal. A1 and A2 must be equal in every key; B may differ in `far_for_sim` and
`film_max_distance` only.

Supported configuration, anything else INVALID: GRIN_Optical, no metric emission (so budget = `steps`), derivative-aware
stepping off, no active derivative or metric override, metric comparison scalar 1, field grid off, insight plane
off, field sources present. The budget is re-derived from the engine's resolver and compared.

### Coverage matrix

Frozen: preregistered and checked against the manifest. Derived: computed by the engine from other inputs. Mutable:
engine state the manifest does not fix. Cached: resolved once per process. "A/B" says whether a value may differ
between A1, B and A2 in an accepted run.

| Input (keys) | Execution source | Kind | A/B | Active validation |
|---|---|---|---|---|
| `far_for_sim`, `film_max_distance`, `auto_range` | film camera values at dispatch | frozen | B only (horizon) | equal to the cap; auto-range false |
| `steps_per_ray`, `step_length`, `min/max_step_length`, `use_integrated_field` | `RayBeamRenderer` after research-mode clamps | frozen | no | equal to manifest |
| `active_transport_model`, `emit_every_metric_step`, `effective_loop_budget` | `ResolveIntegrationBudget` (also used by pass 1) | derived | no | enum, resolver re-derivation, supported set |
| `metric_steering_law`, `override_metric_law` | `GetEffectiveMetricSteeringLaw` | cached (first caller's fallback) | no | enum, no override |
| `metric_comparison_scalar`, `override_metric_scalar` | `ResolveMetricComparisonScalarOverride` | cached | no | exactly 1 |
| `derivative_aware_stepping`, `override_derivative_step` | `IsDerivativeAwareSteppingEnabled` | cached | no | off, no override |
| `derivative_minimum_active_steps`, `override_derivative_min_steps` | `ResolveDerivativeAwareMinimumActiveAcceptedSteps` | cached | no | no override |
| other `derivative_*`, `metric_*`, `step_adapt_gain`, `low_curvature_*`, `radius_*`, `bend_scale`, `field_strength` | instance properties | mutable | no | A1 = B = A2 |
| `collision_*`, `min_collision_every_n_steps`, `min_depth_for_error`, `screen_space_collision_cadence` | instance properties | mutable | no | A1 = B = A2 |
| `field_grid`, `insight_plane`, `insight_epsilon` | dispatch arguments | frozen / mutable | no | grid and plane off |
| `curvature_grid_sha256` | grid rebuilt each frame around the camera (segment radius bound) | derived | no | content digest or `none`, A1 = B = A2 |
| `field_source_content_sha256`, `has_field_sources`, `boundary_*_sha256`, `boundary_ownership`, `field_center_*`, `beta`, `gamma` | frozen frame snapshot | frozen / mutable | no | digests equal the manifest |
| `stop_on_hit`, `pass1_hit_test`, `probe_*`, `collision_mask`, `hit_from_inside`, `hit_back_faces`, `max_segments_per_ray` | dispatch arguments | mutable | no | A1 = B = A2 |
| `film_width/height/stride`, `camera_pixels_per_radian`, `has_camera` | dispatch arguments | frozen / derived | no | size and stride equal the manifest |

Not recorded in the consumed record:

| Input | Why it cannot move the result, or what binds it instead |
|---|---|
| camera pose and basis, physics geometry | sealed disposition manifest, equal to the manifest identity |
| scene, fixture and mode name strings; log warning counters | read for log text only |
| command-line overrides | the launched command is compared whole; cached overrides are also recorded above |
| environment | the runner refuses the named build variables and every `XPRIMERAY_`, `WORMHOLE_`, `OVERSPACE_` variable |
| tile scheduling, HUD | ordering and display; not shown to be inert on a running engine |

The matrix comes from reading the source (the pass-1 call graph), not from an execution trace.

A selected pre-Formal cap that differs from the treatment is refused, even though the engine restores the canonical
cap before Formal: the run did not set up the preregistered recipe.

### Completion record

`compare.verify_acquisition` is the one per-run check, called by the runner before publication and again by the
comparator: capture verification, run/role/manifest/producer binding, sealed generation and policy, Formal evidence
files, schema and hashes, consumed inputs, plane domains and cross-field rules. `COMPLETE.json` is renamed into place
as the last write, only after it passes, the stage is unchanged since it was verified, and ceilings hold. Otherwise
`FAILED.json` (`xprimeray.doe-r1b.failure.v1`) is written and the evidence stays.

Three different statements: exit status 0 (the process ran), `COMPLETE` (the acquisition verified), and the
comparator verdict (the scientific result, which may be INCONCLUSIVE for a complete acquisition). A `FAILED` marker,
non-zero `exit_code.txt` or leftover `COMPLETE.json.tmp` overrides `COMPLETE`. The record is not a signature.

## Analysis and verdicts

- **Primary mask:** all pixels, less any pixel whose disposition class in any run is set to `exclude`. Unique
  excluded pixels and per-run occurrences are reported separately.
- **Cap accounting**, per run, disjoint: range termination before the final budget iteration; range termination on
  the final iteration (step `budget + 1`); raw budget exhaustion; other. The engine classifies budget exhaustion
  first, so a `MaxDistance` result on the final iteration cannot be told from a ray the budget would have stopped.
- **Cap-engagement stratum:** primary pixels where both baselines progressed beyond the short cap. A pixel is
  *engaged* only when B's raw termination is `MaxDistance` and none of A1, B, A2 ended on range on the final
  iteration. The excluded ones are counted as `engagement_excluded_final_iteration`. Ending at the cap by absorption
  is not engagement. Raw budget exhaustion on the primary mask is INCONCLUSIVE.
- **Direction:** B is lower than each baseline on every stratum pixel. Whole-mask "B longer than a baseline" is a
  **diagnostic only**: no prefix invariant is established for the effective transport recipe.
- **Repeatability:** A1 and A2 scientific planes, raw terminal planes and query dataset hashes are exactly equal.
  Hit target and hit position drift is reported separately and gates only if `gate_auxiliary_repeat` is true.
- **Cap arithmetic:** the engine's `traveled >= maxDistance - 1e-4f` in binary32. The analysis tolerances
  (`BEYOND_CAP_TOLERANCE`, `STRATUM_MARGIN`) are declared separately in `compare.py`.

| Verdict | Causes |
|---|---|
| INVALID | integrity, identity, producer, consumed inputs, contradictory terminal evidence, completeness, run order, ceilings, unapproved manifest |
| INCONCLUSIVE | A1/A2 differ, too little engagement, step budget binds on the primary mask, direction fails |
| PASS | every gate held: diagnostic sensitivity in this fixture, nothing more |

`PASS` is not a convergence, accuracy, contact-equivalence, K2 or K3 result. Target-class changes are diagnostic
and are not wrong-object findings. Images are not measurements. Pixels are not replicates.

## Limitations

- The consumed-input record, the evidence export and the harness call are compiled and unit-tested, **never executed
  in Godot**.
- The consumed-input list is maintained by hand. Tests tie its key names and resolver calls to the source, not to
  every value pass 1 reads.
- The recorder reports absorbed rays as incomplete (status 4) in the 2026-12-07 full-size captures of this fixture
  (88 to 9,980 pixels). The pilot refuses incomplete pixels, so such a run is INVALID; the `absorbed` class cannot be
  reached until that is resolved. Not re-checked on the current engine.
- The `identity` values must be known before the first run. Camera, geometry and boundary values appear in retained
  smoke captures; the field digest and module id need a separately authorised preflight on the built DLL.
- The DLL on disk is checked and the loaded module reports its MVID. That does not prove the loaded bytes.
- Hit positions have no qualified join to a terminal hit.
- Output ceilings are checked once a second during a run and again after its records are written, so a run can
  briefly exceed them; it is then marked failed.
- Files are analysed from one in-memory read; capture verification runs on a private copy of those bytes.

## Execution checklist (none of it is authorised yet)

1. Approve D1 (horizons and evidence), D2 (mask, classes, thresholds) and D6 (film size and ceilings); decide D4's
   identity values.
2. Independent review of this tooling. Qualify the changed `GrinFilmCamera.cs` and `RayBeamRenderer.cs` build (K1
   against the baseline), then a recorder-on preflight that exports and verifies `formal_evidence/`.
3. Authorise a reviewed change enabling acquisition, and a preflight capture for `field_digest` and `dll_mvid`.
4. Clean worktree at the approved commit, with no `XPRIME_*`, `GIT_*` or .NET hook variables set and the Godot
   executable itself (not the `_console` wrapper); build; record DLL SHA-256, MVID and source fingerprint. Any untracked,
   non-ignored file (including Godot `.uid` sidecars) makes the tree `dirty` and the pilot INVALID. The
   `claude-reach-r1b-ladder` worktree, where this tooling was written, holds such files and cannot run the pilot.
5. Write the manifest, hash it, and record the hash separately from the file.
6. `run_pilot.py validate`, then `plan` (runs nothing) and read the three commands.
7. No other Godot process (the editor excepted); at least 10 GB free plus the aggregate ceiling; campaign root on
   `W:`, outside every worktree.
8. `run_pilot.py run`. A failed run is kept and never retried; a new attempt needs a new manifest and root.
9. `compare.py --root ... --out <new directory>`; optionally `cutsheet.py`.
10. Seal an evidence record with `SHA256SUMS.txt`, whatever the verdict.
