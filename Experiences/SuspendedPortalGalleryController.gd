extends Node3D

signal portal_transport_applied(source_portal: StringName, count: int)
signal screenshot_captured(path: String, clean: bool, state_restored: bool)

const SEMANTIC_SCENE_ID := "suspended-portal-gallery-v0"
const PLAYER_SCENE := preload("res://Transport/TransportChamberPlayer.tscn")
const FIELD_SCRIPT := preload("res://FieldSource3D.cs")
const RBR_SCRIPT := preload("res://RayBeamRenderer.cs")
const FILM_SCRIPT := preload("res://GrinFilmCamera.cs")
const FILM_CONTROLLER_SCRIPT := preload("res://Transport/FilmController.gd")
const SCENE_NAVIGATOR := preload("res://UI/SceneNavigator.gd")
const INSTRUMENT_STATUS_CARD_SCENE := preload("res://UI/InstrumentStatusCard.tscn")

const AUTHORING_ROOT := "res://Experiences/Authoring/"
const PORTAL_CENTER := Vector3(0.0, 2.5, -1.0)
const ARRIVAL_CENTER := Vector3(0.0, 2.5, -60.0)
const FIELD_RADIUS := 3.0
const SCREENSHOT_OUTPUT_ROOT := "res://output/suspended_portal_gallery_v0/captures"

var transport_application_count := 0
var last_transport_source := StringName()
var _cooldown_remaining := 0.0
var _last_source_delta := 0.0
var _last_arrival_delta := 0.0
var _player: CharacterBody3D
var _camera: Camera3D
var _source_portal: Node3D
var _arrival_portal: Node3D
var _source_field: Node3D
var _arrival_field: Node3D
var _film_camera: Node
var _film_controller: Node
var _scene_hud_canvas: CanvasLayer
var _truth_panel: PanelContainer
var _truth_label: Label
var _instrument_card: Control
var _instrument_status_label: Label
var _film_presentation: Control
var _film_plate: Control
var _legacy_probe_hud_canvas: CanvasLayer
var _decorative_rings: Node3D
var _diagnostic_labels: Array[Label3D] = []
var _rings_visible := true
var _labels_visible := true
var _full_hud := false
var _hud_visible := true
var _capture_in_progress := false
var _capture_thread: Thread
var last_capture_path := ""
var last_capture_clean := false
var last_capture_state_restored := false
var last_capture_hud_hidden_frame := false
var _pending_reveal := false
var auto_reveal_count := 0


func _ready() -> void:
	set_meta("semantic_scene_id", SEMANTIC_SCENE_ID)
	var world := Node3D.new()
	world.name = "SuspendedPortalGalleryWorld"
	_add_authored_scene(world, "GalleryLighting", &"Lighting")
	_add_authored_scene(world, "DiagnosticChamber", &"DiagnosticChamber")
	_add_authored_scene(world, "DestinationChamber", &"DestinationChamber")
	var zoo := _add_authored_scene(world, "DiagnosticGeometryZoo", &"DiagnosticGeometryZoo")
	for label in zoo.find_children("*", "Label3D", true, false):
		_diagnostic_labels.append(label as Label3D)
	_add_authored_scene(world, "SuspendedPortalSupport", &"SuspendedPortalSupport")
	_build_portals_fields_and_boundaries(world)
	_build_player_and_instrument(world)
	_build_hud(world)
	add_child(world)

	_player = world.get_node("TransportChamberPlayer") as CharacterBody3D
	_camera = _player.get_node("Head/PlayerCamera") as Camera3D
	_source_portal = world.get_node("PortalSystem/SuspendedPortal") as Node3D
	_arrival_portal = world.get_node("PortalSystem/ArrivalPortal") as Node3D
	_source_field = world.get_node("SuspendedPortalField") as Node3D
	_arrival_field = world.get_node("ArrivalPortalField") as Node3D
	_film_camera = world.get_node("GrinFilmCamera")
	_film_controller = world.get_node("FilmController")
	_scene_hud_canvas = world.get_node("CanvasLayer") as CanvasLayer
	_truth_panel = world.get_node("CanvasLayer/HUDRoot/TruthBoundary") as PanelContainer
	_truth_label = _truth_panel.get_child(0) as Label
	_decorative_rings = world.get_node("DecorativeFieldRings") as Node3D
	_camera.current = true
	_prime_portal_deltas()
	call_deferred("_configure_presentation_hud")


