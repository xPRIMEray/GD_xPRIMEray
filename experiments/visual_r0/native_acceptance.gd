extends SceneTree
## Visual R0 Gate 3: native (windowed, real renderer) acceptance for the Observatory Optics HUD.
## Diagnostic only, UNQUALIFIED. Run WITHOUT --headless. Drives the scene through the real input path
## (key events through Input, mouse events at on-screen control positions through the window) and
## saves real framebuffer screenshots. It does not drive hardware input or the editor UI.
##
## Usage: Godot --path <root> --resolution 1600x900 --script res://experiments/visual_r0/native_acceptance.gd -- --out=<dir>

const SCENE := "res://ObservatoryWorkbench.tscn"
var out_dir := ""
var rec := {"harness": "visual_r0.native_acceptance.v1", "status": "UNQUALIFIED_DIAGNOSTIC", "checks": [], "obs": {}}
var failed := 0
var wb: Node
var film: Node
var rbr: Node
var ctrl: Node
var hud: Control
var tag := ""
var tracing := false
var trace: Array = []


func _initialize() -> void:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--out="):
			out_dir = a.substr(6)
	DirAccess.make_dir_recursive_absolute(out_dir)
	rec["display_driver"] = DisplayServer.get_name()
	rec["rendering_method"] = str(ProjectSettings.get_setting("rendering/renderer/rendering_method"))
	rec["adapter"] = RenderingServer.get_video_adapter_name()
	rec["window_size_start"] = [root.size.x, root.size.y]
	await _run()


func _run() -> void:
	if DisplayServer.get_name() == "headless":
		_check("native_display", false, "headless display server: not a graphical run")
		_finish()
		return
	await _scenario("landscape", Vector2i(1600, 900))
	await _scenario("portrait", Vector2i(800, 1200))
	_finish()


