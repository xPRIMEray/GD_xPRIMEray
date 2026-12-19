# REACH-R1B diagnostic tools

These tools perform bounded optical-reach diagnostics. They do not alter transport, do not publish Formal scientific evidence, and do not establish causal or production claims.

`run_pilot.sh` measures the actual Git source state before creating output, binds every rung to the commit, source fingerprint and DLL hash, stages each capture, runs `verify_capture.py`, hashes it, and only then renames it to its final rung path. `run_intermediate.sh` is a compatibility wrapper. Set `XPRIME_GODOT` to the Godot 4.5.1 Mono console executable; optionally set `XPRIME_WORKTREE`.

`film_hit_target.bin` is diagnostic fixture classification, not contact authority. Contact classification comes from the sealed portable `contact_counts.bin` plane. All planes use row-major `y*width+x`; dimensions are read from authenticated capture metadata and may be rectangular.

`analyze_pilot.py`, `analyze_three_rungs.py`, and `make_comparison_images.py` refuse mismatched source identities or dimensions. Historical expected values are not embedded. A comparison may use an explicit versioned diagnostic expectation fixture via `--expected-json`.

Run offline acceptance with:

```text
python -I experiments/reach_r1b/test_tools.py
bash -n experiments/reach_r1b/run_pilot.sh
bash -n experiments/reach_r1b/run_intermediate.sh
```