func _process(delta: float) -> void:
	_update_presentation_hud()
	if _source_portal == null or _arrival_portal == null or _camera == null:
		return
	_source_portal.call("UpdatePortalView", _camera)
	_arrival_portal.call("UpdatePortalView", _camera)
	if _cooldown_remaining > 0.0:
		_cooldown_remaining = max(0.0, _cooldown_remaining - delta)
		_prime_portal_deltas()
		return
	_try_cross(_source_portal, true)
	_try_cross(_arrival_portal, false)

func _unhandled_input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_ESCAPE:
		# Capture fixtures embed the gallery beneath another current scene. Only
		# the actual research world owns Esc navigation.
		if get_tree().current_scene == self:
			get_viewport().set_input_as_handled()
			var result := SCENE_NAVIGATOR.navigate(get_tree(), SCENE_NAVIGATOR.WORKBENCH_ID)
			if not bool(result.get("ok", false)):
				push_warning("Workbench navigation failed: %s" % str(result.get("code", "unknown")))
	elif event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_R:
		_rings_visible = not _rings_visible
		_decorative_rings.visible = _rings_visible
		get_viewport().set_input_as_handled()
	elif event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_L:
		_labels_visible = not _labels_visible
		for label in _diagnostic_labels:
			label.visible = _labels_visible
		get_viewport().set_input_as_handled()
	elif event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_H:
		# Manual H is authoritative: it supersedes any reveal still deferred by a capture.
		_pending_reveal = false
		_full_hud = not _full_hud
		_apply_hud_layout()
		get_viewport().set_input_as_handled()
	elif event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_F10:
		_capture_current_viewport(bool(event.shift_pressed))
		get_viewport().set_input_as_handled()


func get_player() -> CharacterBody3D:
	return _player


func get_source_portal() -> Node3D:
	return _source_portal


func get_arrival_portal() -> Node3D:
	return _arrival_portal


func get_semantic_scene_id() -> String:
	return SEMANTIC_SCENE_ID


func get_presentation_diagnostics() -> Dictionary:
	return {
		"truth_rect": _truth_panel.get_global_rect() if _truth_panel != null else Rect2(),
		"instrument_rect": _instrument_card.get_global_rect() if _instrument_card != null else Rect2(),
		"film_plate_rect": _film_plate.get_global_rect() if _film_plate != null else Rect2(),
		"truth_label_rect": _truth_label.get_global_rect() if _truth_label != null else Rect2(),
		"instrument_label_rect": _instrument_status_label.get_global_rect() if _instrument_status_label != null else Rect2(),
		"truth_label_minimum": _truth_label.get_combined_minimum_size() if _truth_label != null else Vector2.ZERO,
		"instrument_label_minimum": _instrument_status_label.get_combined_minimum_size() if _instrument_status_label != null else Vector2.ZERO,
		"truth_text": _truth_label.text if _truth_label != null else "",
		"instrument_text": _instrument_status_label.text if _instrument_status_label != null else "",
		"full_hud": _full_hud,
		"presentation_level": 1 if _full_hud else 0,
		"hud_visible": _hud_visible,
		"film_child_visible": _film_plate.visible if _film_plate != null else false,
		"film_effectively_visible": _film_plate.is_visible_in_tree() if _film_plate != null else false,
		"legacy_probe_hud_visible": _legacy_probe_hud_canvas.visible if _legacy_probe_hud_canvas != null else false,
		"rings_visible": _rings_visible,
		"labels_visible": _labels_visible,
		"field_visible": bool(_source_field.get("DebugVizInGame")) if _source_field != null else false,
		"field_mode": _field_structure_mode_name(),
		"capture_in_progress": _capture_in_progress,
		"last_capture_path": last_capture_path,
		"last_capture_clean": last_capture_clean,
		"last_capture_state_restored": last_capture_state_restored,
		"last_capture_hud_hidden_frame": last_capture_hud_hidden_frame,
		"pending_reveal": _pending_reveal,
		"auto_reveal_count": auto_reveal_count,
	}


