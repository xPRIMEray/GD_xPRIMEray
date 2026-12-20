extends SceneTree

## Visual R1: operator toggle for GrinFilmCamera.RecordFormalTransportLedger (L key + Optics HUD button) and the
## separate sealed-ledger status. Headless: godot --headless --path . --script res://scripts/test_optics_recorder_toggle.gd

const TIMEOUT_FRAMES := 1800
var failures: Array[String] = []
var checks := 0


func _initialize() -> void:
	await _run(true)
	await _run(false)
	print("OPTICS_RECORDER_TOGGLE checks=%d failures=%d result=%s" % [checks, failures.size(), "PASS" if failures.is_empty() else "FAIL"])
	for f in failures:
		print("  FAIL: ", f)
	quit(0 if failures.is_empty() else 1)


func _assert(ok: bool, message: String) -> void:
	checks += 1
	if not ok:
		failures.append(message)


func _key(root: Node, keycode: Key, ctrl := false) -> void:
	var ev := InputEventKey.new()
	ev.keycode = keycode
	ev.pressed = true
	ev.ctrl_pressed = ctrl
	root._input(ev)


func _run(record_during_acquisition: bool) -> void:
	var label := "recorder_on_acquisition" if record_during_acquisition else "recorder_off_acquisition"
	var root := (load("res://ObservatoryWorkbench.tscn") as PackedScene).instantiate()
	get_root().add_child(root)
	for _i in 12:
		await process_frame
	var chamber := root.get_node("PlayableWorld/TransportChamberWorld")
	var film := chamber.get_node("GrinFilmCamera")
	var controller := chamber.get_node("FilmController")
	var hud := root.get_node("UILayer/UIRoot/SideDock/Tabs/Optics")
	_assert(film.get("SealedFormalTransportLedgerAvailable") != null, label + ": DLL exposes SealedFormalTransportLedgerAvailable")
	var authored := bool(film.get("RecordFormalTransportLedger"))
	_assert(hud.call("recorder_configured") == authored, label + ": HUD reads the configured recorder")
	_assert(hud.call("sealed_ledger_state") == "no_sealed_acquisition", label + ": no sealed acquisition at start")

	# Make the configured state what this run needs using the real operator paths.
	if bool(hud.call("recorder_configured")) != record_during_acquisition:
		_key(root, KEY_L)
	_assert(bool(film.get("RecordFormalTransportLedger")) == record_during_acquisition, label + ": L set the configured recorder")
	_key(root, KEY_L, true)
	_assert(bool(film.get("RecordFormalTransportLedger")) == record_during_acquisition, label + ": Ctrl+L is not the shortcut")
	var field := LineEdit.new()
	root.add_child(field)
	field.grab_focus()
	_key(root, KEY_L)
	_assert(bool(film.get("RecordFormalTransportLedger")) == record_during_acquisition, label + ": L ignored while a text field has focus")
	field.release_focus()
	field.queue_free()
	var button := hud.get_node("Margin/Vbox/RecorderRow/RecorderBtn") as Button
	hud.call("_refresh")
	_assert(button.text.find("ON" if record_during_acquisition else "OFF") >= 0, label + ": button text mirrors the configured state")
	_assert(not button.disabled, label + ": button enabled when idle")

	_assert(bool(controller.call("EnterFormalSnapshotFromInput")), label + ": Formal acquisition started")
	_assert(bool(film.get("CathedralSnapshotLifecycleActive")), label + ": lifecycle active")
	hud.call("_refresh")
	_assert(button.disabled, label + ": recorder button locked while acquiring")
	var before := bool(film.get("RecordFormalTransportLedger"))
	_key(root, KEY_L)
	_assert(bool(film.get("RecordFormalTransportLedger")) == before, label + ": L refused while acquiring")
	_assert(not bool(hud.call("toggle_recorder_configured")), label + ": toggle API refused while acquiring")

	var frames := 0
	while not bool(film.get("ProbeViewAvailable")) and frames < TIMEOUT_FRAMES:
		await process_frame
		frames += 1
	_assert(bool(film.get("ProbeViewAvailable")), label + ": acquisition sealed (frames=%d)" % frames)
	await process_frame
	hud.call("_refresh")
	var expected := "recorded" if record_during_acquisition else "not_recorded"
	_assert(hud.call("sealed_ledger_state") == expected, label + ": sealed ledger state is " + expected)
	_assert(bool(film.get("SealedFormalTransportLedgerAvailable")) == record_during_acquisition, label + ": camera status matches")

	# Configured and sealed are independent after sealing.
	_assert(bool(hud.call("toggle_recorder_configured")), label + ": toggle allowed after sealing")
	_assert(bool(film.get("RecordFormalTransportLedger")) != record_during_acquisition, label + ": configured flipped")
	hud.call("_refresh")
	_assert(hud.call("sealed_ledger_state") == expected, label + ": sealed state unchanged by toggling the configuration")
	var ledger_label := hud.get_node("Margin/Vbox/RecorderRow/LedgerLabel") as Label
	_assert(ledger_label.text.find("NOT recorded" if not record_during_acquisition else "recorded") >= 0, label + ": ledger label shows sealed state")
	_assert(button.text.find("ON" if not record_during_acquisition else "OFF") >= 0, label + ": button shows the new configured state")

	root.queue_free()
	for _i in 4:
		await process_frame
