# Portal authoring fidelity tools (offline, not loaded by the game)

`tools/` carries a `.gdignore`; nothing here is imported by Godot.

- `gallery_world_signature_procedural_1aab0a80.json` is the structural signature of the Suspended Portal Gallery
  world built by the **procedural** controller at base `1aab0a80`, captured windowed on the RX 6700 XT host
  (130 nodes; reproduced byte-identically on a second run).
- `compare_gallery_signatures.py` compares a signature of the current tree against it.

```
godot --path <project> --windowed --resolution 960x540 \
  --script res://Tests/PortalQualification/GalleryWorldSignature.gd -- --out=<authored.json>
python -I tools/portal_authoring/compare_gallery_signatures.py \
  tools/portal_authoring/gallery_world_signature_procedural_1aab0a80.json <authored.json>
```

The signature **must** be captured windowed. Under `--headless`, `ShaderMaterial` parameters read as null.
Reading `get_property_list()` on a `ShaderMaterial` also resets a `Vector3` assigned to a `source_color`
(`Color`-typed) uniform to the shader default, which is why the authored scenes store `Color`.