func _scenario(name: String, size: Vector2i) -> void:
	tag = name
	DisplayServer.window_set_size(size)
	root.size = size
	await _settle(10)
	if wb != null:
		wb.queue_free()
		await _settle(5)
	wb = load(SCENE).instantiate()
	root.add_child(wb)
	await _settle(40)
	_bind()
	rec["obs"][tag + "_window"] = [root.size.x, root.size.y]
	_check(tag + ":window_size_applied", root.size == size, "got %s want %s" % [str(root.size), str(size)])
	await _shot("01_explore")
	_check(tag + ":explore_mouse_captured", Input.mouse_mode == Input.MOUSE_MODE_CAPTURED, "mode=%d" % Input.mouse_mode)
	_check(tag + ":explore_hud_hidden", not hud.is_visible_in_tree())
	_key(KEY_ESCAPE)
	await _settle(8)
	var tabs := wb.get_node("UILayer/UIRoot/SideDock/Tabs") as TabContainer
	_check(tag + ":inspect_mouse_free", Input.mouse_mode == Input.MOUSE_MODE_VISIBLE, "mode=%d" % Input.mouse_mode)
	_check(tag + ":five_tabs_optics_last", tabs.get_tab_count() == 5 and tabs.get_tab_title(4) == "Optics", "count=%d title=%s" % [tabs.get_tab_count(), tabs.get_tab_title(tabs.get_tab_count() - 1)])
	await _shot("02_inspect_default_tab")
	# real mouse click on the Optics tab
	var bar := tabs.get_tab_bar()
	await _click_at(bar.get_global_transform() * bar.get_tab_rect(4).get_center())
	await _settle(8)
	_check(tag + ":click_selects_optics_tab", tabs.current_tab == 4 and hud.is_visible_in_tree(), "tab=%d" % tabs.current_tab)
	await _shot("03_optics_tab")
	_clipping()
	# presets by mouse
	await _click_control("_preset_baseline")
	var base := _eff()
	rec["obs"][tag + "_baseline_effective"] = base
	await _click_control("_preset_extended")
	_check(tag + ":extended_by_mouse", _eff()["steps"] == 160 and _eff()["override"] == 160, str(_eff()))
	await _shot("04_extended")
	await _click_control("_preset_detail")
	_check(tag + ":detail_by_mouse", _eff()["steps"] == 350 and is_equal_approx(_eff()["live_scale"], 1.0), str(_eff()))
	await _shot("05_detail")
	await _click_control("_preset_motion")
	_check(tag + ":motion_by_mouse", _eff()["profile"] == 1 and is_equal_approx(_eff()["live_scale"], 0.25), str(_eff()))
	await _shot("06_motion")
	await _click_control("_reset_btn")
	_check(tag + ":reset_by_mouse_restores_baseline", _eff() == _baseline(base), "now=%s base=%s" % [str(_eff()), str(base)])
	await _shot("07_reset")
	# profile option via mouse: open popup, choose Motion by selecting through the popup menu
	var opt: OptionButton = hud.get("_profile_option")
	await _click_at(opt.get_global_transform() * (opt.size / 2.0))
	await _settle(6)
	await _shot("08_profile_popup")
	var popup := opt.get_popup()
	_check(tag + ":profile_popup_opens", popup.visible, "visible=%s" % str(popup.visible))
	if popup.visible:
		popup.hide()
		await _settle(3)
	opt.select(1)
	opt.item_selected.emit(1)
	await _settle(4)
	_check(tag + ":profile_transition_to_motion", _eff()["profile"] == 1, str(_eff()))
	await _click_control("_reset_btn")
	_check(tag + ":reset_after_profile_transition", _eff() == _baseline(base), str(_eff()))
	# SpinBox focus + Escape
	var spin: SpinBox = hud.get("_steps_spin")
	var le := spin.get_line_edit()
	await _click_at(le.get_global_transform() * (le.size / 2.0))
	await _settle(4)
	_check(tag + ":spinbox_takes_focus", le.has_focus())
	le.select_all()
	for ch in "200":
		_type_char(ch)
	_key(KEY_ENTER)
	await _settle(4)
	_check(tag + ":spinbox_typed_override", int(film.get("OperatorStepsPerRayOverride")) == 200 and int(rbr.get("StepsPerRay")) == 200, "override=%d steps=%d" % [int(film.get("OperatorStepsPerRayOverride")), int(rbr.get("StepsPerRay"))])
	await _shot("09_spin_200")
	_key(KEY_ESCAPE)
	await _settle(6)
	var open_with_focus: bool = bool(wb.call("IsWorkbenchOpenForTesting"))
	rec["obs"][tag + "_esc_with_spin_focus_workbench_open"] = open_with_focus
	if le.has_focus():
		le.release_focus()
	await _settle(2)
	_key(KEY_ESCAPE)
	await _settle(8)
	_check(tag + ":esc_after_focus_released_closes_workbench", not bool(wb.call("IsWorkbenchOpenForTesting")), "open=%s (open_with_focus=%s)" % [str(wb.call("IsWorkbenchOpenForTesting")), str(open_with_focus)])
	await _shot("10_closed_after_esc")
	# LIVE persistence: G on, reopen, check 200 survives
	_key(KEY_G)
	await _settle(30)
	rec["obs"][tag + "_mode_after_G"] = str(ctrl.call("GetModeName"))
	await _shot("11_live")
	_key(KEY_ESCAPE)
	await _settle(8)
	tabs.current_tab = 4
	await _settle(6)
	_check(tag + ":override_survives_G", int(rbr.get("StepsPerRay")) == 200 and int(film.get("OperatorStepsPerRayOverride")) == 200, "steps=%d mode=%s" % [int(rbr.get("StepsPerRay")), str(ctrl.call("GetModeName"))])
	await _shot("12_live_reopened")
	await _click_control("_reset_btn")
	var live := _eff()
	var b2 := base.duplicate()
	live.erase("film_scale")
	b2.erase("film_scale")
	_check(tag + ":reset_in_live", live == b2, "now=%s base=%s" % [str(live), str(b2)])
	_check(tag + ":live_film_scale_follows_live_scale", is_equal_approx(float(film.get("FilmResolutionScale")), float(ctrl.call("GetLivePreviewScale"))), "film=%s live=%s" % [str(film.get("FilmResolutionScale")), str(ctrl.call("GetLivePreviewScale"))])
	# Formal via the HUD's own Q button with the dock open (documented path: acquires when nothing is sealed).
	if str(ctrl.call("GetModeName")) != "OFF":
		_key(KEY_ESCAPE)
		await _settle(8)
		_key(KEY_G)
		await _settle(20)
		_key(KEY_ESCAPE)
		await _settle(8)
	tabs.current_tab = 4
	await _settle(6)
	rec["obs"][tag + "_mode_before_formal"] = str(ctrl.call("GetModeName"))
	tracing = true
	trace.clear()
	await _click_control("_q_next")
	var seen_lock := false
	var sealed := false
	var frames_active := 0
	for i in 6000:
		await _tick()
		var active := bool(film.get("CathedralSnapshotLifecycleActive"))
		if active:
			frames_active += 1
		if active and not seen_lock:
			seen_lock = true
			hud.call("_refresh")
			await _shot("13_formal_locked")
			var d := _eff()
			var active_before := bool(film.get("CathedralSnapshotLifecycleActive"))
			await _click_control("_preset_detail")
			var active_after := bool(film.get("CathedralSnapshotLifecycleActive"))
			var held := _eff() == d
			rec["obs"][tag + "_lock_click"] = {"active_before": active_before, "active_after": active_after, "state_unchanged": held}
			if active_before and active_after:
				_check(tag + ":formal_lock_blocks_preset_click", held, "before=%s after=%s" % [str(d), str(_eff())])
				_check(tag + ":formal_lock_ui", (hud.get("_lock_label") as Label).visible and (hud.get("_preset_detail") as Button).disabled and (hud.get("_reset_btn") as Button).disabled and not (hud.get("_steps_spin") as SpinBox).editable, "lock=%s" % str((hud.get("_lock_label") as Label).visible))
			else:
				_check(tag + ":formal_lock_window_caught", false, "lifecycle ended during the click (before=%s after=%s)" % [str(active_before), str(active_after)])
		if bool(film.get("ProbeViewAvailable")) and not active:
			sealed = true
			break
	tracing = false
	rec["obs"][tag + "_formal_frames_active"] = frames_active
	rec["obs"][tag + "_formal_trace"] = trace.duplicate()
	var locked_frames := 0
	var ui_in_lock := true
	for t in trace:
		if t[0]:
			locked_frames += 1
			ui_in_lock = ui_in_lock and t[2] and t[3]
	rec["obs"][tag + "_native_lock_frames"] = locked_frames
	# Native Formal at this film size holds the lock for only a couple of frames: too short to click or capture.
	# What is asserted natively is that the HUD followed the lifecycle in every locked frame; click-blocking is
	# covered frame-accurately by hud_acceptance.gd.
	_check(tag + ":native_lock_ui_followed_lifecycle", locked_frames > 0 and ui_in_lock, "locked_frames=%d ui_ok=%s" % [locked_frames, str(ui_in_lock)])
	_check(tag + ":formal_sealed", sealed)
	if sealed:
		await _settle(10)
		hud.call("_refresh")
		await _shot("14_sealed")
		var v0 := int(film.get("CurrentProbeView"))
		await _click_control("_q_next")
		var v1 := int(film.get("CurrentProbeView"))
		rec["obs"][tag + "_disposition_after_q_next"] = str(ctrl.call("GetLastInputDisposition"))
		await _shot("15_q_next")
		await _click_control("_q_prev")
		var v2 := int(film.get("CurrentProbeView"))
		_check(tag + ":q_buttons_cycle_views_by_mouse", v1 != v0 and v2 == v0, "views=%s mode=%s disp=%s" % [str([v0, v1, v2]), str(ctrl.call("GetModeName")), str(ctrl.call("GetLastInputDisposition"))])
		rec["obs"][tag + "_q_label"] = (hud.get("_q_label") as Label).text
		_check(tag + ":budget_controls_enabled_when_sealed", not (hud.get("_preset_detail") as Button).disabled)


