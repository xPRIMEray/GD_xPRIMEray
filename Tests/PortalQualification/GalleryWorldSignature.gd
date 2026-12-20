extends SceneTree
## Structural signature of the Suspended Portal Gallery world (M3 fidelity tool).
##
## Instantiates the real Gallery scene, lets it settle, and writes a deterministic
## JSON description of the authored world (node path, class, script, groups,
## stored properties, and a nested summary of every mesh, material and shape
## resource). It is passive: it only reads. Runtime-stateful rigs (player,
## renderer, film, film controller, HUD canvas) are recorded shallowly because their
## state is not authored geometry.
##
## Must run windowed (real RenderingServer): ShaderMaterial parameters read as null headless.
## Usage: godot --path <project> --script res://Tests/PortalQualification/GalleryWorldSignature.gd -- --out=<file.json>

const GALLERY_SCENE := "res://Experiences/SuspendedPortalGallery.tscn"
const SHALLOW_CHILDREN := ["TransportChamberPlayer", "RayBeamRenderer", "GrinFilmCamera", "CanvasLayer", "FilmController"]
const SKIP_PROPS := ["resource_path", "resource_name", "resource_local_to_scene", "scene_file_path", "owner", "multiplayer", "script", "metadata/_edit_lock_", "editor_description"]
const MAX_RESOURCE_DEPTH := 4


func _initialize() -> void:
	var out_path := ""
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--out="):
			out_path = arg.substr(6)
	var packed := load(GALLERY_SCENE) as PackedScene
	var gallery := packed.instantiate()
	# --authored selects the editable authored world; the default is the identity-qualified path.
	gallery.set("authored_world", OS.get_cmdline_user_args().has("--authored"))
	get_root().add_child(gallery)
	for _i in 12:
		await process_frame
	var world := gallery.get_node("SuspendedPortalGalleryWorld")
	var rows: Array = []
	_collect(world, ".", rows)
	var signature := {
		"scene": GALLERY_SCENE,
		"semantic_scene_id": str(gallery.get_meta("semantic_scene_id", "")),
		"node_count": rows.size(),
		"nodes": rows,
	}
	var text := JSON.stringify(signature, "\t", true)
	if out_path.is_empty():
		print(text)
	else:
		var file := FileAccess.open(out_path, FileAccess.WRITE)
		if file == null:
			push_error("cannot open %s" % out_path)
			quit(2)
			return
		file.store_string(text + "\n")
		file.close()
	print("GALLERY_WORLD_SIGNATURE nodes=%d sha256=%s" % [rows.size(), text.sha256_text()])
	quit(0)


## Engine auto-names (`@Class@N`) depend on construction history, so they are
## replaced by the class name with a per-parent numeric suffix, which is what an
## authored scene stores for the same unnamed children.
func _normalized_child_names(parent: Node) -> Array:
	var used := {}
	for child in parent.get_children():
		if not String(child.name).begins_with("@"):
			used[String(child.name)] = true
	var names: Array = []
	for child in parent.get_children():
		var raw := String(child.name)
		if not raw.begins_with("@"):
			names.append(raw)
			continue
		var base := raw.trim_prefix("@").get_slice("@", 0)
		var candidate := base
		var suffix := 2
		while used.has(candidate):
			candidate = "%s%d" % [base, suffix]
			suffix += 1
		used[candidate] = true
		names.append(candidate)
	return names


func _collect(node: Node, relative: String, rows: Array) -> void:
	var row := {"path": relative, "class": node.get_class()}
	var script := node.get_script() as Script
	row["script"] = script.resource_path if script != null else ""
	var shallow := relative != "." and SHALLOW_CHILDREN.has(relative.get_slice("/", 0))
	if not shallow:
		var groups: Array = []
		for group in node.get_groups():
			if not str(group).begins_with("_"):
				groups.append(str(group))
		groups.sort()
		row["groups"] = groups
		row["props"] = _stored_props(node, 0)
	rows.append(row)
	var child_names := _normalized_child_names(node)
	var index := 0
	for child in node.get_children():
		var child_path: String = child_names[index] if relative == "." else relative + "/" + child_names[index]
		_collect(child, child_path, rows)
		index += 1