# Accepted operator G/Q actions reveal a hidden film by promoting the minimal HUD
# to full instrumentation once. A capture in progress saves and restores the HUD,
# so the reveal is deferred until that capture has finished and reported.
func _on_operator_observation_accepted(_action: StringName) -> void:
	if _full_hud:
		return
	if _capture_in_progress:
		_pending_reveal = true
		return
	_apply_reveal()


func _apply_reveal() -> void:
	_pending_reveal = false
	if _full_hud:
		return
	_full_hud = true
	auto_reveal_count += 1
	_apply_hud_layout()


func _configure_presentation_hud() -> void:
	if _film_camera == null:
		return
	for child in _film_camera.get_children():
		if child is CanvasLayer and int((child as CanvasLayer).layer) == 12:
			_legacy_probe_hud_canvas = child as CanvasLayer
			_legacy_probe_hud_canvas.visible = false
			break
	_apply_hud_layout()
	_update_presentation_hud()


func _apply_hud_layout() -> void:
	if _truth_panel == null or _truth_label == null:
		return
	_truth_panel.custom_minimum_size = Vector2.ZERO
	_truth_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	if _full_hud:
		_truth_panel.size = Vector2(400.0, 285.0)
		_truth_label.add_theme_font_size_override("font_size", 13)
	else:
		_truth_panel.size = Vector2(350.0, 116.0)
		_truth_label.add_theme_font_size_override("font_size", 14)
	if _instrument_card != null:
		_instrument_card.position = Vector2(430.0, 12.0) if _full_hud else Vector2(386.0, 12.0)
		_instrument_card.call("SetPresentationLevel", 1 if _full_hud else 0)
		# PanelContainer retains its expanded runtime size unless it is explicitly
		# returned to the minimum required by the newly selected card level.
		_instrument_card.reset_size()
	if _film_presentation != null:
		_film_presentation.visible = _full_hud
	if _legacy_probe_hud_canvas != null:
		_legacy_probe_hud_canvas.visible = false


func _update_presentation_hud() -> void:
	if _truth_label == null or _film_camera == null:
		return
	var field_mode := _field_structure_mode_name()
	var film_mode := String(_film_controller.call("GetModeName"))
	var row_cursor := int(_film_camera.get("FilmRowCursor"))
	var live_row_status := "LIVE row %d" % row_cursor if film_mode == "LIVE" else "row inactive"
	if _full_hud:
		_truth_label.text = "THE OPTICAL FUNHOUSE / INSTRUMENT\nP Profile | G Film | Q Formal/View | N LIVE Shading | F Field\nWASD Move | Mouse Look | Shift Sprint | V Walk/Fly\n[ / ] Opacity | Shift+Q Previous | Ctrl+Q Reacquire\nH Explore | R Rings | L Labels | Esc Workbench\nF10 Capture | Shift+F10 Beauty\nDisabled: O Optical-only | E reserved\nF1/F2 renderer debug | F6-F9 legacy macros\n\nField: %s\nRings: %s · Labels: %s\nG cadence: %s · Portal remaps: %d\n\nGodot presentation != transport evidence\nGeometry + contacts + normals authoritative\nRaster materials: presentation only\nN Material (CPU): authored colour at LIVE hit" % [
			_field_structure_truth_text(field_mode),
			"ON" if _rings_visible else "OFF",
			"ON" if _labels_visible else "OFF",
			live_row_status,
			transport_application_count,
		]
	else:
		_truth_label.text = "EXPLORE · V MOVE · F FIELD · H INSTRUMENT\nR %s · L %s · %s · remaps %d\ngeom/hits/normals evidence · raster != transport" % [
			"ON" if _rings_visible else "OFF",
			"ON" if _labels_visible else "OFF",
			live_row_status,
			transport_application_count,
		]
		# PanelContainer initially sees the verbose label installed during scene
		# construction. Reassert the compact bounds after replacing that text so
		# the obsolete child minimum cannot keep the old footprint alive.
		_truth_panel.size = Vector2(350.0, 116.0)


