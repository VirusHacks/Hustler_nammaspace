# M0 contract decisions (approved)

**Status:** approved by the external technical orchestrator in the M0 review (M0.1, 29 Nov 2026).
**Scope:** file contracts, shared fixtures and repository structure. This record supplements [ARCHITECTURE.md](../ARCHITECTURE.md) v1.1 and does not change it. Where the two overlap, the architecture's wording stands and this record pins the details it leaves open.

How to read the tags:

- **[A]** Architecture v1.1 requirement, restated here for completeness.
- **[N]** Newly approved implementation detail: binding for all platforms.
- **[P]** Provisional: approved for now, must be verified on a real device in M2.
- **[D]** Deferred responsibility: the milestone that implements it.

Approval of one decision does not authorise changes to unrelated behaviour.

---

## D-NAV: navigation (2.5D grid A*)

Normative text: [shared/fixtures/navigation/RULES.md](../../shared/fixtures/navigation/RULES.md). Reference implementation for fixture authoring: `shared/fixtures/navigation/reference.py`.

| # | Decision | Tag |
|---|---|---|
| NAV-1 | Grid resolution 0.05 m. `grid.png` keeps its existing 8-bit meaning (> 127 walkable). | A |
| NAV-2 | Unknown space is blocked. Space outside the grid is blocked. | A / N |
| NAV-3 | Clearance = `cellSize × sqrt(d²)`, measured from the cell centre to the nearest blocked cell centre. The ring of cells just outside the grid counts as blocked. | N |
| NAV-4 | Agent radius 0.25 m. A cell is safe only when clearance is strictly greater than the radius. | A / N |
| NAV-5 | POI approach cell: clearance of at least 0.30 m. | A |
| NAV-6 | Edge clearance is the minimum of the two endpoint clearances. | N |
| NAV-7 | Eight-connected moves. Diagonal corner cutting is forbidden: both orthogonal neighbours must be safe. | A / N |
| NAV-8 | Octile heuristic `h = (dmax − dmin) × cellSize + dmin × (cellSize × √2)`. | A / N |
| NAV-9 | Cost `L × (1 + 0.5 / edgeClearance) + 2 × abs(Δv) × step`, where L is the actual horizontal length of the edge. | A |
| NAV-10 | Open-set order: f, then h, then cell index, lowest first. **Cell index = `row × width + col`** (row 0 = smallest z, col 0 = smallest x). | A / N |
| NAV-11 | IEEE-754 binary64 throughout. Expressions are evaluated in the order written in RULES.md. | N |
| NAV-12 | g (and parent) are updated only on a strictly lower score. Closed cells are never reopened. | N |
| NAV-13 | Neighbours are evaluated in the fixed order of the reference implementation: (−1,−1), (0,−1), (1,−1), (−1,0), (1,0), (−1,1), (0,1), (1,1) as (dcol, drow). | N |
| NAV-14 | Boundary comparisons use the reference implementation's 1e-9 m tolerance: safe means `c > r + 1e-9`, approach means `c ≥ 0.30 − 1e-9`, step means `Δh ≤ limit + 1e-9`. It keeps the 0.18 m stair limit inclusive and the 0.25 m radius strictly exclusive in binary64. **Explicitly approved by the orchestrator at the start of M1.** The tolerance applies **only** to these three comparisons. It is never applied to g-score updates (strict `<`), to open-set ordering (exact binary64 f, h, index) or to any other calculation. | N (approved M1) |
| NAV-15 | Route smoothing (line-of-sight string pulling) must obey the same collision, corner-cutting and height-transition rules as pathfinding. Catmull-Rom remains display-only. | A / N |
| NAV-16 | Production viewer A* and smoothing: M1. Swift `AStar.swift`: M8. Both must reproduce the shared fixtures exactly. | D |

## D-HEIGHT: height and stairs

| # | Decision | Tag |
|---|---|---|
| H-1 | `height.png` is a separate 8-bit file with the grid's size and origin. `h = origin + value × 0.02 m`. | A |
| H-2 | There is no no-data sentinel. A height value is used only where the grid is walkable. Unknown and blocked cells stay non-walkable whatever their height value. | N |
| H-3 | Outside stair areas, an edge may change height by at most `0.18 × L / 0.30`, where L is the edge's actual horizontal length: 0.05 m orthogonal, 0.0707 m diagonal. That allows 0.03 m and 0.0424 m. | N |
| H-4 | Inside stair areas, a single step's rise or descent must not exceed 0.18 m (inclusive). The exception applies only when **both** endpoints are stair-area cells. Entering or leaving a stair area uses H-3. | N |
| H-5 | A stair-area cell is a cell whose centre lies within half a cell of an `edits.json` `stairs` rect. This is the existing `rasterize_blockers` rule. | N |
| H-6 | A forbidden height transition is a **blocked edge**. Cells are never turned into obstacles because one of their edges is forbidden. Geometric clearance ignores height. | N |
| H-7 | Production floor-following, 2.5D navigation and `grid.py` height output: M4/M7. | D |

## D-CAP: capture bundle

| # | Decision | Tag |
|---|---|---|
| CAP-1 | The M0 layouts of `manifest.json`, `frames.jsonl`, `markers.jsonl` and `pois.jsonl` are approved (`shared/schemas/`). | N |
| CAP-2 | Depth: raw little-endian float32, metres (z-depth), row-major. Confidence: raw uint8 with values 0, 1, 2 only. | N |
| CAP-3 | Depth and confidence dimensions must match `manifest.depth`. File lengths must equal width × height × element size (4 for depth, 1 for confidence). | N |
| CAP-4 | Intrinsics are per frame. Transforms are column-major camera → ARKit world. Timestamps strictly increase within a bundle. | A / N |
| CAP-5 | `capture_log.csv` columns: `t,event,frameId,tracking,detail`. | N |
| CAP-6 | Bundle validation checks file counts, byte lengths, SHA-256 and cross-references (`namma bundle-check`). | N |
| CAP-7 | Synthetic bundles set `synthetic: true`. Real device artefacts (ARWorldMap, raw video) are never fabricated; synthetic fixtures list them in `omitted`. | N |
| CAP-8 | Synthetic reprojection tests prove the conversion code matches the documented conventions. They do **not** establish real-world ARKit accuracy. | N |
| CAP-9 | Native capture app (BundleWriter etc.): M3. Bundle QA gates (tracking %, frame gaps, marker overlap): M4. | D |

### D-CAP-P: provisional conventions, mandatory M2 device verification

