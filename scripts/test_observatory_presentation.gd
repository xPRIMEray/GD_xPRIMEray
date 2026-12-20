extends SceneTree

const FIELD_PRESENTATION_LAYER_MASK := 1 << 19

var scene_root: Node
var chamber: Node
var film: Node
var film_controller: Node
var player: CharacterBody3D
var player_camera: Camera3D


func _initialize() -> void:
	scene_root = load("res://ObservatoryWorkbench.tscn").instantiate()
	get_root().add_child(scene_root)
	await _settle(30)
	chamber = scene_root.get_node("PlayableWorld/TransportChamberWorld")
	film = chamber.get_node("GrinFilmCamera")
	film_controller = chamber.get_node("FilmController")
	player = chamber.get_node("TransportChamberPlayer")
	player_camera = player.get_camera()

	var normal_cull_mask := player_camera.cull_mask
	var observer_transform := player.global_transform
	var camera_transform := player_camera.global_transform
	var active_state_before := _active_experiment_state()
	var film_overlay: Node = chamber.get_node("CanvasLayer/HUDRoot/FilmModule/FilmPlate/FilmOverlay2D")
	var telemetry: Control = chamber.get_node("CanvasLayer/HUDRoot/TelemetryModule")
	var optical_check: CheckButton = scene_root.get_node("UILayer/UIRoot/SideDock/Tabs/Observatory/Margin/Root/PresentationControls/OpticalOnlyCheck")
	var demo_check: CheckButton = scene_root.get_node("UILayer/UIRoot/SideDock/Tabs/Observatory/Margin/Root/PresentationControls/DemoModeCheck")
	_assert(bool(chamber.call("IsOperatorUiOwningViewport")), "Workbench owns the viewport from its first frame")
	_assert(film_overlay.get("SuppressDebugOverlayBusPresentation") == true, "Workbench suppresses the DebugOverlayBus render-health text it would paint behind its UI")
	_assert(not bool(chamber.call("IsOpticalOnlyPresentation")), "O starts in normal presentation")
	_assert(not optical_check.button_pressed, "Workbench starts synchronized to normal presentation")
	_assert(not _field_visuals_camera_visible(), "F OFF + O OFF")

	_send_key(KEY_F)
	await _settle(12)
	_assert(_field_visuals_camera_visible(), "F ON + O OFF")
	_assert(str(film.get("CurrentFieldStructureModeName")) == "Vectors", "first F selects Vectors")
	# FIELDVIZ-R0: F cycles Hidden -> Vectors -> Rays -> Hidden.
	_send_key(KEY_F)
	await _settle(12)
	_assert(_field_visuals_camera_visible() and str(film.get("CurrentFieldStructureModeName")) == "Rays", "second F selects Rays + O OFF")
	_send_key(KEY_F)
	await _settle(4)
	_assert(not _field_visuals_camera_visible(), "repeated F OFF + O OFF")
	_assert(str(film.get("CurrentFieldStructureModeName")) == "Hidden", "third F returns to Hidden")

	_send_key(KEY_O)
	await _settle(2)
	_assert(bool(chamber.call("IsOpticalOnlyPresentation")), "O enables optical-only while Workbench is closed")
	_assert(optical_check.button_pressed, "O ON synchronizes Workbench toggle")
	_assert(player_camera.cull_mask == FIELD_PRESENTATION_LAYER_MASK, "O ON selects field presentation layer")
	_assert(not _field_visuals_camera_visible(), "F OFF + O ON")
	_send_key(KEY_F)
	await _settle(4)
	_assert(_field_visuals_camera_visible(), "F ON + O ON")

	_send_key(KEY_O)
	await _settle(2)
	_assert(not bool(chamber.call("IsOpticalOnlyPresentation")), "O restores normal presentation")
	_assert(not optical_check.button_pressed, "O OFF synchronizes Workbench toggle")
	_assert(player_camera.cull_mask == normal_cull_mask, "O OFF restores normal camera mask")
	_assert(_field_visuals_camera_visible(), "O and F remain independent")
	for _i in range(3):
		_send_key(KEY_O)
		await _settle(2)
		_assert(bool(chamber.call("IsOpticalOnlyPresentation")), "repeated O ON")
		_send_key(KEY_O)
		await _settle(2)
		_assert(not bool(chamber.call("IsOpticalOnlyPresentation")), "repeated O OFF")

	optical_check.button_pressed = true
	await _settle(2)
	_assert(bool(chamber.call("IsOpticalOnlyPresentation")), "Workbench toggle enables shared O state")
	optical_check.button_pressed = false
	await _settle(2)
	_assert(not bool(chamber.call("IsOpticalOnlyPresentation")), "Workbench toggle disables shared O state")

	_send_key(KEY_TAB)
	await _settle(2)
	_assert(telemetry.visible, "advanced telemetry opens before demo mode")
	_send_key(KEY_F)
	await _settle(4)
	_assert(_field_visuals_camera_visible(), "F ON before demo makes field overlays camera-visible")
	demo_check.button_pressed = true
	await _settle(2)
	_assert(player_camera.cull_mask == FIELD_PRESENTATION_LAYER_MASK, "demo mode selects optical-only observer")
	_assert(optical_check.button_pressed and optical_check.disabled, "demo synchronizes and owns Workbench O toggle")
	_assert(_field_visuals_camera_visible(), "demo preserves F ON camera visibility")
	_assert(film_overlay.get("SuppressDebugOverlayBusPresentation") == true, "demo mode suppresses development annotations")
	_assert(not telemetry.visible, "demo mode hides advanced telemetry")
	demo_check.button_pressed = false
	await _settle(2)
	_assert(not bool(chamber.call("IsOpticalOnlyPresentation")), "demo restores prior O OFF state")
	_assert(not optical_check.button_pressed and not optical_check.disabled, "Workbench reflects restored O OFF state")

	_send_key(KEY_O)
	await _settle(2)
	demo_check.button_pressed = true
	await _settle(2)
	demo_check.button_pressed = false
	await _settle(2)
	_assert(bool(chamber.call("IsOpticalOnlyPresentation")), "demo restores prior O ON state")
	_assert(optical_check.button_pressed, "Workbench reflects restored O ON state")
	_assert(film_overlay.get("SuppressDebugOverlayBusPresentation") == true, "demo exit restores the prior state: still suppressed while the Workbench owns the viewport")
	_assert(not bool(chamber.call("IsDemoPresentationMode")), "demo mode is off")
	_assert(telemetry.visible, "demo mode restores prior advanced telemetry state")
	_send_key(KEY_O)
	await _settle(2)
	_send_key(KEY_TAB)
	await _settle(2)
	_assert(_active_experiment_state() == active_state_before, "demo mode preserves active experiment state")

	_send_key(KEY_F)
	await _settle(4)
	_assert(_all_field_sources_visible(), "F enables FieldSource3D overlays")
	_assert(_all_field_visuals_use_presentation_layer(), "field overlays use presentation layer")
	if OS.get_cmdline_user_args().has("--optical-first"):
		_send_key(KEY_O)
		await _settle(2)

	# Establish the scene-authored OFF->LIVE effective preview before Formal
	# temporarily applies its own row scheduling limits.
	_send_key(KEY_G)
	await _settle(4)
	var off_to_live_signature := _live_effective_signature()
	print("OBSERVATORY LIVE_SIGNATURE OFF_TO_LIVE %s" % off_to_live_signature)
	_send_key(KEY_G)
	await _settle(4)

	_send_key(KEY_Q)
	await _wait_for_complete()
	var visible_identity := _formal_identity()
	var visible_result := _formal_result()
	print("OBSERVATORY PRESENTATION FIRST_RESULT %s" % visible_result)
	var generation := int(film.get("SealedProbeViewGeneration"))
	_assert(_formal_validation_green(), "visible formal authority validation")

	if not bool(chamber.call("IsOpticalOnlyPresentation")):
		_send_key(KEY_O)
	await _settle(4)
	_assert(bool(chamber.call("IsOpticalOnlyPresentation")), "optical-only state")
	_assert(player_camera.cull_mask == FIELD_PRESENTATION_LAYER_MASK, "optical-only camera mask")
	_assert(_formal_result() == visible_result, "presentation toggle preserves sealed result")
	_assert(int(film.get("SealedProbeViewGeneration")) == generation, "presentation toggle preserves generation")
	_assert(_active_experiment_state() == active_state_before, "presentation toggle preserves active experiment state")
	_assert(_all_field_sources_visible(), "F overlays remain enabled in optical-only mode")

	var q_replay_invocations := int(film.get("CathedralContactReplayInvocationCount"))
	var q_lifecycle_state := str(film.get("CathedralSnapshotLifecycleStateName"))
	var q_start_view := int(film.get("CurrentProbeView"))
	for _i in range(3):
		_send_key(KEY_Q)
		await _settle(2)
	_assert(int(film.get("CurrentProbeView")) == q_start_view, "Q cycles sealed views under O ON")
	_assert(int(film.get("SealedProbeViewGeneration")) == generation, "Q remains mapping-only")
	_assert(_formal_result() == visible_result, "Q preserves formal result")
	_assert(int(film.get("CathedralContactReplayInvocationCount")) == q_replay_invocations, "Q does not replay contacts")
	_assert(str(film.get("CathedralSnapshotLifecycleStateName")) == q_lifecycle_state, "Q does not restart acquisition")

	_send_key(KEY_G)
	await _settle(4)
	_assert(film_controller.call("GetModeName") == "LIVE", "G enters LIVE")
	var post_formal_live_signature := _live_effective_signature()
	print("OBSERVATORY LIVE_SIGNATURE POST_FORMAL %s" % post_formal_live_signature)
	_assert(post_formal_live_signature == off_to_live_signature,
		"COMPLETE->LIVE inherited Formal scheduling or differs from OFF->LIVE")
	_assert(str(film_controller.call("GetLastInputDisposition")) == "live_started_sealed_evidence_released",
		"G did not disclose sealed-evidence release")
	_assert(not bool(film.get("ProbeViewAvailable")), "G entering LIVE retained sealed evidence")
	_send_key(KEY_G)
	await _settle(12)
	_assert(film_controller.call("GetModeName") == "OFF", "G returns OFF")
	var off_heartbeat_count := int(film.get("RuntimeHealthHeartbeatCount"))
	await _settle(12)
	_assert(int(film.get("RuntimeHealthHeartbeatCount")) == off_heartbeat_count, "post-G OFF is quiescent")

	player.global_transform = observer_transform
	player.velocity = Vector3.ZERO
	player_camera.global_transform = camera_transform
	await _settle(2)
	_send_key(KEY_Q)
	await _wait_for_complete()
	_assert(_formal_validation_green(), "optical-only formal authority validation")
	_assert(_formal_identity() == visible_identity, "visible and optical-only formal identity match")

	_send_key(KEY_O)
	await _settle(4)
	_assert(player_camera.cull_mask == normal_cull_mask, "normal camera mask restored exactly")
	_assert(_active_experiment_state() == active_state_before, "normal restore preserves active experiment state")
	# Leaving the Workbench hands the viewport back: presentation is restored to the pre-Workbench state.
	get_root().remove_child(scene_root)
	_assert(not bool(chamber.call("IsOperatorUiOwningViewport")), "leaving the Workbench releases viewport ownership")
	_assert(film_overlay.get("SuppressDebugOverlayBusPresentation") == false, "leaving the Workbench restores diagnostic annotation presentation")
	scene_root.free()
	print("OBSERVATORY PRESENTATION PASS identity=%s" % visible_identity)
	quit(0)


