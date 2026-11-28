# Namma Space: final architecture

**Version:** 1.1 final, 29 Nov 2026
**How it was decided:** `/decide` (brainstorm → weigh → independent correctness, operations and blast-radius probes). All three probes' required changes are built in.
**Replaces:** `plan.md` v3 and `plan-v2-superseded.md` (kept only as history).
**Key constraint:** **no backend server.** The pipeline runs on the MacBook, and a cloud GPU is used only as a remote training job. The only thing deployed is the **static web viewer + scene files** (free static hosting), plus the iOS app via TestFlight. An offline copy runs on the laptop as backup.

**Why an iOS app and not Safari alone:** Safari on iPhone has no LiDAR depth, no ARKit world tracking and no WebXR AR. So capture and AR need a native app. Everything you look at (walkthrough, search, paths) runs on the web, which also works in Safari on the iPhone.

---

## 1. Summary

A LiDAR iPhone captures the venue in one ARKit session per zone and records:

- keyframes, camera poses, LiDAR depth and the raw video
- POIs that the operator drops on the spot
- observations of printed markers

The MacBook runs our existing Python pipeline, extended for ARKit data. A cloud GPU trains the Gaussian splat. The output is one **scene package**: a folder of static files with the splat, walkability grid, height map, POIs, floor plan and AR data.

The same scene package powers three demo surfaces:

| Surface | Device | Covers |
|---|---|---|
| **Desktop web** | Any laptop browser → hosted static viewer (offline backup: `vite preview` on our MacBook) | **mandatory** desktop navigation with WASD + mouse; zero install; judges can open the link themselves |
| **Mobile web** | Safari on any phone → the same URL (touch joystick, mobile splat) | web-view walkthrough, POI search, paths on the phone |
| **Navigate (AR)** | NammaCapture iOS app, ARKit + RealityKit | AR navigation bonus: live camera arrows |

The iOS app has exactly two jobs: **Capture** and **Navigate**. Its "Explore" button just opens the viewer URL in Safari.

### Decisions

| Area | Decision | Rejected | Why |
|---|---|---|---|
| Capture | ARKit + LiDAR, one session per zone, native iOS app | RoomPlan as backbone | RoomPlan turns off `sceneDepth` while it runs (Apple forums), which would force a second pass. It handles lecture halls badly (tiers, rooms > 9 m). Capture-time POIs are more accurate. |
| Poses | ARKit poses = reference frame. COLMAP only as gated bundle adjustment (BA) with ARKit pose priors. | COLMAP from scratch | Metric, gravity-aligned, never fails to register. COLMAP-only registered 2–46 % of frames in our tests. |
| Visuals | gsplat 1.5.3 (existing integration), Brush (Metal) offline fallback | Nerfstudio / Splatfacto | Same core with fewer dependencies, already measured |
| Geometry | Open3D TSDF fusion of LiDAR depth + ICP between zones | Mesh from RoomPlan | One geometry rebuilt from raw data, so it can never drift out of the splat's frame |
| Navigation | 2.5D grid A* (5 cm `grid.png` + `height.png`) | NavMesh | Matches existing collision, editable, identical results in JS and Swift, handles raked floors |
| Backend | **None.** The pipeline is a CLI on the Mac; files move by AirDrop / USB | FastAPI + PostGIS + object storage | A backend would only be a remote control for the pipeline. Nothing scored needs it, and it's one more thing to fail during the live demo. |
| Frontend | Existing Vite + vanilla JS + three.js 0.180 + Spark 2.3.1, JSDoc + `checkJs` types | Next.js + R3F | Works now, about 98 tests; a rewrite earns no points |
| Hosting | **Static only:** viewer build + scene files on Vercel (already set up) or GitHub Pages. It's also the Round 2 `LIVE_WEB_APP` link. Offline backup: `vite preview` on the laptop. | Hosted services with servers | Free, nothing to keep running, and judges get a link to click |
| App distribution | TestFlight (paid Apple Developer Program) | Free signing | Free builds expire after 7 days |
| AR | Native iOS, marker relocalisation → per-zone ARWorldMap → "tap where you are" | WebXR | WebXR AR doesn't run on iOS Safari |
| Fallback | Tier 2: non-LiDAR iPhone (ARKit poses, grid from the splat). Tier 3: any phone video through the existing COLMAP pipeline | — | "Ordinary smartphone" path, honestly labelled |

