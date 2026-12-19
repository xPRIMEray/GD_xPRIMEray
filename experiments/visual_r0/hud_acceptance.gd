extends SceneTree
## Visual R0 Phase A: Observatory HUD acceptance harness. Diagnostic only, UNQUALIFIED.
## Loads res://ObservatoryWorkbench.tscn, drives the shared OpticalWorkbenchHud through the real
## key/signal paths and writes one JSON record. Nothing here is scientific evidence.
##
## Usage: Godot --headless --path <root> --script res://experiments/visual_r0/hud_acceptance.gd -- --out=<abs json path>
## Prints exactly one "HUD_ACCEPTANCE PASS|FAIL checks=N failed=M" line.

const SCENE := "res://ObservatoryWorkbench.tscn"
const SIZES := [Vector2i(1280, 720), Vector2i(1600, 900), Vector2i(1152, 648), Vector2i(1920, 1080), Vector2i(860, 760), Vector2i(720, 1280)]

var out_path := ""
var rec := {"harness": "visual_r0.hud_acceptance.v1", "status": "UNQUALIFIED_DIAGNOSTIC", "checks": [], "obs": {}}
var failed := 0
var stages: Array = []
const REQUIRED_STAGES := ["structure", "signals", "visibility", "layout", "presets", "input", "persistence", "metrics", "formal_q"]
var wb: Node
var world: Node
var film: Node
var rbr: Node
var dial: Node
var ctrl: Node
var hud: Control
var card: Control


func _initialize() -> void:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--out="):
			out_path = a.substr(6)
	rec["display_server"] = DisplayServer.get_name()
	root.size = SIZES[0]
	for _i in 3:
		await process_frame
	wb = load(SCENE).instantiate()
	root.add_child(wb)
	await _settle(12)
	_bind()
	if hud == null:
		_check("hud_present", false, "OpticalWorkbenchHud not found")
		_finish()
		return
	_structure()
	stages.append("structure")
	_signals()
	stages.append("signals")
	await _modes_and_visibility()
	stages.append("visibility")
	await _layout()
	stages.append("layout")
	await _presets_and_reset()
	stages.append("presets")
	await _input_ownership()
	stages.append("input")
	await _persistence_through_live()
	stages.append("persistence")
	await _metrics()
	stages.append("metrics")
	await _formal_and_q()
	stages.append("formal_q")
	_finish()


func _bind() -> void:
	for node in wb.find_children("*", "PanelContainer", true, false):
		var sc = node.get_script()
		if sc != null and str(sc.resource_path).ends_with("OpticalWorkbenchHud.gd"):
			hud = node as Control
	world = wb.get_node_or_null("PlayableWorld/TransportChamberWorld")
	if world != null:
		film = world.get_node_or_null("GrinFilmCamera")
		rbr = world.get_node_or_null("RayBeamRenderer")
		dial = world.get_node_or_null("FieldDialController")
		ctrl = world.get_node_or_null("FilmController")
		card = world.find_child("InstrumentStatusCard", true, false) as Control


func _structure() -> void:
	rec["obs"]["hud_path"] = str(wb.get_path_to(hud))
	rec["obs"]["hud_parent_class"] = hud.get_parent().get_class()
	var n := 0
	for node in wb.find_children("*", "PanelContainer", true, false):
		var s = node.get_script()
		if s != null and str(s.resource_path).ends_with("OpticalWorkbenchHud.gd"):
			n += 1
	_check("single_hud_instance", n == 1, "instances=%d" % n)
	var pairs := {"film_camera_path": film, "ray_beam_renderer_path": rbr, "field_dial_path": dial, "film_controller_path": ctrl}
	for k in pairs:
		var target := hud.get_node_or_null(hud.get(k))
		_check("nodepath_" + k, target != null and target == pairs[k], "resolved=%s" % (str(target.get_path()) if target != null else "null"))
	for k in ["_film", "_rbr", "_dial", "_controller"]:
		_check("hud_bound" + k, hud.get(k) != null)
	var opt: OptionButton = hud.get("_profile_option")
	_check("profile_items_match_catalog", opt.item_count == int(film.get("ProbeProfileCount")), "items=%d" % opt.item_count)
	_check("profile_selected_matches", opt.selected == int(film.get("ProbeProfileIndex")))
	rec["obs"]["authored"] = _state()


