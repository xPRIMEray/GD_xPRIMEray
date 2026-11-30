extends SceneTree

# HUD-CANON S0: runtime conformance driver (test process only; never mixed with identity runs).
#
# For each operator context it records
#   census     every live node that has a script: script path, the engine input-processing flags,
#              simple-typed script/exported variables (the gate values), and GUI-signal connections;
#   matrix     for each probed input: observable state before/after the event, and whether the event
#              reached the propagation sink (a node placed first under root, so it receives an
#              unhandled event only if no scene node consumed it);
#   modifiers  the same for modifier variants (Shift+P, Ctrl+P, Alt+Q, ...).
# Python (runtime_check.py) compares this record with the generated registry. Nothing here changes
# production code; it drives the real scenes through Input.parse_input_event.
#
# Usage: Godot --headless --path <root> --script res://tools/hud_registry/godot/hud_runtime_conformance.gd \
#            -- --output=<absolute json path>

const WORKBENCH := "res://ObservatoryWorkbench.tscn"
const GALLERY := "res://Experiences/SuspendedPortalGallery.tscn"
const NAV := preload("res://UI/SceneNavigator.gd")
const DRIVER_ID := "hud_runtime_conformance.v1"

# Order matters only for state-dependent effects: G is probed twice (LIVE on, LIVE off) before Q, so Q starts
# from OFF; polls are probed first, before any acquisition holds the SNAPSHOT pose.
const WORKBENCH_KEYS := ["P", "F", "Tab", "O", "F1", "F2", "N", "BracketLeft", "BracketRight", "V", "Comma", "Period",
	"Key0", "Key1", "H", "F6", "F7", "G", "G2", "Q"]
const PIXEL_LIFE_KEYS := ["Up", "Down", "Right", "Left", "U", "Home"]
const GALLERY_KEYS := ["P", "F", "Tab", "O", "F1", "F2", "N", "BracketLeft", "BracketRight", "V", "R", "L", "H", "F6", "F7", "G", "G2", "Q"]
const MODIFIER_PROBES := [["P", "shift"], ["P", "ctrl"], ["P", "alt"], ["F", "ctrl"], ["F", "alt"], ["F", "shift"],
	["Q", "alt"], ["Tab", "shift"], ["O", "ctrl"], ["H", "shift"]]
const KEYCODES := {
	"P": KEY_P, "F": KEY_F, "Tab": KEY_TAB, "O": KEY_O, "F1": KEY_F1, "F2": KEY_F2, "N": KEY_N, "BracketLeft": KEY_BRACKETLEFT,
	"BracketRight": KEY_BRACKETRIGHT, "V": KEY_V, "Comma": KEY_COMMA, "Period": KEY_PERIOD, "Key0": KEY_0, "Key1": KEY_1,
	"H": KEY_H, "F6": KEY_F6, "F7": KEY_F7, "Q": KEY_Q, "G": KEY_G, "G2": KEY_G, "R": KEY_R, "L": KEY_L, "I": KEY_I, "Esc": KEY_ESCAPE,
	"Up": KEY_UP, "Down": KEY_DOWN, "Right": KEY_RIGHT, "Left": KEY_LEFT, "U": KEY_U, "Home": KEY_HOME,
}


class PropagationSink extends Node:
	var seen: Array = []

	func _unhandled_input(event: InputEvent) -> void:
		if event is InputEventKey and event.pressed:
			seen.append(int((event as InputEventKey).keycode))

	func _unhandled_key_input(_event: InputEvent) -> void:
		pass


var output_path := ""
var result := {}
var _sink: PropagationSink


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--output="):
			output_path = arg.trim_prefix("--output=")
	result = {"driver": DRIVER_ID, "contexts": {}, "failed": false, "reason": "ok", "headless": DisplayServer.get_name()}
	_sink = PropagationSink.new()
	_sink.name = "HudPropagationSink"
	root.add_child(_sink)
	await _settle(2)
	await _run()
	_write()
	quit(1 if bool(result["failed"]) else 0)


