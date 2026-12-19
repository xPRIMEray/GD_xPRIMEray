# M3 slice 1: Gallery H2 identity measurement (new, UNQUALIFIED)

Driver `hud_identity_history.U.v1`, H2 (direct Gallery), compared with Codex's recorded base H2 (`codex_visual_r0_qualification_20261218_124105/identity_runs2/base_H2`).
Runs: `W:\xPRIMEray_diag\m3_resume_20261218\runs\` (`m3head_H2`, `m3hud_H2`, `hoist_H2`, `gb2_*`).

| Candidate | K1 | K2 | K3 |
|---|---|---|---|
| Visual R0 fixed `144330b6` (procedural) | equal | equal | equal |
| M3 HEAD `dc532a81` (authored scenes) | **geometry_sha256 and spatial_sha256 differ**; film, queries, contacts, policy, seal equal | 2 protected paths (the boundary volumes, under the new `PortalBoundaries` holder) | differ, 24 distinct offsets, epoch 3410266122 -> 199554164 |
| M3 + HUD (scratch) | same as M3 HEAD | same | same |
| scratch: boundaries hoisted to the old path | same two hashes differ | equal | differ |

## Cause of the K1 geometry/spatial hash change
`SpatialSnapshotBuilder` builds `CanonicalPrimitiveId = "<CollisionShape3D path>#<ordinal>"` from node names. The procedural builder left 11 shapes
unnamed, so their ids were engine auto-names (`@CollisionShape3D@3` ... `@CollisionShape3D@18`, which depend on construction history). The authored scenes carry stable
names (`CollisionShape3D`, `CollisionShape3D2`, ...). Godot rejects `@` in node names, so authored scenes cannot reproduce the old ids.
Exact-bit comparison (`tools/geometry_bits.gd`, `gb_*`/`gb2_*`): all 22 fixture bodies and 25 shapes have byte-identical transforms, shape sizes/radii and layers;
only the 11 shape paths differ. So geometry content is unchanged; the hashes differ because the ids are renamed.

This was not stated in my earlier M3 report, which claimed film/frame equality and "no identity claim". Correction: **M3 slice 1 changes two K1 hashes for the
Gallery by renaming canonical primitive ids.** It does not pass the strict H2 K1/K2/K3 as written.

## Options for the operator / Codex
A. Accept the stable-name ids as a documented, reviewed change of the Gallery's frozen geometry reference (new reference hashes), with K3 re-baselined.
B. Keep the Gallery's world procedural (revert slice 1 for the Gallery) and only author what is outside the frozen geometry (lights, rings, labels).
C. Make the 11 shapes' names reproduce the old ids at load time in code (defeats editability; not recommended).
