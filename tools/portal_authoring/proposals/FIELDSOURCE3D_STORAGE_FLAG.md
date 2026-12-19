# Proposal: FieldSource3D `SetPropertyVisibility` storage-flag defect (NOT APPLIED)

Status: **proposal only**. `FieldSource3D.cs` is protected scientific code; nothing in this repository was edited.
Reader: operator and Codex. Evidence: `W:\xPRIMEray_diag\m3_resume_20261218\fs_probe\` (scratch copy; control and patched runs).

## Defect
`PropertyUsageFlags.NoEditor` and `Storage` are the same bit (2); the Inspector bit is `Editor` (4).
`FieldSource3D._ValidateProperty` ends with `SetPropertyVisibility(property, visible)`:

* `visible == true` (almost every property, including `transform`, `ROuter`, `Amp`, `Enabled`, `ShapeType`, `CurveType`):
  `usage &= ~NoEditor` clears the **Storage** bit. Scene/resource serialization (PackedScene.pack, editor Save) drops the property.
* `visible == false` (legacy controls such as `Strength`, `Attract`, `RInner`): `usage |= NoEditor` sets Storage, which hides nothing.

Control run (unpatched DLL, `fs_roundtrip.gd`): `transform` usage 0, `ROuter`/`Amp`/`Enabled`/`ShapeType` usage 4100 (no storage);
pack → save → load returns `pos=(0,0,0) ROuter=2.0 Amp=1.0`. Gallery fields: 10 property differences on 2 nodes
(`transform`, `ROuter`, `DebugVizInGame`, `DebugDrawInGame`, `AcademicReference`, ...).

Wider hazard (not only M3): 75 tracked `.tscn` files contain `FieldSource3D` nodes with hand-written `ROuter`/`Amp`. Opening and saving
any of them in the Godot editor rewrites the scene **without** those values.

## Correction (7 lines, `proposals/fieldsource3d_storage_flag.patch`)
```
visible  -> leave the engine usage untouched
hidden   -> usage &= ~Editor      (Storage kept)
```
Patched run: `transform` usage 2, `ROuter`/`Amp` 4102, legacy `Strength`/`RInner` 4098 (stored, hidden); round trip equal; the Gallery's two
fields round trip with 0 differences over 88 exported properties each, groups and transform.

## Identity and scope assessment
* No runtime field math, no allocation, no exported-property default changes; only the property-list dictionary returned to the engine.
  The `FieldSource3D` runtime path does not read `usage`. `test_field_structure_modes` (41), `test_material_cpu_bindings` (40),
  `test_probe_policy_inspector` (11), `test_gallery_presentation_levels` pass on the patched scratch build.
* It changes the DLL (new SHA-256, deterministic-build claims must be remade) and the Inspector: the legacy controls become really hidden
  until `ShowLegacyControls`, as their tooltip intends. Operator may prefer option B: keep them visible (`hidden` branch becomes a no-op).
* Saved scenes will now also store read-only derived text (`AcademicReference`, `EffectiveEquation*`). They are overwritten at runtime;
  a follow-up could mark them non-stored. Not part of this patch.
* Using the fix in M3 means the Gallery fields would be created by PackedScene instantiation (`PortalFields.tscn.proposed`) instead of
  `_make_field`. That changes allocation order, so **K3 for H2 must be re-measured**; no neutrality is claimed (AUTHOR-R1 ObjectDB +7 hold applies).
* Observed once in the scratch copy: exit-time segfault (rc 139, after PASS) in `test_gallery_presentation_levels`; two reruns clean.
  Unattributed; the unpatched build was not rerun enough to say whether it also occurs.

## Approval requested
1. Apply the patch to `FieldSource3D.cs` (option A or B), as its own commit with a K1/K2/K3 campaign.
2. Or keep the fields procedural and accept that the fields stay uneditable in the scene dock.

## Operator decision (2026-12-19) and the keep-visible variant

Decision: keep this a separate proposal; preserve the currently visible Inspector controls; do not modify protected
C# and do not add `PortalFields.tscn` in M3. `fieldsource3d_storage_flag_keep_visible.patch` is that variant (option B:
`SetPropertyVisibility` stops touching usage entirely, so the legacy controls stay visible and every property stays stored).
Checked with `git apply --check` only; unlike the first patch it has not been built or round-tripped. Neither patch is
applied in M3, and the Gallery fields remain procedural.
