extends SceneTree

## M3 save/reload round trip for every authored Hanging Portal scene.
##
## What the Godot editor does on "Save Scene" is reproduced with the same engine calls: instantiate the authored
## PackedScene, pack the live node tree (PackedScene.pack), write it with ResourceSaver, load the written file and
## instantiate again. The node/resource signature (class, script, groups, every STORAGE property, nested resources,
## shader parameters) of the first and second instantiation must be equal. A property the editor would drop on save
## (for example the FieldSource3D storage-flag defect) shows up as a difference here.
##
## This is NOT the editor GUI: it does not open the scene dock, move a node or press Ctrl+S. Run WITHOUT --headless
## (headless returns null shader parameters, which would make the colour comparison vacuous).
##
## Usage: Godot --path <root> --script res://Tests/PortalQualification/HangingPortalSaveReloadRoundTrip.gd -- [--out=<dir>]

const LIB := preload("res://Tests/PortalQualification/GallerySignatureLib.gd")
const AUTHORING_ROOT := "res://Experiences/Authoring/"
const SCENES := [
	"GalleryLighting", "DiagnosticChamber", "DestinationChamber", "DiagnosticGeometryZoo",
	"SuspendedPortalSupport", "PortalSystem", "PortalBoundaries", "DecorativeFieldRings",
]
const OPTIONAL := ["PortalFields"]

var _checks := 0
var _failed := 0
var _out := ""


func _check(label: String, ok: bool, detail: String = "") -> void:
	_checks += 1
	if not ok:
		_failed += 1
		print("FAIL ", label, " ", detail)


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--out="):
			_out = arg.substr(6)
	if DisplayServer.get_name() == "headless":
		print("HANGING_PORTAL_ROUNDTRIP REFUSED headless: shader parameters are unreadable; run windowed")
		quit(3)
		return
	var tmp := "user://m3_roundtrip/"
	DirAccess.make_dir_recursive_absolute(tmp)
	var names: Array = SCENES.duplicate()
	for optional in OPTIONAL:
		if ResourceLoader.exists(AUTHORING_ROOT + optional + ".tscn"):
			names.append(optional)
	for scene_name in names:
		_round_trip(scene_name, tmp)
	print("HANGING_PORTAL_ROUNDTRIP %s checks=%d failed=%d scenes=%d display=%s" % ["PASS" if _failed == 0 else "FAIL", _checks, _failed, names.size(), DisplayServer.get_name()])
	quit(1 if _failed > 0 else 0)


func _round_trip(scene_name: String, tmp: String) -> void:
	var path := AUTHORING_ROOT + scene_name + ".tscn"
	var packed := ResourceLoader.load(path, "PackedScene", ResourceLoader.CACHE_MODE_REUSE) as PackedScene
	_check(scene_name + ":loads", packed != null)
	if packed == null:
		return
	var first := packed.instantiate()
	var sig_first := LIB.signature_of(first)
	var repacked := PackedScene.new()
	var pack_err := repacked.pack(first)
	_check(scene_name + ":pack", pack_err == OK, "err=%d" % pack_err)
	var saved := tmp + scene_name + ".tscn"
	var save_err := ResourceSaver.save(repacked, saved)
	_check(scene_name + ":save", save_err == OK, "err=%d" % save_err)
	var text := FileAccess.get_file_as_string(saved)
	_check(scene_name + ":saved_without_uid", not text.contains("uid://"))
	var reloaded := ResourceLoader.load(saved, "PackedScene", ResourceLoader.CACHE_MODE_IGNORE) as PackedScene
	_check(scene_name + ":reload", reloaded != null)
	if reloaded == null:
		first.free()
		return
	var second := reloaded.instantiate()
	var sig_second := LIB.signature_of(second)
	_check(scene_name + ":node_count", sig_first.size() == sig_second.size(), "%d vs %d" % [sig_first.size(), sig_second.size()])
	var diffs := 0
	for index in mini(sig_first.size(), sig_second.size()):
		var a: Dictionary = sig_first[index]
		var b: Dictionary = sig_second[index]
		if JSON.stringify(a, "", true) != JSON.stringify(b, "", true):
			diffs += 1
			if diffs <= 3:
				print("DIFF ", scene_name, " ", a.get("path"), " ", _first_difference(a, b))
	_check(scene_name + ":signature_equal", diffs == 0, "differing_nodes=%d" % diffs)
	# Reloading must not create a second signature after another save (idempotent).
	var again := PackedScene.new()
	again.pack(second)
	var saved2 := tmp + scene_name + "_2.tscn"
	ResourceSaver.save(again, saved2)
	_check(scene_name + ":second_save_text_equal", _without_random_ids(FileAccess.get_file_as_string(saved2)) == _without_random_ids(text))
	first.free()
	second.free()
	print("ROUNDTRIP ", scene_name, " nodes=", sig_first.size(), " diffs=", diffs)


## Godot writes a fresh random suffix on every resource id (`1_4a3fe`) on each save; the rest must be identical.
func _without_random_ids(text: String) -> String:
	var regex := RegEx.new()
	regex.compile("_[a-z0-9]{5}\"")
	return regex.sub(text, "\"", true)


func _first_difference(a: Dictionary, b: Dictionary) -> String:
	for key in a:
		if key == "props":
			for prop in a[key]:
				if JSON.stringify(a[key][prop]) != JSON.stringify(b.get(key, {}).get(prop)):
					return "prop %s: %s -> %s" % [prop, str(a[key][prop]).left(80), str(b.get(key, {}).get(prop)).left(80)]
			for prop in b.get(key, {}):
				if not a[key].has(prop):
					return "prop %s only after reload" % prop
		elif JSON.stringify(a[key]) != JSON.stringify(b.get(key)):
			return "%s: %s -> %s" % [key, str(a[key]).left(80), str(b.get(key)).left(80)]
	return "unknown"