func _state() -> Dictionary:
	return {
		"profile_index": int(film.get("ProbeProfileIndex")),
		"profile_name": str(film.get("ProbeProfileDisplayName")),
		"steps_per_ray": int(rbr.get("StepsPerRay")),
		"film_scale": float(film.get("FilmResolutionScale")),
		"live_scale": float(ctrl.call("GetLivePreviewScale")),
		"steps_override": int(film.get("OperatorStepsPerRayOverride")),
		"spin_value": (hud.get("_steps_spin") as SpinBox).value,
		"enable_frame_perf": bool(film.get("EnableFramePerf")),
		"update_every_frame": bool(film.get("UpdateEveryFrame")),
		"mode": str(ctrl.call("GetModeName")),
		"metrics_label": (hud.get("_metrics_label") as Label).text,
		"grin_label": (hud.get("_grin_label") as Label).text,
		"coverage": (hud.get("_coverage_bar") as ProgressBar).value,
	}


func _effective() -> Dictionary:
	return {
		"profile_index": int(film.get("ProbeProfileIndex")),
		"macro_mode": str(film.get("RuntimeMacroSelectedMode")),
		"steps_per_ray": int(rbr.get("StepsPerRay")),
		"step_length": snappedf(float(rbr.get("StepLength")), 0.0001),
		"steps_override": int(film.get("OperatorStepsPerRayOverride")),
		"film_scale": snappedf(float(film.get("FilmResolutionScale")), 0.0001),
		"live_scale": snappedf(float(ctrl.call("GetLivePreviewScale")), 0.0001),
		"rows_cap": int(film.get("MaxRowsPerFrameCap")),
		"rows_per_step": int(film.get("UpdateEveryFrameMaxRowsPerStep")),
		"budget_ms": snappedf(float(film.get("UpdateEveryFrameBudgetMs")), 0.01),
	}


func _signals() -> void:
	var prof := film.get_signal_connection_list("ProbeProfileChanged")
	var to_hud := 0
	var targets := []
	for c in prof:
		var o: Object = c["callable"].get_object()
		targets.append(o.get_class() if o != null else "null")
		if o == hud:
			to_hud += 1
	rec["obs"]["profile_changed_listeners"] = targets
	_check("one_profile_listener_on_hud", to_hud == 1, "hud_listeners=%d" % to_hud)
	var tm: Timer = hud.get("_timer")
	_check("timer_single_timeout_connection", tm.timeout.get_connections().size() == 1, "n=%d" % tm.timeout.get_connections().size())
	var vis := 0
	for c in hud.visibility_changed.get_connections():
		if c["callable"].get_object() == hud:
			vis += 1
	_check("visibility_single_connection", vis == 1, "n=%d" % vis)
	_check("timer_running_when_visible", hud.is_visible_in_tree() == (not tm.is_stopped()), "visible=%s stopped=%s" % [hud.is_visible_in_tree(), tm.is_stopped()])


func _overlap(a: Rect2, b: Rect2) -> float:
	var i := a.intersection(b)
	return i.size.x * i.size.y if i.has_area() else 0.0


