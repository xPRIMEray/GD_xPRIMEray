# REACH-R1B diagnostic tools

These tools perform bounded optical-reach diagnostics. They do not alter transport, do not publish Formal scientific evidence, and do not establish causal or production claims.

`run_pilot.sh` measures the actual Git source state before creating output, remeasures it around every rung, and binds every rung to the commit, source fingerprint and DLL hash. It stages each capture, runs `verify_capture.py`, hashes it, renames it to its final rung path, and then re-verifies both the checksums and capture at that published path. `run_intermediate.sh` is a compatibility wrapper. Set `XPRIME_GODOT` to the Godot 4.5.1 Mono console executable; optionally set `XPRIME_WORKTREE`.

The always-present `source_fingerprint_sha256` uses algorithm id `reach-r1b-source-state-v2`: SHA-256 over NUL-delimited algorithm id, Git commit, porcelain status, sorted untracked path/byte hashes, then `git diff --binary`. Git is pinned to LF (`core.autocrlf=false`, `core.eol=lf`), and only the current run output is excluded. The API-facing `authored_diff_sha256` is empty for a clean tree; for a dirty tree it uses `reach-r1b-authored-diff-v1`, the same serialization without the commit. Portable bundle manifests retain the production API's broader legacy human-readable algorithm label; `meta.json` records the exact diagnostic algorithm ids.

The runner refuses a DLL older than any tracked C#/project build input. Alternatively, an operator may set `XPRIME_EXPECTED_DLL_SHA256` to an independently qualified exact hash. The DLL hash and validation mode are recorded in every `meta.json` and `COMPLETE.json`. These checks do **not** claim a deterministic PathMap build.

`film_hit_target.bin` is diagnostic fixture classification, not contact authority. Contact classification comes from the sealed portable `contact_counts.bin` plane. All planes use row-major `y*width+x`; dimensions are read from authenticated capture metadata and may be rectangular.

`verify_capture.py` parses JSON with duplicate-key refusal, hashes all five portable authority planes, checks acquisition generation/dimensions and same-generation proof, validates source/commit/policy identity, and requires and verifies the recorder disposition bundle. A PASS therefore describes content verification, not merely file presence.

`analyze_pilot.py`, `analyze_three_rungs.py`, and `make_comparison_images.py` refuse mismatched source identities or dimensions. Historical expected values are not embedded. A comparison may use an explicit versioned diagnostic expectation fixture via `--expected-json`.

Run offline acceptance with:

```text
python -I experiments/reach_r1b/test_tools.py
bash -n experiments/reach_r1b/run_pilot.sh
bash -n experiments/reach_r1b/run_intermediate.sh
```

Godot 4.5 may create untracked `.uid` sidecars when importing a checkout. They remain source state: the runner does not ignore, delete, normalize, or silently classify them as generated. Such a checkout is correctly recorded as dirty. A genuinely clean capture requires a prepared clean checkout whose required UID/import state does not change during the rung.
