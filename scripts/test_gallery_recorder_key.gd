extends SceneTree

## Visual R1: Shift+L configures the Formal transport recorder in the Suspended Portal Gallery; plain L keeps owning
## Labels. Headless: godot --headless --path . --script res://scripts/test_gallery_recorder_key.gd

const TIMEOUT_FRAMES := 1800
var failures: Array[String] = []
var checks := 0


func _initialize() -> void:
	var gallery := (load("res://Experiences/SuspendedPortalGallery.tscn") as PackedScene).instantiate()
	get_root().add_child(gallery)
	for _i in 12:
		await process_frame
	var film: Node = gallery.get("_film_camera")
	var controller: Node = gallery.get("_film_controller")
	_assert(film != null and controller != null, "gallery owns a film camera and controller")
	var start := bool(film.get("RecordFormalTransportLedger"))
	_assert(gallery.call("recorder_configured") == start, "gallery reads the configured recorder")
	_assert(gallery.call("sealed_ledger_state") == "no sealed acquisition", "no sealed acquisition at start")

	var labels_before := bool(gallery.get("_labels_visible"))
	_key(gallery, KEY_L, false)
	_assert(bool(gallery.get("_labels_visible")) != labels_before, "plain L still toggles Labels")
	_assert(bool(film.get("RecordFormalTransportLedger")) == start, "plain L does not touch the recorder")
	_key(gallery, KEY_L, false)
	_assert(bool(gallery.get("_labels_visible")) == labels_before, "second plain L restores Labels")

	_key(gallery, KEY_L, true)
	_assert(bool(film.get("RecordFormalTransportLedger")) != start, "Shift+L toggles the configured recorder")
	_assert(bool(gallery.get("_labels_visible")) == labels_before, "Shift+L does not touch Labels")
	_key(gallery, KEY_L, true)
	_assert(bool(film.get("RecordFormalTransportLedger")) == start, "second Shift+L restores the recorder")

	# The Gallery's embedded shared Optics HUD names the Gallery key, and its button follows the same configured state.
	var hud: Node = gallery.get("_optics_hud")
	_assert(hud != null, "gallery composes the shared Optics HUD")
	if hud != null:
		var btn := hud.get_node("Margin/Vbox/RecorderRow/RecorderBtn") as Button
		hud.call("_refresh")
		_assert(btn.text.find("(Shift+L)") >= 0 and btn.tooltip_text.find("(Shift+L)") >= 0, "Gallery HUD recorder button names Shift+L, not L")
		_key(gallery, KEY_L, true)
		hud.call("_refresh")
		_assert(btn.text.find("ON" if not start else "OFF") >= 0, "Gallery HUD button follows Shift+L")
		_key(gallery, KEY_L, true)
		hud.call("_refresh")
		_assert(btn.text.find("ON" if start else "OFF") >= 0, "Gallery HUD button follows the restored recorder")

	gallery.call("set", "_full_hud", true)
	gallery.call("_apply_hud_layout")
	gallery.call("_update_presentation_hud")
	var truth := String(gallery.call("get_presentation_diagnostics")["truth_text"])
	_assert(truth.find("Recorder (Shift+L): %s" % ("ON" if start else "OFF")) >= 0, "full HUD shows configured recorder")
	_assert(truth.find("sealed ledger: no sealed acquisition") >= 0, "full HUD shows sealed ledger separately")

	_assert(bool(controller.call("EnterFormalSnapshotFromInput")), "Formal acquisition started")
	_assert(bool(film.get("CathedralSnapshotLifecycleActive")), "lifecycle active")
	var before := bool(film.get("RecordFormalTransportLedger"))
	_key(gallery, KEY_L, true)
	_assert(bool(film.get("RecordFormalTransportLedger")) == before, "Shift+L refused while acquiring")
	_assert(not bool(gallery.call("toggle_recorder_configured")), "toggle API refused while acquiring")
	var frames := 0
	while not bool(film.get("ProbeViewAvailable")) and frames < TIMEOUT_FRAMES:
		await process_frame
		frames += 1
	_assert(bool(film.get("ProbeViewAvailable")), "acquisition sealed (frames=%d)" % frames)
	await process_frame
	var expected := "recorded" if before else "NOT recorded"
	_assert(gallery.call("sealed_ledger_state") == expected, "sealed ledger state is " + expected)
	_key(gallery, KEY_L, true)
	_assert(bool(film.get("RecordFormalTransportLedger")) != before, "Shift+L allowed after sealing")
	_assert(gallery.call("sealed_ledger_state") == expected, "sealed state independent of configuration")

	print("GALLERY_RECORDER_KEY checks=%d failures=%d result=%s" % [checks, failures.size(), "PASS" if failures.is_empty() else "FAIL"])
	for f in failures:
		print("  FAIL: ", f)
	quit(0 if failures.is_empty() else 1)


func _assert(ok: bool, message: String) -> void:
	checks += 1
	if not ok:
		failures.append(message)


func _key(node: Node, keycode: Key, shift: bool) -> void:
	var ev := InputEventKey.new()
	ev.keycode = keycode
	ev.pressed = true
	ev.shift_pressed = shift
	node._unhandled_input(ev)
