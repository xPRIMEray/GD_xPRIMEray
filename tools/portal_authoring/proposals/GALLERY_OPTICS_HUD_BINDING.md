# Plan: bind the shared Optics HUD in the Hanging Portal Gallery (NOT APPLIED, waits for Visual R0 on main)

Patch: `gallery_optics_hud_binding.patch` (controller + acceptance test, applies cleanly to M3 `dc532a81`).
It needs the Visual R0 interface: `UI/OpticalWorkbenchHud.{gd,tscn}`, `Transport/FilmController.gd`, `GrinFilmCamera.cs`
(candidate `144330b6` on `claude/visual-r0`). I did not merge or copy those files into this branch.

Verified in a scratch copy (R0 interface patch applied on top of M3, W: only), windowed and headless:
* HUD composed at the end of the Gallery `_ready` (after every protected node exists; same rule as the Workbench K3 repair).
* Bound only by NodePath to the existing `GrinFilmCamera`, `RayBeamRenderer`, `FilmController`; `field_dial_path` empty (optional; the Gallery has no dial).
  Acceptance (165 checks, was 160) asserts one HUD, shared script, identity of the three bound nodes, hidden at explore level.
* Visible only at the instrument level (`H`), bottom-right, 300x252 at 1152x648 logical: no overlap with truth panel, instrument card or film plate.
  `test_gallery_presentation_levels` PASS (max_card_height 252, min_film_clearance 44), V0 headless 3/3 PASS.
  Screenshot: `W:\xPRIMEray_diag\m3_resume_20261218\gallery_instrument_hud_PROBE.png`.

## Decisions needed (not guessed)
1. **Pointer interaction.** The Gallery keeps the mouse captured (`TransportChamberPlayer`); the HUD's buttons, profile popup and SpinBox cannot be clicked
   there, only read. Options: (a) read-only display now; (b) a cursor-release key; (c) leave interaction to the Workbench. Nothing was invented.
2. **Registry.** The HUD-CANON registry must be regenerated after the Gallery controller changes (and will textually conflict with Visual R0's regeneration).
3. **Identity.** Re-measure H2 K3 on the final candidate; see `GALLERY_IDENTITY_FINDINGS.md` for the baseline already shifted by authoring.
