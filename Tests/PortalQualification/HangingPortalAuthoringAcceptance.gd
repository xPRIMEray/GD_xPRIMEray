extends SceneTree
## M3 slice 3: bounded acceptance for the editor-authored Hanging Portal gallery.
##
## Headless-capable and passive. Checks, in order: authored resource paths,
## scene loading and root contract, scientific group membership, portal/boundary
## binding, single acquisition authority, FilmController binding, and that the
## default Gallery starts in the OFF acquisition state. It does not acquire a
## film. Formal/SNAPSHOT behaviour is covered by test_gallery_sealed_plate.gd and
## is run alongside this test, not re-implemented here.
##
## godot --headless --path <project> --script res://Tests/PortalQualification/HangingPortalAuthoringAcceptance.gd

const GALLERY_SCENE := "res://Experiences/SuspendedPortalGallery.tscn"
const AUTHORING_ROOT := "res://Experiences/Authoring/"
const AUTHORED := {
	"GalleryLighting": "Lighting",
	"DiagnosticChamber": "DiagnosticChamber",
	"DestinationChamber": "DestinationChamber",
	"PortalSystem": "PortalSystem",
}
## The rings are authored only in authored mode. On the canonical path they are the historical procedural
## construction: loading their PackedScene before the player/camera/renderer/film exist shifts every later
## ObjectDB id (M3 qualification finding), so a PackedScene load there is an identity change.
const AUTHORED_ONLY_RINGS := {"DecorativeFieldRings": "DecorativeFieldRings"}
const RESOURCE_SCENES := ["GalleryLighting", "DiagnosticChamber", "DestinationChamber", "PortalSystem", "PortalBoundaries", "DecorativeFieldRings"]
## Default mode (authored_world=false) is the identity-qualified path; --authored runs the editable authored world.
var authored_mode := false
## Scenes whose collision geometry stays procedural (protected canonical primitive IDs).
const PROCEDURAL_GEOMETRY := ["DiagnosticGeometryZoo", "SuspendedPortalSupport"]
const HOISTED_BOUNDARIES := ["SuspendedPortalBoundary", "ArrivalPortalBoundary"]
## Counts of authoritative bodies authored per scene (fixture_geometry and raytrace_geometry).
const EXPECTED_BODIES := {
	"DiagnosticChamber": 6,
	"DestinationChamber": 6,
}
const REQUIRED_STAGES := ["resources", "loading", "groups", "binding", "authority", "cursor"]

var failures: Array[String] = []
var checks := 0
var stages_done: Array[String] = []


func _initialize() -> void:
	authored_mode = OS.get_cmdline_user_args().has("--authored")
	_check_resource_paths()
	stages_done.append("resources")
	var gallery := (load(GALLERY_SCENE) as PackedScene).instantiate()
	gallery.set("authored_world", authored_mode)
	get_root().add_child(gallery)
	for _i in 8:
		await process_frame
	var world := gallery.get_node("SuspendedPortalGalleryWorld")
	_check_loading(gallery, world)
	stages_done.append("loading")
	_check_groups(world)
	stages_done.append("groups")
	_check_binding(world)
	stages_done.append("binding")
	_check_single_authority(gallery, world)
	stages_done.append("authority")
	await _check_optics_cursor(gallery, world)
	stages_done.append("cursor")
	for stage in REQUIRED_STAGES:
		_assert(stages_done.has(stage), "stage did not run: " + stage)
	var passed := failures.is_empty()
	print("HANGING_PORTAL_AUTHORING_ACCEPTANCE checks=%d failures=%d result=%s" % [checks, failures.size(), "PASS" if passed else "FAIL"])
	for failure in failures:
		print("  FAIL: ", failure)
	quit(0 if passed else 1)


func _assert(condition: bool, message: String) -> void:
	checks += 1
	if not condition:
		failures.append(message)