# FIELDVIZ-R0: the camera owns the three-state F mode; this text mirrors it truthfully.
func _field_structure_mode_name() -> String:
	if _film_camera == null:
		return "Hidden"
	return str(_film_camera.get("CurrentFieldStructureModeName"))


func _field_structure_truth_text(mode_name: String) -> String:
	var text := "hidden (field physics remains active)"
	match mode_name:
		"Vectors":
			text = "outer / inner limits · density direction"
		"Rays":
			text = "outer / inner limits · illustrative density rays"
		"Mixed":
			text = "mixed presentation (F returns to hidden)"
	if mode_name != "Hidden" and _film_camera != null and _film_camera.has_method("GetFieldStructurePresentation"):
		var presentation: Dictionary = _film_camera.call("GetFieldStructurePresentation")
		var disabled := int(presentation.get("disabled_not_drawn", 0))
		var unsupported := int(presentation.get("rays_unsupported", 0)) + int(presentation.get("vectors_unsupported", 0))
		if disabled > 0:
			text += " · %d disabled not drawn" % disabled
		if unsupported > 0:
			text += " · %d unsupported shape" % unsupported
	return text


func _set_hud_visible(visible_value: bool) -> void:
	_hud_visible = visible_value
	if _scene_hud_canvas != null:
		_scene_hud_canvas.visible = visible_value
	if _legacy_probe_hud_canvas != null:
		_legacy_probe_hud_canvas.visible = false


func _capture_current_viewport(clean: bool) -> void:
	if _capture_in_progress:
		return
	_capture_in_progress = true
	last_capture_path = ""
	last_capture_clean = clean
	last_capture_state_restored = false
	last_capture_hud_hidden_frame = false
	var previous_full_hud := _full_hud
	var previous_hud_visible := _hud_visible
	var camera_transform := _camera.global_transform
	var portal_count := transport_application_count
	var profile_id := String(_film_camera.get("ProbeProfileStableId"))
	var sealed_generation := int(_film_camera.get("SealedProbeViewGeneration"))
	if clean:
		_set_hud_visible(false)
		await get_tree().process_frame
		last_capture_hud_hidden_frame = not _hud_visible
	await RenderingServer.frame_post_draw
	var image := get_viewport().get_texture().get_image()
	if clean:
		_set_hud_visible(previous_hud_visible)
		_full_hud = previous_full_hud
		_apply_hud_layout()
	var timestamp := Time.get_datetime_string_from_system(false, true).replace(":", "-")
	var mode_name := "beauty" if clean else ("full" if _full_hud else "minimal")
	var base_name := "%s_%s_%dx%d" % [timestamp, mode_name, image.get_width(), image.get_height()]
	var output_dir := ProjectSettings.globalize_path(SCREENSHOT_OUTPUT_ROOT)
	DirAccess.make_dir_recursive_absolute(output_dir)
	var output_path := unique_capture_path(output_dir, base_name)
	_capture_thread = Thread.new()
	var start_error := _capture_thread.start(_save_screenshot_worker.bind(image, output_path))
	var save_error := start_error
	if start_error == OK:
		while _capture_thread.is_alive():
			await get_tree().process_frame
		save_error = int(_capture_thread.wait_to_finish())
	_capture_thread = null
	last_capture_state_restored = (
		_full_hud == previous_full_hud
		and _hud_visible == previous_hud_visible
		and _camera.global_transform.is_equal_approx(camera_transform)
		and transport_application_count == portal_count
		and String(_film_camera.get("ProbeProfileStableId")) == profile_id
		and int(_film_camera.get("SealedProbeViewGeneration")) == sealed_generation
	)
	if save_error == OK:
		last_capture_path = output_path
		print("[SuspendedPortalCapture] saved=%s clean=%d hudRestored=%d sha256=%s" % [
			output_path,
			1 if clean else 0,
			1 if last_capture_state_restored else 0,
			FileAccess.get_sha256(output_path),
		])
	else:
		push_error("[SuspendedPortalCapture] save failed error=%d path=%s" % [save_error, output_path])
	_capture_in_progress = false
	screenshot_captured.emit(last_capture_path, clean, last_capture_state_restored)
	if _pending_reveal:
		_apply_reveal()