### Invariants (rules that never break)

1. **One world frame, decided once.** Every spatial artefact is recomputed from per-keyframe raw data plus the final poses. Nothing is converted between frames after the fact.
2. **Contracts stay backward compatible.** `scene.json` stays at `"version": 1` with only new optional fields. `grid.png` keeps its exact meaning. Old scenes keep loading.
3. **Unknown = blocked.** Only space that was measured or physically walked is walkable.
4. **Offline-capable.** The hosted viewer is the main path, but every demo surface can also run with no internet: `vite preview` on the laptop over the team hotspot, and the scene package stored on the iPhone for AR. Training is the only step that needs the network, and it has a local fallback (Brush).

---

## 2. Problem-statement traceability

| Requirement | Met by |
|---|---|
| Own SOP for data collection | §8 field SOP + app QA gates |
| Smartphone only, no technical skills | Guided capture app; one command on the Mac; tier 2/3 fallbacks |
| Photorealistic 3D, no manual modelling | gsplat + LiDAR depth supervision, fully automatic |
| Zero-install desktop **or web-view** walkthrough, WASD + mouse, smooth without navigation | Hosted static viewer: desktop browser (WASD + mouse) and phone Safari (touch joystick, existing). Navigation is an overlay, so roaming never depends on it. |
| POI tagging; click rooms/zones → names | Drop POI + room polygons + `?edit` editor; click → name card |
| Search → jump straight to it | Fuse.js search → eased fly-to the POI's view pose |
| Mandatory desktop navigation: optimal paths, on the floor, avoiding obstacles | 2.5D clearance-weighted A*, floor ribbon, "walk me there" |
| Google-Maps-like guidance | Turn-by-turn steps, live re-planning, ETA |
| AR navigation (bonus) | Navigate mode on the same package, same A* |
| Round 2: live web app link, repo, raw video + `capture_log.csv`, credits, honest claims | Hosted static viewer (Vercel / GitHub Pages); app records raw video; licences in §3; integrity rule §10 |
| Round 3: new venue on site, turnaround, live demo | Zoned capture, Mac pipeline + warm cloud GPU, quality gates, offline demo surfaces |

---

## 3. Architecture

```
┌──────────────────────────────────────── NammaCapture (iOS, Swift) ────────────────────────────────────────┐
│ CAPTURE  ARWorldTracking per zone · 1920×1440 · sceneDepth + smoothedSceneDepth · mesh (hints only)       │
│          exposure/focus locked per segment · keyframes (JPEG + pose + K + depth/conf + tracking state)     │
│          raw video (AVAssetWriter) · Drop POI (keyframe-anchored) · marker observations · ARWorldMap/zone  │
│          QA gates: tracking · speed · thermal · depth coverage · frame gaps · marker overlap               │
│ NAVIGATE relocalise (marker → world map → tap) → AStar.swift on grid/height → RealityKit arrows + HUD      │
│ EXPLORE  button → opens the hosted viewer URL in Safari                                                    │
└───────────────┬───────────────────────────────────────────────────────────────────────▲────────────────────┘
   zone bundles │ AirDrop / USB-C / Files                                scene package │ AirDrop / Files /
   (zip + sha256)▼                                                       (zip, versioned)│ download from hosted URL
┌──────────────────────────────────────── MacBook (processing station) ───────────────────────────────────────┐
│ scripts/reconstruct.sh --bundle zone1 zone2 … <venue>                                                      │
│  validate → arkit_io → zones (marker guess + ICP) ─┬─► train (remote GPU job) ─► QA gate                   │
│                                                    └─► BA gate (local COLMAP, in parallel)                 │
│  → fuse (Open3D TSDF) → align → clean → grid + height (+ edits.json) → pois/rooms → tour/plan/views        │
│  → spz + spz-mobile → report → package  scenes/<venue>/v<N>/  + scene-<venue>-v<N>.zip                     │
│ viewer: `npm run edit` (editor saves to disk) · `npm run build` + static upload · `npm run preview` (offline) │
└───────┬──────────────────────────────────────────────────────────────┬──────────────────────────────────────┘
        ▼ train job (dataset zip up, raw.ply + metrics down)             ▼ static upload (viewer dist + scenes/<venue>/v<N>/)
 Remote GPU: RunPod / Modal / Kaggle running gsplat_job.py         Vercel / GitHub Pages (no server)
 offline fallback: Brush on the Mac                                  → desktop browsers (WASD) · phone Safari (touch)
```