func _stored_props(object: Object, depth: int) -> Dictionary:
	var result := {}
	for info in object.get_property_list():
		var usage := int(info["usage"])
		if usage & PROPERTY_USAGE_STORAGE == 0:
			continue
		var prop_name := str(info["name"])
		if SKIP_PROPS.has(prop_name):
			continue
		result[prop_name] = _norm(object.get(prop_name), depth)
	return result


func _norm(value: Variant, depth: int) -> Variant:
	match typeof(value):
		TYPE_FLOAT:
			return snappedf(float(value), 0.00001)
		TYPE_NIL, TYPE_BOOL, TYPE_INT, TYPE_STRING:
			return value
		TYPE_STRING_NAME, TYPE_NODE_PATH:
			return str(value)
		TYPE_VECTOR2, TYPE_VECTOR3, TYPE_VECTOR4, TYPE_COLOR, TYPE_QUATERNION, TYPE_VECTOR2I, TYPE_VECTOR3I, TYPE_RECT2, TYPE_PLANE, TYPE_AABB, TYPE_BASIS, TYPE_TRANSFORM3D, TYPE_TRANSFORM2D, TYPE_PROJECTION:
			return _round_text(var_to_str(value))
		TYPE_OBJECT:
			if value == null:
				return null
			if value is Node:
				return "node:" + str(value.name)
			if value is Resource:
				var path := String(value.resource_path)
				if not path.is_empty() and not path.contains("::"):
					return "ext:" + path
				if depth >= MAX_RESOURCE_DEPTH:
					return "res:" + value.get_class()
				# Read shader parameters BEFORE enumerating properties: calling
				# get_property_list() on a ShaderMaterial resets any Vector3 value
				# assigned to a Color-typed (source_color) uniform to its default.
				var params := {}
				if value is ShaderMaterial and (value as ShaderMaterial).shader != null:
					var shader_material := value as ShaderMaterial
					for uniform in shader_material.shader.get_shader_uniform_list():
						var uniform_name := str(uniform["name"])
						params["shader_parameter/" + uniform_name] = _norm_param(shader_material.get_shader_parameter(uniform_name))
				var summary := _stored_props(value, depth + 1)
				summary["__class"] = value.get_class()
				for key in params:
					summary[key] = params[key]
				return summary
			return "object:" + value.get_class()
		TYPE_ARRAY:
			var items: Array = []
			for item in value:
				items.append(_norm(item, depth))
			return items
		TYPE_DICTIONARY:
			var d := {}
			for key in value:
				d[str(key)] = _norm(value[key], depth)
			return d
		_:
			return _round_text(var_to_str(value))


## A colour uniform may legitimately be a Vector3 (procedural builders) or a
## Color (authored scenes); both are compared as the same three numbers.
func _norm_param(value: Variant) -> Variant:
	if typeof(value) == TYPE_VECTOR3:
		return "rgb(%.5f, %.5f, %.5f)" % [value.x, value.y, value.z]
	if typeof(value) == TYPE_COLOR:
		return "rgb(%.5f, %.5f, %.5f)" % [value.r, value.g, value.b]
	return _norm(value, 0)


## Rounds every decimal number in a var_to_str text to five places so float32
## text round trips through .tscn compare equal.
func _round_text(text: String) -> String:
	var regex := RegEx.new()
	regex.compile("-?\\d+\\.\\d+(?:e-?\\d+)?")
	var out := ""
	var cursor := 0
	for match in regex.search_all(text):
		out += text.substr(cursor, match.get_start() - cursor)
		var number := snappedf(float(match.get_string()), 0.00001)
		var formatted := "%.5f" % (0.0 if number == 0.0 else number)
		out += formatted
		cursor = match.get_end()
	out += text.substr(cursor)
	return out