| # | Convention | M2 verification task |
|---|---|---|
| CAP-P1 | Marker corner order TL, TR, BR, BL = marker-local (−w/2,0,−h/2), (+w/2,0,−h/2), (+w/2,0,+h/2), (−w/2,0,+h/2) | Print a marker with an asymmetric pattern. Log `ARImageAnchor.transform` and render the four corners into the captured frame. Each corner must land on the matching printed corner. |
| CAP-P2 | Marker axes: +x = image right, +z = image down, +y = normal out of the print | Same capture. Check the direction of the anchor's x/y/z axes against the print. |
| CAP-P3 | Intrinsics pixel origin = pixel corner (COLMAP convention); depth intrinsics = image intrinsics × (256/1920, 192/1440) | Project LiDAR points from `sceneDepth` into the RGB frame and measure edge alignment on a high-contrast target. Compare the corner and centre (+0.5 px) conventions and record the result in `capture-ios/SPIKES.md`. |

If any M2 check contradicts a provisional convention, the work stops and the contradiction goes to the orchestrator for review. The convention is not changed silently.

## D-POI: POIs

| # | Decision | Tag |
|---|---|---|
| POI-1 | IDs are unique, stable lowercase slugs. They never change across rebuilds. Duplicates fail validation. | A / N |
| POI-2 | `label` is the primary searchable name. `aliases`, `category` and `room` are searchable metadata. | N |
| POI-3 | **Merge precedence** (generated `pois.json` + `pois.manual.json`), in order: (1) Start from the generated list. Both files must pass their contracts. (2) Apply manual entries in file order. (3) `deleted: true` removes the id, and keeps removing it on every later rebuild because the manual file persists. Deletion wins over any other fields in the same entry. A tombstone for an unknown id is a no-op. (4) Otherwise a known id gets each **supplied** top-level field replaced. `id` never changes and nested objects (`view`, `approach`) are replaced whole. (5) An unknown id is an addition and must supply `label` and `position`. (6) Output: the surviving generated POIs in generated order, then the additions in manual-file order. Fixture: `shared/fixtures/contracts/poi-merge.json`. | N |
| POI-4 | Keyframe-anchored capture POIs keep `{keyframeId, offsetCam}`. Their world position is always recomputed from that keyframe's final pose. | A |
| POI-5 | Merge implementation (`pois.py`): M4. Editor, search and labels: M1. | D |

## D-GRID: pinned grid bounding box

| # | Decision | Tag |
|---|---|---|
| G-1 | The existing `scene.json` `grid` block (`cellSize`, `originX`, `originZ`, `width`, `height`) **is** the bounding box. There is no second representation. | N |
| G-2 | A rebuild in the same scene lineage copies all five values exactly. Any difference is an incompatible bounding-box change, reported per field (`grid_bounds_problems` / `gridBoundsProblems` / `GridMeta.boundsProblems`; fixture `shared/fixtures/contracts/grid-lineage.json`). | N |
| G-3 | `height.png` must have the grid's width and height (`validate_scene_files`). | A / N |
| G-4 | Existing scenes are unaffected: their grid block is their pinned box. | N |
| G-5 | Grid generation honouring a pinned box: M4/M7. How a lineage is identified (`scenes/<venue>/v<N>` → previous `v<N−1>`): M5 packaging. | D |

## D-ROOM: rooms and zones (project-owner decision in M1; ratified by the orchestrator at the start of M2)

During M1 the project owner chose this contract from the options presented, after the gap was reported under M1 §9.5. It extends D-POI.

| # | Decision | Tag |
|---|---|---|
| ROOM-1 | Rooms and zones are **POI records** in the existing `pois.json` / `pois.manual.json`, with `category` `"room"` or `"zone"`. There is no separate rooms file. They use the same ids, merge precedence (POI-3), search, cards and editor files. | N |
| ROOM-2 | One new **optional** POI field, `polygon`: `[[x, z], …]` in scene-world metres, at least 3 vertices, a simple polygon (no self-intersection, no repeated closing vertex). It is allowed only on `room` and `zone` records. Backward compatible. | N |
| ROOM-3 | `position` is the label anchor, as for every POI. The room approach point is resolved like any POI's (NAV-5, clearance ≥ 0.30 m), starting from `position`. | N |
| ROOM-4 | A polygon is semantic only. It is never an obstacle and never changes walkability. The existing free-text `room` field on other POIs is unchanged. The viewer links it to a room record when it equals that room's id or label; otherwise it stays plain searchable text. | N |
| ROOM-5 | Room crossings in turn instructions come from these polygons. Door crossings are not generated, because there is no reliable door data. | N |

## D-WEB: M1 web navigation parameters (ratified by the orchestrator at the start of M2)

| # | Decision | Tag |
|---|---|---|
| WEB-1 | D-ROOM is ratified. Room and zone polygons are semantic only and never physical obstacles. | N |
| WEB-2 | Web arrival radius: 0.4 m from the approach point. | N |
| WEB-3 | Web route recalculation: when more than 1 m off the route, rate-limited to one re-plan per second. | N |
| WEB-4 | Walk-me-there vertex switch: 0.16 m. Maximum blocked-route retries: 2. | N |
| WEB-5 | Label visibility range: POIs 9 m, rooms 30 m. Label occlusion for existing scenes uses layout.json walls ≥ 1.9 m. | N |
| WEB-6 | Fly-to: glide 0.35–0.75 s, fade 0.36 s. | N |
| WEB-7 | Spatial edits (`edits.json`) become authoritative only after the corresponding reconstruction grid rebuild (M4). | N |
| WEB-8 | Production height-map integration (loading `height.png`, floor-following, stairs in the player) remains M7. | D |
| WEB-9 | **Start snap, conditionally approved; safety correction approved and implemented in M3-A.1.** A route may start from a safe cell within 1 m of the player only through a **validated connector**. Candidates are the safe cells (R2) whose centres lie within `START_SNAP` = 1 m, in a fixed order: distance, then cell index. The first candidate is used whose connector passes `connectorClear`: the player's footprint under the existing collision model (the centre plus the 8 ring points at the 0.25 m agent radius, `collision.js` `RING`) is swept straight from the player's actual position to the cell centre. Every grid cell that each of the 9 point paths touches (closed squares, exact traversal, no sampling) must be walkable and inside the grid. So no blocked, unknown or out-of-grid cell is crossed, no wall is crossed, and the start is always in the player's own walkable region. The player is never moved: the connector is the route's first leg (`route.connector`). **Results:** `no-start` when no safe cell lies within 1 m; **`invalid-start`** when safe cells exist but none has a validated connector, including an unsafe starting footprint. The agent radius, A* cost, tie-breaking and shared fixtures are unchanged. **Evidence:** `viewer/tests/nav-start-snap.test.js` (10 tests). These cover an opposite-side-of-wall cell that M1 would have used, a sealed closet, an unsafe start, a valid approach, the 1 m limit, unknown cells and the grid edge, deterministic ties, and a seeded property test against an independent reference that checks `circleWalkable` along every connector and walkable-region membership. **Limit:** the full disk between ring points is not modelled; that is WEB-10. | N (corrected M3-A) |
| WEB-10 | **Known discrepancy.** A* safety is defined centre to centre (R2: clearance > 0.25 m to the nearest blocked cell centre). The legacy player collision tests an 8-point, 0.25 m circle against cell areas, so a "safe" cell can be marginal for the collision circle. Full traversability parity verification is assigned to **M7** (web, 2.5D) and **M8** (Swift / AR). The navigation engine is not rewritten in M2. | D |