---

## 4. Technology stack

| Layer | Choice | Licence |
|---|---|---|
| iOS app | Swift 5.10+, SwiftUI, ARKit, RealityKit, AVFoundation, iOS 17+, LiDAR device | Apple Developer Agreement |
| Web hosting | Vercel (existing `vercel.json`) or GitHub Pages: static files only; each file < 100 MB | free tier |
| App install | Paid Apple Developer Program + TestFlight (no 7-day expiry) | — |
| Pipeline | Python 3.12, uv, NumPy, SciPy, Pillow, plyfile, Open3D, PyAV, pytest | BSD / MIT / GPL-3 (plyfile) |
| Pose refinement | COLMAP 4.x | BSD-3 |
| Training | gsplat 1.5.3 `simple_trainer` (MCMC, `depth_loss`, `pose_opt`, `app_opt`, `--no-normalize-world-space`) on RunPod/Modal 4090/A100; Kaggle T4; Brush offline | Apache-2.0 |
| Compression | splat-transform → `.spz` (desktop + mobile ≤ 1.5 M Gaussians / ≤ 15 MB) | MIT |
| Viewer | Vite 7, three.js 0.180, Spark 2.3.1, Fuse.js, Vitest, `tsc --checkJs` | MIT / Apache-2.0 |
| Optional (late) | OWLv2 POI suggestions; Depth-Anything-V2-**Small** for tier 2 | Apache-2.0 |
| Not used | RoomPlan (core), Nerfstudio, NavMesh, FastAPI, PostgreSQL/PostGIS, object storage, Next.js, R3F | — |

---

## 5. The hard parts

### 5.1 Coordinate frames and alignment

| Frame | Convention |
|---|---|
| ARKit world | right-handed, +Y up (gravity), metres, origin = session start |
| ARKit camera | +X right, +Y up, looks down −Z |
| COLMAP/OpenCV camera | +X right, +Y down, looks down +Z |
| **Venue frame V** | the reference zone's ARKit world; other zones are registered rigidly into it (§5.3) |
| **Scene world (three.js)**, unchanged | Y-up, metres, floor y = 0 at the spawn; `scene.json.splat.matrix` maps V → scene (yaw + translation only) |

- **Pose conversion:** `R_cv = R_arkit · diag(1, −1, −1)`, then invert to world→camera for `images.txt`.
- **Images** stay in native landscape orientation. **Intrinsics are per frame.** Depth intrinsics are scaled to 256×192.
- **Mesh anchors** are exported with `anchor.transform` applied, after the session's final update.
- **Tracking discontinuity:** when tracking goes limited → normal, or the pose jumps more than 10 cm, the capture is split into a new **segment**, which is registered like a zone.
- **Gate before anything else:** a reprojection known-answer test. Marker corners and LiDAR points, projected through our COLMAP model, must land within 1 px.

### 5.2 Scale calibration

- **Primary:** ARKit metric scale (VIO + LiDAR).
- **Check:** markers of measured size + 2–3 tape measurements entered in the app. The report shows the error, with a target under 2 %.
- **Guard:** any COLMAP Sim3 must have scale 1 ± 0.01, or it is rejected.
- **Tier 3:** the existing camera-height + tape method.

### 5.3 Geometry fusion

1. Keyframes `{image, K, depth, confidence, pose}`, where pose comes from the **final** pose set.
2. **Zone and segment registration:**
   - **Initial guess:** a rigid transform from shared markers, averaged over several observations.
   - **Refinement:** ICP on fused LiDAR in the overlap. **The SOP requires at least 3 m of overlap.**
   - **Joint correction:** COLMAP BA across zones with ARKit priors.
   - **Test:** CI checks that every POI is reachable across seams.
3. **TSDF fusion** (Open3D, 2 cm voxels, high-confidence depth only, up to 4 m) gives `fused.ply`. This is the only metric geometry.
4. **Floor field:** RANSAC planes on horizontal surfaces; the ARKit `floor` class is only a hint. The lowest supported surface becomes each 5 cm cell's height. Gaps are filled only within 0.3 m.
5. **Obstacles:** fused surfaces 0.15–1.8 m above the local floor ∪ splat obstacles where LiDAR never measured ∪ manual blockers.
6. **Edits** go in `edits.json`: blocker lines and rectangles, clear rectangles, stair areas. They are never hand-painted, and the grid's bounding box is pinned per scene, so edits survive re-runs.