func _run() -> void:
	change_scene_to_file(WORKBENCH)
	await _settle(35)
	root.move_child(_sink, 0)
	await _context("workbench.explore", WORKBENCH_KEYS, true)
	await _press("H")
	await _context("workbench.instrument", [], false)
	await _press("H")
	await _press("Esc")
	await _context("workbench.inspect", WORKBENCH_KEYS, false)
	var text := _first_visible_text_field(current_scene)
	if text != null:
		result["text_focus_node"] = str(text.get_path())
		text.grab_focus()
		await _settle(2)
		await _context("workbench.text_focus", ["I", "Esc", "H", "P", "F", "Tab", "F1"], false)
		text.release_focus()
		await _settle(2)
	else:
		result["contexts"]["workbench.text_focus"] = {"skipped": "no visible, focusable LineEdit/TextEdit in Inspect"}
	await _press("Esc")
	await _press("I")
	await _settle(5)
	await _context("workbench.pixel_life", WORKBENCH_KEYS + PIXEL_LIFE_KEYS, false)
	await _press("I")
	var nav: Dictionary = NAV.navigate(self, NAV.GALLERY_ID)
	if not bool(nav.get("ok", false)):
		_fail("navigation_failed")
		return
	await _settle(35)
	root.move_child(_sink, 0)
	await _context("gallery.explore", GALLERY_KEYS, true)
	await _press("H")
	await _context("gallery.instrument", [], false)


func _context(name: String, keys: Array, with_modifiers: bool) -> void:
	var ctx := {"census": _census(), "matrix": {}, "modifiers": {}, "mouse_mode": Input.mouse_mode,
		"scene": current_scene.scene_file_path}
	ctx["poll_move_forward"] = await _poll_probe("move_forward")
	for key in keys:
		ctx["matrix"][key] = await _probe(key, "")
	if with_modifiers:
		for probe in MODIFIER_PROBES:
			ctx["modifiers"]["%s+%s" % [probe[1], probe[0]]] = await _probe(probe[0], probe[1])
	result["contexts"][name] = ctx


func _probe(key: String, modifier: String) -> Dictionary:
	_sink.seen.clear()
	var before := _observe()
	await _press(key, modifier)
	var after := _observe()
	var changed: Array = []
	for k in before:
		if str(before[k]) != str(after.get(k)):
			changed.append(k)
	var reached_sink := _sink.seen.has(int(KEYCODES[key]))
	# Undo cycling side effects that would mask later probes is deliberately NOT done: each probe
	# reports its own before/after, so ordering only changes which value is observed, not whether.
	return {"changed": changed, "reached_sink": reached_sink, "before": before, "after": after}


func _poll_probe(action: String) -> Dictionary:
	var player := _find("TransportChamberPlayer") as Node3D
	if player == null:
		return {"available": false}
	var p0 := player.global_position
	var pose_held := bool(player.call("IsPoseHeld")) if player.has_method("IsPoseHeld") else false
	Input.action_press(action)
	for _i in 6:
		await physics_frame
	Input.action_release(action)
	await _settle(2)
	return {"available": true, "moved": player.global_position.distance_to(p0) > 1e-4,
		"distance": player.global_position.distance_to(p0), "pose_held": pose_held}


func _observe() -> Dictionary:
	var o := {}
	var film := _find("GrinFilmCamera")
	var controller := _find("FilmController")
	var chamber := _find("TransportChamberWorld")
	var player := _find("TransportChamberPlayer")
	var renderer := _find("RayBeamRenderer")
	var dial := _find("FieldDialController")
	var pl := _find("PixelLifeInspector")
	if film != null:
		o["film.profile"] = str(film.get("ProbeProfileStableId"))
		o["film.field_structure"] = str(film.get("CurrentFieldStructureModeName"))
		o["film.probe_view"] = int(film.get("CurrentProbeView"))
		o["film.macro_selected"] = int(film.get("RuntimeMacroSelectedMode"))
		o["film.sealed_generation"] = int(film.get("SealedProbeViewGeneration"))
		o["film.capture_generation"] = int(film.get("CathedralSnapshotGeneration"))
	if controller != null:
		o["controller.mode"] = str(controller.call("GetModeName"))
		o["controller.disposition"] = str(controller.call("GetLastInputDisposition"))
		o["controller.opacity"] = float(controller.get("_opacity"))
		o["controller.shading"] = str(controller.call("GetShadingModeName"))
	if chamber != null:
		o["chamber.telemetry"] = bool(chamber.get("_advanced_telemetry_visible"))
		o["chamber.optical_only"] = bool(chamber.call("IsOpticalOnlyPresentation")) if chamber.has_method("IsOpticalOnlyPresentation") else false
	if player != null:
		o["player.locomotion"] = str(player.call("GetLocomotionModeName"))
	if renderer != null:
		o["renderer.debug_mode"] = int(renderer.get("DebugMode"))
		o["renderer.hits_only"] = bool(renderer.get("DebugDrawOnlyHits"))
	if dial != null:
		o["dial.strength"] = float(dial.call("GetFieldStrength"))
	if current_scene != null and current_scene.scene_file_path == WORKBENCH:
		o["workbench.closed_level"] = int(current_scene.get("_closed_presentation_level"))
		o["workbench.open"] = bool(current_scene.get("_workbench_open"))
		o["workbench.pixel_life_open"] = bool(current_scene.get("_pixel_life_open"))
	if current_scene != null and current_scene.scene_file_path == GALLERY:
		o["gallery.full_hud"] = bool(current_scene.get("_full_hud"))
		o["gallery.rings"] = bool(current_scene.get("_rings_visible"))
		o["gallery.labels"] = bool(current_scene.get("_labels_visible"))
	if pl != null:
		o["pixel_life.focus_row"] = int(pl.get("_focus_row"))
		o["pixel_life.selected_event"] = int(pl.get("_selected_event"))
		o["pixel_life.show_unavailable"] = bool(pl.get("_show_unavailable"))
		o["pixel_life.rows"] = str(pl.get("_rows"))
	o["input.mouse_mode"] = Input.mouse_mode
	return o


