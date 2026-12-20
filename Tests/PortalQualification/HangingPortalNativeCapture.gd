extends SceneTree
## M3 slice 3: native visible-rendering acceptance for the authored Hanging Portal.
##
## Run WINDOWED (a real RenderingServer is required; headless returns blank
## frames). Poses the player at fixed vantage points, saves framebuffer PNGs,
## and asserts that each frame is non-blank and that the authored materials
## render: a two-tone checker on the floor, a visible portal surface, and a
## visible ring presentation that the R key can toggle. Passive: no film is
## acquired and no scientific state is changed.
##
## godot --path <project> --windowed --resolution 1280x720 \
##   --script res://Tests/PortalQualification/HangingPortalNativeCapture.gd -- --out=<dir>

const GALLERY_SCENE := "res://Experiences/SuspendedPortalGallery.tscn"
const SETTLE_FRAMES := 20

var out_dir := ""
var failures: Array[String] = []
var checks := 0
var gallery: Node
var player: CharacterBody3D
var shots := {}


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--out="):
			out_dir = arg.substr(6)
	if out_dir.is_empty():
		push_error("--out=<dir> is required")
		quit(2)
		return
	DirAccess.make_dir_recursive_absolute(out_dir)
	_run()


func _run() -> void:
	gallery = (load(GALLERY_SCENE) as PackedScene).instantiate()
	get_root().add_child(gallery)
	await _settle(SETTLE_FRAMES)
	player = gallery.call("get_player") as CharacterBody3D
	var info := RenderingServer.get_video_adapter_name()
	print("NATIVE_ADAPTER ", info, " driver=", DisplayServer.get_name(), " window=", get_root().size)
	_assert(DisplayServer.get_name() != "headless", "run must be windowed, driver=" + DisplayServer.get_name())

	# 1. Default spawn: looks down -Z at the suspended portal across the checker floor.
	await _pose(Vector3(0.0, 0.125, 7.5), 0.0)
	var spawn := await _shot("01_spawn_explore")
	_assert_not_blank(spawn, "spawn")
	_assert_checker_floor(spawn, "spawn floor")

	# 2. Close to the portal: the portal surface must contribute a distinct region.
	await _pose(Vector3(0.0, 0.125, 3.2), 0.0)
	var portal_view := await _shot("02_portal_close")
	_assert_not_blank(portal_view, "portal close")
	_assert(_region_contrast(portal_view, Rect2(0.35, 0.30, 0.30, 0.30)) > 0.02, "portal region carries image content")

	# 3. Zoo: sphere on the left, cube on the right (world-space checker materials).
	await _pose(Vector3(0.0, 0.125, 2.0), -PI / 4.0)
	var zoo_left := await _shot("03_zoo_right_cube")
	_assert_not_blank(zoo_left, "zoo left")
	await _pose(Vector3(0.0, 0.125, 2.0), PI / 4.0)
	var zoo_right := await _shot("04_zoo_left_sphere")
	_assert_not_blank(zoo_right, "zoo right")
	_assert(_mean_abs_diff(zoo_left, zoo_right) > 0.02, "left and right zoo views differ")

	# 4. Rings: R toggles the presentation-only rings and the frame changes.
	await _pose(Vector3(0.0, 0.125, 4.0), 0.0)
	var rings_on := await _shot("05_rings_on")
	_key(KEY_R)
	await _settle(4)
	var rings_off := await _shot("06_rings_off")
	_key(KEY_R)
	await _settle(4)
	_assert(_mean_abs_diff(rings_on, rings_off) > 0.001, "ring toggle changes the frame")
	var diagnostics: Dictionary = gallery.call("get_presentation_diagnostics")
	_assert(bool(diagnostics.get("rings_visible", false)), "rings restored visible after second R")

	# 5. Labels: L toggles the Label3D set.
	var labels_on := await _shot("07_labels_on")
	_key(KEY_L)
	await _settle(4)
	var labels_off := await _shot("08_labels_off")
	_key(KEY_L)
	await _settle(4)
	_assert(_mean_abs_diff(labels_on, labels_off) > 0.0005, "label toggle changes the frame")

	# 6. Beyond the portal: the destination chamber renders after a transport.
	await _pose(Vector3(0.0, 0.125, 0.4), 0.0)
	Input.action_press("move_forward")
	for _i in 120:
		await physics_frame
		if int(gallery.get("transport_application_count")) > 0:
			break
	Input.action_release("move_forward")
	await _settle(SETTLE_FRAMES)
	_assert(int(gallery.get("transport_application_count")) == 1, "walk-through produced one transport")
	var destination := await _shot("09_destination_chamber")
	_assert_not_blank(destination, "destination")
	var mean_destination := _mean_luma(destination)
	var mean_spawn := _mean_luma(spawn)
	_assert(absf(mean_destination - mean_spawn) > 0.005, "destination frame differs in tone from the gallery frame")

	var passed := failures.is_empty()
	print("HANGING_PORTAL_NATIVE_CAPTURE checks=%d failures=%d result=%s shots=%d out=%s" % [checks, failures.size(), "PASS" if passed else "FAIL", shots.size(), out_dir])
	for failure in failures:
		print("  FAIL: ", failure)
	quit(0 if passed else 1)