### 5.4 Drift gate and bundle adjustment

1. Training starts at once on ARKit poses (`pose_opt` handles small per-frame jitter).
2. In parallel on the Mac: pose-prior BA (`spatial_matcher` → `point_triangulator` → `bundle_adjuster`), then `model_aligner` back onto the ARKit camera centres. **The frame never moves.**
3. The gate fires only on robust signals: median marker residual over 8 cm, BA delta p90 over 8 cm, or a zone-seam residual over 5 cm.
4. When it fires: rebuild fusion, grid and POIs from the BA poses, then retrain.
5. **Day-1 hard stop:** if BA isn't ready by T+90 min, ship the ARKit-pose version, which is already consistent in itself.

### 5.5 Collision and floor-following (2.5D)

- **`grid.png`:** unchanged meaning (8-bit, white = walkable, 5 cm cells).
- **`height.png`:** a separate 8-bit file. `h = heightOrigin + value × 0.02 m`, decoded identically in JS and Swift through shared fixtures.
- **Player:** `y = floorAt(x, z) + eyeHeight`, smoothed. Without `height`, the old behaviour applies.
- **Eye height:** the median camera height above the local floor, through the existing `eye_height()` clamp (1.2–1.7 m).
- **Step rule:** at most 0.18 m of rise over 0.3 m. Stairs only inside stair areas. App-tagged overhead frames don't seed walkable cells.
- **Collision:** the existing 0.25 m circle with sub-stepping, plus the step rule.

### 5.6 POI mapping

- **Drop POI** stores `{id: slug, label, keyframeId, offsetCam}`, where `offsetCam` is the depth ray-hit at screen centre. Because it's tied to a keyframe, it follows any pose correction.
- **Rooms and zones:** polygons drawn in `?edit` or suggested from grid regions and door gaps, then named by the operator.
- **At build:**
  - snap each POI to an approach point (the nearest reachable cell with at least 0.3 m clearance)
  - add a view pose
  - fail the build if any POI is unreachable
- **IDs and edits:** IDs are stable slugs; manual edits in `pois.manual.json` win when merged.
- **Search:** Fuse.js over name, aliases, category and room.
- **Optional:** OWLv2 detections back-projected with depth become **suggested** POIs for the editor (for "3-seater sofas").

### 5.7 Navigation

- **Clearance:** distance transform; the 0.25 m agent radius is blocked.
- **A*:** 8-connected, octile heuristic, cost = length × (1 + 0.5 / clearance) + 2 × |Δh|. The step rule is enforced on edges. **Tie-breaking is deterministic:** f, then h, then cell index.
- **Smoothing:** line-of-sight string pulling inside safe cells under the step rule. Catmull-Rom is for display only.
- **Route:** turns over 30°, door and zone crossings, distance, ETA at 1.2 m/s.
- **Re-planning:** when off the path by more than 1 m (web) or 1.5 m (AR), plus every 1 s in AR.
- **Shared fixtures** (grid, height, start, goal, **expected cell path**) run in Vitest and XCTest, so web and AR routes match exactly.

### 5.8 Web delivery and the handoff to AR

- **One build serves every browser.** `viewer/dist` + `scenes/<venue>/v<N>/` are uploaded as static files. Desktop browsers get the full splat; phones get `splat-mobile.spz` automatically (existing logic) and the touch joystick.
- **Size limits:** keep every file under 100 MB (Vercel / GitHub Pages limit). The mobile splat is capped at 15 MB; check the desktop splat's size in `build.json` before uploading.
- **Caching:** scene folders are versioned (`v<N>`), so a new upload never mixes old and new files. The footer shows the scene hash so you can confirm what's live.
- **Web → AR handoff:** on a phone, a POI card shows "Navigate in AR". It's a deep link (`nammacapture://navigate?scene=<venue>&poi=<id>`) that opens the iOS app straight to that destination.
- **AR scene download:** the app downloads the scene package from the same hosted URL (or imports a zip via AirDrop when offline).
- **Offline backup:** `npm run preview` on the laptop, opened from phones over the team hotspot.

---

## 6. Modules

