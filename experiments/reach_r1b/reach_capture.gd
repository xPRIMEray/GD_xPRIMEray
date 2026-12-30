extends SceneTree
## REACH-R1B capture harness (experimental, GDScript only, no production source change).
## Adapted from REACH-R0 harness (SHA-256 c903dc5f...) with lineage updated to reach_r1b.
## Original: C:\godot\xPRIMEray_archive\2026-12-05_reach_r0_first_light_optical_reach_20261205_123258\harness\reach_capture.gd
##
## Instantiates the authored scene res://test-grin-basic-visual.tscn, applies the requested reach policy to the
## *exported* RayBeamRenderer / GrinFilmCamera properties BEFORE the scene enters the tree (so
## GrinFilmCamera._Ready captures it as the canonical Formal policy), runs one public Formal acquisition
## (RequestCathedralProbeSnapshot) and exports the sealed result through the existing public capture APIs.
##
## Usage (after "--"):
##   --out=<abs dir> --label=<name> [--steps=N] [--step-length=F] [--min-step=F] [--max-step=F]
##   [--max-distance=F] [--auto-range=true|false] [--field=on|off] [--recorder=true|false] [--film-scale=F]
##   [--doe-evidence=true --execution-id=<id>]
##   [--budget-frames=N] [--settle-frames=N] [--commit=<sha>] [--source-state=clean|dirty]
##   [--diff-sha=<empty-or-sha>] --source-fingerprint=<sha> --dll-sha=<sha>
##   --campaign-root=<abs dir> --run-id=<id> [--prereg-sha=<sha> --cell-id=<id> --replicate-id=<id>]
## Prints exactly one "REACH_CAPTURE PASS ..." or "REACH_CAPTURE FAIL ..." line.

const SCENE_PATH := "res://test-grin-basic-visual.tscn"
const SCENE_ID := "xprimeray.fixtures.grin_basic_visual.test_harness"
const CONTRACT_ID := "xprimeray.reach-r1b.diagnostic-capture.v2"

var opts := {}

func _fail(reason: String) -> void:
	print("REACH_CAPTURE FAIL label=%s reason=%s" % [opts.get("label", "?"), reason])
	quit(1)

func _parse() -> void:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--") and a.contains("="):
			var k := a.substr(2, a.find("=") - 2)
			opts[k] = a.substr(a.find("=") + 1)

func _b(k: String, d: bool) -> bool:
	if not opts.has(k):
		return d
	return str(opts[k]).to_lower() in ["1", "true", "on", "yes"]

func _rbr_settings(rbr: Node) -> Dictionary:
	var d := {}
	for p in ["StepsPerRay", "StepLength", "MinStepLength", "MaxStepLength", "StepAdaptGain", "LowCurvaturePerpAccel",
			"LowCurvatureStepBoost", "UseIntegratedField", "BendScale", "FieldStrength", "FieldCenterIsCamera",
			"StopOnHit", "CollisionMask", "CollisionEveryNSteps", "CollisionRadius", "UseSphereSweepCollision",
			"CollisionRaySubdivideThreshold", "MaxCollisionSubsteps", "RequireHitToRender",
			"CheckCollisionsEvenIfNotStopping", "UseScreenSpaceCollisionCadence", "CollisionMaxErrorPixels",
			"MinDepthForError", "MinCollisionEveryNSteps", "TerminateTrailOnHit", "UseDerivativeAwareStepping",
			"MetricAdaptiveMaxSubdivisions", "DebugMode", "UpdateEveryFrame"]:
		var v = rbr.get(p)
		d[p] = v if typeof(v) in [TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING] else str(v)
	return d

func _film_settings(film: Node) -> Dictionary:
	var d := {}
	for p in ["Width", "Height", "FilmResolutionScale", "PixelStride", "RowsPerFrame", "MaxDistance", "AutoRangeDepth",
			"AutoRangeMin", "AutoRangeMax", "AutoRangeSmoothing", "AutoRangeSafety", "DepthHistoryFrames",
			"Pass1DoHitTest", "Pass1ProbeEveryNSegments", "Pass1ProbeMinTravelDelta", "SharedRbrStepsPerRay",
			"SharedRbrCollisionEveryNSteps", "SharedRbrMinStepLength", "SharedRbrMaxStepLength", "SharedRbrStopOnHit",
			"SharedRbrMinCollisionEveryNSteps", "UseFieldGrid", "BroadphasePolicy", "SelectedProbeProfile",
			"RecordFormalTransportLedger", "UpdateEveryFrame", "TargetMsPerFrame", "RenderStepMaxMs",
			"FixtureDebugHitColoringEnabled", "FixtureDebugColorAuthorityEnabled", "ShadingMode"]:
		var v = film.get(p)
		d[p] = v if typeof(v) in [TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING] else str(v)
	return d

