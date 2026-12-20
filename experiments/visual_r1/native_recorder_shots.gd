extends SceneTree
## Visual R1: native (windowed) screenshots of the Formal recorder controls plus rect-overlap measurements for the
## Workbench HUD surfaces. Diagnostic only, UNQUALIFIED. Run WITHOUT --headless.
## Usage: Godot --path <root> --resolution 1600x900 --script res://experiments/visual_r1/native_recorder_shots.gd -- --out=<dir>

var out_dir := ""
var rec := {"harness": "visual_r1.native_recorder_shots.v1", "status": "UNQUALIFIED_DIAGNOSTIC", "checks": [], "obs": {}}
var failed := 0
var tag := ""
var wb: Node


func _initialize() -> void:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--out="):
			out_dir = a.substr(6)
	DirAccess.make_dir_recursive_absolute(out_dir)
	rec["display_driver"] = DisplayServer.get_name()
	rec["adapter"] = RenderingServer.get_video_adapter_name()
	await _run()


func _run() -> void:
	if DisplayServer.get_name() == "headless":
		_check("native_display", false, "headless display server")
		_finish()
		return
	await _workbench("landscape", Vector2i(1600, 900))
	await _workbench("portrait", Vector2i(800, 1200))
	await _gallery("gallery", Vector2i(1600, 900))
	_finish()


func _workbench(name: String, size: Vector2i) -> void:
	tag = name
	DisplayServer.window_set_size(size)
	root.size = size
	await _settle(10)
	wb = (load("res://ObservatoryWorkbench.tscn") as PackedScene).instantiate()
	root.add_child(wb)
	await _settle(40)
	var film := wb.get_node("PlayableWorld/TransportChamberWorld/GrinFilmCamera")
	var ctrl := wb.get_node("PlayableWorld/TransportChamberWorld/FilmController")
	var tabs := wb.get_node("UILayer/UIRoot/SideDock/Tabs") as TabContainer
	var hud := tabs.get_node("Optics") as Control
	await _shot("01_explore")
	_key(KEY_ESCAPE)
	await _settle(8)
	tabs.current_tab = 4
	await _settle(8)
	var btn := hud.get_node("Margin/Vbox/RecorderRow/RecorderBtn") as Button
	var led := hud.get_node("Margin/Vbox/RecorderRow/LedgerLabel") as Label
	_row_geometry("idle", hud, btn, led)
	await _shot("02_inspect_optics_idle")
	var before := bool(film.get("RecordFormalTransportLedger"))
	_key(KEY_L)
	await _settle(6)
	_check(tag + ":L_toggles_configured", bool(film.get("RecordFormalTransportLedger")) != before)
	await _shot("03_after_L_%s" % ("on" if not before else "off"))
	# Mouse path: click the real button back.
	await _click(btn.get_global_rect().get_center())
	await _settle(6)
	_check(tag + ":button_click_toggles_back", bool(film.get("RecordFormalTransportLedger")) == before)
	_key(KEY_L)
	await _settle(6)
	var recorded := bool(film.get("RecordFormalTransportLedger"))
	_check(tag + ":start_formal", bool(ctrl.call("EnterFormalSnapshotFromInput")))
	hud.call("_refresh")
	_row_geometry("acquiring", hud, btn, led)
	_check(tag + ":lifecycle_active_after_start", bool(film.get("CathedralSnapshotLifecycleActive")))
	_check(tag + ":button_disabled_while_acquiring", btn.disabled)
	var locked_before := bool(film.get("RecordFormalTransportLedger"))
	_key(KEY_L)
	await _tick()
	_check(tag + ":L_refused_while_acquiring", bool(film.get("RecordFormalTransportLedger")) == locked_before)
	await _shot("04_acquiring_locked")
	await _diagnostic_text_proof(wb)
	var n := 0
	while not bool(film.get("ProbeViewAvailable")) and n < 3000:
		await _tick()
		n += 1
	await _settle(8)
	_row_geometry("sealed", hud, btn, led)
	_check(tag + ":sealed_matches_recorder_at_start", bool(film.get("SealedFormalTransportLedgerAvailable")) == recorded)
	await _shot("05_sealed_%s" % ("recorded" if recorded else "not_recorded"))
	_key(KEY_L)
	await _settle(6)
	await _shot("06_configured_flipped_sealed_unchanged")
	# Overlap census over every visible Control under UILayer in the closed and open states.
	_overlap_census("inspect_optics")
	for i in tabs.get_tab_count():
		tabs.current_tab = i
		await _settle(6)
		_overlap_census("inspect_tab%d_%s" % [i, tabs.get_tab_title(i)])
		await _shot("07_tab%d_%s" % [i, tabs.get_tab_title(i)])
	_key(KEY_ESCAPE)
	await _settle(8)
	_key(KEY_H)
	await _settle(8)
	_overlap_census("closed_instrument")
	await _shot("08_closed_instrument_level")
	wb.queue_free()
	await _settle(6)