func _check_resource_paths() -> void:
	for scene_name in RESOURCE_SCENES:
		var path: String = AUTHORING_ROOT + scene_name + ".tscn"
		_assert(ResourceLoader.exists(path, "PackedScene"), "authored scene missing: " + path)
		var text := FileAccess.get_file_as_string(path)
		_assert(not text.is_empty(), "authored scene unreadable: " + path)
		# Scenes are referenced by path only: no UID header and no UID references.
		_assert(not text.contains("uid://"), "authored scene carries a uid:// reference: " + path)
		var regex := RegEx.new()
		regex.compile("path=\"(res://[^\"]+)\"")
		for match in regex.search_all(text):
			var dependency := match.get_string(1)
			_assert(ResourceLoader.exists(dependency), "%s: unresolved dependency %s" % [path, dependency])


func _check_loading(gallery: Node, world: Node) -> void:
	_check_identity_marking(gallery)
	var expected := {}
	if authored_mode:
		expected.merge(AUTHORED_ONLY_RINGS)
		expected.merge(AUTHORED)
	for scene_name in expected:
		var root_name: String = expected[scene_name]
		var root := world.get_node_or_null(root_name)
		_assert(root != null, "authored root not instantiated: " + root_name)
		if root != null:
			_assert(root.get_parent() == world, "authored root not a direct child of the world: " + root_name)
			_assert(root.scene_file_path == AUTHORING_ROOT + scene_name + ".tscn", "%s is not instanced from its authored scene (%s)" % [root_name, root.scene_file_path])
	if not authored_mode:
		_assert(int(gallery.get("authored_scene_load_count")) == 0, "canonical path loaded %d PackedScenes during construction (identity shift)" % int(gallery.get("authored_scene_load_count")))
		var canonical_rings := world.get_node_or_null("DecorativeFieldRings")
		_assert(canonical_rings != null and canonical_rings.scene_file_path.is_empty(), "canonical rings must be the procedural construction")
		_assert(canonical_rings != null and canonical_rings.get_child_count() == 3 and canonical_rings.position.is_equal_approx(Vector3(0.0, 2.5, -1.0)), "canonical rings shape")
		for scene_name in AUTHORED:
			var proc_root := world.get_node_or_null(String(AUTHORED[scene_name]))
			if proc_root != null:
				_assert(proc_root.scene_file_path.is_empty(), "%s must be procedural in the default (identity) mode" % AUTHORED[scene_name])
		_assert(world.get_node_or_null("WorldEnvironment") != null and world.get_node_or_null("KeyLight") != null, "procedural lighting present")
	_assert(gallery.get_node_or_null("SuspendedPortalGalleryWorld/PortalSystem/SuspendedPortal/PortalViewport/PortalCamera") != null, "portal camera present")
	# Protected geometry is procedural: no authored scene instance, historical node paths.
	for root_name in PROCEDURAL_GEOMETRY:
		var proc := world.get_node_or_null(root_name)
		_assert(proc != null, "procedural root missing: " + root_name)
		if proc != null:
			_assert(proc.scene_file_path.is_empty(), "%s must be procedural, not an authored scene" % root_name)
		_assert(not ResourceLoader.exists(AUTHORING_ROOT + root_name + ".tscn"), "%s must not exist as an authored scene" % root_name)
	# Boundary volumes sit at their historical K2 paths; the authoring holder is gone.
	_assert(world.get_node_or_null("PortalBoundaries") == null, "authoring holder PortalBoundaries must not survive in the tree")
	for boundary_name in HOISTED_BOUNDARIES:
		_assert(world.get_node_or_null(boundary_name) != null, "boundary not at the world level: " + boundary_name)