func _layout() -> void:
	_check("layout_precondition_inspect_open_optics_selected", bool(wb.call("IsWorkbenchOpenForTesting")) and hud.is_visible_in_tree())
	var rows := []
	for s in SIZES:
		root.size = s
		await _settle(4)
		var hr := hud.get_global_rect()
		var row := {"size": [s.x, s.y], "hud": [hr.position.x, hr.position.y, hr.size.x, hr.size.y], "hud_visible": hud.is_visible_in_tree()}
		var dock: Control = wb.get_node("UILayer/UIRoot/SideDock")
		row["dock_visible"] = dock.visible
		row["overlap_dock_px"] = _overlap(hr, dock.get_global_rect())
		if card != null:
			row["overlap_status_card_px"] = _overlap(hr, card.get_global_rect())
		var plate: Control = world.find_child("FilmPlate", true, false) as Control
		if plate != null:
			row["overlap_film_plate_px"] = _overlap(hr, plate.get_global_rect())
		var hint: Control = wb.get_node("UILayer/UIRoot/LaunchHintPanel")
		row["overlap_hint_px"] = _overlap(hr, hint.get_global_rect())
		var vr := root.get_visible_rect()
		row["visible_rect"] = [vr.position.x, vr.position.y, vr.size.x, vr.size.y]
		row["inside_viewport"] = vr.encloses(hr)
		var hm := hud.get_combined_minimum_size()
		row["hud_min"] = [hm.x, hm.y]
		row["hud_min_fits_dock"] = hm.x <= dock.size.x and hm.y <= dock.size.y - 48.0
		row["inside_dock"] = dock.get_global_rect().encloses(hr)
		rows.append(row)
	rec["obs"]["layout"] = rows
	root.size = SIZES[0]
	await _settle(3)
	var worst_card := 0.0
	var worst_film := 0.0
	var offscreen := 0
	for r in rows:
		worst_card = maxf(worst_card, float(r.get("overlap_status_card_px", 0.0)))
		worst_film = maxf(worst_film, float(r.get("overlap_film_plate_px", 0.0)))
		if not bool(r["inside_viewport"]):
			offscreen += 1
	_check("hud_no_overlap_status_card", worst_card == 0.0, "worst_px=%.0f" % worst_card)
	_check("hud_no_overlap_film_plate", worst_film == 0.0, "worst_px=%.0f" % worst_film)
	_check("hud_inside_viewport_all_sizes", offscreen == 0, "offscreen_sizes=%d" % offscreen)
	var outside_dock := 0
	for r in rows:
		if not bool(r["inside_dock"]):
			outside_dock += 1
	_check("hud_inside_dock_all_sizes", outside_dock == 0, "outside_sizes=%d" % outside_dock)
	var cramped := 0
	for r in rows:
		if not bool(r["hud_min_fits_dock"]):
			cramped += 1
	_check("hud_min_size_fits_dock_all_sizes", cramped == 0, "cramped_sizes=%d" % cramped)


func _key(code: Key, shift := false) -> void:
	var e := InputEventKey.new()
	e.keycode = code
	e.physical_keycode = code
	e.pressed = true
	e.echo = false
	e.shift_pressed = shift
	if code >= KEY_A and code <= KEY_Z:
		e.unicode = int(code) + (0 if shift else 32)
	Input.parse_input_event(e)


func _tabs() -> TabContainer:
	return wb.get_node("UILayer/UIRoot/SideDock/Tabs") as TabContainer


func _modes_and_visibility() -> void:
	var states := {}
	states["explore"] = {"hud_visible": hud.is_visible_in_tree(), "mouse_mode": Input.mouse_mode, "workbench_open": bool(wb.call("IsWorkbenchOpenForTesting"))}
	_key(KEY_ESCAPE)
	await _settle(3)
	states["inspect_other_tab"] = {"hud_visible": hud.is_visible_in_tree(), "workbench_open": bool(wb.call("IsWorkbenchOpenForTesting")), "current_tab": _tabs().current_tab}
	var tm: Timer = hud.get("_timer")
	states["inspect_other_tab"]["timer_stopped"] = tm.is_stopped()
	_tabs().current_tab = hud.get_index()
	await _settle(3)
	states["inspect_optics_tab"] = {"hud_visible": hud.is_visible_in_tree(), "mouse_mode": Input.mouse_mode, "timer_running": not tm.is_stopped(), "tab_title": _tabs().get_tab_title(hud.get_index())}
	rec["obs"]["visibility_by_mode"] = states
	_check("hud_hidden_in_explore", not bool(states["explore"]["hud_visible"]), "explore_visible=%s" % states["explore"]["hud_visible"])
	_check("hud_timer_stopped_when_hidden", bool(states["inspect_other_tab"]["timer_stopped"]) and not bool(states["inspect_other_tab"]["hud_visible"]), "stopped=%s" % states["inspect_other_tab"]["timer_stopped"])
	_check("hud_reachable_in_inspect_optics_tab", bool(states["inspect_optics_tab"]["hud_visible"]) and bool(states["inspect_optics_tab"]["timer_running"]), "visible=%s timer_running=%s" % [states["inspect_optics_tab"]["hud_visible"], states["inspect_optics_tab"]["timer_running"]])
	_check("mouse_free_when_hud_reachable", int(states["inspect_optics_tab"]["mouse_mode"]) == Input.MOUSE_MODE_VISIBLE, "mouse_mode=%d" % int(states["inspect_optics_tab"]["mouse_mode"]))