func _gallery(name: String, size: Vector2i) -> void:
	tag = name
	DisplayServer.window_set_size(size)
	root.size = size
	await _settle(10)
	var g := (load("res://Experiences/SuspendedPortalGallery.tscn") as PackedScene).instantiate()
	root.add_child(g)
	await _settle(40)
	var film: Node = g.get("_film_camera")
	_key(KEY_H)
	await _settle(8)
	await _shot("01_full_hud_default")
	var before := bool(film.get("RecordFormalTransportLedger"))
	_key(KEY_L, true)
	await _settle(8)
	_check("gallery:shift_L_toggles", bool(film.get("RecordFormalTransportLedger")) != before)
	await _shot("02_after_shift_L")
	var labels := bool(g.get("_labels_visible"))
	_key(KEY_L)
	await _settle(4)
	_check("gallery:plain_L_still_labels", bool(g.get("_labels_visible")) != labels)
	var d: Dictionary = g.call("get_presentation_diagnostics")
	var truth: Rect2 = d["truth_rect"]
	var label_rect: Rect2 = d["truth_label_rect"]
	var min_h: float = (d["truth_label_minimum"] as Vector2).y
	rec["obs"]["gallery_truth_rect"] = [truth.position.x, truth.position.y, truth.size.x, truth.size.y]
	rec["obs"]["gallery_truth_label_min_h"] = min_h
	_check("gallery:truth_text_fits_panel", truth.grow(1.0).encloses(label_rect) and min_h <= truth.size.y + 1.0, "panel=%s label=%s min_h=%s" % [str(truth), str(label_rect), str(min_h)])
	await _shot("03_after_plain_L")
	g.queue_free()
	await _settle(6)


## Proof that the render-health text (DebugOverlayBus, drawn at screen (16,24)) is no longer presented behind the
## Workbench UI. Same live acquisition, same frame region: two suppressed frames give the noise floor; releasing viewport
## ownership for a few frames gives the unsuppressed reference. The text must add pixels well above the noise.
func _diagnostic_text_proof(workbench: Node) -> void:
	var chamber := workbench.get_node("PlayableWorld/TransportChamberWorld")
	var overlay := chamber.get_node("CanvasLayer/HUDRoot/FilmModule/FilmPlate/FilmOverlay2D")
	_check(tag + ":overlay_suppressed_in_workbench", overlay.get("SuppressDebugOverlayBusPresentation") == true)
	var region := Rect2i(0, 0, 640, 150)
	var s1 := await _grab(region)
	await _settle(2)
	var s2 := await _grab(region)
	var noise := _diff_pixels(s1, s2)
	chamber.call("SetOperatorUiOwnsViewport", false)
	_check(tag + ":overlay_unsuppressed_after_release", overlay.get("SuppressDebugOverlayBusPresentation") == false)
	await _settle(3)
	var ref := await _grab(region)
	ref.save_png("%s/%s_04b_reference_text_visible_region.png" % [out_dir, tag])
	var signal_px := _diff_pixels(s2, ref)
	s2.save_png("%s/%s_04c_suppressed_region.png" % [out_dir, tag])
	await _shot("04d_reference_unsuppressed_full")
	chamber.call("SetOperatorUiOwnsViewport", true)
	await _settle(3)
	_check(tag + ":overlay_resuppressed", overlay.get("SuppressDebugOverlayBusPresentation") == true)
	rec["obs"][tag + "_diag_text_proof"] = {"region": [region.position.x, region.position.y, region.size.x, region.size.y], "noise_px": noise, "unsuppressed_minus_suppressed_px": signal_px}
	_check(tag + ":render_health_text_absent_when_suppressed", signal_px > noise + 150, "noise=%d signal=%d" % [noise, signal_px])


func _grab(region: Rect2i) -> Image:
	await RenderingServer.frame_post_draw
	return root.get_texture().get_image().get_region(region)


func _diff_pixels(a: Image, b: Image) -> int:
	var n := 0
	for y in a.get_height():
		for x in a.get_width():
			var ca := a.get_pixel(x, y)
			var cb := b.get_pixel(x, y)
			if absf(ca.r - cb.r) + absf(ca.g - cb.g) + absf(ca.b - cb.b) > 0.06:
				n += 1
	return n