## Capture names have one-second resolution. A second capture of the same mode within that second keeps the
## established name with a numeric suffix (_2, _3, ...) instead of overwriting the first file. Captures are
## serialized by _capture_in_progress, so the chosen path is not raced by another capture.
func unique_capture_path(output_dir: String, base_name: String) -> String:
	var path := output_dir.path_join(base_name + ".png")
	var suffix := 2
	while FileAccess.file_exists(path):
		path = output_dir.path_join("%s_%d.png" % [base_name, suffix])
		suffix += 1
	return path


func _save_screenshot_worker(image: Image, output_path: String) -> int:
	return image.save_png(output_path)


func _try_cross(portal: Node3D, source_side: bool) -> void:
	var current_delta := float(portal.call("SignedRadiusDelta", _camera.global_position))
	var previous_delta := _last_source_delta if source_side else _last_arrival_delta
	if source_side:
		_last_source_delta = current_delta
	else:
		_last_arrival_delta = current_delta
	if previous_delta <= 0.0 or current_delta > 0.0:
		return
	var mapped = portal.call("BuildExitTransform", _camera.global_transform)
	if mapped is not Transform3D:
		return
	_player.call("ApplyCameraTransform", mapped)
	transport_application_count += 1
	last_transport_source = portal.name
	portal_transport_applied.emit(last_transport_source, transport_application_count)
	_cooldown_remaining = 0.4
	_prime_portal_deltas()


func _prime_portal_deltas() -> void:
	_last_source_delta = float(_source_portal.call("SignedRadiusDelta", _camera.global_position))
	_last_arrival_delta = float(_arrival_portal.call("SignedRadiusDelta", _camera.global_position))


func _build_portals_fields_and_boundaries(world: Node3D) -> void:
	# Portal surfaces, boundaries and rings are authored scenes
	# (Experiences/Authoring/). Order is the historical construction order:
	# portals, fields, boundaries, decorative rings.
	_add_authored_scene(world, "PortalSystem", &"PortalSystem")

	# Fields stay procedural. FieldSource3D._ValidateProperty clears the STORAGE
	# bit (== NO_EDITOR) of every property it marks visible, including transform,
	# ROuter and Amp, so a PackedScene or an editor save cannot hold them.
	_source_field = _make_field("SuspendedPortalField", PORTAL_CENTER)
	_arrival_field = _make_field("ArrivalPortalField", ARRIVAL_CENTER)
	world.add_child(_source_field)
	world.add_child(_arrival_field)

	_add_authored_scene(world, "PortalBoundaries", &"PortalBoundaries")
	_add_authored_scene(world, "DecorativeFieldRings", &"DecorativeFieldRings")


## Loads one editor-authored scene from Experiences/Authoring/ at the same call
## site the procedural builder used. Fails closed: a missing or mis-rooted scene
## is a configuration error, not something to paper over.
func _add_authored_scene(world: Node3D, scene_name: String, root_name: StringName) -> Node3D:
	var path := AUTHORING_ROOT + scene_name + ".tscn"
	var resource := ResourceLoader.load(path, "PackedScene", ResourceLoader.CACHE_MODE_REUSE)
	var root := resource.instantiate() as Node3D if resource is PackedScene else null
	var refusal_reason := ""
	if root == null:
		refusal_reason = "resource_not_packed_node3d"
	elif root.name != root_name:
		refusal_reason = "root_name_mismatch"
	elif scene_name == "DecorativeFieldRings":
		refusal_reason = _presentation_only_refusal(root)
	if not refusal_reason.is_empty():
		push_error("Authored scene %s refused: %s" % [path, refusal_reason])
		if root != null:
			root.free()
		get_tree().quit(1)
		return null
	world.add_child(root)
	return root