## D-REPO: repository and tooling

| # | Decision | Tag |
|---|---|---|
| R-1 | Viewer modules are grouped as `src/{core,rendering,controls,nav,ui,styles}`. `src/editor/` (M1) and `src/utils/` are created only when they get real content. The final mapping is in `docs/MIGRATION.md`. | N |
| R-2 | Swift Testing is approved for macOS host tests. XCTest and iOS verification start with the Xcode project. macOS host tests are not iOS app tests. | N |
| R-3 | TypeScript `checkJs` (strict) covers every contract module and every new M1 module. The legacy modules not yet covered are listed in `docs/MIGRATION.md`. | N |

## D-M3A: M3-A decisions ratified by the orchestrator (recorded at the start of M4-A, 30 Nov 2026)

| # | Decision | Tag |
|---|---|---|
| M3A-1 | The six-frame keyframe candidate window and the 0.5 s marker-triggered window are **provisionally approved**. | P |
| M3A-2 | `mesh.ply` is written as **binary little-endian** PLY (same elements as the ASCII fixture). **Approved.** | N |
| M3A-3 | **Limited-tracking keyframes are excluded** (the app never persists them; the pipeline never reconstructs from one that is present). Tracking diagnostics (`capture_log.csv` tracking states, `tracking_change`, QA) are kept and reported. | N |
| M3A-4 | The existing configurable capture parameters and QA thresholds (M3-A §31) **remain provisional**. | P |
| M3A-5 | CAP-P1, CAP-P2 and CAP-P3 **remain unresolved** pending physical evidence (M2-B). Nothing in M4 redefines them; the pipeline keeps them in one module (`pipeline/namma/conventions.py`). | P |
| M3A-6 | WEB-9 is **approved** within the existing collision semantics. WEB-10 stays with M7/M8. | N / D |
| M3A-7 | Whether the app's recorded video satisfies the raw-video rule **remains unconfirmed** (organiser query open; the second-phone backup stays mandatory). | open |

## D-MARK: reference marker set (M4-A)

| # | Decision | Tag |
|---|---|---|
| MARK-1 | Twelve printed reference markers, ids `namma-marker-A` … `namma-marker-L`, generated deterministically by `capture-ios/markers/generate_marker.py` (the M2 approach: black border, random rectangles and circles, red top-left triangle, TL/TR/BR/BL labels; B–L add a large off-centre letter). | N |
| MARK-2 | **Marker A is unchanged**: same id, byte-identical PNG (sha256 `70b7cc7e…ceb7bc`), its M2 PDF is not rewritten. | N |
| MARK-3 | Each design is a 150 mm square on an A4 PDF with a 100 mm scale bar (10 mm ticks) and the instruction to measure the print. `capture-ios/markers/registry.json` lists ids, image names, seeds and PNG checksums; the native `MarkerRegistry.bundled` lists the same 12 (Swift test). | N |
| MARK-4 | Only marker A is enabled by default. Every enabled marker needs its **measured** width (within 50 % of the design size) before capture can start; ARKit receives only measured widths. | N |
| MARK-5 | The generator's design checks (self-correlation under the 7 other rotations/mirrors ≤ 0.60, cross-correlation with every other marker ≤ 0.60, gradient-texture share ≥ 0.02; marker A measures 0.028) are image statistics only. **They are not evidence of ARKit tracking reliability**, which needs M2-B. | P |

## D-M4A: M4-A implementation decisions (proposed; for orchestrator review)

Architecture v1.1 values are restated as [A]. Everything else is new and provisional until reviewed and, where marked, measured on device data in M4-B.