### 6.1 iOS app: `capture-ios/`

| Module | Responsibility |
|---|---|
| `Capture/CaptureSession.swift` | ARKit config, exposure/focus lock per segment (`configurableCaptureDeviceForPrimaryCamera`), segment splitting |
| `Capture/FrameSink.swift` | Copy buffers and release `ARFrame` at once; background encoding; keyframe selection (≥ 10 cm / 5°, sharpest by Laplacian) |
| `Capture/VideoRecorder.swift` | Raw HEVC video with presentation timestamps |
| `Capture/MarkerTracker.swift` | Printed reference images of measured size; logs every observation |
| `Capture/MeshExporter.swift` | Mesh anchors with transforms (hints only) |
| `Capture/QAHUD.swift` | Gates: tracking, speed, `thermalState`, depth coverage, frame gaps, marker overlap, coverage map. Ending a zone that fails needs an explicit override. |
| `Capture/DropPOI.swift` | Depth ray-cast, label, slug |
| `Capture/BundleWriter.swift` | Zone bundle, `manifest.json` (counts, sha256), `capture_log.csv`; share sheet |
| `Library/ScenePackages.swift` | Download a scene package from the hosted URL or import a zip (AirDrop / Files); list versions; delete old ones |
| `Library/DeepLinks.swift` | Handle `nammacapture://navigate?scene=…&poi=…` from the web viewer; the "Explore" button opens the viewer URL in Safari |
| `Navigate/Relocalizer.swift` | Markers → world map → tap fallback; computes `worldFromArkit` |
| `Navigate/AStar.swift`, `Navigate/Height.swift` | Ports passing the shared fixtures |
| `Navigate/ARRoute.swift` | RealityKit arrows, destination pin, turn HUD, re-routing |

### 6.2 Pipeline: `pipeline/namma/` (existing, extended)

| Module | Status | Responsibility |
|---|---|---|
| `bundle.py` | new | Validate manifests, checksums, tracking %, frame gaps, marker overlap |
| `frames.py` | extend | Tier 3 video path unchanged; bundle keyframe loading + timestamp check |
| `arkit_io.py` | new | COLMAP text model in V: per-frame cameras, poses, LiDAR points with **z-tested tracks** |
| `zones.py` | new | Marker guess → ICP → zone/segment transforms |
| `refine.py` | new | Pose-prior BA, `model_aligner`, gate decision |
| `fuse.py` | new | Open3D TSDF → `fused.ply` |
| `align.py` | extend | New `align_arkit()`; existing camera-height path untouched |
| `clean.py` | keep | Existing filters |
| `grid.py` | extend | Floor field, obstacles, `edits.json`, pinned bounding box, `grid.png` + `height.png`, unknown = blocked |
| `pois.py`, `rooms.py` | new | Keyframe-anchored POIs, approach/view poses, reachability; room suggestions |
| `tour.py`, `plan.py`, `views.py`, `layout.py` | keep, height-aware | Read `height.png` where they assumed y = 0 |
| `report.py` | extend | Branch on input type; tracking %, gate signals, seam residuals, tape error, PSNR/SSIM/LPIPS, reachability |
| `scene.py` | extend | Optional keys only, version 1 |
| `package.py` | new | `scenes/<venue>/v<N>/` (immutable) + `scene-<venue>-v<N>.zip` + `build.json` (hash, time, sizes) |

`scripts/reconstruct.sh`: `--bundle <zone dirs…>` alongside `--video`; resumable; `FROM=<stage>`.
`scripts/train/gsplat_job.py`: one entry point for RunPod, Modal and Kaggle, with identical flags.
- It always passes `--no-normalize-world-space`.
- It writes held-out metrics.
- **Automatic quality gate:** PSNR below the preview − 1 dB, a splat count out of band, or a diverging loss → failed.

### 6.3 Viewer: `viewer/src/` (existing, extended)

