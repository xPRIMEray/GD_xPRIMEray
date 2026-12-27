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
| `compare.py` | Verification, paired comparison, verdict, `result.json` and `report.md` |
| `cutsheet.py` | Optional A1 / B / A2 / abs(B-A1) image from verified planes |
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
| `analysis` | `engagement_rule`, `min_engaged_pixels`, `min_engaged_fraction`, `classes` (`fault`, `absorbed`, `truncated`, `no_probe`, `contact`) |
| `resources` | `max_wall_seconds_per_run`, `max_engine_frames`, `max_output_bytes_per_run`, `max_output_bytes_total`, `min_free_bytes` |

JSON types are strict: a float setting is written `4.0`, not `4`.

## What each identity rests on

| Identity | Evidence | Kind |
|---|---|---|
| Source commit, fingerprint, clean tree | `run_pilot.sh --print-identity` before and after each run | measured by the runner |
| DLL file | SHA-256 equals the preregistered value | measured by the runner |
| Loaded assembly | Module version id read inside Godot equals the manifest and the DLL on disk | runtime binding |
| Field | `SealedFrameFieldSourceContentSha256` and the frozen acquisition digest | sealed |
| Camera pose and FOV, geometry, boundaries, film stride | disposition manifest | sealed |
| Formal policy and query dataset | hashes: A1 = A2; B's policy must differ from A1's | sealed |
| Consumed horizon | no pixel beyond the cap; every range-exhausted pixel ends at it (`1e-4`, the engine's own test) | recorder |
| Other transport settings, integrator branch | requested values and engine readbacks, equal across runs | readback only |

## Analysis and verdicts

- **Primary mask:** all pixels, less any pixel whose disposition class in any run is set to `exclude`.
  Any incomplete, sentinel, non-finite, negative or beyond-cap value makes the pilot INVALID.
- **Cap-engagement stratum:** primary pixels where both baselines progressed beyond the short cap.
  A pixel is *engaged* when B also stopped at the short cap.
- **Direction:** B is lower than each baseline on every stratum pixel (this follows from the cap checks), and B is
  longer than a baseline on no primary pixel (this can fail).
- **Repeatability:** A1 and A2 numerical planes and query dataset hashes are exactly equal.

| Verdict | Causes |
|---|---|
| INVALID | integrity, identity, settings, completeness, run order, ceilings, unconsumed treatment, unapproved manifest |
| INCONCLUSIVE | A1/A2 differ, too little engagement, step budget binds on the primary mask, direction fails |
| PASS | every gate held: diagnostic sensitivity in this fixture, nothing more |

`PASS` is not a convergence, accuracy, contact-equivalence, K2 or K3 result. Target-class changes are diagnostic
and are not wrong-object findings. Images are not measurements. Pixels are not replicates.

## Limitations

- No sealed per-setting export exists. The Formal policy hash differs between the arms because the horizon does, so
  it cannot show that nothing *else* differs between A and B; that rests on readbacks.
- The `identity` values must be known before the first run. Camera, geometry and boundary values appear in retained
  smoke captures; the field digest and module id need a separately authorised preflight on the built DLL.
- Per-pixel termination reason is not exported; disposition, step count and progress stand in for it.
- Hit positions are not compared (diagnostic only, no qualified join to a terminal hit).
- Frame, wall-time and size ceilings are enforced by the wrapper and comparator; size is polled once a second, so a
  run can briefly exceed it before it is stopped.
- The harness and C# getter have been compiled and unit-tested around, **never executed in Godot**.

## Execution checklist (none of it is authorised yet)

1. Approve D1 (horizons and evidence), D2 (mask, classes, thresholds) and D6 (film size and ceilings); decide D4's
   identity values.
2. Independent review of this tooling. Qualify the changed `GrinFilmCamera.cs` build (K1 against the baseline).
3. Authorise a reviewed change enabling acquisition, and a preflight capture for `field_digest` and `dll_mvid`.
4. Clean worktree at the approved commit; build; record DLL SHA-256, MVID and source fingerprint. Any untracked,
   non-ignored file (including Godot `.uid` sidecars) makes the tree `dirty` and the pilot INVALID. The
   `claude-reach-r1b-ladder` worktree, where this tooling was written, holds such files and cannot run the pilot.
5. Write the manifest, hash it, and record the hash separately from the file.
6. `run_pilot.py validate`, then `plan` (runs nothing) and read the three commands.
7. No other Godot process (the editor excepted); at least 10 GB free plus the aggregate ceiling; campaign root on
   `W:`, outside every worktree.
8. `run_pilot.py run`. A failed run is kept and never retried; a new attempt needs a new manifest and root.
9. `compare.py --root ... --out <new directory>`; optionally `cutsheet.py`.
10. Seal an evidence record with `SHA256SUMS.txt`, whatever the verdict.
