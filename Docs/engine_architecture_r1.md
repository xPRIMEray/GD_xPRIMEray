# Engine architecture

**Published source baseline:** [`43670561`](https://github.com/xPRIMEray/GD_xPRIMEray/commit/43670561d00d53747a4dda9d533637a159f697df). This is a conceptual control/data-flow view of reachable implementation paths, not a claim that all query modes execute simultaneously.

```mermaid
flowchart TD
  START["Godot startup"] --> WB["Observatory Workbench"]
  WB -->|"Scenes tab"| NAV["SceneNavigator"]
  GAL["Suspended Portal Gallery"] -->|"Esc return"| NAV
  NAV -->|"FilmController OFF before replacement"| FC["FilmController"]
  NAV --> WB
  NAV --> GAL
  WB -->|"After protected construction"| HUD["Shared Optics HUD"]
  GAL -->|"After protected construction"| HUD
  HUD --> FC
  HUD --> CAM["GrinFilmCamera"]
  PROFILE["Probe profiles / effective settings"] ==> CAM
  FC -->|"G"| LIVE["LIVE film scheduling"]
  FC -->|"Eligible Q request"| FORM["Formal acquisition lifecycle"]
  LIVE --> CAM
  FORM --> CAM
  SCENE["Scene fields / geometry / boundaries / portals"] ==> FIELD["Resolved field snapshots"]
  SCENE ==> LOOKUP["FieldTLAS and LIVE geometry pruning"]
  SCENE ==> SPATIAL["Frozen Formal spatial authority / witnesses"]
  FIELD ==> RAY["RayBeamRenderer: transport and boundaries"]
  CAM --> RAY
  RAY ==> CAM
  LOOKUP ==> CAM
  SPATIAL ==> CAM
  CAM ==> FILM["LIVE film presentation"]
  CAM ==> SEAL["Valid Formal seal / three Probe Views"]
  RAY -.-> REC["Optional recorder observations"]
  REC -.-> INSPECT["Workbench Pixel Life"]
  SEAL -.-> INSPECT
  SEAL -.-> EXPORT["Portable / diagnostic exports"]
  REC -.-> EXPORT
  EXPORT -.-> REACH["Offline REACH verification and comparisons"]
```

**Legend:** Solid arrows denote control and scheduling; thick arrows denote data; dotted arrows denote optional observation and export. The offline verification tools do not feed decisions back into ray integration.

## Controller responsibilities

| Component | Responsibility | Source |
|---|---|---|
| SceneNavigator | Selects between the two registered scenes, invalidating the previous film mode before replacement. | [`UI/SceneNavigator.gd`](https://github.com/xPRIMEray/GD_xPRIMEray/blob/43670561/UI/SceneNavigator.gd) |
| FilmController | Owns OFF/LIVE/SNAPSHOT transitions, Q request routing, and sealed-view selection. | [`Transport/FilmController.gd`](https://github.com/xPRIMEray/GD_xPRIMEray/blob/43670561/Transport/FilmController.gd) |
| GrinFilmCamera | Resolves effective settings, executes film acquisition and presentation, and owns request/recorder context. | [`GrinFilmCamera.cs`](https://github.com/xPRIMEray/GD_xPRIMEray/blob/43670561/GrinFilmCamera.cs) |
| FieldSource3D and field snapshots | Define configured model, shape, parameters, and resolved transport inputs. | [`FieldSource3D.cs`](https://github.com/xPRIMEray/GD_xPRIMEray/blob/43670561/FieldSource3D.cs) |
| RayBeamRenderer | Integrates ray segments and handles supported boundary and portal context. | [`RayBeamRenderer.cs`](https://github.com/xPRIMEray/GD_xPRIMEray/blob/43670561/RayBeamRenderer.cs) |
| Spatial query systems | Separate field lookup, LIVE pruning, and scoped Formal contact authority and witnesses. | [`src/XPrimeRay.Spatial/`](https://github.com/xPRIMEray/GD_xPRIMEray/tree/43670561/src/XPrimeRay.Spatial) |
| REACH tooling | Verifies declared capture files, identities, hashes, and run sequence; does not validate a scientific hypothesis by itself. | [`experiments/reach_r1b/`](https://github.com/xPRIMEray/GD_xPRIMEray/tree/43670561/experiments/reach_r1b) |

The Gallery's authored mode and the canonical procedural mode have different identities. UI creation order matters for protected runtime identity gates, so a future shared scene shell must be independently qualified.
