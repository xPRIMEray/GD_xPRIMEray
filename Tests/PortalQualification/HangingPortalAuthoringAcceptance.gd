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
	"DiagnosticGeometryZoo": "DiagnosticGeometryZoo",
	"SuspendedPortalSupport": "SuspendedPortalSupport",
	"PortalSystem": "PortalSystem",
	"PortalBoundaries": "PortalBoundaries",
	"DecorativeFieldRings": "DecorativeFieldRings",
}
## Counts of authoritative bodies authored per scene (fixture_geometry and raytrace_geometry).
const EXPECTED_BODIES := {
	"DiagnosticChamber": 6,
	"DestinationChamber": 6,
	"DiagnosticGeometryZoo": 3,
	"SuspendedPortalSupport": 7,
}
const REQUIRED_STAGES := ["resources", "loading", "groups", "binding", "authority"]

var failures: Array[String] = []
var checks := 0
var stages_done: Array[String] = []


func _initialize() -> void:
	_check_resource_paths()
	stages_done.append("resources")
	var gallery := (load(GALLERY_SCENE) as PackedScene).instantiate()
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
	for scene_name in AUTHORED:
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
	_assert(str(gallery.call("get_semantic_scene_id")) == "suspended-portal-gallery-v0", "semantic scene id")
	for scene_name in AUTHORED:
		var root_name: String = AUTHORED[scene_name]
		var root := world.get_node_or_null(root_name)
		_assert(root != null, "authored root not instantiated: " + root_name)
		if root != null:
			_assert(root.get_parent() == world, "authored root not a direct child of the world: " + root_name)
			_assert(root.scene_file_path == AUTHORING_ROOT + scene_name + ".tscn", "%s is not instanced from its authored scene (%s)" % [root_name, root.scene_file_path])
	_assert(gallery.get_node_or_null("SuspendedPortalGalleryWorld/PortalSystem/SuspendedPortal/PortalViewport/PortalCamera") != null, "portal camera present")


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
	# Counted authoritative surfaces across the whole tree: authored 22 bodies in four scenes.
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
	var boundaries := world.get_node("PortalBoundaries")
	var source_boundary := boundaries.get_node("SuspendedPortalBoundary")
	var arrival_boundary := boundaries.get_node("ArrivalPortalBoundary")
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
	# The shared Optics HUD is bound to the Observatory controller only after Visual R0
	# is promoted; until then the Gallery must not host a second acquisition surface.
	_assert(gallery.find_children("OpticalWorkbenchHud", "", true, false).is_empty(), "no shared optics HUD instance yet (deferred binding)")