func _press(btn_name: String) -> void:
	var b: Button = hud.get(btn_name)
	b.pressed.emit()


func _presets_and_reset() -> void:
	var raw_authored_steps := int(rbr.get("StepsPerRay"))
	var raw_authored_profile := int(film.get("ProbeProfileIndex"))
	var log := []
	for item in [["_preset_baseline", "baseline"], ["_preset_extended", "extended"], ["_preset_detail", "detail"], ["_preset_motion", "motion"], ["_preset_baseline", "baseline_again"], ["_preset_detail", "detail_2"]]:
		_press(item[0])
		await _settle(2)
		var st := _state()
		st["preset"] = item[1]
		log.append(st)
	rec["obs"]["preset_sequence"] = log
	var by := {}
	for s in log:
		by[s["preset"]] = s
	_check("preset_baseline_values", by["baseline"]["steps_per_ray"] == 80 and is_equal_approx(by["baseline"]["live_scale"], 0.5) and by["baseline"]["profile_index"] == 0 and by["baseline"]["steps_override"] == 0, "steps=%d live_scale=%.2f override=%d" % [by["baseline"]["steps_per_ray"], by["baseline"]["live_scale"], by["baseline"]["steps_override"]])
	_check("preset_extended_values", by["extended"]["steps_per_ray"] == 160 and is_equal_approx(by["extended"]["live_scale"], 0.5) and by["extended"]["profile_index"] == 0)
	_check("preset_detail_values", by["detail"]["steps_per_ray"] == 350 and is_equal_approx(by["detail"]["live_scale"], 1.0) and by["detail"]["profile_index"] == 0)
	_check("preset_motion_selects_motion_profile", by["motion"]["profile_index"] == 1 and by["motion"]["steps_override"] == 0 and is_equal_approx(by["motion"]["live_scale"], 0.25), "steps=%d live_scale=%.3f override=%d" % [by["motion"]["steps_per_ray"], by["motion"]["live_scale"], by["motion"]["steps_override"]])
	_check("preset_after_motion_overrides_survive_profile_reset", by["baseline_again"]["steps_per_ray"] == 80 and is_equal_approx(by["baseline_again"]["live_scale"], 0.5), "steps=%d live_scale=%.3f" % [by["baseline_again"]["steps_per_ray"], by["baseline_again"]["live_scale"]])

	_check("spin_tracks_steps", int(by["detail_2"]["spin_value"]) == by["detail_2"]["steps_per_ray"], "spin=%s steps=%d" % [by["detail_2"]["spin_value"], by["detail_2"]["steps_per_ray"]])
	# manual step control
	var spin: SpinBox = hud.get("_steps_spin")
	spin.value = 123
	await _settle(2)
	_check("steps_spin_writes_rbr", int(rbr.get("StepsPerRay")) == 123, "steps=%d" % int(rbr.get("StepsPerRay")))
	# profile combo selection
	var opt: OptionButton = hud.get("_profile_option")
	opt.select(0)
	opt.item_selected.emit(0)
	await _settle(2)
	_check("profile_option_selects_cathedral", int(film.get("ProbeProfileIndex")) == 0)
	var items_before := opt.item_count
	for _i in 3:
		_press("_preset_baseline")
	await _settle(2)
	_check("repeat_press_no_duplicate_items", opt.item_count == items_before)
	# reset from a detail override
	_press("_preset_detail")
	await _settle(2)
	_press("_reset_btn")
	await _settle(2)
	var after_reset := _state()
	rec["obs"]["after_reset_from_detail"] = after_reset
	_check("reset_restores_authored_steps", after_reset["steps_per_ray"] == 80, "steps=%d" % after_reset["steps_per_ray"])
	_check("reset_restores_default_live_scale", is_equal_approx(after_reset["live_scale"], 0.5) and after_reset["steps_override"] == 0, "live_scale=%.3f override=%d" % [after_reset["live_scale"], after_reset["steps_override"]])
	_press("_preset_baseline")
	await _settle(2)
	rec["obs"]["authored_baseline"] = _effective()
	_check("baseline_matches_scene_authored_steps_and_profile", int(rec["obs"]["authored_baseline"]["steps_per_ray"]) == raw_authored_steps and int(rec["obs"]["authored_baseline"]["profile_index"]) == raw_authored_profile, "steps %d vs authored %d, profile %d vs %d" % [int(rec["obs"]["authored_baseline"]["steps_per_ray"]), raw_authored_steps, int(rec["obs"]["authored_baseline"]["profile_index"]), raw_authored_profile])
	# Reset must return to the authored baseline from every non-baseline state, judged on the EFFECTIVE policy
	# (profile, live-policy macro mode, steps, row/pass budgets, scale), not on the OptionButton index.
	var authored: Dictionary = rec["obs"]["authored_baseline"]
	for start in [["_preset_motion", "motion"], ["_preset_extended", "extended"], ["_preset_detail", "detail"]]:
		_press(start[0])
		await _settle(2)
		var before := _effective()
		if start[1] == "motion":
			_check("reset_precondition_motion_differs", before["profile_index"] == 1 and before["macro_mode"] != authored["macro_mode"], "profile=%d macro=%s" % [before["profile_index"], before["macro_mode"]])
		else:
			_check("reset_precondition_%s_differs" % start[1], before["steps_per_ray"] != authored["steps_per_ray"], "steps=%d" % before["steps_per_ray"])
		_press("_reset_btn")
		await _settle(2)
		var after := _effective()
		rec["obs"]["after_reset_from_" + start[1]] = after
		_check("reset_from_%s_effective_policy_is_authored" % start[1], after == authored, "after=%s authored=%s" % [str(after), str(authored)])
		_check("reset_from_%s_hud_follows_film" % start[1], (hud.get("_profile_option") as OptionButton).selected == int(film.get("ProbeProfileIndex")) and int(_state()["steps_override"]) == 0)
	# Reset with an operator override typed into the SpinBox on top of Motion
	_press("_preset_motion")
	await _settle(2)
	(hud.get("_steps_spin") as SpinBox).value = 123
	await _settle(1)
	_check("reset_precondition_spin_override_applied", int(film.get("OperatorStepsPerRayOverride")) == 123)
	_press("_reset_btn")
	await _settle(2)
	_check("reset_from_motion_plus_spin_is_authored", _effective() == authored, str(_effective()))
	_press("_preset_baseline")
	await _settle(2)
	# G/Q transitions: does a preset survive the live-policy re-application that G performs?
	_press("_preset_detail")
	await _settle(2)
	film.call("ApplySelectedProbeProfileForLive")
	await _settle(1)
	rec["obs"]["detail_after_live_policy_reapply"] = _state()
	_check("detail_override_survives_live_policy_reapply", int(rec["obs"]["detail_after_live_policy_reapply"]["steps_per_ray"]) == 350, "steps=%d" % int(rec["obs"]["detail_after_live_policy_reapply"]["steps_per_ray"]))
	_press("_preset_baseline")
	await _settle(2)


