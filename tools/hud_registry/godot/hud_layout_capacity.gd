extends SceneTree

# HUD-CANON S0: Pixel Life help-capacity measurement (test process only).
#
# For each supported window size it opens the Workbench, opens Pixel Life (I), and measures
#   * the visible viewport rect and the narrow-layout decision PixelLifeInspector._apply_layout makes,
#   * whether Pixel Life covers the instrument status card (rect overlap and canvas-layer order),
#   * the Title label's available width, font size and overrun behaviour,
#   * the rendered width of every line of each candidate string (the label's own font and size),
#     and whether it fits without truncation.
# Nothing is written to production state except opening/closing Pixel Life as an operator would.
#
# Usage: Godot --headless --path <root> --script res://tools/hud_registry/godot/hud_layout_capacity.gd \
#            -- --output=<json> --candidates=<json file with {"id": "text", ...}>

const WORKBENCH := "res://ObservatoryWorkbench.tscn"
const SIZES := [Vector2i(1600, 900), Vector2i(1280, 720), Vector2i(1152, 648), Vector2i(1920, 1080), Vector2i(860, 760), Vector2i(720, 1280)]

var output_path := ""
var candidates := {}
var result := {"driver": "hud_layout_capacity.v1", "layouts": [], "failed": false}


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--output="):
			output_path = arg.trim_prefix("--output=")
		elif arg.begins_with("--candidates="):
			var f := FileAccess.open(arg.trim_prefix("--candidates="), FileAccess.READ)
			candidates = JSON.parse_string(f.get_as_text())
			f.close()
	result["display_server"] = DisplayServer.get_name()
	# Warm-up: the first resize before any frame is not applied to the root window in headless runs.
	root.size = SIZES[0]
	for _i in 3:
		await process_frame
	for size in SIZES:
		await _measure(size)
	var out := FileAccess.open(output_path, FileAccess.WRITE)
	out.store_string(JSON.stringify(result, " ", true))
	out.close()
	print("HUD_LAYOUT output=%s layouts=%d" % [output_path, result["layouts"].size()])
	quit(0)


func _measure(size: Vector2i) -> void:
	DisplayServer.window_set_size(size)
	root.size = size
	change_scene_to_file(WORKBENCH)
	for _i in 35:
		await process_frame
	await _press(KEY_I)
	for _i in 8:
		await process_frame
	var pl := current_scene.find_child("PixelLifeInspector", true, false) as Control
	var card := _find_by_script(current_scene, "res://UI/InstrumentStatusCard.gd") as Control
	var visible := root.get_visible_rect().size
	var row := {"window": [size.x, size.y], "root_size": [root.size.x, root.size.y], "visible_rect": [visible.x, visible.y],
		"narrow": visible.x < 900.0 or visible.y > visible.x * 1.15}
	if pl == null:
		row["error"] = "pixel life not instantiated"
		result["layouts"].append(row)
		return
	var title := pl.get_node("Margin/Content/Title") as Label
	var font := title.get_theme_font("font")
	var font_size := title.get_theme_font_size("font_size")
	row["pixel_life_rect"] = _rect(pl.get_global_rect())
	row["title"] = {"width": title.size.x, "font_size": font_size, "overrun": int(title.text_overrun_behavior),
		"autowrap": int(title.autowrap_mode), "current_text_lines": _lines(title.text, font, font_size, title.size.x)}
	row["pl_layer"] = _layer_of(pl)
	if card != null:
		var cr := card.get_global_rect()
		var inter := cr.intersection(pl.get_global_rect())
		row["card"] = {"rect": _rect(cr), "visible_in_tree": card.is_visible_in_tree(), "layer": _layer_of(card),
			"overlap_fraction": (inter.get_area() / cr.get_area()) if cr.get_area() > 0.0 else 0.0}
		row["card_obscured"] = card.is_visible_in_tree() and row["card"]["overlap_fraction"] > 0.5 and row["pl_layer"] >= row["card"]["layer"]
	var fits := {}
	var vertical := {}
	var timer := pl.get_node_or_null("RefreshTimer") as Timer
	if timer != null:
		timer.stop()  # test process only: keep _render from overwriting the candidate title while it is measured
	var original := title.text
	for id in candidates:
		fits[id] = _lines(str(candidates[id]), font, font_size, title.size.x)
		title.text = str(candidates[id])
		for _i in 3:
			await process_frame
		vertical[id] = {"title_height": title.size.y, "panel_min_height": pl.get_combined_minimum_size().y, "panel_height": pl.size.y,
			"fits": pl.get_combined_minimum_size().y <= pl.size.y + 0.5, "lines_visible": title.get_visible_line_count(),
			"lines_total": title.get_line_count()}
	title.text = original
	row["candidates"] = fits
	row["vertical"] = vertical
	result["layouts"].append(row)
	await _press(KEY_I)


func _lines(text: String, font: Font, font_size: int, width: float) -> Array:
	var out: Array = []
	for line in text.split("\n"):
		var w := font.get_string_size(line, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x
		out.append({"text": line, "chars": line.length(), "width": w, "available": width, "fits": w <= width + 0.5})
	return out


func _layer_of(node: Node) -> int:
	var n := node
	while n != null:
		if n is CanvasLayer:
			return (n as CanvasLayer).layer
		n = n.get_parent()
	return 0


func _find_by_script(node: Node, path: String) -> Node:
	var s = node.get_script()
	if s != null and (s as Script).resource_path == path:
		return node
	for child in node.get_children():
		var f := _find_by_script(child, path)
		if f != null:
			return f
	return null


func _rect(r: Rect2) -> Array:
	return [r.position.x, r.position.y, r.size.x, r.size.y]


func _press(keycode: int) -> void:
	var down := InputEventKey.new()
	down.keycode = keycode
	down.physical_keycode = keycode
	down.pressed = true
	Input.parse_input_event(down)
	var up := down.duplicate()
	up.pressed = false
	Input.parse_input_event(up)
	for _i in 3:
		await process_frame