| Module | Status | Responsibility |
|---|---|---|
| `nav/clearance.js`, `nav/astar.js`, `nav/smooth.js`, `nav/route.js`, `nav/height.js` | new, pure | §5.5, §5.7 |
| `nav/pois.js`, `nav/search.js` | new, pure | Merge, snap, Fuse.js |
| `player.js` | extend | Floor-following y |
| `poi-labels.js`, `room-zones.js` | new | Labels, clickable room polygons → name card + "Go here" |
| `search-bar.js`, `transition.js`, `path-view.js` | new | Search, fly-to, height-following ribbon, walk-me-there |
| `editor/*` | new | `?edit`: POIs, room polygons, blockers/clears/stairs |
| `ar-handoff.js` | new | "Navigate in AR" button on POI cards (phones only) → app deep link |
| `scene-config.js` | extend | Optional fields; tests run against every committed scene |
| `build-info.js` | new | Footer: scene, version, content hash |
| `vite.config.js` | extend | A dev-only plugin (`npm run edit`) that writes editor saves (`pois.manual.json`, `edits.json`) into the scene folder; absent from production builds |

### 6.4 Shared: `shared/`

- `schemas/` (scene, pois, edits, bundle manifest), validated in pytest, Vitest and XCTest.
- `fixtures/` (nav paths, height PNGs, synthetic ARKit bundle).

---

## 7. Data flow and interfaces

No backend API exists. The interfaces are **file contracts**, **one CLI** and **one static upload**.

| # | Stage | Output | Where |
|---|---|---|---|
| 1 | Capture | zone bundle: `keyframes/`, `frames.jsonl`, `depth/`, `markers.jsonl`, `pois.jsonl`, `mesh.ply`, `worldmap.arworldmap`, `video.mov`, `manifest.json`, `capture_log.csv` | iPhone |
| 2 | Transfer | `data/<venue>/zone-<n>/` | AirDrop / USB-C → Mac |
| 3 | Validate, arkit_io, zones | COLMAP model in V, zone transforms, points with tracks | Mac |
| 4 | Train (immediately) | `raw.ply`, `metrics.json` | remote GPU (or Brush locally) |
| 4b | BA gate (in parallel) | refined poses, gate decision → maybe re-run 3–4 | Mac |
| 5 | Fuse, align, clean | `fused.ply`, scene matrix, `clean.ply` | Mac |
| 6 | Grid, height, POIs, rooms | `grid.png`, `grid.json`, `height.png`, `pois.json` | Mac |
| 7 | Tour, plan, views, spz, report | `tour.json`, `plan.svg`, `views/`, `splat.spz`, `splat-mobile.spz`, `report.md` | Mac |
| 8 | Package | `scenes/<venue>/v<N>/`, `scene-<venue>-v<N>.zip` | Mac |
| 9 | Edit loop | editor saves → `FROM=grid` re-run (about 1 min) → v<N+1> | Mac |
| 10 | Deploy | `npm run build` + upload `viewer/dist` and `scenes/<venue>/v<N>/` (static) | Mac → Vercel / GitHub Pages |
| 11 | Demo | Desktop and phone browsers → hosted URL; iOS app downloads the package for AR; `npm run preview` as offline backup | browsers + iPhone + Mac |

**Scene package (`scenes/<venue>/v<N>/`):**

`scene.json` · `splat.spz` · `splat-mobile.spz` · `grid.png` · `grid.json` · `height.png` · `pois.json` · `pois.manual.json` · `edits.json` · `layout.json` · `plan.svg` · `tour.json` · `views/` · `ar/zone-<n>.arworldmap` · `ar/markers.json` · `report.md` · `build.json`

**New optional `scene.json` keys:**

```json
{
  "height":  { "url": "height.png", "origin": 0.0, "step": 0.02 },
  "pois":    { "url": "pois.json" },
  "edits":   { "url": "edits.json" },
  "nav":     { "agentRadius": 0.25, "clearance": 0.30, "maxRise": 0.18, "riseWindow": 0.30 },
  "ar":      { "zones": [ { "worldMap": "ar/zone-1.arworldmap", "worldFromArkit": [16 numbers] } ],
               "markers": "ar/markers.json" },
  "quality": { "psnr": 0, "ssim": 0, "lpips": 0, "tapeErrPct": 0, "seamResidualM": 0 }
}
```

**Rollback** = point `scenes/index.json` back to the previous `v<N>` and redeploy (or open the previous zip offline). Versions are immutable.

---

## 8. Field operations (Round 3)

- **Roles:**
  - capture lead (operator + SOP)
  - data owner (transfers, pipeline, gates)
  - viewer/editor owner (annotation, desktop demo)
  - pitch lead (numbers from `report.md`)
  - **Only one person** creates scene versions.
