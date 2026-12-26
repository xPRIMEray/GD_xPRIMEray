---
title: xPRIMEray | Optical Transport Observatory
description: Explore simulated curved-ray optical transport, field models, and reproducible evidence.
---

# xPRIMEray

**A computational observatory for curved-ray optical transport.**

xPRIMEray is a Godot-based research instrument for exploring simulated gradient-index (GRIN) optical fields, tracing curved ray paths, and inspecting how configured geometry, boundaries, and transport models affect a rendered film. Its diagnostic and evidence tools help distinguish what was measured from what was visualized.

> **Scientific scope:** xPRIMEray models optical transport in configured simulated media. Its portal demonstrations are research fixtures, not a validated physical wormhole or a demonstration of general relativity.

## Explore the two published experiences

| Experience | What it provides | Entry and controls |
|---|---|---|
| **Observatory Workbench** | Default startup scene with Inspect dock, shared Optics HUD, scene selection, LIVE and eligible Formal acquisition, and Pixel Life inspection. | Open the **Scenes** tab to select the Gallery. **I** opens Pixel Life; **L** configures the recorder for the next eligible acquisition. |
| **Suspended Portal Gallery** | Interactive, simulated portal-crossing and remapping fixture with the shared Optics HUD and Gallery-specific presentation controls. | **Esc** returns to Workbench; **T** releases the cursor; **L** toggles labels; **Shift+L** configures the recorder. |

The Gallery's canonical procedural mode has bounded qualification evidence. Its opt-in editable authored mode has a **different scientific identity** and refuses the normal FilmController Formal route. The shared Optics HUD does not yet imply identical scene-level keyboard controls.

## From exploration to evidence

```mermaid
flowchart LR
  P["P: Select probe profile"] --> L["G: LIVE exploration"]
  P --> F["Q: Formal request when eligible"]
  L -->|"Leave LIVE with G first"| F
  F --> S["Completed valid seal"]
  S --> V["Outcome / Contact Events / Transport Effort"]
  S -.->|"When recorded ledger exists"| I["Pixel Life inspection"]
```

**LIVE** budgets interactive rendering and may prioritize where to sample next. Scheduling priority is not a measured value. **Formal** freezes request-owned settings and context for an eligible acquisition, then exposes its evidence only when the declared seal conditions are satisfied. Q from LIVE is refused; exit LIVE before requesting Formal. A completed seal describes the declared acquisition, not unlimited optical reach or guaranteed geometry resolution.

The three sealed Probe Views answer different questions:

- **Outcome:** how each sampled ray's acquisition ended.
- **Contact Events:** counted contact evidence, not a census of unique geometry hits.
- **Transport Effort:** configured numerical step use, not physical energy or elapsed time.

Colors are presentation mappings, not independent measurement authority. Pixel Life can show a recorded symbolic history for a selected pixel; diagnostic contact observations are not automatically qualified terminal hits.

## Engine architecture and validation

- [**How the engine fits together**](engine_architecture_r1.md): field sources, camera and probe profiles, LIVE/Formal controllers, ray integration, spatial queries, and evidence exports.
- [**Feature milestones**](feature_milestones_r1.md): nine feature families with representative published commits and bounded readiness.
- [**Validation and claim boundaries**](validation_and_scope_r1.md): what the instrument demonstrates, and what remains unqualified.
- [**Research roadmap**](research_roadmap_r1.md): DOE, a third GRIN Field Laboratory, unified navigation, optical-island experiments, and wormhole metric research.

**Documentation baseline:** published [`43670561`](https://github.com/xPRIMEray/GD_xPRIMEray/commit/43670561d00d53747a4dda9d533637a159f697df), reviewed December 25, 2026. The feature and validation pages distinguish published code, fixture-specific qualifications, experiments, and proposals. This site is not a certification of numerical or physical correctness for all scenes and models.

The earlier, longer homepage is kept as a dated [historical archive](history/homepage_pre_site_r1.md).

[Explore the source repository](https://github.com/xPRIMEray/GD_xPRIMEray)