## Canonical vs authored identity must be explicit in the scene id, diagnostics, HUD, capture names and Formal gate.
func _check_identity_marking(gallery: Node) -> void:
	var identity := String(gallery.call("get_world_identity"))
	var diagnostics: Dictionary = gallery.call("get_presentation_diagnostics")
	var film_controller := gallery.get_node("SuspendedPortalGalleryWorld/FilmController")
	var base_name := String(gallery.call("capture_base_name", "T", "full", 10, 20))
	var truth := String(diagnostics["truth_text"])
	if authored_mode:
		_assert(identity == "authored_k3_unqualified", "authored identity label")
		_assert(String(gallery.call("get_semantic_scene_id")) == "suspended-portal-gallery-v0+authored_k3_unqualified", "authored semantic scene id")
		_assert(String(gallery.get_meta("world_identity")) == identity, "world_identity meta")
		_assert(String(diagnostics["world_identity"]) == identity and String(diagnostics["semantic_scene_id"]) == String(gallery.call("get_semantic_scene_id")), "diagnostics carry identity")
		_assert(truth.contains("AUTHORED WORLD") and truth.contains("K3 UNQUALIFIED") and truth.contains("FORMAL REFUSED"), "HUD truth text names the authored identity")
		_assert(base_name == "T_authored_k3_unqualified_full_10x20", "capture name carries identity: " + base_name)
		_assert(String(diagnostics["formal_refusal_reason"]) == identity, "formal refusal reason recorded")
		# Formal is refused by every entry point; LIVE/OFF stay available.
		_assert(not bool(film_controller.call("EnterFormalSnapshotFromInput")), "authored Formal refused")
		_assert(String(film_controller.call("GetModeName")) == "OFF", "authored Formal refusal left mode OFF")
		_assert(String(film_controller.call("GetLastInputDisposition")) == "formal_refused_authored_k3_unqualified", "authored Formal refusal disposition")
		film_controller.call("set_mode", 1)
		_assert(String(film_controller.call("GetModeName")) == "OFF", "set_mode(SNAPSHOT) refused in authored mode")
		_assert(not bool(gallery.get_node("SuspendedPortalGalleryWorld/GrinFilmCamera").get("CathedralSnapshotLifecycleActive")), "authored Formal never started a lifecycle")
	else:
		_assert(identity == "canonical_procedural", "canonical identity label")
		_assert(String(gallery.call("get_semantic_scene_id")) == "suspended-portal-gallery-v0", "canonical semantic scene id unchanged")
		_assert(String(diagnostics["world_identity"]) == identity, "diagnostics carry identity")
		_assert(not truth.contains("AUTHORED"), "canonical HUD text unchanged")
		_assert(base_name == "T_full_10x20", "canonical capture name unchanged: " + base_name)
		_assert(String(diagnostics["formal_refusal_reason"]).is_empty(), "canonical Formal is not refused")


func _check_groups(world: Node) -> void:
	for root_name in EXPECTED_BODIES:
		var bodies := world.get_node(root_name).find_children("*", "StaticBody3D", true, false)
		_assert(bodies.size() == int(EXPECTED_BODIES[root_name]), "%s StaticBody3D count %d != %d" % [root_name, bodies.size(), EXPECTED_BODIES[root_name]])
		for body in bodies:
			_assert(body.is_in_group("fixture_geometry") and body.is_in_group("raytrace_geometry"), "%s lacks kernel groups" % body.get_path())
			var has_shape := false
			for child in body.get_children():
				if child is CollisionShape3D and (child as CollisionShape3D).shape != null:
					has_shape = true
			_assert(has_shape, "%s has no collision shape" % body.get_path())
	# Presentation-only rings carry no scientific authority.
	var rings := world.get_node("DecorativeFieldRings")
	_assert(rings.is_in_group("presentation_only"), "rings not presentation_only")
	for node in [rings] + rings.find_children("*", "", true, false):
		_assert(node.get_script() == null, "script on ring node " + str(node.name))
		for group_name in ["field_sources", "raytrace_geometry", "fixture_geometry", "boundary_layer_volumes"]:
			_assert(not node.is_in_group(group_name), "%s in scientific group %s" % [node.name, group_name])
	# Counted authoritative surfaces across the whole tree: 22 bodies: 12 in authored chambers, 10 procedural.
	_assert(get_nodes_in_group("fixture_geometry").size() == 22, "fixture_geometry total %d != 22" % get_nodes_in_group("fixture_geometry").size())
	_assert(get_nodes_in_group("field_sources").size() == 2, "field_sources total != 2")
	_assert(get_nodes_in_group("boundary_layer_volumes").size() == 2, "boundary_layer_volumes total != 2")