func _row_geometry(state: String, hud: Control, btn: Button, led: Label) -> void:
	var hr := hud.get_global_rect()
	var br := btn.get_global_rect()
	var lr := led.get_global_rect()
	rec["obs"][tag + "_row_" + state] = {"hud": str(hr), "button": str(br), "ledger": str(lr), "button_text": btn.text, "ledger_text": led.text, "ledger_min_h": led.get_combined_minimum_size().y}
	_check(tag + ":row_inside_hud_" + state, hr.grow(1.0).encloses(br) and hr.grow(1.0).encloses(lr), "hud=%s btn=%s led=%s" % [str(hr), str(br), str(lr)])
	_check(tag + ":button_ledger_disjoint_" + state, not br.intersects(lr))
	_check(tag + ":ledger_text_not_clipped_" + state, led.get_combined_minimum_size().y <= lr.size.y + 1.0, "min_h=%s h=%s" % [str(led.get_combined_minimum_size().y), str(lr.size.y)])


# Every pair of visible leaf Labels/Buttons under the UI layer whose global rects overlap is recorded.
func _overlap_census(label: String) -> void:
	var items: Array = []
	_collect(wb.get_node("UILayer"), items)
	var hits: Array = []
	for i in items.size():
		for j in range(i + 1, items.size()):
			var a: Control = items[i]
			var b: Control = items[j]
			if a.is_ancestor_of(b) or b.is_ancestor_of(a):
				continue
			var ra := _visible_rect(a)
			var rb := _visible_rect(b)
			if ra.size.x < 2.0 or ra.size.y < 2.0 or rb.size.x < 2.0 or rb.size.y < 2.0:
				continue
			if ra.intersects(rb):
				var ov := ra.intersection(rb)
				if ov.size.x > 2.0 and ov.size.y > 2.0:
					hits.append("%s <> %s overlap=%s" % [str(wb.get_path_to(a)), str(wb.get_path_to(b)), str(ov)])
	rec["obs"][tag + "_overlaps_" + label] = hits
	rec["obs"][tag + "_overlap_count_" + label] = hits.size()


# Global rect clipped by every ancestor ScrollContainer / clip_contents control (what is actually painted).
func _visible_rect(c: Control) -> Rect2:
	var r := c.get_global_rect()
	var p := c.get_parent()
	while p != null and p is Node:
		if p is Control and ((p is ScrollContainer) or (p as Control).clip_contents):
			r = r.intersection((p as Control).get_global_rect())
			if r.size.x <= 0.0 or r.size.y <= 0.0:
				return Rect2()
		p = p.get_parent()
	return r


func _collect(n: Node, out: Array) -> void:
	for c in n.get_children():
		if c is Control and (c as Control).is_visible_in_tree() and (c is Label or c is Button or c is RichTextLabel or c is LineEdit):
			out.append(c)
		_collect(c, out)


func _click(viewport_pos: Vector2) -> void:
	var pos := root.get_final_transform() * viewport_pos
	var m := InputEventMouseMotion.new()
	m.position = pos
	m.global_position = pos
	Input.parse_input_event(m)
	await _settle(2)
	for down in [true, false]:
		var e := InputEventMouseButton.new()
		e.button_index = MOUSE_BUTTON_LEFT
		e.position = pos
		e.global_position = pos
		e.pressed = down
		e.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
		Input.parse_input_event(e)
		await _settle(2)


func _key(code: Key, shift := false) -> void:
	for down in [true, false]:
		var e := InputEventKey.new()
		e.keycode = code
		e.physical_keycode = code
		e.unicode = code
		e.shift_pressed = shift
		e.pressed = down
		Input.parse_input_event(e)


func _shot(label: String) -> void:
	await _settle(3)
	await RenderingServer.frame_post_draw
	var img := root.get_texture().get_image()
	var path := "%s/%s_%s.png" % [out_dir, tag, label]
	var err := img.save_png(path)
	rec["obs"][tag + "_shot_" + label] = {"path": path, "size": [img.get_width(), img.get_height()], "err": err}


func _tick() -> void:
	await process_frame


func _settle(frames: int) -> void:
	for _i in frames:
		await _tick()


func _check(name: String, ok: bool, detail := "") -> void:
	rec["checks"].append({"name": name, "ok": ok, "detail": detail})
	if not ok:
		failed += 1


func _finish() -> void:
	rec["failed"] = failed
	var f := FileAccess.open(out_dir.path_join("native_recorder_shots.json"), FileAccess.WRITE)
	f.store_string(JSON.stringify(rec, "  "))
	f.close()
	print("VISUAL_R1_NATIVE checks=%d failed=%d" % [rec["checks"].size(), failed])
	quit(0 if failed == 0 else 1)