| # | Decision | Tag |
|---|---|---|
| M4A-1 | **Segments.** Segments are registered like zones (5.1), which is M6. Default policy `reference`: only the reference segment (most normal-tracking keyframes, then lowest index) is reconstructed; other segments' keyframes are excluded and listed. Policy `all` uses every segment in the session frame and the report flags it as UNREGISTERED. | P |
| M4A-2 | **Bundle QA (CAP-9).** Recomputed from the bundle: time-weighted normal tracking ≥ 0.9, depth availability ≥ 0.9, mean high-confidence share ≥ 0.5 (the M3-A phone values), longest keyframe gap within a segment ≤ 5 s, ≥ 1 marker observation, a marker revisit ≥ 30 s later. All quality **warnings**, never errors. Malformed input (structure, checksums, non-rigid poses, principal point outside the image, unreadable log rows, impossible POI offsets) is an **error** and nothing is reconstructed. | P |
| M4A-3 | **LiDAR tracks.** High-confidence depth up to 4 m [A], every 4th depth pixel, one point per 2 cm voxel (first in keyframe order), z-test `|z_pred − z_meas| ≤ max(5 cm, 3 %)` against the other keyframe's own high-confidence depth **and** its 2×2 depth neighbourhood (rejects depth edges), track length ≥ 2. Image ids = frames.jsonl position + 1 (stable). | P |
| M4A-4 | **TSDF.** Open3D voxel-block TSDF (`open3d.t` VoxelBlockGrid, CPU): 2 cm voxels [A], ≤ 4 m [A], high confidence only [A], truncation 8 cm (P). Open3D 0.20's legacy ScalableTSDFVolume integrates nothing on this platform (a dense UniformTSDFVolume given the same frames does), hence the voxel-block grid. Its depth lookup truncates the projected coordinate (pixel-corner origin, like ours), so intrinsics pass unchanged: measured on the synthetic room, floor bias +0.1 mm unchanged vs −5.6 mm with a −0.5 px shift. | P |
| M4A-5 | **Alignment (`align_arkit`).** Scale exactly 1; Y stays gravity up; floor = lowest supported upward-facing fused surface (median within 3 cm of the lowest dense band), moved to y = 0; first used camera's x, z moved to 0; yaw from the dominant fused wall normal (4θ vote, in (−45°, 45°]), floor-footprint `manhattan_yaw` only when walls are missing. Floor tilt is measured and reported, never corrected. | P |
| M4A-6 | **Grid.** Walkable = measured floor (fused upward surface within ±5 cm of the floor, P) whose 0.15–1.8 m band [A] LiDAR rays saw empty, or the walked corridor (0.35 m half-width, P, between consecutive same-segment keyframes ≤ 2 m apart, P); minus fused obstacles (≥ 3 hits in the band, P; they always win); minus splat obstacles only where LiDAR never measured the band; gaps ≤ 0.3 m filled [A]; `edits.json` blockers win over clears. Raised floors beyond ±5 cm are unknown (blocked) until the M7 height field. | P |
| M4A-7 | **Height field.** `floor_field` + `encode_height` (H-1 encoding, shared decode) are implemented and written to the work folder only; `scene.json` gets no `height` key until M7 (D-HEIGHT H-7, WEB-8). | D |
| M4A-8 | **Pinned bounds.** When `scenes/<venue>/` already holds a version, the grid copies the latest version's grid block exactly (G-2) and the report lists any geometry outside it. The full lineage rule stays M5 (G-5). | P |
| M4A-9 | **POIs.** World = keyframe final pose · offsetCam, then the scene matrix (POI-4). Approach = nearest cell reachable from the spawn's start cell (its own cell, else the nearest safe cell within 1 m) with clearance ≥ 0.30 m, centre distance then lowest index: the viewer's rule (the viewer test `scene-package.test.js` re-derives the same cells). A manual `approach` is the search target. Unreachable or unplaced POIs (keyframe excluded) **fail the build**. | P |
| M4A-10 | **Rooms.** Room/zone records are checked against D-ROOM; region suggestions (door-width 0.9 m necks, ≥ 2 m², convex hull) go to `rooms.suggested.json` for the editor and are never packaged automatically. | P |
| M4A-11 | **Training interface.** `scripts/train/gsplat_job.py` holds the only definition of the trainer flags: profile `video` = the Kaggle kernel's existing flags exactly; profile `arkit` = + `--depth-loss --pose-opt --app-opt` (MCMC, `--no-normalize-world-space`). Pose-optimisation corrections are exported (`pose_deltas.json`); the ARKit poses stay authoritative for fusion, grid and POIs. Quality gate: PSNR ≥ preview − 1 dB [A], 50 k–1.5 M Gaussians (P), loss not diverging (last-10 % median ≤ 1.5 × best window, P). A check that cannot be measured is reported as such, never as a pass. No trainer available = BLOCKED (exit 3). | P |
| M4A-12 | **Package.** Refused without a real trained splat (no substitution), with unreachable POIs, or with a file ≥ 100 MB / mobile splat > 15 MB [A]. `scene.json` `quality` holds only measured values; `ar` only with a real world map. Versions are immutable (atomic rename, read-only files); `build.json` content hash excludes itself; zip entries use fixed times. | P |
| M4A-13 | **Tape check.** ARKit runs reuse `verify-scale` with capture.json measurements, **report only**: ARKit scale is never corrected. | P |
| M4A-14 | **Dependency.** Open3D (Architecture §4) is added to the pipeline (resolved 0.20.0, with its transitive packages); no existing pinned version changed. | A |

## D-M4A-R: orchestrator ruling on D-M4A (recorded at the start of M5-A, 30 Nov 2026)

Recorded as given. Where the ruling is silent, nothing is ratified (see "Not covered" below).

| # | Ruling | Tag |
|---|---|---|
| M4AR-1 | **Reference-segment policy (M4A-1) temporarily approved until M6.** Excluded frames, segments, POIs and coverage must be reported explicitly; an incomplete capture is never published silently as a complete venue (implemented in M5-A as `build.json` `provenance.coverage` and the `partial` / `coverage-unknown` release labels, D-M5A-5). | P (until M6) |
| M4AR-2 | LiDAR track parameters (M4A-3) remain configurable and **provisional**. | P |
| M4AR-3 | **Voxel-block TSDF (M4A-4) approved. "Binary packaging" approved** (see the open question below). | N |
| M4AR-4 | Floor band and walked-corridor parameters (M4A-6) remain **provisional**. Walked corridors must not override obstacles or classify unsupported space as safe (as implemented: fused obstacles always win; the corridor seeds only measured floor). | P |
| M4AR-5 | **Grid pinning (M4A-8) applies only within the same venue and scene lineage** (D-M5A-4). | N |
| M4AR-6 | The existing training quality gate (M4A-11) remains binding. **Gate-overridden packages are development-only and can never become production releases** (D-M5A-3). | N |
| M4AR-7 | CAP-P1/P2/P3 remain provisional. | P |
| M4AR-8 | Brush failure and gsplat execution remain **unresolved**. | open |
| M4AR-9 | **M4-B PSNR comparison:** identical held-out reference images, compatible camera poses, resolution and evaluation settings. Different image sets (as in the M4-A note §12.5) are not sufficient evidence. | N |
| M4AR-10 | The raw-video eligibility limitation is preserved (M3A-7). | open |

**Not covered by the ruling (flagged, not ratified; they stay as proposed in D-M4A):**