## DecorativeFieldRings is presentation only. Refuse scripts, collision, queries,
## navigation and every scientific group so an edit cannot grant it authority
## (AUTHOR-R1 contract, retained unchanged).
func _presentation_only_refusal(rings: Node3D) -> String:
	if not rings.is_in_group(&"presentation_only"):
		return "presentation_group_missing"
	if rings.get_child_count() != 3:
		return "child_count_mismatch"
	var expected_names := [&"FieldRing00", &"FieldRing01", &"FieldRing02"]
	for index in expected_names.size():
		var child := rings.get_child(index)
		if not child is MeshInstance3D or child.name != expected_names[index]:
			return "child_contract_mismatch"
	var pending: Array[Node] = [rings]
	while not pending.is_empty():
		var candidate: Node = pending.pop_back()
		if candidate.get_script() != null:
			return "script_forbidden"
		if candidate is CollisionObject3D or candidate is CollisionShape3D \
			or candidate is RayCast3D or candidate is ShapeCast3D \
			or candidate is NavigationRegion3D:
			return "scientific_or_collision_node_forbidden"
		for group_name in [&"field_sources", &"raytrace_geometry", &"fixture_geometry", &"boundary_layer_volumes"]:
			if candidate.is_in_group(group_name):
				return "scientific_group_forbidden"
		for child in candidate.get_children():
			pending.append(child)
	return ""


func _build_player_and_instrument(world: Node3D) -> void:
	var player := PLAYER_SCENE.instantiate()
	player.name = "TransportChamberPlayer"
	player.position = Vector3(0.0, 0.125, 7.5)
	world.add_child(player)

	var renderer := Node3D.new()
	renderer.name = "RayBeamRenderer"
	renderer.set_script(RBR_SCRIPT)
	renderer.set("CameraPath", NodePath("../TransportChamberPlayer/Head/PlayerCamera"))
	renderer.set("StepsPerRay", 80)
	renderer.set("StepLength", 0.07)
	renderer.set("CollisionMask", 1)
	renderer.set("FieldCenterIsCamera", false)
	renderer.set("FieldCenter", PORTAL_CENTER)
	renderer.set("BendScale", 1.0)
	renderer.set("UpdateEveryFrame", false)
	# The gallery owns its public function-key vocabulary. Keep legacy renderer
	# debug hotkeys unavailable without changing the renderer's global default.
	renderer.set("DebugHotkeysEnabled", false)
	world.add_child(renderer)

	var film := Node.new()
	film.name = "GrinFilmCamera"
	film.set_script(FILM_SCRIPT)
	film.set("Width", 80)
	film.set("Height", 45)
	film.set("FilmResolutionScale", 0.5)
	film.set("RayBeamRendererPath", NodePath("../RayBeamRenderer"))
	film.set("FilmViewPath", NodePath("../CanvasLayer/HUDRoot/FilmPresentation/FilmPlate/FilmView"))
	film.set("FilmOverlayPath", NodePath("../CanvasLayer/HUDRoot/FilmPresentation/FilmPlate/FilmOverlay"))
	film.set("FixtureDebugSourceGroup", "fixture_geometry")
	film.set("UpdateEveryFrame", false)
	# F10 belongs to this gallery's screenshot capture. Disable the legacy
	# direct macro keys on this independently owned film instance only.
	film.set("RuntimeMacroHotkeysEnabled", false)
	film.set("UpdateEveryFrameMaxRowsPerStep", 2)
	film.set("MinRowsPerFrame", 1)
	film.set("MaxRowsPerFrameCap", 16)
	film.set("UseThreadedBands", true)
	film.set("ThreadedBandWorkerCount", 6)
	film.set("ThreadedBandRowsPerChunk", 1)
	world.add_child(film)