func _check_binding(world: Node) -> void:
	var source := world.get_node("PortalSystem/SuspendedPortal")
	var arrival := world.get_node("PortalSystem/ArrivalPortal")
	_assert(source.get_node_or_null(source.get("LinkedPortalPath")) == arrival, "source portal links arrival")
	_assert(arrival.get_node_or_null(arrival.get("LinkedPortalPath")) == source, "arrival portal links source")
	_assert(String(source.get("WormholeId")) == "suspended_gallery" and String(source.get("LinkedWormholeId")) == "diagnostic_arrival", "source portal ids")
	_assert(source.position.is_equal_approx(Vector3(0.0, 2.5, -1.0)) and arrival.position.is_equal_approx(Vector3(0.0, 2.5, -60.0)), "portal positions")
	for portal in [source, arrival]:
		_assert(portal.get_node_or_null(portal.get("PortalSurfacePath")) is MeshInstance3D, "%s surface path" % portal.name)
		_assert(portal.get_node_or_null(portal.get("PortalViewportPath")) is SubViewport, "%s viewport path" % portal.name)
		_assert(portal.get_node_or_null(portal.get("PortalCameraPath")) is Camera3D, "%s camera path" % portal.name)
	var source_boundary := world.get_node("SuspendedPortalBoundary")
	var arrival_boundary := world.get_node("ArrivalPortalBoundary")
	_assert(source_boundary.get_node_or_null(source_boundary.get("LinkedBoundaryPath")) == arrival_boundary, "source boundary links arrival boundary")
	_assert(arrival_boundary.get_node_or_null(arrival_boundary.get("LinkedBoundaryPath")) == source_boundary, "arrival boundary links source boundary")
	_assert(source_boundary.position.is_equal_approx(source.position) and arrival_boundary.position.is_equal_approx(arrival.position), "boundaries coincide with portals")
	var field_source := world.get_node("SuspendedPortalField")
	_assert(field_source.position.is_equal_approx(source.position), "source field coincides with portal")
	_assert(is_equal_approx(float(field_source.get("ROuter")), 3.0), "source field radius")


func _check_single_authority(gallery: Node, world: Node) -> void:
	var controllers: Array[Node] = []
	var cameras: Array[Node] = []
	for node in gallery.find_children("*", "", true, false):
		var script := node.get_script() as Script
		if script == null:
			continue
		if script.resource_path == "res://Transport/FilmController.gd":
			controllers.append(node)
		elif script.resource_path == "res://GrinFilmCamera.cs":
			cameras.append(node)
	_assert(controllers.size() == 1, "exactly one FilmController (found %d)" % controllers.size())
	_assert(cameras.size() == 1, "exactly one GrinFilmCamera (found %d)" % cameras.size())
	var controller := world.get_node("FilmController")
	var film := world.get_node("GrinFilmCamera")
	_assert(controller.get_node_or_null(controller.get("film_camera_path")) == film, "controller binds the film camera")
	_assert(controller.get_node_or_null(controller.get("player_path")) == world.get_node("TransportChamberPlayer"), "controller binds the player")
	for path_property in ["film_plate_path", "film_view_path", "film_overlay_path", "status_label_path"]:
		_assert(controller.get_node_or_null(controller.get(path_property)) != null, "controller path resolves: " + path_property)
	_assert(film.get_node_or_null(film.get("RayBeamRendererPath")) == world.get_node("RayBeamRenderer"), "film binds the renderer")
	_assert(String(controller.call("GetModeName")) == "OFF", "a fresh Gallery starts in OFF, not LIVE or SNAPSHOT")
	_assert(not bool(film.get("CathedralSnapshotLifecycleActive")), "no Formal lifecycle at start")
	_assert(not bool(film.get("ProbeViewAvailable")), "no seal at start")
	# One shared Optics HUD (Visual R0), composed by the Gallery after protected construction and bound by NodePath
	# to the existing camera, renderer and FilmController. It must not own a second acquisition surface.
	var huds := gallery.find_children("OpticalWorkbenchHud", "", true, false)
	_assert(huds.size() == 1, "exactly one shared optics HUD instance")
	if huds.size() == 1:
		var hud: Control = huds[0]
		var hud_script := hud.get_script() as Script
		_assert(hud_script != null and hud_script.resource_path == "res://UI/OpticalWorkbenchHud.gd", "HUD uses the shared script")
		_assert(hud.get("_film") == film, "HUD binds the Gallery GrinFilmCamera")
		_assert(hud.get("_controller") == controller, "HUD binds the Gallery FilmController")
		_assert(hud.get("_rbr") == world.get_node("RayBeamRenderer"), "HUD binds the Gallery RayBeamRenderer")
		_assert(not hud.visible, "HUD hidden at the explore presentation level")