- **SOP (printed, one page):**
  1. Walk the venue and plan zones: each ≤ 5 min, at least 3 m overlap, seams at doors or corridors.
  2. Tape down laminated markers (two per seam, plus entrances) and photograph each one.
  3. Capture zones. The HUD gates must pass; rest the phone when its thermal state is "serious".
  4. Drop POIs at every sign or named object.
  5. Take 2–3 tape measurements.
  6. AirDrop each zone as soon as it's captured.
- **Timeline gates (T = first zone on the Mac):**
  - T+15: preview splat checked
  - T+60: final training done
  - T+90: BA deadline
  - Then: annotate → package → deploy (static) → smoke-test the URL on a laptop and a phone → download the package onto both iPhones for AR → rehearse all three surfaces
- **Resilience:**
  - warm GPU instance started during capture; Kaggle backup; Brush offline
  - hotspot; 2 iPhones; backup laptop already set up
  - power banks
  - pre-recorded backup of the AR flow
- **Day 2:** re-check the markers in the morning and test relocalisation. Demo from the hosted URL; if venue wifi fails, switch to `vite preview` on the laptop over the hotspot. AR runs from the package already on the iPhone.
- **Raw-video rule:** ask through the portal's Doubt section whether the app's recording counts as "unedited from phone". The backup is a second phone filming with the Camera app at the same time.

---

## 9. Repository structure

```
namma-iit/
  capture-ios/            NammaCapture (Capture · Navigate), XCTest on shared/fixtures
  pipeline/namma/         existing stages + bundle, arkit_io, zones, refine, fuse, pois, rooms, package
  pipeline/tests/         pytest (existing ~131 + known-answer tests)
  scripts/reconstruct.sh  --bundle | --video, resumable
  scripts/train/          gsplat_job.py (RunPod / Modal / Kaggle), kaggle wrapper (existing)
  viewer/                 existing Vite app + src/nav, src/editor, new UI modules; dist/ is the static deploy
  shared/schemas/         scene, pois, edits, bundle-manifest JSON Schemas
  shared/fixtures/        nav, height, synthetic ARKit bundle
  test/sample/            small sample bundle + precomputed scene (Round 2 "test directory")
  docs/                   SOP.md v3, ARCHITECTURE.md (this file), RESULTS.md, TOOLS.md, REFERENCES.md
```

Existing paths stay where they are.

---

## 10. Build roadmap (priority order, each with exit criteria)

Tracks A (web) and B (iOS) start together. C follows the first bundle from B.

| # | Milestone | Track | Exit criteria |
|---|---|---|---|
| **M0** | Contracts & fixtures | all | Schemas; synthetic ARKit bundle; nav/height fixtures; reprojection known-answer test passes |
| **M1** | Web navigation on existing scenes | A | POI labels, room polygons, search + fly-to under 1 s, A* + ribbon + walk-me-there, `npm run edit` saves to disk; Vitest green; old scenes load |
| **M2** | Device spikes | B | 10-min capture at 1920×1440 + depth + mesh (frame rate, thermals, exposure lock, 50 m loop drift via markers); phone Safari runs the mobile splat at ≥ 30 fps on the oldest team phone. Results in `capture-ios/SPIKES.md`. |
| **M3** | Capture app v1 | B | One zone: keyframes, depth, video, Drop POI, markers, QA HUD, bundle + share |
| **M4** | ARKit pipeline | C | Home capture through `--bundle`: tape error under 2 %; PSNR beats the COLMAP-only pipeline on the same space; every POI reachable |
| **M5** | Static deploy + AR handoff | A + B | Hosted URL works on desktop and phone Safari; files < 100 MB; versioned scene folders; "Navigate in AR" deep link opens the app at the right POI; package download into the app |
| **M6** | Multi-zone + BA gate | C | 3 zones: seam residual under 5 cm; cross-zone reachability; gate fires on an injected 15 cm drift |
| **M7** | 2.5D | A + C | Stairs/auditorium test: floor-following, step rule, stair areas, ribbon on the floor |
| **M8** | AR Navigate | B | Marker relocalisation under 10 s; Swift A* matches fixtures exactly; destination error under 0.5 m on 3 routes |
| **M9** | Venue rehearsal ×2 | all | Full Round 3 simulation in a large campus building with failures injected (no GPU, missed marker, phone overheating); timings logged |
| M10 | Optional | — | OWLv2 suggestions; tier-2 non-LiDAR path tested; RoomPlan home enrichment only after M9 passes twice |

