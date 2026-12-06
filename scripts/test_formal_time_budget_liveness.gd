extends SceneTree
## REACH-R1a regression: Formal acquisition liveness under the per-step time budget (RenderStepMaxMs).
##
## Runs the public Formal acquisition (RequestCathedralProbeSnapshot) on res://test-grin-basic-visual.tscn,
## once per requested budget and once with an effectively unbounded control budget. Each run must reach a
## terminal lifecycle result within --timeout-s; every run must seal `complete` with all pixels processed; and
## every sealed channel, the film image and the Formal policy SHA must be byte-identical to the control.
## Before the fix, a band that exceeds the budget was discarded and the pass repeated without end.
##
## Args (after "--"): --budget-ms=1,1000   --film-scale=0.2   --timeout-s=240   --live=off   --output=<abs dir>
## Prints FORMAL_LIVENESS_OK lines and one final "FORMAL_LIVENESS PASS ..." or "FORMAL_LIVENESS FAIL ...".

const SCENE_PATH := "res://test-grin-basic-visual.tscn"
const CONTROL_BUDGET_MS := 600000
const CHANNELS := ["outcomes.bin", "contact_counts.bin", "final_step_counts.bin", "policy_max_steps.bin", "effort_valid.bin"]

var opts := {}
var failures: Array = []

func _parse() -> void:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--") and a.contains("="):
			opts[a.substr(2, a.find("=") - 2)] = a.substr(a.find("=") + 1)

func _check(cond: bool, msg: String) -> void:
	if cond:
		print("FORMAL_LIVENESS_OK ", msg)
	else:
		failures.append(msg)
		print("FORMAL_LIVENESS_FAIL ", msg)

func _run_once(budget_ms: int, film_scale: float, timeout_s: float, live: bool, out_root: String) -> Dictionary:
	var scene: Node = load(SCENE_PATH).instantiate()
	var film: Node = scene.get_node("GrinFilmCamera")
	film.set("FilmResolutionScale", film_scale)
	film.set("RenderStepMaxMs", budget_ms)
	film.set("UpdateEveryFrame", live)
	get_root().add_child(scene)
	current_scene = scene
	for i in 10:
		await process_frame
	var r := {"budget_ms": budget_ms}
	var t0 := Time.get_ticks_usec()
	r["accepted"] = bool(film.call("RequestCathedralProbeSnapshot", 1000000))
	var terminal := false
	while r["accepted"]:
		if bool(film.get("CathedralProbeSnapshotIsTerminal")):
			terminal = true
			break
		if (Time.get_ticks_usec() - t0) / 1000000.0 > timeout_s:
			break
		await process_frame
	r["terminal"] = terminal
	r["elapsed_s"] = (Time.get_ticks_usec() - t0) / 1000000.0
	r["state"] = str(film.get("CathedralSnapshotLifecycleStateName"))
	r["reason"] = str(film.get("CathedralSnapshotLifecycleReasonName"))
	r["processed"] = int(film.get("CathedralSnapshotProcessedPixelCount"))
	r["total"] = int(film.get("CathedralSnapshotTotalPixelCount"))
	r["policy_sha"] = str(film.get("CathedralFormalPolicySha256"))
	r["query_dataset_sha"] = str(film.get("CathedralProbeQueryDatasetSha256"))
	r["hashes"] = {}
	if terminal and r["state"] == "complete":
		var dir := out_root.path_join("budget_%d" % budget_ms)
		DirAccess.make_dir_recursive_absolute(dir)
		var img: Image = film.call("CopyFilmImageForTesting")
		if img != null:
			img.save_png(dir.path_join("film.png"))
			r["hashes"]["film.png"] = FileAccess.get_sha256(dir.path_join("film.png"))
		var reason: String = film.call("CapturePortableObservatoryBundle", dir.path_join("portable"), "reach_r1a_%d" % budget_ms,
			"xprimeray.fixtures.grin_basic_visual.test_harness", SCENE_PATH, "unknown", "reach_r1a_liveness", "unknown", "")
		r["bundle"] = "ok" if reason == "" else reason
		for c in CHANNELS:
			r["hashes"][c] = FileAccess.get_sha256(dir.path_join("portable").path_join(c))
	print("FORMAL_LIVENESS_RUN budget_ms=%d terminal=%s state=%s reason=%s processed=%d/%d elapsed_s=%.1f policy=%s" % [
		budget_ms, str(terminal), r["state"], r["reason"], r["processed"], r["total"], r["elapsed_s"], r["policy_sha"]])
	scene.queue_free()
	for i in 5:
		await process_frame
	return r

func _initialize() -> void:
	_parse()
	var budgets: Array = []
	for b in str(opts.get("budget-ms", "1,1000")).split(","):
		budgets.append(int(b))
	var film_scale := float(opts.get("film-scale", "0.2"))
	var timeout_s := float(opts.get("timeout-s", "240"))
	var live := str(opts.get("live", "off")).to_lower() in ["1", "true", "on", "yes"]
	var out_root := str(opts.get("output", OS.get_user_data_dir().path_join("reach_r1a_liveness")))
	DirAccess.make_dir_recursive_absolute(out_root)

	var control: Dictionary = await _run_once(CONTROL_BUDGET_MS, film_scale, timeout_s, live, out_root)
	_check(control["terminal"] and control["state"] == "complete" and control["processed"] == control["total"],
		"control budget %d ms seals complete (%s/%s)" % [CONTROL_BUDGET_MS, control["state"], control["reason"]])
	for b in budgets:
		var r: Dictionary = await _run_once(b, film_scale, timeout_s, live, out_root)
		_check(r["terminal"], "budget %d ms reaches a terminal result within %.0f s (state=%s)" % [b, timeout_s, r["state"]])
		_check(r["state"] == "complete" and r["processed"] == r["total"] and r["total"] > 0,
			"budget %d ms seals complete with every pixel processed (%s/%s %d/%d)" % [b, r["state"], r["reason"], r["processed"], r["total"]])
		_check(r["policy_sha"] == control["policy_sha"], "budget %d ms keeps the Formal policy SHA" % b)
		_check(r["query_dataset_sha"] == control["query_dataset_sha"], "budget %d ms keeps the query dataset SHA" % b)
		for k in control["hashes"]:
			_check(r["hashes"].get(k, "") == control["hashes"][k], "budget %d ms %s byte-identical to control" % [b, k])
	var f := FileAccess.open(out_root.path_join("liveness_summary.json"), FileAccess.WRITE)
	if f != null:
		f.store_string(JSON.stringify({"control": control, "failures": failures}, "  ", true))
		f.close()
	if failures.is_empty():
		print("FORMAL_LIVENESS PASS budgets=%s film_scale=%s" % [str(budgets), str(film_scale)])
		quit(0)
	else:
		print("FORMAL_LIVENESS FAIL failures=%d first=%s" % [failures.size(), failures[0]])
		quit(1)