func _key(keycode: Key) -> void:
	var event := InputEventKey.new()
	event.keycode = keycode
	event.physical_keycode = keycode
	event.pressed = true
	event.echo = false
	Input.parse_input_event(event)
	await process_frame
	await process_frame
	event.pressed = false
	Input.parse_input_event(event)
	await process_frame


## Cursor release for the Optics HUD: explicit, reversible, never touches acquisition, yields to text focus.
func _check_optics_cursor(gallery: Node, world: Node) -> void:
	var controller := world.get_node("FilmController")
	var film := world.get_node("GrinFilmCamera")
	var hud := gallery.find_children("OpticalWorkbenchHud", "", true, false)[0] as Control
	var captured_before := Input.mouse_mode
	# The headless display server does not keep a mouse mode; real capture is asserted only in a windowed run.
	var real_mouse := DisplayServer.get_name() != "headless"
	_assert(not real_mouse or captured_before == Input.MOUSE_MODE_CAPTURED, "the player holds the mouse captured at start")
	await _key(KEY_T)
	_assert(not bool(gallery.call("is_optics_cursor_open")) and Input.mouse_mode == captured_before, "T at the explore level does nothing")
	await _key(KEY_H)
	_assert(hud.visible, "H shows the HUD at the instrument level")
	await process_frame
	await process_frame
	var hud_rect := hud.get_global_rect()
	var viewport_rect := Rect2(Vector2.ZERO, gallery.get_viewport().get_visible_rect().size)
	_assert(viewport_rect.encloses(hud_rect), "HUD lies inside the viewport: %s in %s" % [hud_rect, viewport_rect])
	for neighbour in [world.get_node("CanvasLayer/HUDRoot/TruthBoundary"), gallery.get("_instrument_card"), gallery.get("_film_plate")]:
		if neighbour is Control and (neighbour as Control).visible:
			_assert(not hud_rect.intersects((neighbour as Control).get_global_rect()), "HUD overlaps %s" % neighbour.name)
	await _key(KEY_T)
	_assert(bool(gallery.call("is_optics_cursor_open")) and Input.mouse_mode == Input.MOUSE_MODE_VISIBLE, "T releases the cursor while Optics is open")
	await _key(KEY_T)
	_assert(not bool(gallery.call("is_optics_cursor_open")) and Input.mouse_mode == captured_before, "T again restores the prior capture")
	await _key(KEY_T)
	await _key(KEY_H)
	_assert(not hud.visible and not bool(gallery.call("is_optics_cursor_open")) and Input.mouse_mode == captured_before, "closing the instrument level closes Optics and restores capture")
	# Text focus owns the keyboard.
	await _key(KEY_H)
	await _key(KEY_T)
	var field := LineEdit.new()
	gallery.get_node("SuspendedPortalGalleryWorld/CanvasLayer/HUDRoot").add_child(field)
	field.grab_focus()
	await process_frame
	await _key(KEY_T)
	_assert(bool(gallery.call("is_optics_cursor_open")), "T does not toggle while a text field has focus")
	field.release_focus()
	field.queue_free()
	await process_frame
	await _key(KEY_T)
	_assert(not bool(gallery.call("is_optics_cursor_open")) and Input.mouse_mode == captured_before, "closed again after focus left the text field")
	# A mouse mode changed by someone else is not overwritten on close.
	await _key(KEY_T)
	Input.mouse_mode = Input.MOUSE_MODE_CONFINED
	await _key(KEY_T)
	_assert(not real_mouse or Input.mouse_mode == Input.MOUSE_MODE_CONFINED, "close does not override a mouse mode changed elsewhere")
	Input.mouse_mode = captured_before
	await _key(KEY_H)
	# Acquisition authority is untouched by every step above.
	_assert(String(controller.call("GetModeName")) == "OFF", "cursor release did not change the film mode")
	_assert(not bool(film.get("CathedralSnapshotLifecycleActive")) and not bool(film.get("ProbeViewAvailable")), "cursor release did not start or seal an acquisition")
