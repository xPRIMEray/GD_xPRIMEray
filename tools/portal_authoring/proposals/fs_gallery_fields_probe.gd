extends SceneTree

func _snapshot(n: Node) -> Dictionary:
	var d := {"name": str(n.name), "transform": str(n.transform), "groups": []}
	var gs: Array = []
	for g in n.get_groups():
		if not str(g).begins_with("_"):
			gs.append(str(g))
	gs.sort()
	d["groups"] = gs
	for p in n.get_property_list():
		var nm := str(p["name"])
		if nm.is_empty() or nm[0] != nm[0].to_upper() or nm[0] == nm[0].to_lower():
			continue
		if int(p["usage"]) & 4096 == 0:
			continue
		d[nm] = str(n.get(nm))
	return d

func _initialize() -> void:
	var gal: Node = (load("res://Experiences/SuspendedPortalGallery.tscn") as PackedScene).instantiate()
	root.add_child(gal)
	await process_frame
	await process_frame
	var fields := get_nodes_in_group("field_sources")
	print("FIELDS ", fields.size())
	var holder := Node3D.new()
	holder.name = "PortalFields"
	var before := []
	for f in fields:
		before.append(_snapshot(f))
		var c: Node = f.duplicate(Node.DUPLICATE_USE_INSTANTIATION | Node.DUPLICATE_GROUPS | Node.DUPLICATE_SCRIPTS | Node.DUPLICATE_SIGNALS)
		holder.add_child(c)
		c.owner = holder
		for g in c.get_groups():
			if not str(g).begins_with("_"):
				c.remove_from_group(g)
				c.add_to_group(g, true)
	var ps := PackedScene.new()
	print("PACK ", ps.pack(holder))
	print("SAVE ", ResourceSaver.save(ps, "user://portal_fields.tscn"))
	var back: Node = (load("user://portal_fields.tscn") as PackedScene).instantiate()
	var ok := true
	for i in before.size():
		var a: Dictionary = before[i]
		var b := _snapshot(back.get_child(i))
		for k in a:
			if str(a[k]) != str(b.get(k)):
				ok = false
				print("DIFF ", a["name"], " ", k, " ", a[k], " -> ", b.get(k))
		print("COMPARED ", a["name"], " props=", a.size())
	print("FIELD_ROUNDTRIP ", "PASS" if ok else "FAIL")
	quit(0)