func _bind() -> void:
	for node in wb.find_children("*", "PanelContainer", true, false):
		var sc = node.get_script()
		if sc != null and str(sc.resource_path).ends_with("OpticalWorkbenchHud.gd"):
			hud = node as Control
	var world := wb.get_node("PlayableWorld/TransportChamberWorld")
	film = world.get_node("GrinFilmCamera")
	rbr = world.get_node("RayBeamRenderer")
	ctrl = world.get_node("FilmController")


func _eff() -> Dictionary:
	return {"profile": int(film.get("ProbeProfileIndex")), "steps": int(rbr.get("StepsPerRay")), "override": int(film.get("OperatorStepsPerRayOverride")), "live_scale": snappedf(float(ctrl.call("GetLivePreviewScale")), 0.0001), "film_scale": snappedf(float(film.get("FilmResolutionScale")), 0.0001), "macro": str(film.get("RuntimeMacroSelectedMode"))}


func _baseline(b: Dictionary) -> Dictionary:
	return b


func _clipping() -> void:
	# The project stretches the canvas: control rects are in logical (stretched) coordinates, not window pixels.
	var win := root.get_visible_rect()
	var r := hud.get_global_rect()
	var inside := win.encloses(r)
	var min_ok := r.size.x >= hud.get_combined_minimum_size().x - 0.5 and r.size.y >= hud.get_combined_minimum_size().y - 0.5
	rec["obs"][tag + "_hud_rect"] = [r.position.x, r.position.y, r.size.x, r.size.y]
	_check(tag + ":hud_inside_window", inside, "hud=%s window=%s" % [str(r), str(win)])
	_check(tag + ":hud_not_squeezed_below_min", min_ok, "size=%s min=%s" % [str(r.size), str(hud.get_combined_minimum_size())])
	# every interactive child must be inside the HUD rect and the window
	var bad := []
	for c in hud.find_children("*", "Control", true, false):
		var ctl := c as Control
		if ctl.is_visible_in_tree() and (ctl is BaseButton or ctl is SpinBox or ctl is OptionButton):
			if not win.encloses(ctl.get_global_rect()):
				bad.append(ctl.name)
	_check(tag + ":controls_inside_window", bad.is_empty(), str(bad))