func _build_hud(world: Node3D) -> void:
	var canvas := CanvasLayer.new()
	canvas.name = "CanvasLayer"
	canvas.layer = 2
	var root := Control.new()
	root.name = "HUDRoot"
	root.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	canvas.add_child(root)

	# FilmController owns this hidden status sink. Its existing terminal-status
	# path also reveals and paints a successfully sealed Q plate; the Gallery
	# presentation HUD intentionally never reads or writes this label.
	var film_status := Label.new()
	film_status.name = "FilmStatusLabel"
	film_status.visible = false
	film_status.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.add_child(film_status)

	var info_panel := PanelContainer.new()
	info_panel.name = "TruthBoundary"
	info_panel.position = Vector2(18.0, 18.0)
	info_panel.custom_minimum_size = Vector2(350.0, 0.0)
	var panel_style := StyleBoxFlat.new()
	panel_style.bg_color = Color(0.025, 0.04, 0.075, 0.84)
	panel_style.border_color = Color("4ddcf0")
	panel_style.set_border_width_all(1)
	panel_style.set_corner_radius_all(8)
	panel_style.set_content_margin_all(12.0)
	info_panel.add_theme_stylebox_override("panel", panel_style)
	var label := Label.new()
	label.text = "THE OPTICAL FUNHOUSE\nSUSPENDED PORTAL GALLERY v0\n\nV  WALK / FLY    F  FIELD    G  OBSERVATION\n\nGodot presentation ≠ transport evidence\nGeometry + contacts + normals are authoritative\nRaster materials are presentation only\nN Material (CPU) observes authored colour at LIVE hits"
	label.add_theme_color_override("font_color", Color("e7f8ff"))
	label.add_theme_font_size_override("font_size", 15)
	info_panel.add_child(label)
	root.add_child(info_panel)

	var instrument_card := INSTRUMENT_STATUS_CARD_SCENE.instantiate()
	instrument_card.name = "InstrumentStatusCard"
	instrument_card.set("scene_label", "GALLERY")
	instrument_card.set("film_camera_path", NodePath("../../../GrinFilmCamera"))
	instrument_card.set("film_controller_path", NodePath("../../../FilmController"))
	instrument_card.set("film_plate_path", NodePath("../FilmPresentation/FilmPlate"))
	instrument_card.set("player_path", NodePath("../../../TransportChamberPlayer"))
	root.add_child(instrument_card)
	_instrument_card = instrument_card as Control
	_instrument_status_label = _instrument_card.get_node("Margin/Content/Status") as Label

	var film_presentation := Control.new()
	film_presentation.name = "FilmPresentation"
	film_presentation.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	film_presentation.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.add_child(film_presentation)
	_film_presentation = film_presentation

	var film_plate := PanelContainer.new()
	film_plate.name = "FilmPlate"
	film_plate.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	film_plate.position = Vector2(-348.0, 18.0)
	film_plate.size = Vector2(330.0, 220.0)
	var film_style := StyleBoxFlat.new()
	film_style.bg_color = Color(0.02, 0.025, 0.05, 0.88)
	film_style.border_color = Color("e84fb8")
	film_style.set_border_width_all(2)
	film_style.set_corner_radius_all(8)
	film_plate.add_theme_stylebox_override("panel", film_style)
	var film_view := TextureRect.new()
	film_view.name = "FilmView"
	film_view.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	film_view.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	film_plate.add_child(film_view)
	var overlay := TextureRect.new()
	overlay.name = "FilmOverlay"
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	overlay.mouse_filter = Control.MOUSE_FILTER_IGNORE
	film_plate.add_child(overlay)
	film_presentation.add_child(film_plate)
	_film_plate = film_plate
	world.add_child(canvas)

	var controller := Node.new()
	controller.name = "FilmController"
	controller.set_script(FILM_CONTROLLER_SCRIPT)
	controller.set("film_camera_path", NodePath("../GrinFilmCamera"))
	controller.set("film_plate_path", NodePath("../CanvasLayer/HUDRoot/FilmPresentation/FilmPlate"))
	controller.set("film_view_path", NodePath("../CanvasLayer/HUDRoot/FilmPresentation/FilmPlate/FilmView"))
	controller.set("film_overlay_path", NodePath("../CanvasLayer/HUDRoot/FilmPresentation/FilmPlate/FilmOverlay"))
	controller.set("status_label_path", NodePath("../CanvasLayer/HUDRoot/FilmStatusLabel"))
	controller.set("player_path", NodePath("../TransportChamberPlayer"))
	controller.connect("operator_observation_accepted", Callable(self, "_on_operator_observation_accepted"))
	world.add_child(controller)


func _make_field(name_value: String, position_value: Vector3) -> Node3D:
	var field := Node3D.new()
	field.name = name_value
	field.position = position_value
	field.set_script(FIELD_SCRIPT)
	field.set("ROuter", FIELD_RADIUS)
	field.set("Amp", 1.0)
	field.set("DebugVizInGame", false)
	return field
