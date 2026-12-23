# REACH-R1B diagnostic tools

These tools perform bounded optical-reach diagnostics. They do not alter transport, do not publish Formal scientific evidence, and do not establish causal or production claims.

`run_pilot.sh` measures the actual Git source state, remeasures it around every rung, and binds every rung to the commit, source fingerprint and DLL hash. It stages each capture, runs `verify_capture.py`, hashes it, renames it to its final rung path, and then re-verifies both the checksums and capture at that published path. Set `XPRIME_GODOT` to the Godot 4.5.1 Mono console executable; optionally set `XPRIME_WORKTREE`.

```text
run_pilot.sh <W:-campaign-root> <run-id> [rungs]
run_pilot.sh <W:-campaign-root> --prereg <file> --prereg-sha256 <sha> --run-id <id>
run_pilot.sh --print-identity
python -I campaign.py validate --prereg <file> --prereg-sha256 <sha>
```

## Campaign root

Output never goes into a worktree. The root must be an absolute directory that resolves to `W:`, is outside every Git worktree and contains none. A new root must be empty; the runner writes `CAMPAIGN.json` and later refuses any entry it did not create, a different preregistration, or a reused run id (case-insensitive). Nothing is excluded from the source fingerprint.

## Preregistration (`xprimeray.reach-r1b.prereg.v1`)

This repository ships no filled preregistration and supplies no values. Members, all required, no others:

| Member | Content |
|---|---|
| `schema`, `campaign_id` | schema id; identifier |
| `expected` | `commit`, `source_fingerprint_sha256`, `dll_sha256` (from `--print-identity`) |
| `scene` | `path`, `semantic_scene_id` of the harness scene |
| `film_size` | `[width, height]` the capture must produce; the harness cannot change resolution |
| `fixed` | parameters shared by all cells |
| `cells` | exactly 7 of `{cell_id, deliberate}`; the same deliberate names in each; no two with equal settings |
| `replicates` | exactly 3 ids |
| `order` | `method`, `seed`, `sequence`: 21 of `{run_id, cell_id, replicate_id}` |
| `resources` | `max_wall_seconds_per_run`, `max_output_bytes_per_run`, `min_free_bytes_before_run` (>= 10e9), `budget_frames` |
| `abort_rules`, `metrics`, `contrasts` | non-empty lists of text |

`fixed` plus `deliberate` must name each of `steps`, `step_length`, `min_step`, `max_step`, `max_distance`, `auto_range`, `field` exactly once. `method`, `seed`, `abort_rules`, `metrics` and `contrasts` are recorded, not executed: the runner follows `sequence`.

A capture is refused unless its requested settings equal the cell exactly, JSON type included (`50` is not `50.0`). Effective values must match in type and value too, except the four C# `float` settings (`step_length`, `min_step`, `max_step`, `max_distance`), which must equal the frozen value rounded to 32 bits.

Keep the file outside the worktree (inside, it would change the fingerprint it names). One invocation runs one run, and only the next one in `sequence`. A failed run stays on disk and blocks the sequence; continuing needs a new preregistration and root.

The always-present `source_fingerprint_sha256` uses algorithm id `reach-r1b-source-state-v2`: SHA-256 over NUL-delimited algorithm id, Git commit, porcelain status, sorted untracked path/byte hashes, then `git diff --binary`. Git is pinned to LF (`core.autocrlf=false`, `core.eol=lf`), and nothing is excluded. The API-facing `authored_diff_sha256` is empty for a clean tree; for a dirty tree it uses `reach-r1b-authored-diff-v1`, the same serialization without the commit. Portable bundle manifests retain the production API's broader legacy human-readable algorithm label; `meta.json` records the exact diagnostic algorithm ids.

The runner refuses a DLL older than any tracked C#/project build input. Alternatively, an operator may set `XPRIME_EXPECTED_DLL_SHA256` to an independently qualified exact hash. The DLL hash and validation mode are recorded in every `meta.json` and `COMPLETE.json`. These checks do **not** claim a deterministic PathMap build.

Capture contract v2 records dtype, shape, byte count, index order, SHA-256 and acquisition generation for `film.png`, `film_hit_target.bin` and `film_hit_position_f32x3.bin`. These prove byte integrity only. `film_hit_target.bin` is diagnostic fixture classification, not contact authority. Contact classification comes from the sealed portable `contact_counts.bin` plane. All planes use row-major `y*width+x`; dimensions are read from authenticated capture metadata and may be rectangular.

`verify_capture.py` parses JSON with duplicate-key refusal, hashes all five portable authority planes, checks acquisition generation/dimensions and same-generation proof (every linked generation must be the same positive JSON integer, and every zero counter an integer zero), validates source/commit/policy identity, and requires and verifies the recorder disposition bundle. A PASS therefore describes content verification, not merely file presence.

Film dimensions, pixel counts and auxiliary shape components must be JSON integers matching the film domain. Completion flags must be JSON `true`. `RecordFormalTransportLedger` must explicitly be a JSON boolean even when verifying a capture outside a preregistered campaign. A true value requires a verified disposition bundle; a false value requires the `recorder_disabled` status.

`analyze_pilot.py`, `analyze_three_rungs.py`, and `make_comparison_images.py` require each rung's `SHA256SUMS.txt` and refuse captures that differ in commit, source fingerprint, DLL, scene or film size. Captures made under contract v1 or earlier are refused; there is no legacy mode. No analyzer for preregistered contrasts exists yet. Historical expected values are not embedded. A comparison may use an explicit versioned diagnostic expectation fixture via `--expected-json`.

Run offline acceptance with:

```text
python -I experiments/reach_r1b/test_tools.py
bash -n experiments/reach_r1b/run_pilot.sh
bash -n experiments/reach_r1b/run_intermediate.sh
```

Godot 4.5 may create untracked `.uid` sidecars when importing a checkout. They remain source state: the runner does not ignore, delete, normalize, or silently classify them as generated. Such a checkout is correctly recorded as dirty. A genuinely clean capture requires a prepared clean checkout whose required UID/import state does not change during the rung.
