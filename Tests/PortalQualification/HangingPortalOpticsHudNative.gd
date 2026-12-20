extends SceneTree
## M3: native check of the Gallery's shared Optics HUD with the explicit cursor release (windowed only).
##
## H shows the instrument level, T releases the cursor, a real mouse click reaches an HUD button (pointer path, not a
## method call), T restores capture. Saves a screenshot with the HUD open. Passive: no acquisition is started.
##
## godot --windowed --resolution 1152x648 --path <project> \
##   --script res://Tests/PortalQualification/HangingPortalOpticsHudNative.gd -- --out=<dir>

const GALLERY_SCENE := "res://Experiences/SuspendedPortalGallery.tscn"

var failures: Array[String] = []
var checks := 0


func _initialize() -> void:
	if DisplayServer.get_name() == "headless":
		print("HANGING_PORTAL_OPTICS_HUD_NATIVE REFUSED headless")
		quit(3)
		return
	var out_dir := ""
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--out="):
			out_dir = arg.substr(6)
	if out_dir.is_empty():
		push_error("--out=<dir> is required")
		quit(2)
		return
	DirAccess.make_dir_recursive_absolute(out_dir)
	var gallery := (load(GALLERY_SCENE) as PackedScene).instantiate()
	get_root().add_child(gallery)
	for _i in 10:
		await process_frame
	var world := gallery.get_node("SuspendedPortalGalleryWorld")
	var hud := gallery.find_children("OpticalWorkbenchHud", "", true, false)[0] as Control
	var controller := world.get_node("FilmController")
	_assert(Input.mouse_mode == Input.MOUSE_MODE_CAPTURED, "mouse starts captured")
	await _key(KEY_H)
	await _key(KEY_T)
	_assert(Input.mouse_mode == Input.MOUSE_MODE_VISIBLE and hud.visible, "T released the cursor with the HUD shown")
	var button := hud.find_child("ExtendedBtn", true, false) as Button
	_assert(button != null and button.is_visible_in_tree(), "Extended preset button is on screen")
	var pressed := [0]
	if button != null:
		button.pressed.connect(func(): pressed[0] += 1)
		var centre := button.get_global_rect().get_center()
		_click(centre)
		await process_frame
		await process_frame
		_assert(pressed[0] == 1, "a real mouse click reached the HUD button (pressed %d times)" % pressed[0])
	await process_frame
	await process_frame
	var image := get_root().get_texture().get_image()
	var path := out_dir.path_join("gallery_optics_hud_cursor_open.png")
	_assert(image != null and image.save_png(path) == OK, "screenshot saved")
	_assert(String(controller.call("GetModeName")) == "OFF", "no acquisition was started")
	await _key(KEY_T)
	_assert(Input.mouse_mode == Input.MOUSE_MODE_CAPTURED, "T restored the capture")
	print("HANGING_PORTAL_OPTICS_HUD_NATIVE checks=%d failures=%d result=%s out=%s" % [checks, failures.size(), "PASS" if failures.is_empty() else "FAIL", out_dir])
	for failure in failures:
		print("  FAIL: ", failure)
	quit(0 if failures.is_empty() else 1)


func _click(position: Vector2) -> void:
	var motion := InputEventMouseMotion.new()
	motion.position = position
	motion.global_position = position
	Input.parse_input_event(motion)
	for pressed_state in [true, false]:
		var event := InputEventMouseButton.new()
		event.button_index = MOUSE_BUTTON_LEFT
		event.position = position
		event.global_position = position
		event.pressed = pressed_state
		event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed_state else 0
		Input.parse_input_event(event)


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


func _assert(condition: bool, message: String) -> void:
	checks += 1
	if not condition:
		failures.append(message)