**Round 2 submission:** submit what exists: our own multi-room capture, the M1 features, and the static viewer build as `LIVE_WEB_APP` (GitHub Pages / Vercel / Drive `web_app` folder). **Integrity rule:** the abstract, video and demo claim only what this repository produced. Everything else is listed as "next steps".

---

## 11. Risks (merged from the three probes, sorted by severity then likelihood)

| # | Risk | L | S | Mitigation |
|---|---|---|---|---|
| 1 | Zones misregistered → seams, "no path" | H | H | ≥ 3 m overlap + ICP + joint BA; cross-zone reachability CI |
| 2 | Flat-only contracts on raked or tiered venues | H | H | `height.png`, floor-following, step rule, stair areas (M7) |
| 3 | Free-signed app expires before the finale | H | H | Paid program + TestFlight |
| 4 | Silent ARKit → COLMAP convention or intrinsics errors | H | H | Reprojection known-answer test in M0 |
| 5 | BA retrain moves the splat while the grid and POIs stay behind | M | H | Rebuild everything from raw data + final poses; BA never re-gauges |
| 6 | Tracking discontinuity inside a session | M | H | Segment splitting + registration |
| 7 | Thermal throttling or retained ARFrames | M-H | H | FrameSink copy/release, background encoding, thermal gate |
| 8 | Wrong depth tracks poison depth supervision | M | H | z-tested tracks + unit test |
| 9 | Training diverges or blurs unnoticed | M | H | Automatic quality gate + preview at T+15 |
| 10 | GPU unavailable or slow wifi on Day 1 | M-H | H | Warm instance, Kaggle backup, Brush offline, hotspot |
| 11 | Phone Safari can't run the splat smoothly or runs out of memory; a scene file exceeds the 100 MB hosting limit; venue wifi is down | M | M-H | M2 test; mobile splat cap (15 MB); size check in `build.json`; offline `vite preview` over the hotspot |
| 12 | Day 2 AR relocalisation fails | H | M | Laminated, photographed markers; morning check; tap fallback; recorded backup |
| 13 | Holes (glass, dark seats, beyond range) read as walkable | M | M | Unknown = blocked; trust only the camera corridor |
| 14 | Edits lost on re-run; POI IDs shift | H | M | `edits.json`, pinned bounding box, slugs, snap at build |
| 15 | JS and Swift A* diverge | H | M | Deterministic tie-breaking + exact-path fixtures |
| 16 | Locked exposure clips in mixed lighting | M | M | Re-meter per segment + `app_opt` |
| 17 | COLMAP fallback path stops working | M | M | Separate `align_arkit()`; existing tests stay green |
| 18 | People or bags captured as obstacles | M | M | Capture early; editor clear rectangles |
| 19 | `report.py` / `reconstruct.sh` hard-code COLMAP paths | H | M | Branch on input type |
| 20 | Raw-video rule interpretation | M | M | Portal Doubt query; second-phone backup |
| 21 | Judges ask "how does this scale without a server?" | M | L | The scene package is static: it can be hosted on any CDN unchanged, and the CLI can be wrapped by a job queue. Say so, and don't claim it as built. |

---

## 12. Q&A preparation

- **No RoomPlan?** It turns off depth while running, so it needs a second pass, and lecture halls break its model. Capture-time POIs are more accurate.
- **COLMAP?** Only to refine ARKit poses. It can never change the frame or the scale.
- **No server?** Every judged feature runs in the browser or on the phone from static files, served from free static hosting and also runnable offline. Scaling means putting the same packages on a CDN and wrapping the CLI in a job queue.
- **Accuracy?** From `report.md`: tape error, seam residual, gate signals, PSNR/SSIM/LPIPS, AR destination error.
- **Ordinary smartphone?** Tier 2 / tier 3 feed the same pipeline from training onwards, with lower geometric certainty, stated openly.

## 13. Credits

Apple ARKit, RealityKit, AVFoundation · gsplat · COLMAP · Open3D · PyAV · Brush · splat-transform · Spark · three.js · Vite/Vitest · Fuse.js · NumPy/SciPy/Pillow/plyfile · RunPod/Modal/Kaggle (compute) · optional OWLv2, Depth-Anything-V2-Small. Full licence table in the README.