func _input_ownership() -> void:
	# State on entry: Inspect open, Optics tab selected. Film/player input is disabled by the workbench here.
	var spin: SpinBox = hud.get("_steps_spin")
	var le: LineEdit = spin.get_line_edit()
	await _ensure_mode("OFF")
	le.grab_focus()
	await _settle(2)
	var focus_owner := get_root().gui_get_focus_owner()
	var obs := {"focus_is_spin_lineedit": focus_owner == le}
	_key(KEY_G)
	await _settle(3)
	obs["mode_after_G_in_inspect"] = str(ctrl.call("GetModeName"))
	_check("g_inert_while_hud_open", obs["mode_after_G_in_inspect"] == "OFF", "mode=%s" % obs["mode_after_G_in_inspect"])
	_key(KEY_ESCAPE)
	await _settle(3)
	obs["workbench_open_after_Esc_with_spin_focused"] = bool(wb.call("IsWorkbenchOpenForTesting"))
	le.release_focus()
	await _settle(2)
	if bool(wb.call("IsWorkbenchOpenForTesting")):
		_key(KEY_ESCAPE)
		await _settle(3)
	_check("esc_closes_inspect_after_focus_release", not bool(wb.call("IsWorkbenchOpenForTesting")))
	_key(KEY_G)
	await _settle(4)
	obs["mode_after_G_explore"] = str(ctrl.call("GetModeName"))
	_check("g_reaches_film_controller_after_hud_closed", obs["mode_after_G_explore"] == "LIVE", "mode=%s" % obs["mode_after_G_explore"])
	await _ensure_mode("OFF")
	obs["hud_root_mouse_filter"] = hud.mouse_filter
	rec["obs"]["input_ownership"] = obs