- **M4A-2** bundle QA thresholds and the error/warning split;
- **M4A-5** `align_arkit` (floor, origin, wall-yaw rules; tilt reported, not corrected);
- **M4A-7** height field written to the work folder only until M7;
- **M4A-9** POI placement, approach rule and "unreachable POI fails the build";
- **M4A-10** room checks and suggestions (never packaged automatically);
- **M4A-11** the specific gate band (50 k–1.5 M Gaussians) and divergence rule (only the gate's binding force is ruled on);
- **M4A-12** packaging rules (refusal without a real splat, `quality` only from measured values, immutability). **Open question:** "binary packaging" in M4AR-3 could mean M4A-12 (versioned package + zip) or binary PLY (already M3A-2). M5-A builds on M4A-12 as written but does not treat it as ratified;
- **M4A-13** tape check is report-only (ARKit scale never corrected);
- **M4A-14** Open3D 0.20 dependency.

## D-M5A: M5-A static distribution, library and handoff decisions (proposed; for orchestrator review)

| # | Decision | Tag |
|---|---|---|
| M5A-1 | **One scene index.** The Architecture's `scenes/index.json` is the deployed file `<site>/scenes/index.json`, whose source is the existing `viewer/public/scenes/index.json` (legacy entries unchanged). Immutable packages stay in the repository's `scenes/<venue>/v<N>/` (package.py output). The Vite build plugin (`viewer/build/scene-packages.js`) copies the listed versions into `dist/scenes/` and writes the deployed index; there is no second index to keep in sync. | P |
| M5A-2 | **Index contract** `shared/schemas/scene-index.schema.json` + shared cases `shared/fixtures/contracts/scene-index.json` (pytest, Vitest, Swift). Legacy entries: `name`, optional `title`, `synthetic`. Versioned entries: `active` + `versions[]` (`version`, `path` = exactly `<name>/v<N>/`, `contentHash` = build.json's, `totalBytes`, `channel`, `labels`, `lineage`, `publishedAt`, optional `partialAck`, `coverage`, `ar`) + `history[]`. Versioned names are capture venue slugs (no underscore). Problem codes are shared across platforms. | P |
| M5A-3 | **Channels and labels.** Each version is `production` or `development`. Labels come from build.json provenance: `synthetic` (also when provenance is missing), `gate-failed`, `gate-overridden`, `gate-unknown`, `partial`, `coverage-unknown`. Production refuses the first four outright; `partial`/`coverage-unknown` need `--accept-partial "<reason>"` and keep the label. Production also needs a mobile splat, a grid, POIs and report.md. A production build deploys only production versions and drops a venue whose active version is development; the default must survive. A development build (`NAMMA_SCENE_CHANNEL=development`) deploys everything and marks its index `"channel": "development"`; the viewer shows a "Development build" label, and `namma release validate --dist` (production) fails on it. | P |
| M5A-4 | **Lineage (G-5).** build.json gets `lineage: {id, parent, gridPinned}`. A new version joins the latest version's lineage and must keep its grid block exactly (G-2), else packaging is refused; `--new-lineage` (`NEW_LINEAGE=1` in reconstruct.sh) starts `<venue>/L<k+1>` and turns pinning off. Release validation re-checks grid equality within each lineage. | P |
| M5A-5 | **Coverage record (M4AR-1).** `provenance.coverage`: keyframes total/used, excluded keyframes with reasons, excluded segments, recorded vs published capture POIs, failed QA gates. `complete` = no excluded segment, no unregistered segments, every recorded capture POI published. Limited-tracking keyframes are listed but alone do not make a capture partial (M3A-3). Unknown (e.g. the bundle is gone, or a package predates M5-A) is never complete. | P |
| M5A-6 | **Viewer URLs.** `?scene=<name>` opens the active version, `?scene=<name>&v=<N>` pins one (text rule `^[1-9][0-9]{0,5}$`). Scenes not in the index still open by `?scene=` from a local folder (unchanged Round 1 behaviour). Switching versions is a page load (shareable, refreshable). | P |
| M5A-7 | **Viewer integrity.** A versioned load fetches build.json and refuses a package whose venue, version or content hash differs from the index, and checks scene.json's SHA-256 against build.json when the browser offers SubtleCrypto (not on plain-http LAN origins, so not on the hotspot preview). Splats and other files are not hashed in the browser. | P |
| M5A-8 | **Deep link pinning extension.** `nammacapture://navigate?scene=<venue>&poi=<id>` plus optional `&v=<N>&hash=<contentHash>` (hash requires v); the viewer always sends both. Identifier rules and error codes: `shared/fixtures/contracts/deep-links.json`. "Navigate in AR" is offered on iPhone/iPad Safari for versioned scenes only (legacy scenes have no package); missing AR metadata is stated on the card. | P |
| M5A-9 | **Destination resolution.** Never against another version than the link names; installed content different from the link's hash = `contentMismatch` (refused). A link without a version uses the freshly fetched active version, or, offline, needs the operator's explicit choice among installed versions. A cached (old) index can offer a download but never declares a version unpublished. | P |
| M5A-10 | **Cache policy** (vercel.json): `/` and `/index.html` `no-cache`; `/assets/*` 1 year immutable; `/scenes/index.json` `no-cache`; `/scenes/<venue>/v<N>/*` 1 year immutable; other `/scenes/*` (legacy) 1 h + stale-while-revalidate (unchanged); `.spz/.ply/.arworldmap` `application/octet-stream`, `.md` `text/markdown`. Verified locally by `scripts/dev/static-serve.mjs`, which applies vercel.json; **not verified on Vercel itself** (no deployment). | P |
| M5A-11 | **App storage and transfer.** Packages live in Application Support/ScenePackages (excluded from backup, not in the Files-visible Documents). Downloads fetch build.json then each listed file from the same static URLs the browser uses (no hosted zip needed), keep partial files for resume, retry transient errors 3× (0.5/1.5/4 s), never retry a 404, verify every SHA-256 and the content hash, and install by one rename. An installed valid version is never replaced; only a damaged one is. | P |
| M5A-12 | **ZIP import limits.** Stored/deflate only; no encryption, ZIP64, multi-disk, links or special files, absolute or `..`/`.` paths, backslashes, colons, control characters, case-insensitive duplicates; ≤ 10,000 entries, each < 100 MB, total ≤ 1.5 GB; inflation past the declared size stops; CRC-32 checked; one wrapping top folder accepted. | P |
| M5A-13 | **ATS.** `NSAllowsLocalNetworking` (plain http to the local network only, for the hotspot preview) + `NSLocalNetworkUsageDescription`; every other host still needs https. | P |
| M5A-14 | The committed `demo` index entry gains `"synthetic": true` (it was already titled synthetic) so the footer labels it. | P |
| M5A-15 | **DEBUG-only Simulator hooks** (compiled out of release): `-NammaTab`, `-NammaAutoDownload`, `-NammaDownloadDelay`, `-NammaImportZip`, `-NammaSelfOpenURL`. They drive real code paths (no synthetic states); `-NammaSelfOpenURL` hands a link to iOS (`UIApplication.open`), which delivers it through `.onOpenURL` without the confirmation prompt `simctl openurl` shows. | N |

## D-M6A-R: orchestrator rulings recorded at the start of M6-A (30 Nov 2026)

Recorded as given in the M6-A brief. Where the ruling is silent, nothing is ratified (see "Not covered" below).

### On the D-M4A items left open by D-M4A-R

| # | Ruling | Tag |
|---|---|---|
| M6R-1 | **M4A-2** bundle QA thresholds (and the error/warning split) remain **provisional**. | P |
| M6R-2 | **M4A-5** `align_arkit` metric alignment **approved** (scale exactly 1, Y up, floor at 0, wall yaw; tilt reported, never corrected). | N |
| M6R-3 | **M4A-7** height-field activation remains **M7** (work-folder output only until then). | D |
| M6R-4 | **M4A-9** POI placement and the reachability gate (an unreachable or unplaced POI fails the build) **approved**. | N |
| M6R-5 | **M4A-10** room suggestions **approved as non-authoritative** (`rooms.suggested.json` for the editor only; never packaged automatically). | N |
| M6R-6 | **M4A-11** the training-gate band (50 k–1.5 M Gaussians) and divergence rule remain **provisional**; **no production override** (a gate-overridden package can never be production, as M4AR-6 / D-M5A-3 already enforce). | P |
| M6R-7 | **M4A-12** versioned ZIP packaging **approved** (immutable `scenes/<venue>/v<N>/`, `scene-<venue>-v<N>.zip`, build.json content hash, refusals). This resolves the M4AR-3 "binary packaging" question: the packaging ruling is M4A-12; **binary little-endian PLY is approved separately** (M3A-2). | N |
| M6R-8 | **M4A-13** tape verification is **report-only; no automatic rescaling** of ARKit scenes. Approved. | N |
| M6R-9 | **M4A-14** Open3D 0.20 dependency **approved**. | N |

### On the D-M5A items

| # | Ruling | Tag |
|---|---|---|
| M6R-10 | **M5A-1** one canonical scene index (`viewer/public/scenes/index.json` → `<site>/scenes/index.json`) **approved**. | N |
| M6R-11 | **M5A-8** version/hash deep links (`&v=<N>&hash=<contentHash>`) **approved**. | N |
| M6R-12 | **M5A-10** cache policies **approved**; physical hosting verification (Vercel or GitHub Pages) remains **pending** (M5-B). | N / open |
| M6R-13 | **Partial releases** require an explicit acknowledgement **and visible coverage limitations** (M5A-3 `--accept-partial`, M5A-5 coverage record). | N |
| M6R-14 | **Plain-HTTP integrity gap (M5A-7) corrected in M6-A:** scene.json is verified with a tested pure-JavaScript SHA-256 where WebCrypto is unavailable (insecure origins such as the hotspot preview); native WebCrypto stays preferred; scene.json verification is never skipped silently. | N (correction) |

### Not covered by the ruling (flagged, not ratified; they stay as proposed in D-M5A)

- **M5A-2** index contract details (field list, problem codes shared across platforms, versioned names without underscores);
- **M5A-3** channel rules beyond partial acknowledgement: the production refusal list (`synthetic`, `gate-failed`, `gate-overridden`, `gate-unknown`), the production file requirements (mobile splat, grid, POIs, report.md), the development-build index marker and `release validate --dist` failing on it;
- **M5A-4** lineage identification (`<venue>/L<k>`, `--new-lineage`, re-check within each lineage);
- **M5A-5** the definition of `complete` (extended for multi-zone coverage in M6-A; see D-M6A);
- **M5A-6** viewer URL rules (`?scene=` / `&v=` text rule, version switch by page load);
- **M5A-7** remaining viewer integrity scope (build.json identity + scene.json hash only; splats and other files are not hashed in the browser);
- **M5A-9** destination resolution (never another version; offline needs an explicit choice; cached index never says "unpublished");
- **M5A-11** app storage and transfer (Application Support, retry 3× 0.5/1.5/4 s, resume, single-rename install, never replace a valid version);
- **M5A-12** ZIP import limits;
- **M5A-13** ATS `NSAllowsLocalNetworking`;
- **M5A-14** `demo` index entry marked synthetic;
- **M5A-15** DEBUG-only Simulator hooks.

Material among these: **M5A-3** (what production refuses), **M5A-4** (lineage), **M5A-9** (which version a link may resolve to) and **M5A-12** (what the app accepts from a ZIP). They are applied as proposed and not changed in M6-A.

## D-M6A: M6-A multi-zone registration and gated refinement decisions (proposed; for orchestrator review)

Architecture v1.1 values are restated as [A]. Every other value is provisional (P) and configurable (`venue-ingest --config`, `REG_DEFAULTS` in `zones.py`, `REFINE_DEFAULTS` in `refine.py`); none was measured on a device.

| # | Decision | Tag |
|---|---|---|
| M6A-1 | **Registration units.** Every tracking segment of every zone is a unit with its own ARKit world. V = the reference segment (most normal-tracking keyframes, then lowest index) of the first zone given (`--reference` overrides). Units not connected to V are **UNRESOLVED**: their keyframes are excluded with the reason, their POIs cannot be placed (the POI gate fails), and coverage is partial (`unresolvedUnits`, `unresolvedZones`). | P |
| M6A-2 | **Segment policy default `register`** for `reconstruct.sh --bundle` (one or several zones); it replaces M4A-1's `reference` policy as M4AR-1 foresaw. `SEGMENTS=reference|all` still run the M4 path unchanged. With one zone nothing is renamed and the reference unit's poses are copied bit for bit. | P |
| M6A-3 | **Namespacing.** Several zones: keyframe ids `<zone>/<id>`, dataset images `<zone>__<file>`, camera/image ids = venue-wide position + 1 (zones in input order), marker observations `<zone>/obs-<n>`; POI ids unchanged and must be unique across the venue (POI-1). Raw records kept (`Keyframe.record`, `origin`). | P |
| M6A-4 | **Venue checks (errors):** unique `zone-<n>` ids, one venue identity, no synthetic/device mix, one depth size, one measured size per marker id (±1 mm), unique POI ids, no bundle given twice, every bundle error-free; a stage refuses a bundle whose manifest changed since ingest. | P |
| M6A-5 | **Marker estimate.** 6 points per observation (4 corners via CAP-P1/P2, centre, +10 cm along the normal so reflections are detectable); observations of one marker in one unit averaged. The transform is **gravity-preserving** (yaw + translation, closed form): both worlds are gravity-aligned ARKit worlds, so Y-up and metric scale hold by construction. Diagnostics from the unconstrained fits reject: degenerate (< 1 shared marker, no horizontal span), reflection (det < 0), Sim(3) scale outside 1 ± 0.01 [A], tilt > 2°, corner residual > 5 cm. With ≥ 3 shared markers one inconsistent marker is dropped (leave one out). Fewer than 2 shared markers is accepted but reported as weakly conditioned [A SOP: two per seam]. | P |
| M6A-6 | **Joint fit and loop closure.** All accepted constraints solved together (robust soft-L1, reference fixed), initialised along the best spanning tree; every cycle's closure error reported. An observation > 0.30 m from the other units' observations of that marker is a **conflict**: removed and refitted. | P |
| M6A-7 | **ICP** (Open3D 0.20 point-to-plane, Tukey k = 5 cm, 20/10/5 cm coarse to fine, 40 iterations per level) against the already registered units, then projected back to gravity-preserving form. Preconditions: measured overlap ≥ 3 m along the seam [A SOP] with ≥ 300 overlapping points (correspondences within 10 cm and 30° normal agreement, not bounding boxes), and conditioning (smallest eigenvalue of the normalised yaw/x/y/z point-to-plane information) ≥ 0.02. Rejected when the correction exceeds 0.30 m / 3°, tilts gravity > 2°, or makes the seam (> 2 mm) or the unit's marker residual (> 2 cm) worse. A rejected ICP keeps the marker transform ("markers only"); the unit stays registered. | P |
| M6A-8 | **Free-space contradiction (new).** After registration, a unit with > 5 % of its points lying ≥ 20 cm inside space another unit's LiDAR observed as empty (≥ 200 checked points) is **UNRESOLVED**: the geometry contradicts its marker registration (wrong or swapped ids, moved marker). Added because symmetric geometry can fit a wrong marker registration perfectly (synthetic: swapped B/C ids → 8.1 %; correct or 15 cm-drifted registrations ≤ 1.0 %). | P |
| M6A-9 | **Gate signal definitions** (Architecture 5.4 leaves them open). *Marker residual*: median over observations of a marker seen at least twice of the leave-one-out mean corner distance (each observation vs the mean of the others), every observation carried into V by its own keyframe's pose. *Seam residual*: per pair of overlapping units, the 90th percentile over keyframes that see the other unit (≥ 40 correspondences within 25 cm, normals agreeing) of each keyframe's own median point-to-plane distance, walls and floors taken separately and the worse kept; the venue value is the worst seam. A whole-cloud median was rejected: floor and ceiling dominated it and drift averaged away (1.4 mm for a 15 cm drift). The same function (`refine.signals_for_poses`) serves `venue-ingest`, the gate and the before/after comparison. | P |
| M6A-10 | **Drift gate** [A thresholds, strictly greater]: marker > 0.08 m, BA pose-delta p90 > 0.08 m, seam > 0.05 m. Not fired and BA measured: registered ARKit poses. Not fired and BA unmeasured (rejected, failed, disabled, timeout): status `incomplete` / `timeout`, **never a pass**; registered ARKit poses ship. Fired: refined poses are final only if valid and not worse than the registered poses on marker and seam residual (2 mm tolerance); otherwise `fired-fallback` / `fired-rejected`, registered ARKit poses ship. | P |
| M6A-11 | **No new release label** for a fired or incomplete drift gate (the M5 label set is a shared contract). The outcome is recorded in `build.json` `provenance.driftGate`, the report and `scene.json` `quality.seamResidualM`; Architecture 8 says the ARKit-pose version ships at T+90. Whether production should refuse `fired-fallback` is for the orchestrator. | open |
| M6A-12 | **Event clock.** T = first zone on the Mac [A 8]: `EVENT_T0` (ISO-8601 or epoch) if given, else the time of the venue's first ingest, recorded once in `<work>/event.json` and reused by every rerun; deadline T + `REFINE_DEADLINE_MIN` (90 [A]). Refinement subprocesses are bounded by it; the gate stage kills a refinement still running at the deadline. | P |
| M6A-13 | **Pose-set identity.** Every pose set has an id = source + sha256 of its canonical transforms (`arkit-registered-…`, `refined-…`, M4 `arkit-<manifest>`). colmap.json, the splat's `pose_set.json`, fuse.json, align.json, grid.json and pois_report.json record it; layout/tour/views/plan are checked through their recorded inputs. `namma poses-check` refuses any mismatch and runs before packaging. Registration transforms are snapped to 1e-12 and fused vertices read in canonical order, because Open3D's parallel code is not bit-reproducible (1e-16 noise flipped a view selection between identical runs). | P |
| M6A-14 | **Venue stages.** `refine` starts in the background right after the registered dataset and runs while `train` trains on the registered ARKit poses [A 5.4]; `drift_gate` waits (deadline), decides, writes `final.json`; `final_colmap` always rebuilds the dataset from raw observations with the final poses; `final_train` reuses the splat only if it was trained on exactly the final pose set, else retrains; every later stage reads `final.json`. Single zone keeps the 20 M4 stages unless `REFINE=colmap|off`. `UNTIL=<stage>` stops after a stage (exit 4) for interrupted-run tests. `REFINE_POSES=<file>` validates an externally computed pose set instead of running COLMAP (recorded as `imported`; used in tests with synthetic ground truth). | P |
| M6A-15 | **AR preparation.** Per zone `worldFromArkit` = scene matrix · T_V←unit of the unit holding the zone's last keyframe (a world map is saved at session end), plus every marker's pose in the scene frame, written to `<work>/ar.json`. `ar/zone-<n>.arworldmap`, `ar/markers.json` and the `scene.json` `ar` block are written **only** for zones whose bundle lists a genuine `worldmap.arworldmap`. No native relocalisation. | P |
| M6A-16 | **Viewer footer** shows what a partial version leaves out (unresolved zones and segments, unpublished places) from the index `coverage`, which now also carries `zones`, `unresolvedZones`, `unresolvedUnits` (optional fields of the existing free-form object). | P |

### Escalation E-M6A-1: COLMAP 4.2.1 has no prior-constrained bundle adjustment in the approved sequence

Probed from the installed binary (recorded in every `refinement.json`): `bundle_adjuster` has **no pose-prior term and no gauge option**; database priors are used by `spatial_matcher` for pair selection only; `point_triangulator` keeps poses fixed only with `--Mapper.fix_existing_frames 1` (its default 0 moves them); `pose_prior_mapper` is the only command with position priors and is not in the approved sequence. The sequence therefore runs **initialised from the registered ARKit poses and gauge-fixed by `model_aligner`, not prior-constrained**, and is labelled exactly so. Measured on synthetic data (non-deterministic between identical runs): clean 47-image venue: Sim(3) scale 1.0121 (rejected) in one run, 1.0 within tolerance but pose-delta p90 11.9 cm and refined poses worse (marker 0.9 → 52 mm) in another (rejected by the gate); 15 cm drift: scale 0.763 and 1.540 (rejected); a single 24-image room probe: `bundle_adjuster` 1.0214, `pose_prior_mapper` continued from the triangulated model 1.0138 (both outside 1 ± 0.01). **Decision needed:** accept that refinement is effectively unavailable until a prior-constrained BA exists (pose_prior_mapper with tuned priors, pycolmap's PosePriorBundleAdjuster, or a custom Ceres BA), or approve one of those. The gate already protects the output: no refined pose set has been accepted from COLMAP in any run.

## D-M6A-R2: orchestrator ruling on D-M6A (recorded at the start of final core development, 1 Dec 2026)

| # | Ruling | Tag |
|---|---|---|
| M6R2-1 | **Approved:** gravity-preserving registration (M6A-5), segment recovery as registration units (M6A-1/2), pose-set identity (M6A-13), rebuild-on-change (M6A-14), T+90 fallback to the registered ARKit poses (M6A-10/12), plain-HTTP integrity fix (M6R-14). | N |
| M6R2-2 | **Provisional:** ICP parameters and acceptance rules (M6A-7), the free-space contradiction rule (M6A-8), sensor conventions CAP-P1/P2/P3. | P |
| M6R2-3 | A confirmed scale inconsistency must not be bypassed through an alternate registration edge. | N |
| M6R2-4 | Single-zone and multi-zone reconstruction get equivalent refinement and quality-gate semantics. | N |
| M6R2-5 | Production publication is blocked while unresolved quality violations remain; explicit partial-coverage reporting stays. | N |
| M6R2-6 | E-M6A-1: investigate PyCOLMAP prior-constrained BA; integrate an isolated adapter only if genuine position priors, covariance, gauge handling, fixed intrinsics and metric alignment are verified; otherwise escalate. No custom Ceres. Unconstrained BA or imported ground truth is never reported as constrained BA. | N |
| M6R2-7 | The marker > 8 cm, BA p90 > 8 cm and seam > 5 cm triggers stay. Localised/temporal drift diagnostics and a provisional supplemental trigger are to be evaluated against abrupt and gradual 15 cm drift, clean data, noise and sparse overlap, without lowering global thresholds or overfitting fixtures. | N / P |

## D-M6C: M6 corrections, decisions taken in final core development (proposed; for orchestrator review)

| # | Decision | Tag |
|---|---|---|
| M6C-1 | **Scale suspects (M6R2-3).** A registration unit with a scale-rejected edge and no accepted ≥ 2-marker edge is a *scale suspect*: it cannot register through any other edge and stays UNRESOLVED (reported, excluded). | N |
| M6C-2 | **One gate semantics (M6R2-4).** Every `SEGMENTS=register` run (one zone included) uses the 25 venue stages (refine, drift_gate, final_colmap, final_train, final_gate). `SEGMENTS=reference|all` keeps the legacy 20-stage path. | N |
| M6C-3 | **Production refusal (M6R2-5).** New labels `drift-gate-failed` (fired, refinement not accepted: development only) and `drift-gate-incomplete` (incomplete / timeout: production needs an explicit acknowledgement), in Python, JS, Swift and the shared index fixture. | N |
| M6C-4 | **Prior-constrained BA (E-M6A-1 resolved, M6R2-6).** `pycolmap==4.2.1` (the official binding of the approved COLMAP) `create_pose_prior_bundle_adjuster` is used by an isolated adapter (`refine.pycolmap_prior_ba`): genuine position priors with isotropic covariance σ², intrinsics fixed, gauge by the priors, metric Sim(3) check after. It is labelled `colmap-prior-ba` / constrained only when prior residual blocks > 0. Measured on synthetic renders it **worsens** geometry (clean venue marker residual 0.9 → 42 mm) and the drift gate rejects it on clean and drifted venues; ARKit-registered poses ship. Not proven useful; kept behind the gate. | P |
| M6C-5 | **Supplemental localised trigger (M6R2-7).** `localSeamResidualM` > 0.05 m: the worst p90 seam over a run of 3 consecutive keyframes. Evaluated: gradual zone-2 ramp 5.4 cm (fires), gradual zone-3 ramp 4.8 cm (missed, recorded, not tuned to fit), clean ≤ 0.8 cm. The global 8/8/5 cm triggers are unchanged. | P |

## D-M7A: 2.5D navigation decisions (proposed; for orchestrator review)

| # | Decision | Tag |
|---|---|---|
| M7A-1 | `height.png` (uint8, same grid, `origin + value × 0.02 m`) and the scene.json `height` key are active; the floor is the lowest supported surface; gaps ≤ 0.30 m are filled; obstacles are floor-relative 0.15–1.8 m; unknown stays blocked; overlapping walkable levels and heights beyond the 5.1 m range are refused (the build fails). | N |
| M7A-2 | **WEB-10 resolution.** One conservative swept footprint everywhere: an edge needs the footprint (centre + 8 points on a 0.25 m ring, all walkable) at both cell centres and at the edge midpoint, on top of the clearance rule. The same rule is used in JS (A*, smoothing, start snapping, manual movement, auto-walk), Python (`NavGrid`) and Swift (`NavGraph`). All 19 shared fixtures stay exact (path and cost). | N |
| M7A-3 | Brush 0.3.0 fails ("early eof") on the 480×360 synthetic ray-cast datasets; it works on the 1920×1440 fixture. Recorded, not patched. | P |

## D-M8A: native AR navigation decisions (proposed; for orchestrator review)

| # | Decision | Tag |
|---|---|---|
| M8A-1 | SwiftPM target `NammaNavigation` (`NammaCapture/Navigate`): an exact port of the shared nav engine (step rule, footprint, A*, smoothing, snapping, instructions, ETA); bit-identical costs on 19/19 fixtures. | N |
| M8A-2 | Relocalisation order: markers (≥ 2 consistent = high, 1 = medium) → ARWorldMap (trusted only when the package's pose set is the registered ARKit set; with refined poses a marker must confirm) → user-assisted tap. An inconsistent marker is dropped as a conflict; tracking loss pauses guidance; an interruption discards the alignment. One ARSession. | P |
| M8A-3 | Guidance: replan when > 1.5 m off route, at most every 1 s; arrival within 0.4 m; capture is blocked while navigation runs. | P |

## D-M9A: integration decisions (proposed; for orchestrator review)

| # | Decision | Tag |
|---|---|---|
| M9A-1 | **Markers are packaged without a world map (corrects M6A-15).** `ar-prep` writes `ar/markers.json` (with the pose-set id) and `scene.json ar.markers` whenever markers were observed; `ar.zones` and `ar/<zone>.arworldmap` only for genuine world maps. Reason: native relocalisation is marker-first, and a venue whose world-map save failed must not lose it. The contract already allowed `markers` without `zones`. | N (integration correction) |
| M9A-2 | **Rehearsal stand-in splat.** `TRAINER=pointsplat` / `namma rehearsal-splat` makes one opaque point Gaussian per LiDAR point, **refused unless every input bundle is synthetic**. The PLY carries the header comment `namma-rehearsal-stand-in`; the training quality gate adds a failing `trainedModel` check for it, so such a package is always `gate-failed` (+ `gate-overridden`) and development-only. The gate's existing rules for real trainers are unchanged. | N |
| M9A-3 | **POI recovery.** A capture POI that cannot be placed is resolved only by the operator: a `pois.manual.json` tombstone, or a manual record with an explicit position. The report lists such POIs under `resolvedByManual`. (Before, the documented recovery did not clear the failure.) | N (bug fix) |