func _formal_identity() -> String:
	return "%s|%s|%s|%s|%s" % [
		str(film.get("CathedralSpatialKernelGeometrySnapshotSha256")),
		str(film.get("CathedralSpatialAuthorityContextSha256")),
		str(film.get("CathedralSpatialKernelContextSha256")),
		str(film.get("CathedralSpatialKernelBvhContextSha256")),
		str(film.get("CathedralContactAuthorityToken")),
	]


func _formal_result() -> String:
	return "%s|%s|%s" % [
		_formal_identity(),
		str(film.get("CathedralProbeQueryDatasetSha256")),
		str(film.get("CathedralSpatialKernelContactCountSha256")),
	]


func _formal_validation_green() -> bool:
	return (
		str(film.get("CathedralContactAuthorityToken")) == "XPrimeRaySpatialKernel/BVH-v0"
		and film.get("CathedralSpatialKernelDualValidationAvailable") == true
		and film.get("CathedralSpatialAuthorityPromotionReady") == true
		and int(film.get("CathedralSpatialKernelTotalAuthorityMismatchPixelCount")) == 0
		and int(film.get("CathedralSpatialKernelMismatchQueryCount")) == 0
	)


func _live_effective_signature() -> String:
	return JSON.stringify({
		"profile": str(film.get("ProbeProfileStableId")),
		"scale": float(film.get("FilmResolutionScale")),
		"pixel_stride": int(film.get("PixelStride")),
		"rows_per_frame": int(film.get("RowsPerFrame")),
		"min_rows_per_frame": int(film.get("MinRowsPerFrame")),
		"rows_cap": int(film.get("MaxRowsPerFrameCap")),
		"rows_per_step": int(film.get("UpdateEveryFrameMaxRowsPerStep")),
		"budget_ms": float(film.get("UpdateEveryFrameBudgetMs")),
		"target_ms": int(film.get("TargetMsPerFrame")),
		"render_max_ms": int(film.get("RenderStepMaxMs")),
		"render_pixel_cap": int(film.get("RenderStepMaxPixelsPerFrame")),
		"update_every_frame": bool(film.get("UpdateEveryFrame")),
		"max_distance": float(film.get("MaxDistance")),
		"auto_range": bool(film.get("AutoRangeDepth")),
		"auto_range_min": float(film.get("AutoRangeMin")),
		"auto_range_max": float(film.get("AutoRangeMax")),
		"steps": int(film.get("SharedRbrStepsPerRay")),
		"step_length": float(film.get("SharedRbrStepLength")),
		"min_step": float(film.get("SharedRbrMinStepLength")),
		"max_step": float(film.get("SharedRbrMaxStepLength")),
		"collision_stride": int(film.get("SharedRbrCollisionEveryNSteps")),
		"min_collision_stride": int(film.get("SharedRbrMinCollisionEveryNSteps")),
		"pass1_probe_stride": int(film.get("Pass1ProbeEveryNSegments")),
		"pass1_probe_delta": float(film.get("Pass1ProbeMinTravelDelta")),
		"pass1_hit_test": bool(film.get("Pass1DoHitTest")),
		"adaptive_substeps": bool(film.get("UseAdaptiveSubsteps")),
		"band_hit_skip": bool(film.get("UseBandHitSkip")),
		"broadphase_mode": int(film.get("BroadphaseControlMode")),
		"broadphase_policy": int(film.get("BroadphasePolicy")),
		"broadphase_quick_ray": bool(film.get("UseBroadphaseQuickRay")),
		"broadphase_overlap": bool(film.get("UseBroadphaseOverlap")),
		"effective_broadphase_mode": int(film.get("EffectiveBroadphaseMode")),
		"effective_broadphase_policy": int(film.get("EffectiveBroadphasePolicy")),
		"effective_broadphase_quick_ray": bool(film.get("EffectiveBroadphaseQuickRay")),
		"effective_broadphase_overlap": bool(film.get("EffectiveBroadphaseOverlap")),
		"stride": bool(film.get("UsePass2CollisionStride")),
		"stride_near": int(film.get("Pass2CollisionStrideNear")),
		"stride_far": int(film.get("Pass2CollisionStrideFar")),
		"stride_far_start": float(film.get("Pass2CollisionStrideFarStartT")),
		"stride_min_segment": float(film.get("MinSegLenForStrideSkip")),
		"envelope_radius": float(film.get("Pass2GeomEnvelopeRadiusScale")),
		"envelope_expand": float(film.get("Pass2GeomEnvelopeAabbExpand")),
		"tlas_pruning": bool(film.get("UseGeometryTLASPruning")),
		"adaptive_envelope": bool(film.get("AdaptiveTelemetryEnvelopeScalingEnabled")),
		"adaptive_envelope_mode": str(film.get("AdaptiveEnvelopeControllerMode")),
		"adaptive_envelope_prior": str(film.get("AdaptiveEnvelopePriorSource")),
		"soft_gate_quick_miss": bool(film.get("Pass2SoftGateEnableQuickRayMiss")),
		"soft_gate_scoring": bool(film.get("Pass2SoftGateScoringEnabled")),
		"pass2_hit_back_faces": bool(film.get("Pass2HitBackFaces")),
		"pass2_hit_from_inside": bool(film.get("Pass2HitFromInside")),
		"render_segment_cap": int(film.get("RenderStepMaxSegmentsPerFrame")),
		"recorder_enabled": bool(film.get("RecordFormalTransportLedger")),
	})