func _persistence_through_live() -> void:
	# Workbench closed, mode OFF. Operator presses a budget preset, then G.
	await _ensure_mode("OFF")
	_press("_preset_detail")
	await _settle(2)
	_key(KEY_G)
	await _settle(6)
	var live := _state()
	live["film_scale_effective"] = float(film.get("FilmResolutionScale"))
	rec["obs"]["detail_after_G_live"] = live
	_check("detail_steps_survive_G_live_entry", live["steps_per_ray"] == 350, "steps=%d" % live["steps_per_ray"])
	_check("detail_scale_survives_G_live_entry", is_equal_approx(live["film_scale_effective"], 1.0), "film_scale=%.3f" % live["film_scale_effective"])
	_press("_reset_btn")
	await _settle(4)
	var after := _state()
	after["film_scale_effective"] = float(film.get("FilmResolutionScale"))
	rec["obs"]["reset_while_live"] = after
	_check("reset_while_live_restores_default", after["steps_per_ray"] == 80 and is_equal_approx(after["film_scale_effective"], 0.5), "steps=%d film_scale=%.3f" % [after["steps_per_ray"], after["film_scale_effective"]])
	_press("_preset_extended")
	await _settle(4)
	_check("extended_applies_to_running_live", int(rbr.get("StepsPerRay")) == 160, "steps=%d" % int(rbr.get("StepsPerRay")))
	await _ensure_mode("OFF")
	_press("_preset_baseline")
	await _settle(2)


func _ensure_mode(target: String) -> void:
	for _i in 3:
		if str(ctrl.call("GetModeName")) == target:
			return
		ctrl.call("ToggleLiveFromInput")
		await _settle(4)


func _median(a: Array) -> float:
	var b := a.duplicate()
	b.sort()
	return 0.0 if b.is_empty() else float(b[b.size() / 2])


func _sample(frames: int) -> Dictionary:
	var ms := []
	var sp := []
	for _i in frames:
		await process_frame
		ms.append(float(film.get("LastFrameRenderMs")))
		sp.append(float(film.get("LastSegsPerPixel")))
	var nz := ms.filter(func(v): return v > 0.0)
	return {"frames": frames, "render_ms_nonzero_samples": nz.size(), "render_ms_median": _median(nz), "segs_px_max": (sp.max() if not sp.is_empty() else 0.0), "segs_px_last": sp[-1] if not sp.is_empty() else 0.0}


