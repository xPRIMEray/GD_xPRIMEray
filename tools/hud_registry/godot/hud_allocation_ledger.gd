extends SceneTree

# HUD-CANON S0: L-mode (allocation-instrumented) ledger driver. DIAGNOSTIC ONLY.
#
# Same histories as hud_identity_history.gd (U-mode), plus an allocation probe: at every checkpoint
# and after every settle frame it creates and frees one Node and records that Node's instance ID.
# The probe ID exposes the ObjectDB validator counter (bits 24..62) and the slot (bits 0..23) at that
# moment, so runs can be aligned frame by frame to find the earliest point where allocation
# histories diverge. The probes are themselves allocations: they shift every later instance ID, so
# L-mode results are compared ONLY with other L-mode results and never used as identity evidence.
#
# This file lives under tools/ (gdignored). It is not part of any scene and is loaded only by an
# explicit `--script res://tools/hud_registry/godot/hud_allocation_ledger.gd` invocation.
#
# Usage: Godot --headless --path <root> --script res://tools/hud_registry/godot/hud_allocation_ledger.gd \
#            -- --history=H4 --output=<absolute json path>

const WORKBENCH := "res://ObservatoryWorkbench.tscn"
const GALLERY := "res://Experiences/SuspendedPortalGallery.tscn"
const NAV := preload("res://UI/SceneNavigator.gd")
const FORMAL_TIMEOUT := 1400
const SETTLE := 35
const DRIVER_ID := "hud_allocation_ledger.L.v1"

var history := "H1"
var output_path := ""
var result := {}


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--history="):
			history = arg.trim_prefix("--history=").to_upper()
		elif arg.begins_with("--output="):
			output_path = arg.trim_prefix("--output=")
	result = {"driver": DRIVER_ID, "mode": "L", "ledger": [], "history": history, "checkpoints": [], "failed": false, "reason": "ok"}
	await _run()
	_write()
	quit(1 if bool(result["failed"]) else 0)


func _run() -> void:
	_checkpoint("process_start")
	match history:
		"H1":
			await _open(WORKBENCH, "workbench_direct")
		"H2":
			await _open(GALLERY, "gallery_direct")
		"H3":
			await _open(WORKBENCH, "workbench")
			await _navigate(NAV.GALLERY_ID, "gallery")
		"H4":
			await _open(WORKBENCH, "workbench")
			await _press(KEY_I)
			await _settle(5)
			result["pixel_life_instantiated"] = bool(current_scene.call("IsPixelLifeInstantiatedForTesting"))
			_checkpoint("pixel_life_open")
			await _press(KEY_I)
			_checkpoint("pixel_life_closed")
			await _navigate(NAV.GALLERY_ID, "gallery_after_pixel_life")
		"H5":
			await _open(GALLERY, "gallery")
			await _press(KEY_ESCAPE)
			await _settle(SETTLE)
			_checkpoint("workbench_after_gallery_escape")
		"H6":
			await _open(WORKBENCH, "workbench_1")
			await _navigate(NAV.GALLERY_ID, "gallery_1")
			await _press(KEY_ESCAPE)
			await _settle(SETTLE)
			_checkpoint("workbench_2")
			await _navigate(NAV.GALLERY_ID, "gallery_2")
		_:
			_fail("unknown_history")
			return
	if bool(result["failed"]):
		return
	result["pre_formal"] = _identity()
	result["formal"] = await _formal()
	result["final_scene"] = current_scene.scene_file_path if current_scene != null else ""
	if not bool(result["formal"].get("complete", false)):
		_fail("formal_incomplete")


func _probe(label: String) -> void:
	var probe := Node.new()
	var id := probe.get_instance_id()
	probe.free()
	result["ledger"].append([label, Engine.get_process_frames(), id, int(Performance.get_monitor(Performance.OBJECT_COUNT))])


func _checkpoint(label: String) -> void:
	_probe("cp:" + label)
	var nodes: Array = []
	_census(root, nodes)
	result["checkpoints"].append({
		"label": label,
		"process_frames": Engine.get_process_frames(),
		"physics_frames": Engine.get_physics_frames(),
		"object_count": int(Performance.get_monitor(Performance.OBJECT_COUNT)),
		"resource_count": int(Performance.get_monitor(Performance.OBJECT_RESOURCE_COUNT)),
		"node_count": int(Performance.get_monitor(Performance.OBJECT_NODE_COUNT)),
		"orphan_node_count": int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)),
		"scene": current_scene.scene_file_path if current_scene != null else "",
		"nodes": nodes,
	})


func _census(node: Node, out: Array) -> void:
	# At process start the root window is not yet inside the tree; record its name instead of a path.
	out.append([str(node.get_path()) if node.is_inside_tree() else "<outside-tree>:" + str(node.name), node.get_instance_id()])
	for child in node.get_children():
		_census(child, out)