func _active_experiment_state() -> String:
	var rows: Array[String] = []
	_collect_active_state(scene_root, rows)
	rows.sort()
	return "\n".join(rows)


func _collect_active_state(node: Node, rows: Array[String]) -> void:
	if node is CollisionObject3D:
		rows.append("collision|%s|%s|%s|%s" % [
			node.get_path(), node.collision_layer, node.collision_mask, node.process_mode])
	elif node is CollisionShape3D:
		rows.append("shape|%s|%s|%s" % [node.get_path(), node.disabled, node.process_mode])
	elif node.is_in_group("field_sources"):
		rows.append("field|%s|%s|%s|%s|%s" % [
			node.get_path(), node.get("Enabled"), node.get("Amp"), node.get("RInner"), node.get("ROuter")])
	elif node is VisualInstance3D and not node.name.begins_with("_FieldSourceAcademicViz"):
		rows.append("visual|%s|%s|%s" % [node.get_path(), node.visible, node.process_mode])
	for child in node.get_children():
		_collect_active_state(child, rows)


func _all_field_sources_visible() -> bool:
	for source in scene_root.get_tree().get_nodes_in_group("field_sources"):
		if bool(source.get("Enabled")) and bool(source.get("DebugVizEnabled")) and not bool(source.get("DebugVizInGame")):
			return false
	return true


