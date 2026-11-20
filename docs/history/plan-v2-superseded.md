# Namma Space: Apple hybrid architecture plan (v2)

**Status:** proposed, revised 29 Nov 2026 after a `/probe` stress test
**Goal:** build the best-quality pipeline we can, so we qualify for Round 3 and win it. This plan is ordered by quality and by dependencies, not by deadline.
**Repo:** `namma-iit/` (branch: `hybrid`)

### What changed from v1 (and why)

| v1 assumption | Problem found | v2 decision |
|---|---|---|
| RoomPlan and our ARKit capture share one session and get LiDAR depth + frames together | Developers report `sceneDepth` is `nil` while RoomPlan runs ([forum 728601](https://developer.apple.com/forums/thread/728601), [808834](https://developer.apple.com/forums/thread/808834)). Only an unconfirmed workaround exists ([763400](https://developer.apple.com/forums/thread/763400)). | **Two-pass capture is the default.** Pass A: RoomPlan. Pass B: our own ARKit session (4K, depth, mesh). Single-pass becomes an optional "quick mode" only if the workaround is proven on our devices. |
| Pass B's relocalisation into pass A is good enough to use RoomPlan walls as-is | Relocalisation error can be 10–20 cm, so walls drift off the splat | **The LiDAR geometry from pass B is the truth for walls.** RoomPlan is ICP-aligned to it (ICP = automatic point-cloud alignment) and supplies semantics: room names, door positions, object categories. |
| gsplat `pose_opt` absorbs ARKit drift | It only nudges each frame (`pose_opt_lr = 1e-5`). Drift between rooms is baked into the logged poses. | **COLMAP bundle adjustment, starting from the ARKit poses, is a standard step,** then aligned back to ARKit's metric, gravity-aligned frame |
| gsplat depth loss reads LiDAR depth maps | gsplat 1.5.3 `depth_loss` only uses COLMAP points **with per-image tracks** | `arkit_io` writes tracks (each LiDAR point lists the frames it is seen in) and parser compatibility is tested |
| One intrinsics entry per resolution; exposure not handled | Autofocus changes intrinsics; auto-exposure causes brightness flicker, so splats come out soft | Exposure and focus locked in pass B. Intrinsics stored **per frame**. Appearance compensation (`app_opt`) in training. |
| Extract frames from the video by timestamp with ffmpeg | Dropped or variable-rate frames silently pair images with the wrong poses | Decode every frame with its presentation timestamp, match by nearest timestamp, assert the gap is under half a frame |
| Grid walkable area = RoomPlan floor ∩ obstacles | A door RoomPlan misses disconnects the rooms | **The camera path is always walkable** (existing rule, now explicit), plus a test that every POI is reachable |
| Training "15–25 min" | Measured: **76 min for 30k steps on a Kaggle T4** (`docs/TOOLS.md`) | Use a 4090/A100 for final-quality runs; Kaggle T4 for previews and experiments |

---

## 1. The decision in one paragraph

Apple frameworks provide **tracking, depth, room semantics and AR relocalisation**. Gaussian splats provide the **visuals**. Every space is captured in two passes with one app, NammaCapture.

- **Pass A (RoomPlan):** a fast scan giving walls, doors, windows, labelled objects and room types, plus the `ARWorldMap`.
- **Pass B (our ARKit session):** relocalised into pass A's world map. It records 4K video, per-frame poses and intrinsics, LiDAR depth and the ARKit scene mesh, with exposure and focus locked.

The pipeline then:

1. refines pass B's poses with COLMAP bundle adjustment, starting from the ARKit poses and keeping ARKit's metric, gravity-aligned frame
2. trains the splat with LiDAR points as both initialisation and depth supervision
3. ICP-aligns RoomPlan to the LiDAR geometry
4. builds the walkable grid from LiDAR mesh + splat + RoomPlan
5. generates POIs from RoomPlan semantics

The web viewer and the iOS AR mode share one coordinate frame, one grid and one POI file.

### Why this beats the current COLMAP-only pipeline

| Problem today (`docs/IMPROVEMENTS.md`) | Hybrid fix |
|---|---|
| COLMAP registered 46 % / 2 % of frames | Every frame has an ARKit pose; COLMAP only refines them, so it can't fail to register frames |
| Scale guessed from camera height | ARKit is metric |
| Floor and up-vector estimated statistically | ARKit is gravity-aligned; floor comes from the ARKit mesh's "floor" class and the RoomPlan floor |
| Noisy walls, blobby edges | LiDAR mesh "wall" class + RoomPlan wall planes |
| No POIs | RoomPlan object categories + room sections |
| White walls and low texture break tracking | ARKit fuses the IMU (motion sensors) and LiDAR; depth loss constrains textureless surfaces |
| Soft, smeared renders | 4K frames, locked exposure, per-frame intrinsics, depth supervision, BA-refined poses |
| AR needs a separate alignment | `ARWorldMap` from pass A is the shared frame |

---

## 2. Requirements and constraints

| Item | Requirement |
|---|---|
| Capture devices | 2 × LiDAR iPhone (12 Pro or later) or iPad Pro, iOS 17+. Two devices so one captures while the other tests AR, and as a spare. |
| Dev machine | Apple Silicon Mac, Xcode 16+ |
| Signing | Paid Apple Developer Program recommended (TestFlight, no 7-day expiry). With a free Apple ID, re-install the app before the finale. |
| GPU | RTX 4090 / L40S / A100 for final runs (RunPod or Modal); Kaggle T4 for previews (§9) |
| Licences | ARKit, RoomPlan, RealityKit and AVFoundation under the Apple Developer Agreement (commercial use allowed). gsplat Apache-2.0, COLMAP BSD-3, Open3D MIT, Fuse.js Apache-2.0. Credit all of them. |
| Competition rules | Our own capture; several rooms; raw unedited phone video + `capture_log.csv`; **the abstract, code, video and demo must all describe the pipeline that actually produced the submitted scene** |

---

## 3. Architecture

```
┌──────────────────────────── NammaCapture (Swift, SwiftUI + RoomPlan + ARKit + RealityKit) ────────────────────────────┐
│ PASS A: RoomPlan                                     PASS B: Namma ARKit session (initialWorldMap = pass A)            │
│  RoomCaptureSession per room                          ARWorldTrackingConfiguration                                     │
│   stop(pauseARSession:false) → next room                videoFormat: 4K (recommendedVideoFormatFor4KResolution)        │
│  StructureBuilder → CapturedStructure                   frameSemantics: sceneDepth + smoothedSceneDepth                │
│  getCurrentWorldMap → worldmap.arworldmap               sceneReconstruction: .meshWithClassification                   │
│  → structure.json / .usdz / rooms/*.json                exposure + focus locked (configurableCaptureDeviceForPrimaryCamera)│
│                                                        → video.mov (HEVC, raw) + frames.jsonl (pose, K, exposure, PTS)   │
│                                                        → depth/*.png + conf, mesh.ply (with classes), reloc.json        │
└──────────────────────────────────────────────────────┬─────────────────────────────────────────────────────────────────┘
                                                       ▼  bundle folder (AirDrop / USB)
┌──────────────────────────── Mac / cloud: scripts/reconstruct.sh --bundle <dir> <name> ──────────────────────────────────┐
│ bundle    validate: tracking %, relocalisation state, timestamps, coverage per room                                     │
│ frames    decode all frames + timestamps → pair with frames.jsonl → keyframes (pose distance + sharpness)               │
│ arkit_io  COLMAP model in ARKit frame: per-frame cameras, poses, LiDAR points WITH tracks                               │
│ refine    COLMAP features + spatial/sequential matching (pose-guided) → triangulate → bundle_adjuster                    │
│           → model_aligner back to ARKit positions (keeps metric scale + gravity) → drift report                         │
│ train     gsplat (MCMC, pose_opt, app_opt, depth_loss) on GPU · Brush fallback                                          │
│ check_frame / align (rigid yaw + floor only) / clean        (existing, adapted)                                         │
│ rp_align  ICP: RoomPlan walls+floors → LiDAR mesh (wall/floor classes) → residual report                                │
│ grid      walkable = floor ∩ ¬(mesh obstacles ∪ splat obstacles ∪ RoomPlan walls/objects) ∪ doors ∪ camera path          │
│ layout · pois · tour · plan · views · spz · report                                                                      │
└──────────────────────────────────────────────────────┬─────────────────────────────────────────────────────────────────┘
                                                       ▼
   viewer/public/scenes/<name>/ scene.json · splat.spz · grid.png · layout.json · pois.json · plan.svg · tour.json · views/ · ar/
              │                                                                       │
   Web viewer (Vercel): WASD roaming + POI labels + search + A* + "walk me there"   NammaCapture "Navigate": relocalise → A* → AR arrows
```

---

## 4. Coordinate frames (read this before writing any code)

| Frame | Axes | Units | Origin |
|---|---|---|---|
| **ARKit world (A)** | right-handed, **+Y up (gravity)** | metres | pass A session start |
| **Pass B** | same as A **after relocalisation** (`initialWorldMap`) | metres | A's origin |
| **ARKit camera** | +X right, +Y up, **looks down −Z** | | |
| **COLMAP / OpenCV camera** | +X right, **+Y down, looks down +Z** | | |
| **Scene world (three.js)**, unchanged contract | right-handed, +Y up, **floor at y = 0** | metres | first camera position projected to the floor |

1. **Pass B frames must be logged only after relocalisation succeeds.** That means tracking is `.normal` and `ARSession.Delegate` reports a world-mapping status that isn't `.notAvailable`, after it has finished relocalising. The app blocks recording until then and writes `reloc.json` (time to relocalise, residual of the anchors placed in pass A).
2. **The splat is trained in A's frame.** After `refine`, COLMAP's model is Sim3-aligned (rotation + translation + uniform scale) back onto the ARKit camera positions with `model_aligner`, so BA can't change the scale or tilt.
3. **`scene.json.splat.matrix` = A → scene world** = `Ry(yaw) · T(−x0, −floorY, −z0)`. Rigid, yaw-only, no scale. `align` asserts this.
4. **`scene.json.ar.worldFromArkit`** = the same matrix; the iOS app inverts it for AR.
5. **`rp_align` output `T_rp`** (RoomPlan → A, corrected) is a small rigid transform from ICP. It is applied to RoomPlan geometry before anything else uses it. Expected size: under 20 cm and under 2°. Larger values fail the bundle.
6. **Pose conversion** (ARKit camera→world `T` to COLMAP world→camera):

   ```python
   FLIP = np.diag([1.0, -1.0, -1.0])           # ARKit camera axes → OpenCV camera axes
   def arkit_to_colmap(T_c2w: np.ndarray):     # 4×4 from JSON: np.array(v).reshape(4, 4).T  (column-major)
       R_c2w = T_c2w[:3, :3] @ FLIP
       R_w2c = R_c2w.T
       t_w2c = -R_w2c @ T_c2w[:3, 3]
       return R_w2c, t_w2c                     # → qvec (qw,qx,qy,qz) + tvec for images.txt
   ```
7. **Images** stay in sensor orientation; never rotate the pixels. **Intrinsics are per frame** (`ARFrame.camera.intrinsics`), so autofocus breathing is captured even with focus locked.
8. **Depth intrinsics:** scale fx, fy, cx, cy by `depthWidth / imageWidth` (and the same for height) before back-projecting.
9. **JSON matrices:** 16 numbers, column-major (simd and three.js order).

Known-answer pytest cases cover rules 3, 5, 6 and 8 before any real capture goes through.

---

## 5. Components

### 5.1 NammaCapture iOS app (`capture-ios/`)

**Pass A: RoomPlan**
- `RoomCaptureView` / `RoomCaptureSession` with Apple's coaching UI, one session per room, `stop(pauseARSession: false)` between rooms so every room shares one ARKit frame.
- Finishing runs `StructureBuilder` on all rooms to produce a `CapturedStructure`. The app writes `structure.json`, `structure.usdz`, each `CapturedRoom` as JSON (before merging, as the ground truth for coordinates) and `worldmap.arworldmap`.
- Pass A is quick, about 1 min per room. It is about semantics and the world map, not visual quality.

**Pass B: Namma ARKit session**
- `ARWorldTrackingConfiguration` with:
  - `initialWorldMap` = pass A's map
  - `videoFormat = recommendedVideoFormatFor4KResolution`, falling back to the highest format that supports `sceneDepth`
  - `frameSemantics = [.sceneDepth, .smoothedSceneDepth]`
  - `sceneReconstruction = .meshWithClassification`
- **Exposure and focus lock:** after relocalising, lock both via `configurableCaptureDeviceForPrimaryCamera` (`AVCaptureDevice.lockForConfiguration`, `.locked` modes) at a mid-scene exposure. Log the ISO, exposure duration and lens position.
- **Recording:**
  - `AVAssetWriter`, HEVC at about 80–100 Mbit/s at 4K. This file is the raw capture video.
  - `frames.jsonl`, one line per frame: `{ "i", "t", "pts", "T": [16], "K": [fx,fy,cx,cy], "size": [w,h], "track", "iso", "exp", "lens" }`.
  - Depth and confidence PNGs at about 5 Hz, or when the phone has moved more than 10 cm or turned more than 5°.
  - At the end: export `ARMeshAnchor`s (vertices, faces, per-face classification: wall, floor, ceiling, table, seat, door, window) to `mesh.ply` in world coordinates.
- **Never retain `ARFrame`s.** Copy what you need and drop the frame.
- **Live QA HUD:**
  - relocalised ✓ / ✗
  - tracking state
  - speed warning (rotation over 30°/s, translation over 0.6 m/s)
  - exposure locked ✓
  - top-down coverage map showing pass A's room outlines and pass B's path, with uncovered wall segments in red
  - a "close the loop" prompt to return to the start point at the end of each room

**Optional quick mode (single pass):** RoomPlan + recording in one session, using the [763400](https://developer.apple.com/forums/thread/763400) workaround (re-run a depth-enabled configuration after `captureSession(_:didStartWith:)`). Ship it **only if** a test on both devices shows `sceneDepth` stays non-nil for a whole multi-room capture and the image resolution is at least 1920×1440. Otherwise leave it out.

**Device spikes to run first** (record the results in `capture-ios/SPIKES.md`):
1. Do 4K format + `sceneDepth` + `meshWithClassification` all run together? What frame rate and how hot does the phone get over 5 min?
2. Does locking exposure with `configurableCaptureDeviceForPrimaryCamera` hold for a whole session?
3. How good is relocalisation? Place 3 anchors in pass A, then measure their pose change in pass B after relocalising (target under 5 cm).
4. Do `CapturedRoom` transforms (before `StructureBuilder`) match the ARKit frame? Test by placing an anchor on a detected table.
5. The quick-mode workaround (above).

### 5.2 Capture bundle (the phone→pipeline contract)

```
<name>_<yyyymmdd-hhmm>/
  manifest.json            app/iOS/device, passes, rooms[], formats, exposure lock values, spike-relevant flags
  capture_log.csv          columns from the official raw_capture README
  passA/
    roomplan/structure.json · structure.usdz · rooms/<n>.json
    worldmap.arworldmap
  passB/
    video.mov              raw HEVC (Round 2 raw-capture upload)
    frames.jsonl
    depth/<i>.png (uint16 mm) · depth/<i>_conf.png (uint8 0–2)
    mesh.ply               world-space vertices, faces, face class
    reloc.json             relocalisation time + anchor residuals
```

`bundle.py` rejects a capture when any of these fail:
- tracking `normal` < 95 % of frames
- relocalisation never succeeded, or an anchor residual is over 10 cm
- a timestamp gap is over 3 frames
- a room in pass A has no pass B coverage

### 5.3 Pipeline (`pipeline/namma/`, Python 3.12, uv, pytest)

| Module | New / changed | Job |
|---|---|---|
| `bundle.py` | new | Validate and load the bundle (above) |
| `frames.py` | changed | Decode **every** frame with its PTS (PyAV, or ffprobe + ffmpeg `-vsync passthrough`). Pair each with the `frames.jsonl` entry nearest in timestamp and **assert the gap is under half a frame**. Pick keyframes by pose distance (≥ 10 cm or ≥ 5°), taking the sharpest in each window by Laplacian. Write the full 4K frames (training can downscale). |
| `arkit_io.py` | new | Write the COLMAP model in A's frame. `cameras.txt` has **one PINHOLE camera per frame** (or per 0.5 % focal-length bucket). `images.txt` has the poses from §4.6 **plus POINTS2D**. `points3D.txt` holds high-confidence LiDAR points, voxel-downsampled to 2 cm, coloured, each with a **track listing the keyframes where it projects within the depth map at matching depth (±3 %)**. Tracks are what make gsplat's `depth_loss` work. |
| `refine.py` | new, **standard step** | COLMAP `feature_extractor` → `spatial_matcher` (neighbours from the ARKit positions) + `sequential_matcher` with loop detection → `point_triangulator` with the ARKit poses as input → `bundle_adjuster` (refine extrinsics; intrinsics held per frame) → `model_aligner` back to the ARKit camera centres (Sim3; the reported scale must be within 1 ± 0.01). Merges the triangulated SIFT points with the LiDAR points. Reports the **drift**: how far each BA camera moved from its ARKit pose, broken down by room. |
| `align.py` | changed | `--arkit` mode: rigid yaw + floor only. `floorY` = median of the ARKit mesh `floor` class, cross-checked against the RoomPlan floor (within 3 cm). Yaw from the dominant wall normal. The old COLMAP mode stays for non-LiDAR captures. |
| `rp_align.py` | new | ICP (Open3D, point-to-plane) from RoomPlan wall and floor surfaces to the LiDAR mesh's wall and floor faces, constrained to yaw + translation. Writes `T_rp` and the residual; fails above 20 cm or 2°. |
| `roomplan.py` | new | Apply `T_rp`, then write `layout.json`: walls (segments, thickness, height), doors and openings, windows, objects (oriented boxes + category + attributes + confidence), rooms (section label, polygon, centroid, ceiling). |
| `grid.py` | changed | Walkable = floor (union of the mesh `floor` class and RoomPlan floor polygons), **minus** obstacles (mesh faces 0.15–1.8 m above the floor in classes wall/table/seat/other, splat obstacles from the existing band, RoomPlan walls, objects from the blocking categories), **plus** RoomPlan doors and openings carved to wall thickness, **plus the camera path, which is always walkable** (physically walked). Then keep the region reachable from the path, and drop islands under 1 m² (existing). `grid.png` stays the editable source of truth. |
| `pois.py` | new | POIs, explained below |
| `scene.py` / `report.py` | changed | New keys (§5.5). The report adds: tracking %, relocalisation residual, BA drift per room, `T_rp` residual, held-out PSNR/SSIM/LPIPS, POI reachability |

**POIs from `pois.py`:**
- **Rooms:** from RoomPlan sections, numbered when they repeat ("Bedroom 2").
- **Objects:** named by **RoomPlan category + attributes as-is** (e.g. "Sofa", "Table: rectangular"). Specific names like "3-seater sofa" come only from `pois.manual.json`. We don't guess them.
- **Doors:** "Door: Kitchen ↔ Hall".
- Each POI gets an **approach point**, the nearest reachable walkable cell facing the object with at least 0.3 m clearance. It also gets a **view pose**.
- **Build-time check:** every POI's approach point must be reachable from the spawn. Otherwise the build fails with the POI named.

**Blocking object categories:** bed, sofa, table, chair, storage, refrigerator, stove, oven, dishwasher, washerDryer, sink, toilet, bathtub, fireplace, television (only when floor-standing), stairs (non-walkable unless multi-floor routing is added).

**`reconstruct.sh`:** `--bundle <dir>` runs `bundle → frames → arkit_io → refine → train → check_frame → align → clean → rp_align → roomplan → grid → pois → …`. The `--video` COLMAP path stays for non-LiDAR captures. Both share everything from `train` onwards.

### 5.4 Training (gsplat 1.5.3 `simple_trainer`, flags checked against the source)

- `mcmc` strategy, cap 1.5–3 M Gaussians for final runs (higher on 24 GB+ GPUs); **`--pose_opt`** for leftover per-frame jitter; **`--app_opt`** for remaining exposure and white-balance differences; **`--depth_loss`** with `depth_lambda` tuned between 1e-2 and 5e-2 on a held-out set.
- Resolution: train at 1920 px wide for previews, full 4K (or 2880 px) for final runs if VRAM allows.
- Steps: 7k for preview, 30k for final, 50k optional when PSNR is still rising.
- Measured baseline: 30k steps = 76 min on a Kaggle T4 (184 frames, 1920 px). Final runs go to a 4090/A100.
- **Held-out evaluation on every final run:** every 8th frame held out. PSNR/SSIM/LPIPS go into the report and the abstract.
- Gaussians on transparent surfaces (windows, glass doors) are tracked by `clean.py`'s existing filters plus the mesh `window` class.

### 5.5 `scene.json` additions

```json
{
  "pois":      { "url": "pois.json" },
  "structure": { "url": "layout.json", "source": "roomplan+lidar", "rpResidualM": 0.04 },
  "nav":       { "clearance": 0.30, "agentRadius": 0.25 },
  "ar":        { "worldMap": "ar/worldmap.arworldmap", "worldFromArkit": [16 numbers, column-major] },
  "quality":   { "psnr": 0, "ssim": 0, "lpips": 0, "trackingPct": 0, "baDriftP95M": 0 }
}
```

`pois.json` (with manual overrides in `pois.manual.json`, merged by `id`, never overwritten by the pipeline):

```json
{
  "version": 1,
  "rooms": [ { "id": "living", "name": "Living room", "polygon": [[x, z], ...], "centroid": [x, z] } ],
  "pois": [
    { "id": "sofa-1", "name": "Sofa", "aliases": ["couch"], "category": "sofa", "room": "living",
      "source": "roomplan", "footprint": { "center": [x, z], "size": [w, d], "yaw": 0.0, "height": 0.85 },
      "approach": [x, z], "view": { "x": 0, "z": 0, "yaw": 0, "pitch": -0.15 } }
  ]
}
```

### 5.6 Web viewer (`viewer/src/`, vanilla JS, vitest)

Pure, testable logic goes in `viewer/src/nav/`:

| Module | Job |
|---|---|
| `nav/clearance.js` | Distance transform; cells closer than `agentRadius` are blocked |
| `nav/astar.js` | 8-connected A*, octile heuristic, cost = length × (1 + k / clearance), binary heap; under 50 ms on 1000×600 |
| `nav/smooth.js` | Line-of-sight string pulling on the clearance-safe grid; Catmull-Rom for display only |
| `nav/route.js` | Turn-by-turn steps and door crossings ("go through the door to Kitchen") |
| `nav/pois.js` | Load and merge POIs; point-in-room lookup |
| `nav/search.js` | Fuzzy search on name, aliases, category and room (Fuse.js) |

| UI module | Job |
|---|---|
| `poi-labels.js` | Floating labels; click an object box or room floor polygon to see its name card with "Go here" |
| `search-bar.js` | `/` or ⌘K; results grouped by room |
| `path-view.js` | Floor ribbon + chevrons, distance and ETA; re-plans when the player strays more than 1 m; also drawn on the minimap and plan |
| `transition.js` | Eased fly-to the POI view pose, or "Walk me there" (auto-walk with collision on, cancelled by any key) |
| `poi-editor.js` | `?edit`: add, move, rename and alias POIs, export `pois.manual.json` |
| `quality-badge.js` | Optional: shows the PSNR, scale source and capture date from `scene.quality`, so judges see the measured numbers |

Free roaming works without navigation running, as the PS requires.

### 5.7 AR navigation (NammaCapture "Navigate" mode)

1. QR code → scene URL → download `scene.json`, `grid.png`, `pois.json`, `worldmap.arworldmap`.
2. `ARWorldTrackingConfiguration(initialWorldMap:)` with a "look around slowly" coaching screen until relocalised.
3. ARKit pose → `worldFromArkit` → scene world → grid cell.
4. A* in Swift, a port of `nav/astar.js` that passes the **same JSON test fixtures**.
5. RealityKit: floor arrows every 1 m, a destination pin, a HUD with the next turn and distance. Re-plan every 1 s; re-route when more than 1.5 m off the path.
6. Large venues: one world map per zone with automatic zone selection, `ARImageAnchor` markers at entrances as a fallback, and a "tap where you are on the map" manual fallback.

---

## 6. Build order (by dependency and quality, no deadlines)

Each phase ends with **exit criteria**. Don't start the next phase until they're met, because a weak earlier phase caps the quality of everything after it.

| Phase | Build | Exit criteria |
|---|---|---|
| **0. Foundations** | Coordinate known-answer tests (§4); synthetic bundle (cube room, known poses + depth) → `arkit_io` → gsplat parser loads it | All §4 tests pass; gsplat's `colmap.py` loads our model with tracks and `depth_loss=True` without errors |
| **1. Device spikes** | The 5 spikes in §5.1, on both devices | `SPIKES.md` filled in; pass B config chosen; quick mode decided yes/no |
| **2. Capture app** | Pass A + pass B + QA HUD + bundle export | A 3-room home bundle passes `bundle.py`; relocalisation residual under 5 cm |
| **3. Poses & points** | `frames.py` PTS pairing, `arkit_io`, `refine` | BA drift p95 under 5 cm; Sim3 scale 1 ± 0.01; reprojection error under 1 px; pairing assertions pass |
| **4. Visual quality** | gsplat with pose_opt / app_opt / depth_loss; parameter sweeps on held-out frames | Held-out PSNR beats the COLMAP-only pipeline on the **same space**; no visible doubled walls; tape check under 2 % |
| **5. Spatial layer** | `rp_align`, `roomplan`, `grid` merge, `pois` | `T_rp` residual under 5 cm; every POI reachable; 3 generated paths walked in reality without hitting anything |
| **6. Web navigation** | `nav/*` + UI modules + editor | vitest green; search → fly-to under 1 s; path re-plans live; works on phone and desktop |
| **7. AR navigation** | Navigate mode, zones, image anchors | Relocalises in under 10 s; arrow error at the destination under 0.5 m on 3 test routes |
| **8. Venue scale** | Zoned capture, multi-world-map AR, cloud one-command run | Full run on a large public building (corridors + a lecture hall) with timings logged in the report |
| **9. Polish & proof** | Quality badge, report numbers in the abstract, demo script, Q&A rehearsal | Every claim in the abstract and video is backed by a number in `report.md` |

The web navigation phase (6) only depends on the `grid.png` and `pois.json` contracts. It can be built **in parallel** from phase 0 onwards against the existing scenes.

**Submission integrity rule (any round):** the abstract, video and demo describe the pipeline that actually produced the submitted scene. If a phase isn't finished at submission time, it goes in the abstract as a "next step", not as a feature.

---

## 7. Testing

- **pytest:**
  - pose flip, world→camera inverse, depth intrinsics scale
  - synthetic bundle round trip
  - **timestamp pairing with dropped frames and variable frame rate** (must pair correctly or fail loudly)
  - track generation (every track point reprojects within 1 px)
  - `refine` on a synthetic scene with 10 cm of injected drift (must recover to under 2 cm)
  - `rp_align` on a known offset
  - grid: a missed door is still connected via the camera path
  - POI reachability
- **vitest:** A* optimality, never crossing blocked cells, clearance respected, paths through doorways, unreachable → `null`, smoothing never cuts corners, search ranking.
- **Swift XCTest:** A* on the shared fixtures; `worldFromArkit` inverse; bundle writer schema.
- **Field checks (in the report):** 3 tape measurements vs the model; 3 walked paths; AR destination error; held-out PSNR/SSIM/LPIPS against the COLMAP-only baseline.

---

## 8. Field kit (Round 3)

2 LiDAR devices with the app installed (TestFlight, or freshly re-signed) · power banks + cables · Mac + charger · hotspot · printed A4 texture sheets · printed image-anchor markers · laser/tape measure · cloud GPU account with the image pre-pulled · Kaggle as backup · Brush on the Mac as the offline fallback.

---

## 9. GPU plan

| Use | Provider | Notes |
|---|---|---|
| Previews, experiments | **Kaggle** T4 ×2 (free, about 30 h/week) | Already integrated; 76 min per 30k steps |
| Final-quality runs, sweeps | **RunPod** RTX 4090 / A100 with our Docker image | Fastest per rupee; run several parameter sweeps side by side |
| One-command automation | **Modal** (L4/A10G/A100, per-second billing) | Called from `reconstruct.sh` |
| Offline fallback | Brush on Mac (Metal) | No internet needed |

---

## 10. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| 4K + depth + mesh can't run together, or the phone overheats | Medium | Medium | Spike 1; drop the mesh (RoomPlan + depth cover it) or step down to 1920×1440; sessions of at most 5 min |
| Relocalisation residual too high | Medium | High | Spike 3; the QA HUD blocks recording until relocalised; `rp_align` corrects RoomPlan anyway |
| ARKit drift between rooms | High | High | `refine` (BA) is standard; loop-closing capture; drift report per room |
| Exposure lock not honoured | Medium | Medium | Spike 2; `app_opt` compensates |
| Silent frame↔pose mismatch | Medium | High | PTS pairing with assertions; reprojection check |
| Track-less points break the parser or disable depth loss | Medium | Medium | Phase 0 exit criterion |
| RoomPlan misses doors or rooms | Medium | High | Camera path always walkable; reachability test; manual blockers and doors in `capture.json` |
| Large halls beyond LiDAR's ~5 m range / RoomPlan's limits | High at the venue | Medium | Zones; splat obstacles; SIFT points from `refine` cover far surfaces |
| Glass and mirrors | Medium | Low | Mesh `window` class + existing blockers + editable grid |
| AR relocalisation fails in a large venue | Medium | Bonus only | Per-zone maps, image anchors, manual "you are here" |
| App signing expires | Low with TestFlight | High | Paid program, or re-sign before the event |
| Claims don't match the implementation | — | Elimination | Integrity rule (§6); every number comes from `report.md` |

---

## 11. How the plan maps to the scoring

| Criterion | What we show |
|---|---|
| SOP & field capture | Two-pass guided app with live QA (relocalisation, speed, exposure, coverage); no tape-measured scale needed |
| Reconstruction & visual quality | 4K, locked exposure, BA-refined metric poses, LiDAR depth supervision; **held-out PSNR/SSIM/LPIPS vs our own COLMAP baseline** |
| Web viewer & UX | Existing adaptive viewer + nav overlay + quality badge |
| Spatial search & POIs | RoomPlan semantics + room polygons + manual editor; every POI reachable by construction |
| Pathfinding accuracy | Grid from LiDAR mesh + RoomPlan + splat; clearance-aware A*; walked-path field checks |
| Code & repo | Pure tested modules, one-command pipeline, sample bundle in `test/`, credits |
| Pitch & Q&A | Measured drift, residuals, PSNR and turnaround from the report |
| AR bonus | Relocalised RealityKit arrows on the same path, with a measured destination error |

---

## 12. Q&A preparation

- **"Why two passes?"** RoomPlan turns off LiDAR depth for the app while it runs (forum-reported, confirmed in our spikes). Splitting gives the best of both: RoomPlan's semantics and our own 4K, depth and mesh. Pass B relocalises into pass A, so everything shares one frame.
- **"Why not just RoomPlan?"** It isn't photorealistic and it misses unclassified obstacles. We use it for semantics.
- **"Why still COLMAP?"** Only to *refine* ARKit poses (bundle adjustment). It can't fail to register frames, and ARKit fixes the scale and gravity. It removes the drift ARKit leaves.
- **"How accurate?"** Quote `report.md`: BA drift p95, `T_rp` residual, tape error, PSNR, AR destination error.
- **"Scalability?"** Zones in capture, per-zone world maps, parallel GPU training per zone, static CDN delivery.
- **"Without LiDAR?"** The `--video` COLMAP path plus a splat-based grid and manual POIs.
- **Limitations to state openly:** the full pipeline needs a LiDAR iOS device; glass and mirrors need manual fixes; AR depends on the venue staying visually similar.

---

## 13. Credits to add (README + abstract)

Apple ARKit, RoomPlan, RealityKit and AVFoundation (Apple Developer Agreement) · gsplat (Apache-2.0) · COLMAP (BSD-3-Clause) · Open3D (MIT) · PyAV (BSD-3-Clause) · Fuse.js (Apache-2.0) · plus the existing README Credits table.

## Sources checked for v2

- RoomPlan and `sceneDepth`: Apple Developer Forums threads [710134](https://developer.apple.com/forums/thread/710134), [728601](https://developer.apple.com/forums/thread/728601), [763400](https://developer.apple.com/forums/thread/763400), [808834](https://developer.apple.com/forums/thread/808834); [WWDC23 session 10192](https://developer.apple.com/wwdc23/10192)
- gsplat v1.5.3 `examples/simple_trainer.py` (`pose_opt`, `app_opt`, `depth_loss`) and `examples/datasets/colmap.py` (depth from tracked sparse points), read from GitHub
- Training baseline: `namma-iit/docs/TOOLS.md` (76 min / 30k steps / T4)