func _identity() -> Dictionary:
	var groups := {}
	for group in ["field_sources", "raytrace_geometry", "fixture_geometry", "boundary_layer_volumes"]:
		var rows: Array = []
		for node in get_nodes_in_group(group):
			rows.append(_node_identity(node))
		rows.sort_custom(func(a, b): return str(a["path"]) < str(b["path"]))
		groups[group] = rows
	var film := _find("GrinFilmCamera")
	return {
		"scene": current_scene.scene_file_path if current_scene != null else "",
		"groups": groups,
		"field_epoch": int(film.get("CurrentFieldSourceEpoch")) if film != null else -1,
		"field_digest": str(film.get("CurrentFieldSourceContentSha256")) if film != null else "",
	}


func _node_identity(node: Node) -> Dictionary:
	var value := {"path": str(node.get_path()), "instance_id": node.get_instance_id(), "process_mode": int(node.process_mode)}
	if node is Node3D:
		var n3 := node as Node3D
		value["visible"] = n3.visible
		var t := n3.global_transform
		value["transform"] = "%.6f,%.6f,%.6f|%.6f,%.6f,%.6f|%.6f,%.6f,%.6f|%.6f,%.6f,%.6f" % [
			t.basis.x.x, t.basis.x.y, t.basis.x.z, t.basis.y.x, t.basis.y.y, t.basis.y.z,
			t.basis.z.x, t.basis.z.y, t.basis.z.z, t.origin.x, t.origin.y, t.origin.z]
	elif node is CanvasItem:
		value["visible"] = (node as CanvasItem).visible
	if node is CollisionObject3D:
		value["collision_layer"] = int((node as CollisionObject3D).collision_layer)
		value["collision_mask"] = int((node as CollisionObject3D).collision_mask)
	return value


func _formal() -> Dictionary:
	var film := _find("GrinFilmCamera")
	var controller := _find("FilmController")
	if film == null or controller == null:
		return {"complete": false, "reason": "instrument_missing"}
	var player := _find("TransportChamberPlayer")
	if player != null:
		player.set_physics_process(false)
	controller.call("set_mode", 1)
	for frame in FORMAL_TIMEOUT:
		await process_frame
		if bool(film.get("ProbeViewAvailable")):
			var out := {
				"complete": true, "frames": frame + 1,
				"seal_generation": int(film.get("SealedProbeViewGeneration")),
				"capture_generation": int(film.get("CathedralSnapshotGeneration")),
				"profile": str(film.get("CathedralSealedProbeProfileStableId")),
				"policy_id": str(film.get("CathedralFormalPolicyId")),
				"policy_sha256": str(film.get("CathedralFormalPolicySha256")),
				"query_sha256": str(film.get("CathedralProbeQueryDatasetSha256")),
				"query_count": int(film.get("CathedralProbeQueryCount")),
				"contact_sha256": str(film.get("CathedralSpatialKernelContactCountSha256")),
				"geometry_sha256": str(film.get("CathedralSpatialKernelGeometrySnapshotSha256")),
				"spatial_sha256": str(film.get("CathedralSpatialAuthorityContextSha256")),
				"field_epoch": int(film.get("CurrentFieldSourceEpoch")),
				"field_digest": str(film.get("SealedFrameFieldSourceContentSha256")),
				"processed": int(film.get("CathedralSnapshotProcessedPixelCount")),
				"total": int(film.get("CathedralSnapshotTotalPixelCount")),
			}
			var view := current_scene.find_child("FilmView", true, false) as TextureRect
			if view != null and view.texture != null:
				var image := view.texture.get_image()
				out["film_image_sha256"] = image.get_data().hex_encode().sha256_text() if image != null else ""
			return out
	return {"complete": false, "reason": str(film.get("CathedralSnapshotLifecycleReasonName")),
		"state": str(film.get("CathedralSnapshotLifecycleStateName"))}


func _open(path: String, label: String) -> void:
	var error := change_scene_to_file(path)
	if error != OK:
		_fail("scene_change_error_%d" % error)
		return
	await _settle(SETTLE)
	_checkpoint(label)


func _navigate(scene_id: String, label: String) -> void:
	var navigation: Dictionary = NAV.navigate(self, scene_id)
	if not bool(navigation.get("ok", false)):
		_fail("navigation_%s" % str(navigation.get("code", "failed")))
		return
	await _settle(SETTLE)
	_checkpoint(label)


func _press(keycode: int) -> void:
	var down := InputEventKey.new()
	down.keycode = keycode
	down.physical_keycode = keycode
	down.pressed = true
	Input.parse_input_event(down)
	var up := down.duplicate()
	up.pressed = false
	Input.parse_input_event(up)
	await _settle(3)


func _settle(frames: int) -> void:
	for _i in frames:
		await process_frame
		_probe("frame")


func _find(node_name: String) -> Node:
	return current_scene.find_child(node_name, true, false) if current_scene != null else null


func _fail(reason: String) -> void:
	result["failed"] = true
	result["reason"] = reason


func _write() -> void:
	if output_path.is_empty():
		push_error("HUD_LEDGER no --output")
		return
	var file := FileAccess.open(output_path, FileAccess.WRITE)
	file.store_string(JSON.stringify(result, " ", true))
	file.close()
	print("HUD_LEDGER history=%s failed=%s reason=%s output=%s" % [history, result["failed"], result["reason"], output_path])
