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

## Identity-preserving modes (M3, operator decision: Option B)

`SuspendedPortalGalleryController.authored_world` selects how the world is built:

- **false (default, `canonical_procedural`).** The exact historical procedural construction order of `1aab0a80`,
  including the procedural `DecorativeFieldRings`. No PackedScene is loaded during world construction: any load before
  the player/camera/renderer/film exist shifts every later ObjectDB id (the first M3 candidate failed H2 K3 this way).
  `compare_checkpoint_ids.py` checks every common checkpoint node, not only the scientific groups.
- **true (editable authored world).** Lighting, both chambers, portals and boundaries come from `Experiences/Authoring/`.
  Structurally identical (`compare_gallery_signatures.py`: 0 differences) but the instance-id epoch (K3) shifts because
  instance ids depend on every allocation made before a protected node. It is not identity-neutral.
  It is labelled `authored_k3_unqualified` in the semantic scene id (`suspended-portal-gallery-v0+authored_k3_unqualified`),
  the presentation diagnostics, the HUD text, screenshot names and capture logs. Formal acquisition cannot carry that
  identity in its evidence contract, so `FilmController.formal_refusal_reason` makes Formal/SNAPSHOT fail closed there.

The geometry zoo and suspended support are procedural in both modes: their collision shapes carry engine auto-names
(`@CollisionShape3D@N`) that feed the canonical primitive ids, and Godot rejects `@` in authored node names.
Their former authored scenes remain in history at `0efc863b`. In authored mode the boundary volumes are hoisted from
`PortalBoundaries.tscn` to the world so their K2 paths stay `/SuspendedPortalGalleryWorld/<name>`.
Tests: `HangingPortalAuthoringAcceptance.gd` (default) and `... -- --authored`; `GalleryWorldSignature.gd [--authored]`.
