extends SceneTree

const NAMES := ["transform", "ROuter", "Amp", "Enabled", "ShapeType", "Strength", "Attract", "MinRadius", "RInner", "CurveType"]

func _initialize() -> void:
	var root := Node3D.new()
	root.name = "Root"
	var f: Node3D = load("res://FieldSource3D.cs").new()
	f.name = "F"
	root.add_child(f)
	f.owner = root
	f.position = Vector3(1.5, 2.5, 3.5)
	f.set("ROuter", 7.25)
	f.set("Amp", 0.42)
	f.set("Strength", 3.0)
	var usage := {}
	for p in f.get_property_list():
		if str(p["name"]) in NAMES:
			var u := int(p["usage"])
			usage[str(p["name"])] = {"usage": u, "storage": (u & 2) != 0, "editor": (u & 4) != 0}
	for n in NAMES:
		print("USAGE ", n, " ", usage.get(n, "absent"))
	var ps := PackedScene.new()
	print("PACK_ERR ", ps.pack(root))
	var path := "user://fs_roundtrip.tscn"
	print("SAVE_ERR ", ResourceSaver.save(ps, path))
	var text := FileAccess.get_file_as_string(path)
	print("TSCN_HAS position/transform ", text.contains("transform") or text.contains("position"), " ROuter ", text.contains("ROuter = 7.25"), " Amp ", text.contains("Amp = 0.42"), " Strength ", text.contains("Strength = 3"))
	var back: Node = (load(path) as PackedScene).instantiate()
	var g: Node3D = back.get_node("F")
	print("RT_VALUES pos=", g.position, " ROuter=", g.get("ROuter"), " Amp=", g.get("Amp"), " Strength=", g.get("Strength"))
	print("RT_EQUAL ", g.position == Vector3(1.5, 2.5, 3.5) and is_equal_approx(float(g.get("ROuter")), 7.25) and is_equal_approx(float(g.get("Amp")), 0.42))
	quit(0)
