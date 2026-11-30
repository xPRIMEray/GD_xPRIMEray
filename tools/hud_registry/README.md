# HUD control registry (offline, test/export only)

This directory is the HUD-CANON S0 tooling. Nothing here is loaded by the game:

- `tools/` carries a `.gdignore`, so Godot neither imports nor scans it, and no `.uid` files are generated.
- No production script, scene, resource or `project.godot` references this directory. `tests/` checks that.
- The Godot drivers under `godot/` run only when invoked explicitly with `--script`. They declare no `class_name` and are never part of a scene.

Presentation strings stay in their existing owning scripts. The registry describes them and checks them; it never supplies them at runtime.

## Pipeline

```
closure.py        scene closure: scripts reachable from each root scene (ext_resource, preload, load, extends,
                  C# inheritance, construction); navigation targets recorded, not descended (scene isolation)
extract.py        handler facts from source: per input (key / mouse / action / poll) and per execution path:
                  phase, press/release, echo, modifiers, state guards, propagation, calls, effect gates, anchor
crosscheck.py     independent line-level sweep that every input token in a closure script is explained by a fact
annotations.json  curated, anchored meaning: contexts, state-atom truth table, initiator, authoritative owner,
                  invoked setter, effect gates, observables, GUI routes, acknowledged findings
build_registry.py facts + annotations -> generated/control_registry.json (deterministic; REG-ANCHOR/COVER/CONSIST/GEN)
validate.py       JSON Schema (registry_schema.json) and source-hash conformance (sha256 + git blob id)
conformance.py    help-text literals (help_surfaces.json) vs registry status (CONF-TRUTH/COMPLETE/REQUIRE/ROUTE)
literal_only.py   BND-1/BND-2 literal-only boundary for proposed R1 slice patches
runtime_check.py  compares a runtime record (godot/hud_runtime_conformance.gd) with the registry (RC-1..5, RB-1..4)
campaign.py       interleaved baseline/candidate identity campaigns (U-mode or L-mode drivers)
analyze_identity.py  K1/K2/K3 decomposition, repeatability classes, verdicts, earliest divergence
passivity.py      runtime-input equivalence of two trees (PAS-FILES/UID/CACHE/ASM/SCOPE), raw bytes;
                  DIAG-EOL lists line-ending-only differences as a diagnostic, never as part of the verdict
```

## Scope of the registry

The registry covers exactly two root scenes and their static scene closures:

- the Observatory Workbench closure (Pixel Life included, as a lazily loaded part of it);
- the Suspended Portal Gallery closure.

Navigation targets are recorded but not descended, so each closure contains only what its own scene loads. No claim of engine-wide or project-wide input coverage is made.

Four scripts outside both closures define input entry points. They are **out of scope**: they have no registry entries, and the cross-check lists them as `OUT_OF_CLOSURE` without requiring facts for them:

| Script | Status in S0 |
|---|---|
| `GrinObserveDemoHud.cs` | out of scope; not live in either scene (runtime census, RC-3) |
| `ObservatoryModeController.cs` | out of scope; not live in either scene (runtime census, RC-3) |
| `TraversalEmergenceSequencer.cs` | out of scope; not live in either scene (runtime census, RC-3) |
| `Wormhole/WormholePrototypeRig.cs` | out of scope; not live in either scene (runtime census, RC-3) |

If any of these becomes reachable from either closure, or a new root scene is brought into scope, the registry must be extended and requalified before it is relied on there.

## Commands (from the repository root)

```
python tools/hud_registry/build_registry.py . --annotations tools/hud_registry/annotations.json --out tools/hud_registry/generated/control_registry.json
python tools/hud_registry/build_registry.py . --annotations tools/hud_registry/annotations.json --check tools/hud_registry/generated/control_registry.json
python tools/hud_registry/validate.py . tools/hud_registry/generated/control_registry.json
python tools/hud_registry/extract.py . <facts.json> && python tools/hud_registry/crosscheck.py . <facts.json>
python tools/hud_registry/conformance.py . tools/hud_registry/generated/control_registry.json [--patch slice.patch]
python -W ignore::ResourceWarning tools/hud_registry/tests/test_hud_registry.py -v
```

When source changes, `build_registry.py` reports `REG-ANCHOR` for every annotation whose facts changed. Review the change first. Only then run `--refresh-anchors`, and commit the anchor diff together with the reviewed annotation.

## Godot drivers (test processes only; never mixed)

| Driver | Purpose |
|---|---|
| `godot/hud_identity_history.gd` | U-mode identity histories H1–H6. Passive: no probe objects; checkpoints read engine counters and existing instance IDs. |
| `godot/hud_allocation_ledger.gd` | L-mode diagnostic. One probe `Node` per checkpoint and per settle frame localizes allocation divergence. Compared only with L-mode runs. |
| `godot/hud_runtime_conformance.gd` | Census of input flags, gate variables and GUI connections; key, modifier and poll matrix with a propagation sink. |
| `godot/hud_layout_capacity.gd` | Pixel Life title capacity and card occlusion at the supported window sizes. |

## Limits (stated, not hidden)

- The extractor parses the handler subset used in this project: GDScript by indentation, C# by braces. Syntax it cannot reduce to literals is reported as `complex`, never guessed. The cross-check and the runtime census are the independent controls on its coverage.
- GUI-phase consumption by focused controls is not modelled statically. At this baseline no visible, focusable text field exists in Inspect, so `workbench.text_focus` is derived statically from `_keyboard_focus_blocks_shortcuts()` and the runtime check records it as skipped. This is an accepted S0 limitation. **Runtime focus tests become mandatory** as soon as any change introduces focus-sensitive behaviour: a focusable text field, a change to focus handling, or a shortcut whose effect depends on focus. Such a change cannot be qualified on static evidence alone.
- Help-text checks here are textual and headless. Any future change to an on-screen help surface (for example the S4 Pixel Life title) requires a rendered, non-headless check (HELP-RENDER-1) at **all six supported window sizes**: 1920×1080, 1600×900, 1280×720, 1152×648, 860×760 and 720×1280. Checking only 720×1280 and 1280×720 is not sufficient.
- Headless runs cannot capture the mouse, so atoms marked `environment_limited` are reported, not compared.