func _field_settings(field: Node) -> Dictionary:
	var d := {}
	for p in ["Enabled", "TransportModel", "CurveType", "ROuter", "RInner", "Amp", "CanonicalGamma",
			"CanonicalBetaScale", "CanonicalOverrideBetaScale", "CanonicalEnableInnerRadius", "Softening", "ModeFlags"]:
		var v = field.get(p)
		d[p] = v if typeof(v) in [TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING] else str(v)
	d["global_position"] = [field.global_position.x, field.global_position.y, field.global_position.z]
	return d

func _write_json(path: String, data) -> bool:
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		_fail("json_open_failed:%s" % path)
		return false
	f.store_string(JSON.stringify(data, "  ", true))
	f.close()
	return true

func _initialize() -> void:
	_parse()
	var out := str(opts.get("out", ""))
	var label := str(opts.get("label", ""))
	if out == "" or label == "":
		_fail("missing_out_or_label")
		return
	if DirAccess.dir_exists_absolute(out) or FileAccess.file_exists(out):
		_fail("output_already_exists")
		return
	if DirAccess.make_dir_recursive_absolute(out) != OK:
		_fail("output_create_failed")
		return
	var commit := str(opts.get("commit", "unknown"))
	var source_state := str(opts.get("source-state", "unknown"))
	var diff_sha := str(opts.get("diff-sha", ""))
	var source_fingerprint := str(opts.get("source-fingerprint", ""))
	var source_fingerprint_algorithm := str(opts.get("source-fingerprint-algorithm", ""))
	var authored_diff_algorithm := str(opts.get("authored-diff-algorithm", ""))
	var dll_sha := str(opts.get("dll-sha", ""))
	var dll_validation := str(opts.get("dll-validation", ""))
	if not commit.is_valid_hex_number(false) or commit.length() != 40:
		_fail("invalid_commit_identity")
		return
	if source_state not in ["clean", "dirty"]:
		_fail("invalid_source_state")
		return
	if source_state == "clean" and diff_sha != "":
		_fail("clean_source_has_authored_diff")
		return
	if source_state == "dirty" and (not diff_sha.is_valid_hex_number(false) or diff_sha.length() != 64):
		_fail("dirty_source_lacks_authored_diff")
		return
	if not source_fingerprint.is_valid_hex_number(false) or source_fingerprint.length() != 64:
		_fail("invalid_source_fingerprint")
		return
	if source_fingerprint_algorithm != "reach-r1b-source-state-v2":
		_fail("invalid_source_fingerprint_algorithm")
		return
	if authored_diff_algorithm != "reach-r1b-authored-diff-v1":
		_fail("invalid_authored_diff_algorithm")
		return
	if not dll_sha.is_valid_hex_number(false) or dll_sha.length() != 64:
		_fail("invalid_dll_sha256")
		return
	if dll_validation not in ["expected_sha256", "tracked_inputs_not_newer"]:
		_fail("invalid_dll_validation")
		return

	var scene: Node = load(SCENE_PATH).instantiate()
	var rbr: Node = scene.get_node("FixtureGrinBasicVisual/RayBeamRenderer")
	var film: Node = scene.get_node("GrinFilmCamera")
	var field: Node = scene.get_node("FixtureGrinBasicVisual/FieldSource3D")
	var authored := {"rbr": _rbr_settings(rbr), "film": _film_settings(film), "field": _field_settings_static(field)}

	# ---- requested policy: exported properties only, applied before _Ready ----
	var requested := {}
	if opts.has("steps"): rbr.set("StepsPerRay", int(opts["steps"])); requested["StepsPerRay"] = int(opts["steps"])
	if opts.has("step-length"): rbr.set("StepLength", float(opts["step-length"])); requested["StepLength"] = float(opts["step-length"])
	if opts.has("min-step"): rbr.set("MinStepLength", float(opts["min-step"])); requested["MinStepLength"] = float(opts["min-step"])
	if opts.has("max-step"): rbr.set("MaxStepLength", float(opts["max-step"])); requested["MaxStepLength"] = float(opts["max-step"])
	if opts.has("max-distance"): film.set("MaxDistance", float(opts["max-distance"])); requested["MaxDistance"] = float(opts["max-distance"])
	if opts.has("auto-range"): film.set("AutoRangeDepth", _b("auto-range", true)); requested["AutoRangeDepth"] = _b("auto-range", true)
	if opts.has("field"): field.set("Enabled", _b("field", true)); requested["FieldEnabled"] = _b("field", true)
	if opts.has("smoke-film-scale"): film.set("FilmResolutionScale", float(opts["smoke-film-scale"])); requested["SMOKE_FilmResolutionScale"] = float(opts["smoke-film-scale"])
	# DOE-R1B: preregistered film size. Distinct from the SMOKE key so a smoke rung can never pass as a pilot run.
	if opts.has("film-scale"): film.set("FilmResolutionScale", float(opts["film-scale"])); requested["FilmResolutionScale"] = float(opts["film-scale"])
	if opts.has("render-step-max-ms"): film.set("RenderStepMaxMs", int(opts["render-step-max-ms"])); requested["RenderStepMaxMs"] = int(opts["render-step-max-ms"])
	if opts.has("verbosity"):
		film.set("DiagnosticsVerbosityPreference", 1); film.set("DiagnosticsVerbosity", int(opts["verbosity"]))
		requested["DIAG_Verbosity"] = int(opts["verbosity"])
	if opts.has("live"): film.set("UpdateEveryFrame", _b("live", true)); requested["UpdateEveryFrame_LIVE"] = _b("live", true)
	var process_identity := {"pid": OS.get_process_id(), "start_unix_time": Time.get_unix_time_from_system()}
	var recorder := _b("recorder", true)
	film.set("RecordFormalTransportLedger", recorder); requested["RecordFormalTransportLedger"] = recorder

	get_root().add_child(scene)
	current_scene = scene
	var settle := int(opts.get("settle-frames", "30"))
	for i in settle:
		await process_frame
	var selected := {"rbr": _rbr_settings(rbr), "film": _film_settings(film), "field": _field_settings(field)}

	# ---- collider identity map (instance id -> fixture target code) ----
	var fixture: Node = scene.get_node("FixtureGrinBasicVisual")
	var id_to_code := {}
	var code_names := {}
	for child in fixture.get_children():
		if child is StaticBody3D:
			var n := str(child.name)
			var code := 254
			if n == "background_screen":
				code = 15
			elif n.begins_with("dot_r"):
				code = int(n.substr(5, 1)) * 5 + int(n.substr(7, 1))
			id_to_code[child.get_instance_id()] = code
			code_names[str(code)] = n

	# ---- Formal acquisition ----
	var budget := int(opts.get("budget-frames", "20000"))
	var gen_before := int(film.get("CathedralSnapshotGeneration"))
	var t0 := Time.get_ticks_usec()
	var pf0 := Engine.get_physics_frames()
	var accepted: bool = film.call("RequestCathedralProbeSnapshot", budget)
	if not accepted:
		_fail("formal_request_rejected")
		return
	var frames := 0
	while not bool(film.get("CathedralProbeSnapshotIsTerminal")):
		await process_frame
		frames += 1
		if frames % int(opts.get("status-every", "60")) == 0:
			print("REACH_STATUS frame=%d state=%s reason=%s processed=%d total=%d replay=%s queries=%d t_ms=%d" % [
				frames, str(film.get("CathedralSnapshotLifecycleStateName")), str(film.get("CathedralSnapshotLifecycleReasonName")),
				int(film.get("CathedralSnapshotProcessedPixelCount")), int(film.get("CathedralSnapshotTotalPixelCount")),
				str(film.get("CathedralContactReplayComplete")), int(film.get("CathedralRawProbeQueryCount")),
				(Time.get_ticks_usec() - t0) / 1000])
		if frames > budget + 600:
			_fail("harness_timeout")
			return
	var elapsed_us := Time.get_ticks_usec() - t0
	var physics_frames := Engine.get_physics_frames() - pf0
	var state := str(film.get("CathedralSnapshotLifecycleStateName"))
	var reason := str(film.get("CathedralSnapshotLifecycleReasonName"))
	var processed := int(film.get("CathedralSnapshotProcessedPixelCount"))
	var total := int(film.get("CathedralSnapshotTotalPixelCount"))
	var effective := {"rbr": _rbr_settings(rbr), "film": _film_settings(film), "field": _field_settings(field)}

	var meta := {
		"contract_id": CONTRACT_ID,
		"authority": "diagnostic-only",
		"label": label, "scene_path": SCENE_PATH, "semantic_scene_id": SCENE_ID,
		"campaign": "reach_r1b",
		"campaign_binding": {
			"root": str(opts.get("campaign-root", "")), "run_id": str(opts.get("run-id", "")),
			"prereg_sha256": str(opts.get("prereg-sha", "")), "cell_id": str(opts.get("cell-id", "")),
			"replicate_id": str(opts.get("replicate-id", "")),
		},
		"engine_commit": commit, "source_tree_state": source_state, "authored_diff_sha256": diff_sha,
		"source_fingerprint_sha256": source_fingerprint,
		"source_fingerprint_algorithm": source_fingerprint_algorithm,
		"authored_diff_algorithm": authored_diff_algorithm,
		"dll_sha256": dll_sha, "dll_validation": dll_validation,
		"godot_version": Engine.get_version_info(), "cmdline_user_args": OS.get_cmdline_user_args(),
		"authored": authored, "requested": requested, "selected_before_formal": selected,
		"effective_after_formal": effective,
		"formal": {
			"accepted": accepted, "generation_before": gen_before,
			"generation": int(film.get("CathedralSnapshotGeneration")),
			"state": state, "reason": reason, "processed_pixels": processed, "total_pixels": total,
			"elapsed_us": elapsed_us, "process_frames": frames, "physics_frames": physics_frames,
			"budget_frames": budget,
			"probe_view_available": bool(film.get("ProbeViewAvailable")),
			"sealed_generation": int(film.get("SealedProbeViewGeneration")),
			"probe_profile": str(film.get("ProbeProfileStableId")),
			"formal_policy_id": str(film.get("CathedralFormalPolicyId")),
			"formal_policy_sha256": str(film.get("CathedralFormalPolicySha256")),
			"query_count": int(film.get("CathedralProbeQueryCount")),
			"raw_query_count": int(film.get("CathedralRawProbeQueryCount")),
			"query_dataset_sha256": str(film.get("CathedralProbeQueryDatasetSha256")),
			"contact_replay_complete": bool(film.get("CathedralContactReplayComplete")),
			"work_unit_commits": int(film.get("CathedralFormalWorkUnitCommitCount")),
			"work_unit_replacements": int(film.get("CathedralFormalWorkUnitReplacementCount")),
		},
		"camera": {
			"origin": [scene.get_node("FixtureGrinBasicVisual/Camera3D").global_position.x,
				scene.get_node("FixtureGrinBasicVisual/Camera3D").global_position.y,
				scene.get_node("FixtureGrinBasicVisual/Camera3D").global_position.z],
			"basis": str(scene.get_node("FixtureGrinBasicVisual/Camera3D").global_transform.basis),
			"fov": scene.get_node("FixtureGrinBasicVisual/Camera3D").fov,
		},
		# DOE-R1B identity: read from the sealed frame after the acquisition is terminal.
		"sealed_identity": {
			"field_source_content_sha256": str(film.get("SealedFrameFieldSourceContentSha256")),
			"frozen_field_source_content_sha256": str(film.get("CathedralFrozenFieldSourceContentSha256")),
			"loaded_module_mvid": str(film.get("DiagnosticAssemblyModuleVersionId")),
		},
		"execution_profile": {
			"os": OS.get_name(), "display_server": DisplayServer.get_name(),
			"processor_name": OS.get_processor_name(), "processor_count": OS.get_processor_count(),
			"pid": process_identity["pid"], "start_unix_time": process_identity["start_unix_time"],
			"execution_id": str(opts.get("execution-id", "")),
		},
		"viewport_visible_size": [get_root().get_visible_rect().size.x, get_root().get_visible_rect().size.y],
		"target_codes": code_names,
	}
	if state != "complete" or processed != total or total <= 0:
		if not _write_json(out.path_join("meta.json"), meta):
			return
		_fail("formal_not_complete state=%s reason=%s processed=%d total=%d" % [state, reason, processed, total])
		return

	# ---- exports (existing public capture APIs only) ----
	var img: Image = film.call("CopyFilmImageForTesting")
	if img == null:
		_fail("film_image_unavailable")
		return
	if img.save_png(out.path_join("film.png")) != OK:
		_fail("film_png_write_failed")
		return
	var w := img.get_width()
	var h := img.get_height()
	if w <= 0 or h <= 0:
		_fail("invalid_film_dimensions")
		return
	meta["film_size"] = [w, h]
	meta["pixel_domain"] = {
		"width": w, "height": h, "index": "row-major:y*width+x",
		"film_hit_target": "diagnostic fixture classification; not contact authority",
		"contact_authority": "portable/contact_counts.bin",
	}
	var lineage := "reach_r1b:%s" % label
	var r1: String = film.call("CapturePortableObservatoryBundle", out.path_join("portable"), "reach_r1b_" + label,
		SCENE_ID, SCENE_PATH, commit, lineage, source_state, diff_sha)
	meta["portable_bundle"] = "ok" if r1 == "" else r1
	var r2 := "recorder_disabled"
	if recorder:
		r2 = film.call("CaptureTransportDispositionObservationBundle", out.path_join("disposition"), "reach_r1b_" + label,
			SCENE_ID, SCENE_PATH, commit, source_state, diff_sha)
		if r2 == "":
			r2 = "ok"
	meta["disposition_bundle"] = r2
	# DOE-R1B only: sealed consumed inputs and raw terminal reasons. Other campaigns do not request it.
	var r3 := ""
	if _b("doe-evidence", false):
		r3 = film.call("CaptureFormalAcquisitionEvidenceBundle", out.path_join("formal_evidence"))
		meta["formal_evidence"] = "ok" if r3 == "" else r3

	# Per-pixel diagnostic hit record (film-side fixture diagnostics, not a sealed channel).
	var target := PackedByteArray()
	target.resize(w * h)
	var hitpos := PackedFloat32Array()
	hitpos.resize(w * h * 3)
	var unknown_ids := {}
	for y in h:
		for x in w:
			var i := y * w + x
			var rec: Dictionary = film.call("GetFilmHitRecordForTesting", x, y)
			var code := 255
			if bool(rec.get("valid", false)) and bool(rec.get("had_hit", false)):
				var cid := int(rec["collider_id"])
				code = int(id_to_code.get(cid, 254))
				if code == 254:
					unknown_ids[str(cid)] = true
				var p: Vector3 = rec["position"]
				hitpos[i * 3] = p.x; hitpos[i * 3 + 1] = p.y; hitpos[i * 3 + 2] = p.z
			else:
				hitpos[i * 3] = NAN; hitpos[i * 3 + 1] = NAN; hitpos[i * 3 + 2] = NAN
			target[i] = code
	var f := FileAccess.open(out.path_join("film_hit_target.bin"), FileAccess.WRITE)
	if f == null:
		_fail("target_plane_open_failed")
		return
	f.store_buffer(target); f.close()
	f = FileAccess.open(out.path_join("film_hit_position_f32x3.bin"), FileAccess.WRITE)
	if f == null:
		_fail("position_plane_open_failed")
		return
	f.store_buffer(hitpos.to_byte_array()); f.close()
	meta["unknown_collider_ids"] = unknown_ids.keys()

	# Authenticate the diagnostic planes. The generation must not have moved during export and readback.
	var generation := int(meta["formal"]["generation"])
	if int(film.get("CathedralSnapshotGeneration")) != generation:
		_fail("aux_generation_changed")
		return
	var aux := {}
	for plane in [["film.png", "png", [h, w], "png-scanline"],
			["film_hit_target.bin", "uint8", [h, w], "row-major:y*width+x"],
			["film_hit_position_f32x3.bin", "float32le", [h, w, 3], "row-major:(y*width+x)*3+component"]]:
		var path := out.path_join(plane[0])
		aux[plane[0]] = {
			"dtype": plane[1], "shape": plane[2], "index_order": plane[3],
			"byte_count": FileAccess.get_file_as_bytes(path).size(),
			"sha256": FileAccess.get_sha256(path),
			"acquisition_generation": generation,
		}
	meta["aux_planes"] = aux
	if not _write_json(out.path_join("meta.json"), meta):
		return
	if r1 != "" or (recorder and r2 != "ok") or r3 != "":
		_fail("bundle_failed portable=%s disposition=%s formal_evidence=%s" % [r1, r2, r3])
		return
	print("REACH_CAPTURE PASS label=%s state=%s pixels=%d elapsed_ms=%d physics_frames=%d policy_sha=%s steps=%s" % [
		label, state, total, elapsed_us / 1000, physics_frames, meta["formal"]["formal_policy_sha256"],
		str(effective["rbr"]["StepsPerRay"])])
	quit(0)

func _field_settings_static(field: Node) -> Dictionary:
	var d := {}
	for p in ["Enabled", "TransportModel", "CurveType", "ROuter", "RInner", "Amp", "CanonicalGamma"]:
		var v = field.get(p)
		d[p] = v if typeof(v) in [TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING] else str(v)
	return d