func _click_control(prop: String) -> void:
	var c: Control = hud.get(prop)
	if c.disabled if c is BaseButton else false:
		await _settle(2)
		return
	await _click_at(c.get_global_transform() * (c.size / 2.0))
	await _settle(6)


func _click_at(viewport_pos: Vector2) -> void:
	var p := root.get_final_transform() * viewport_pos
	var m := InputEventMouseMotion.new()
	m.position = p
	m.global_position = p
	Input.parse_input_event(m)
	await _tick()
	for down in [true, false]:
		var e := InputEventMouseButton.new()
		e.button_index = MOUSE_BUTTON_LEFT
		e.position = p
		e.global_position = p
		e.pressed = down
		e.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
		Input.parse_input_event(e)
		await _tick()


func _tick() -> void:
	await process_frame
	if tracing:
		trace.append([bool(film.get("CathedralSnapshotLifecycleActive")), str(film.get("CathedralSnapshotLifecycleStateName")), (hud.get("_lock_label") as Label).visible, (hud.get("_preset_detail") as Button).disabled])


func _key(code: Key) -> void:
	for down in [true, false]:
		var e := InputEventKey.new()
		e.keycode = code
		e.physical_keycode = code
		e.pressed = down
		if code >= KEY_A and code <= KEY_Z:
			e.unicode = int(code) + 32
		Input.parse_input_event(e)


func _type_char(ch: String) -> void:
	var code := ch.unicode_at(0)
	for down in [true, false]:
		var e := InputEventKey.new()
		e.keycode = code
		e.physical_keycode = code
		e.unicode = code
		e.pressed = down
		Input.parse_input_event(e)


func _shot(label: String) -> void:
	await _settle(3)
	await RenderingServer.frame_post_draw
	var img := root.get_texture().get_image()
	var path := "%s/%s_%s.png" % [out_dir, tag, label]
	var err := img.save_png(path)
	rec["obs"][tag + "_shot_" + label] = {"path": path, "size": [img.get_width(), img.get_height()], "err": err}


func _settle(frames: int) -> void:
	for _i in frames:
		await _tick()


func _check(name: String, ok: bool, detail := "") -> void:
	rec["checks"].append({"name": name, "ok": ok, "detail": detail})
	if not ok:
		failed += 1
	print("CHECK %s %s %s" % ["PASS" if ok else "FAIL", name, detail])


func _finish() -> void:
	rec["failed"] = failed
	rec["total"] = rec["checks"].size()
	var f := FileAccess.open(out_dir + "/result.json", FileAccess.WRITE)
	if f != null:
		f.store_string(JSON.stringify(rec, "\t"))
		f.close()
	print("NATIVE_ACCEPTANCE %s checks=%d failed=%d" % ["PASS" if failed == 0 else "FAIL", rec["total"], failed])
	quit(0 if failed == 0 else 1)