func _metrics() -> void:
	await _ensure_mode("OFF")
	_press("_preset_baseline")
	await _settle(2)
	_key(KEY_G)
	await _settle(6)
	_check("live_entered", str(ctrl.call("GetModeName")) == "LIVE", "mode=%s" % str(ctrl.call("GetModeName")))
	var m := {}
	film.set("EnableFramePerf", false)
	await _settle(6)
	m["perf_off"] = await _sample(10)
	hud.call("_refresh")
	m["perf_off_labels"] = (hud.get("_metrics_label") as Label).text
	film.set("EnableFramePerf", true)
	await _settle(6)
	m["perf_on"] = await _sample(10)
	hud.call("_refresh")
	m["perf_on_labels"] = (hud.get("_metrics_label") as Label).text
	film.set("EnableFramePerf", false)
	await _settle(4)
	m["perf_off_again"] = await _sample(10)
	rec["obs"]["metrics"] = m
	_check("frame_ms_available_in_live", m["perf_off"]["render_ms_nonzero_samples"] > 0, "nonzero=%d" % m["perf_off"]["render_ms_nonzero_samples"])
	_check("segs_px_zero_when_frameperf_off", m["perf_off"]["segs_px_max"] == 0.0, "max=%.3f" % m["perf_off"]["segs_px_max"])
	_check("segs_px_positive_when_frameperf_on", m["perf_on"]["segs_px_max"] > 0.0, "max=%.3f" % m["perf_on"]["segs_px_max"])
	_key(KEY_G)
	await _settle(5)
	_check("live_exited", str(ctrl.call("GetModeName")) == "OFF", "mode=%s" % str(ctrl.call("GetModeName")))