func _all_field_visuals_use_presentation_layer() -> bool:
	var found := false
	for source in scene_root.get_tree().get_nodes_in_group("field_sources"):
		var visual := source.get_node_or_null("_FieldSourceAcademicViz") as MeshInstance3D
		if visual == null or not visual.visible:
			continue
		found = true
		if visual.layers != FIELD_PRESENTATION_LAYER_MASK:
			return false
	return found


func _field_visuals_camera_visible() -> bool:
	var active_camera := scene_root.get_viewport().get_camera_3d()
	if active_camera != player_camera or not player_camera.current:
		return false
	var found_eligible := false
	for source in scene_root.get_tree().get_nodes_in_group("field_sources"):
		if not bool(source.get("Enabled")) or not bool(source.get("DebugVizEnabled")):
			continue
		found_eligible = true
		var visual := source.get_node_or_null("_FieldSourceAcademicViz") as MeshInstance3D
		if not bool(source.get("DebugVizInGame")):
			if visual != null and visual.is_visible_in_tree():
				return true
			continue
		if visual == null or visual.mesh == null or visual.mesh.get_surface_count() == 0 or not visual.is_visible_in_tree():
			return false
		if (player_camera.cull_mask & visual.layers) == 0:
			return false
	return found_eligible and _all_field_sources_visible()


func _wait_for_complete() -> void:
	for _i in range(900):
		await process_frame
		if bool(film.get("ProbeViewAvailable")):
			return
	_fail("formal Snapshot timeout")


func _send_key(code: Key) -> void:
	var event := InputEventKey.new()
	event.keycode = code
	event.physical_keycode = code
	event.pressed = true
	event.echo = false
	Input.parse_input_event(event)


func _settle(frames: int) -> void:
	for _i in range(frames):
		await process_frame


func _assert(condition: bool, message: String) -> void:
	if not condition:
		_fail(message)


func _fail(message: String) -> void:
	push_error("OBSERVATORY PRESENTATION FAIL: " + message)
	quit(1)