func _census() -> Array:
	var rows: Array = []
	_census_walk(root, rows)
	return rows


func _census_walk(node: Node, rows: Array) -> void:
	var script = node.get_script()
	if script != null and node != _sink:
		var vars := {}
		for prop in node.get_property_list():
			var usage := int(prop.get("usage", 0))
			if usage & (PROPERTY_USAGE_SCRIPT_VARIABLE | PROPERTY_USAGE_STORAGE) == 0:
				continue
			var t := int(prop.get("type", 0))
			if t in [TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING, TYPE_STRING_NAME]:
				vars[str(prop["name"])] = node.get(prop["name"])
		var signals := []
		for sig in ["gui_input", "pressed", "toggled", "item_selected", "id_pressed", "value_changed", "text_submitted"]:
			if node.has_signal(sig):
				for c in node.get_signal_connection_list(sig):
					var callable: Callable = c["callable"]
					var target = callable.get_object()
					signals.append({"signal": sig, "method": str(callable.get_method()),
						"target": str(target.get_path()) if target is Node and (target as Node).is_inside_tree() else str(target)})
		rows.append({
			"path": str(node.get_path()),
			"script": str((script as Script).resource_path),
			"input": node.is_processing_input(),
			"unhandled_input": node.is_processing_unhandled_input(),
			"unhandled_key_input": node.is_processing_unhandled_key_input(),
			"shortcut_input": node.is_processing_shortcut_input(),
			"physics_process": node.is_physics_processing(),
			"process": node.is_processing(),
			"visible_in_tree": (node as CanvasItem).is_visible_in_tree() if node is CanvasItem else null,
			"vars": vars,
			"signals": signals,
		})
	for child in node.get_children():
		_census_walk(child, rows)


func _press(key: String, modifier: String = "") -> void:
	var down := InputEventKey.new()
	down.keycode = int(KEYCODES[key])
	down.physical_keycode = int(KEYCODES[key])
	down.shift_pressed = modifier == "shift"
	down.ctrl_pressed = modifier == "ctrl"
	down.alt_pressed = modifier == "alt"
	down.pressed = true
	Input.parse_input_event(down)
	var up := down.duplicate()
	up.pressed = false
	Input.parse_input_event(up)
	await _settle(3)


func _first_visible_text_field(node: Node) -> Control:
	if (node is LineEdit or node is TextEdit) and (node as Control).is_visible_in_tree() and (node as Control).focus_mode != Control.FOCUS_NONE:
		return node as Control
	for child in node.get_children():
		var found := _first_visible_text_field(child)
		if found != null:
			return found
	return null


func _settle(frames: int) -> void:
	for _i in frames:
		await process_frame


func _find(node_name: String) -> Node:
	return current_scene.find_child(node_name, true, false) if current_scene != null else null


func _fail(reason: String) -> void:
	result["failed"] = true
	result["reason"] = reason


func _write() -> void:
	var file := FileAccess.open(output_path, FileAccess.WRITE)
	file.store_string(JSON.stringify(result, " ", true))
	file.close()
	print("HUD_RUNTIME failed=%s reason=%s output=%s" % [result["failed"], result["reason"], output_path])