func _formal_and_q() -> void:
	var q := {}
	await _ensure_mode("OFF")
	_press("_preset_baseline")
	await _settle(2)
	q["before"] = {"mode": str(ctrl.call("GetModeName")), "sealed": bool(film.get("ProbeViewAvailable"))}
	# Start Formal the way an operator does from the HUD: Inspect open (keyboard film input disabled), Q > button.
	if not bool(wb.call("IsWorkbenchOpenForTesting")):
		_key(KEY_ESCAPE)
		await _settle(6)
	_tabs().current_tab = hud.get_index()
	await _settle(4)
	q["inspect_input_enabled"] = bool(ctrl.call("IsInteractiveInputEnabled"))
	_check("inspect_disables_keyboard_film_input", not bool(q["inspect_input_enabled"]))
	_press("_q_next")
	q["disposition_after_hud_q_in_inspect"] = str(ctrl.call("GetLastInputDisposition"))
	_check("hud_q_button_works_while_inspect_disables_keys", q["disposition_after_hud_q_in_inspect"] != "interactive_input_disabled" and not str(q["disposition_after_hud_q_in_inspect"]).begins_with("formal_from_live"), "disposition=%s" % q["disposition_after_hud_q_in_inspect"])
	_check("hud_q_button_restores_input_gate", not bool(ctrl.call("IsInteractiveInputEnabled")))
	var guard_locked := false
	for i in 1500:
		await process_frame
		if bool(film.get("CathedralSnapshotLifecycleActive")) and not guard_locked:
			guard_locked = true
			var steps_before := int(rbr.get("StepsPerRay"))
			hud.call("_refresh")
			_press("_preset_detail")
			await process_frame
			hud.call("_refresh")
			q["during_formal_after_detail_press"] = {"steps_before": steps_before, "steps_after": int(rbr.get("StepsPerRay")), "scale_after": float(film.get("FilmResolutionScale")), "profile": int(film.get("ProbeProfileIndex")), "buttons_disabled": (hud.get("_preset_detail") as Button).disabled and (hud.get("_reset_btn") as Button).disabled, "lock_label_visible": (hud.get("_lock_label") as Label).visible, "q_label": (hud.get("_q_label") as Label).text, "spin_editable": (hud.get("_steps_spin") as SpinBox).editable, "coverage_bar": (hud.get("_coverage_bar") as ProgressBar).value}
			var reset_before := _state()
			_press("_reset_btn")
			await process_frame
			q["during_formal_after_reset_press"] = {"before": reset_before, "after": _state()}
		if bool(film.get("ProbeViewAvailable")):
			break
	if bool(wb.call("IsWorkbenchOpenForTesting")):
		_key(KEY_ESCAPE)
		await _settle(6)
	q["sealed"] = bool(film.get("ProbeViewAvailable"))
	q["formal_seen_active"] = guard_locked
	if bool(q["sealed"]):
		var names := []
		for _i in 3:
			hud.call("_refresh")
			names.append(str(film.get("CurrentProbeViewDisplayName")))
			ctrl.call("HandleProbeViewInput", false, false)
			await _settle(2)
		q["view_names_cycle"] = names
		q["hud_metrics_label_sealed"] = (hud.get("_metrics_label") as Label).text
		q["hud_coverage_sealed"] = (hud.get("_coverage_bar") as ProgressBar).value
		hud.call("_refresh")
		q["hud_q_label_sealed"] = (hud.get("_q_label") as Label).text
		q["hud_has_q_control"] = hud.get("_q_label") != null and hud.get("_q_next") != null and (hud.get("_q_label") as Label).text.begins_with("Q: ") and str(film.get("CurrentProbeViewDisplayName")) != "" and (hud.get("_q_label") as Label).text.contains(str(film.get("CurrentProbeViewDisplayName")))
	if bool(q["sealed"]):
		var v0 := int(film.get("CurrentProbeView"))
		(hud.get("_q_next") as Button).pressed.emit()
		await _settle(2)
		var v1 := int(film.get("CurrentProbeView"))
		(hud.get("_q_prev") as Button).pressed.emit()
		await _settle(2)
		var v2 := int(film.get("CurrentProbeView"))
		q["hud_q_buttons_views"] = [v0, v1, v2]
		_check("hud_q_next_changes_view", v1 != v0, "views=%s" % str(q["hud_q_buttons_views"]))
		_check("hud_q_prev_returns_view", v2 == v0, "views=%s" % str(q["hud_q_buttons_views"]))
	rec["obs"]["formal_and_q"] = q
	_check("formal_acquisition_sealed", bool(q["sealed"]))
	if q.has("during_formal_after_detail_press"):
		var d: Dictionary = q["during_formal_after_detail_press"]
		_check("budget_controls_locked_during_formal", d["steps_after"] == d["steps_before"], "steps %d -> %d" % [d["steps_before"], d["steps_after"]])
		_check("lock_ui_shown_during_formal", bool(d["buttons_disabled"]) and bool(d["lock_label_visible"]), "disabled=%s label=%s" % [d["buttons_disabled"], d["lock_label_visible"]])
		var r: Dictionary = q["during_formal_after_reset_press"]
		_check("reset_inert_during_formal", r["before"]["steps_per_ray"] == r["after"]["steps_per_ray"] and is_equal_approx(r["before"]["film_scale"], r["after"]["film_scale"]))
	else:
		_check("formal_lifecycle_observed_active", false, "lifecycle never observed active")
	_check("hud_has_q_probe_view_control", bool(q.get("hud_has_q_control", false)), "Q/probe-view readout and cycling control present in HUD")


func _check(name: String, ok: bool, detail := "") -> void:
	rec["checks"].append({"name": name, "ok": ok, "detail": detail})
	if not ok:
		failed += 1
	print("CHECK %s %s %s" % ["PASS" if ok else "FAIL", name, detail])


func _settle(frames: int) -> void:
	for _i in frames:
		await process_frame


func _finish() -> void:
	for st in REQUIRED_STAGES:
		if not stages.has(st):
			_check("stage_completed_" + st, false, "stage did not complete (script error aborted it)")
	rec["stages_completed"] = stages
	rec["failed"] = failed
	rec["total"] = rec["checks"].size()
	if out_path != "":
		DirAccess.make_dir_recursive_absolute(out_path.get_base_dir())
		var f := FileAccess.open(out_path, FileAccess.WRITE)
		f.store_string(JSON.stringify(rec, "  ", true))
		f.close()
	print("HUD_ACCEPTANCE %s checks=%d failed=%d" % ["PASS" if failed == 0 else "FAIL", rec["checks"].size(), failed])
	quit(0 if failed == 0 else 1)