func _settle(frames: int) -> void:
	for _i in frames:
		await process_frame


func _pose(position: Vector3, yaw: float) -> void:
	player.call("SetLocomotionModeForTesting", "walk")
	player.global_transform = Transform3D(Basis.from_euler(Vector3(0.0, yaw, 0.0)), position)
	player.velocity = Vector3.ZERO
	await physics_frame
	await _settle(SETTLE_FRAMES)


func _key(keycode: int) -> void:
	var press := InputEventKey.new()
	press.keycode = keycode
	press.physical_keycode = keycode
	press.pressed = true
	Input.parse_input_event(press)
	var release := InputEventKey.new()
	release.keycode = keycode
	release.physical_keycode = keycode
	release.pressed = false
	Input.parse_input_event(release)


func _shot(shot_name: String) -> Image:
	await RenderingServer.frame_post_draw
	var image := get_root().get_texture().get_image()
	var path := out_dir.path_join(shot_name + ".png")
	var err := image.save_png(path)
	_assert(err == OK, "saved " + path)
	shots[shot_name] = path
	return image


func _luma(color: Color) -> float:
	return 0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b


func _mean_luma(image: Image) -> float:
	var total := 0.0
	var count := 0
	for y in range(0, image.get_height(), 4):
		for x in range(0, image.get_width(), 4):
			total += _luma(image.get_pixel(x, y))
			count += 1
	return total / maxf(1.0, float(count))


func _region_contrast(image: Image, region: Rect2) -> float:
	var x0 := int(region.position.x * image.get_width())
	var y0 := int(region.position.y * image.get_height())
	var x1 := int((region.position.x + region.size.x) * image.get_width())
	var y1 := int((region.position.y + region.size.y) * image.get_height())
	var lo := 1.0
	var hi := 0.0
	for y in range(y0, y1, 3):
		for x in range(x0, x1, 3):
			var value := _luma(image.get_pixel(x, y))
			lo = minf(lo, value)
			hi = maxf(hi, value)
	return hi - lo


func _mean_abs_diff(a: Image, b: Image) -> float:
	var total := 0.0
	var count := 0
	var width := mini(a.get_width(), b.get_width())
	var height := mini(a.get_height(), b.get_height())
	for y in range(0, height, 3):
		for x in range(0, width, 3):
			total += absf(_luma(a.get_pixel(x, y)) - _luma(b.get_pixel(x, y)))
			count += 1
	return total / maxf(1.0, float(count))


func _assert_not_blank(image: Image, label: String) -> void:
	_assert(_region_contrast(image, Rect2(0.0, 0.0, 1.0, 1.0)) > 0.15, "%s frame is not blank (contrast)" % label)
	var mean := _mean_luma(image)
	_assert(mean > 0.02 and mean < 0.98, "%s mean luminance %.3f in range" % [label, mean])


## The floor is a world-space two-tone checker; a horizontal scan across the lower
## part of the frame must alternate between two luminance levels several times.
func _assert_checker_floor(image: Image, label: String) -> void:
	var best := 0
	for row_fraction in [0.80, 0.85, 0.90, 0.95]:
		var y := int(row_fraction * image.get_height())
		var transitions := 0
		var previous := -1
		var low := 1.0
		var high := 0.0
		for x in image.get_width():
			var value := _luma(image.get_pixel(x, y))
			low = minf(low, value)
			high = maxf(high, value)
		var threshold := (low + high) * 0.5
		if high - low < 0.10:
			continue
		for x in image.get_width():
			var state := 1 if _luma(image.get_pixel(x, y)) > threshold else 0
			if previous != -1 and state != previous:
				transitions += 1
			previous = state
		best = maxi(best, transitions)
	_assert(best >= 4, "%s alternates between two tones (%d transitions)" % [label, best])


func _assert(condition: bool, message: String) -> void:
	checks += 1
	if not condition:
		failures.append(message)
