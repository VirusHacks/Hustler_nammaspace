# Namma Space: system architecture reference

## 1. What it does

Input: one phone video of an indoor space. Output: a photorealistic 3D walkthrough in the browser. You walk with WASD or touch, collide with walls, and have a minimap, a floor plan, a guided tour and a photo-vs-3D compare mode.

There is **no backend server, no custom ML and no custom renderer**. An offline pipeline produces static files, and a static website displays them.

**Two separate layers, joined by `scene.json`:**

- **Visual layer**: the Gaussian splat (`splat.spz`). This is what you *see*.
- **Spatial layer**: the walkability grid (`grid.png`) and `layout.json`. This is what you *collide with* and navigate on.

## 2. High-level diagram

```mermaid
flowchart LR
  subgraph Capture
    V[Phone video] --- C[capture.json<br/>camera height, tape measurements,<br/>blockers]
  end
  subgraph Offline pipeline [Offline pipeline: scripts/reconstruct.sh / pipeline.py]
    F[frames<br/>ffmpeg + sharpest-of-group] --> S[COLMAP<br/>features → mapper → undistort → txt]
    S --> T{train}
    T -->|Mac, Metal| B[Brush]
    T -->|optional, cloud GPU| K[Kaggle T4<br/>gsplat MCMC]
    B --> CF[check_frame]
    K --> CF
    CF --> AL[align<br/>floor y=0, metres, Y-up]
    AL --> CL[clean<br/>5 filters]
    CL --> G[grid<br/>walkability PNG]
    G --> L[layout<br/>walls, objects, ceiling]
    L --> VE[verify<br/>tape check]
    VE --> TO[tour] --> PL[plan.svg] --> VW[views] --> Z[spz + spz_mobile<br/>splat-transform]
    Z --> R[report.md + coverage.png]
  end
  subgraph Static output [viewer/public/scenes/NAME/]
    O1[scene.json] & O2[splat.spz / splat-mobile.spz] & O3[grid.png] & O4[layout.json] & O5[tour.json] & O6[plan.svg] & O7[views/*.jpg]
  end
  subgraph Browser [Static viewer: Vite + three.js + Spark]
    M[main.js] --> SP[SparkRenderer + SplatMesh]
    M --> PY[player + collision on grid]
    M --> UI[HUD, toolbar, minimap, plan, tour, compare, touch]
  end
  V --> F
  C -.-> F & AL & G & VE
  Z --> O2
  O1 & O2 & O3 & O4 & O5 & O6 & O7 --> M
  Browser -.hosted on.-> VC[Vercel static hosting / CDN]
```

## 3. Pipeline stages, in order

The driver is `scripts/reconstruct.sh <video> <name>`; `pipeline.py` is a Python front end with the same options.

- **Resumable:** each step writes a `.done_<step>` marker. `FROM=<step>` redoes that step and everything after it; `FORCE=1` redoes everything.
- **Folders:** intermediate files go to `work/<name>/`, final files to `viewer/public/scenes/<name>/`.

| # | Step | Tool | What it does | Output |
|---|---|---|---|---|
| 1 | `frames` | ffmpeg + `namma/frames.py` | Extracts frames at FRAME_FPS (default 6), keeps the sharpest of each group of 3, resizes to 1600 px wide | `work/images/*.jpg` |
| 2 | `features` | COLMAP | SIFT feature extraction and matching | `database.db` |
| 3 | `mapper` | COLMAP + `checks.py` | Structure-from-Motion: camera poses and sparse points; fails if the model splits | `sparse/N/` |
| 4 | `undistort` | COLMAP | Undistorts the images to a pinhole model | training dataset |
| 5 | `txt` | COLMAP | Converts the model to text | `images.txt`, `points3D.txt` |
| 6 | `train` | **Brush** (Mac, Metal) or **`scripts/kaggle_train.py`** (Kaggle 2×T4, gsplat 1.5.3 MCMC, 1M cap) | Trains the 3D Gaussian splat; output stays in COLMAP's coordinate frame | `raw.ply` |
| 7 | `check_frame` | `checks.py` | Checks the trainer did not move or rescale the scene (splats must lie on COLMAP's points) | pass/fail |
| 8 | `align` | `align.py` | Fits the floor plane, Y-up, floor at y=0, scale from camera height, origin under the first camera | 4×4 matrix in `scene.json` |
| 9 | `clean` | `clean.py` | Five filters: opacity < 0.05, outside the bounds, oversized (> 1 m), needles, floaters | `clean.ply` (+ `visual.ply` if KEEP_OUTSIDE=1) |
| 10 | `grid` | `grid.py` | Projects solid splats into a top-down grid of 5 cm cells, free floor vs blocked | `grid.png`, `grid.json` (stats) |
| 11 | `layout` | `layout.py` | Ceiling height, wall rectangles, object boxes | `layout.json` |
| 12 | `verify` | `verify.py` | Compares the model with the tape measurements in `capture.json`; optional rescale | `scale.json` |
| 13 | `tour` | `tour.py` | Smoothed, evenly paced capture path | `tour.json` |
| 14 | `plan` | `plan.py` | Measured floor plan in metres | `plan.svg` |
| 15 | `views` | `views.py` | Real frames with their exact pose and FOV, for photo-vs-3D compare | `views/*.jpg` + entries in `scene.json` |
| 16 | `spz` / `spz_mobile` | splat-transform | Compresses the splat, with a lighter copy for phones | `splat.spz`, `splat-mobile.spz` |
| — | `report` | `report.py` | Frames, registration, Gaussian counts, scale, cleanup, grid gaps, timings | `report.md`, `coverage.png` |

**External tools:** uv (runs the Python stages), ffmpeg, COLMAP (CPU), Brush (Metal), splat-transform, and optionally Kaggle CLI 2.2.4.

## 4. Optional cloud GPU path (Kaggle)

```
Mac: reconstruct.sh with BRUSH=scripts/kaggle_train.py
  → zip the COLMAP dataset → upload it as a private Kaggle dataset (skipped if the fingerprint is unchanged)
  → push a private kernel (scripts/kaggle/train_gsplat.py, CONFIG prepended), GPU = NvidiaTeslaT4 ×2
      GPU0: full run (all frames)           → raw.ply
      GPU1: eval run (every 8th held out)   → metrics.json (PSNR/SSIM/LPIPS), renders/
  → poll status → download outputs → pipeline continues at check_frame on the Mac
```

This path is a drop-in replacement for Brush, so nothing downstream changes. It sets MIN_OPACITY to 0.1 automatically because MCMC training leaves floors semi-transparent.

## 5. Data contracts

**Coordinates:** three.js world space, **Y-up, metres, floor at y = 0**. Only the raw PLY stays in COLMAP's frame.

**`scene.json`** is the pipeline→viewer contract (`namma/scene.py` ↔ `viewer/src/scene-config.js`):

```json
{ "version": 1, "units": "meters", "eyeHeight": 1.2, "name": "...",
  "splat":  { "url": "splat.spz", "mobileUrl": "splat-mobile.spz",
              "matrix": [16 numbers, column-major, COLMAP→world] },
  "spawn":  { "x": 0, "z": 0, "yaw": 0.61 },
  "scale":  { "metresPerUnit": 0.573, "source": "cameraHeight|tape", "tapeFactor": 1.0, "cameraHeight": 1.2 },
  "grid":   { "url": "grid.png", "cellSize": 0.05, "originX": -14.2, "originZ": -12.3, "width": 331, "height": 274 },
  "layout": { "url": "layout.json" }, "tour": { "url": "tour.json" }, "plan": { "url": "plan.svg" },
  "views":  [ { "image": "views/view_01.jpg", "position": [x,y,z], "quaternion": [x,y,z,w], "fovY": 65.7, "aspect": 1.87 } ] }
```

**`grid.png`**:

- 8-bit grayscale. White (> 127) is walkable, black is blocked.
- The centre of cell (col, row) is at `x = originX + (col+0.5)*cellSize`, `z = originZ + (row+0.5)*cellSize`.
- It can be edited by hand and is the single source of truth for collision.

**`layout.json`**: `ceilingHeight`, `walls[].rect [x0,z0,x1,z1]`, `objects[] {center [x,z], size [w,d], yaw}`.

**`capture.json`** (input, see `docs/SOP.md`): camera height, tape measurements, blockers, overhead segments, scale correction.

**`scenes/index.json`**: the list of scenes and the default one, read by the viewer.

## 6. Viewer (browser)

The viewer is a static single-page app built with Vite 7, three.js 0.180 and Spark 2.3.1 (`@sparkjsdev/spark`). Pick a scene with `?scene=NAME`.

| Module | Role |
|---|---|
| `main.js` | Bootstrap: loads `scene.json`, creates the SplatMesh, applies the matrix (`matrixAutoUpdate=false`), starts the render loop |
| `scene-config.js` | Validates `scene.json` |
| `grid.js` / `collision.js` | Loads the grid PNG; the player is a circle of radius 0.25 m that slides along walls and never skips a cell |
| `player.js` / `motion.js` / `input.js` / `keys.js` / `touch.js` | WASD and mouse, phone joystick, inertia, head bob, click/tap to walk |
| `render-loop.js` / `resolution.js` | About 90° horizontal FOV; idles when nothing changes; adaptive resolution to hold 45–58 fps |
| `minimap.js` / `plan-view.js` / `layout-view.js` | Top-down minimap, full-screen floor plan (click to teleport), wall/object outline overlay |
| `tour.js` | Guided tour along `tour.json` |
| `compare.js` | Photo-vs-3D wipe from a real capture pose |
| `spot.js` | Shareable `#@x,z,yaw,pitch` URL |
| `hud.js` / `toolbar.js` | Loading screen, help, toasts, debug overlay, toolbar |

**Deploy:** Vercel serves `viewer/dist` statically (`vercel.json`). Built assets are cached as immutable; scenes are cached for 1 h with stale-while-revalidate.

## 7. Quality and verification

**Tests:** 229 in total, 131 pytest (`pipeline/tests`) and 98 vitest (`viewer/tests`).

**Built-in checks:**

- split COLMAP model
- frame check (the trainer must not move or rescale the scene)
- floor check
- tape-measurement check
- coverage gaps in the report: floor far from every camera, narrow necks, unexplained holes

**Measured accuracy (r1-sample):**

- Held-out frames: PSNR 33.37 dB, SSIM 0.971, LPIPS 0.087
- COLMAP: 184/184 frames registered, 0.50 px mean reprojection error
- Viewer: 303k Gaussians at 55–60 fps on an M3

## 8. Repo map

```
scripts/reconstruct.sh           pipeline driver (bash, resumable)
pipeline.py                      Python front end
pipeline/namma/*.py              one module per stage + cli.py (`namma <stage>`)
scripts/kaggle_train.py          cloud-GPU trainer (drop-in for Brush)
scripts/kaggle/train_gsplat.py   Kaggle kernel
viewer/src/*.js                  browser app
viewer/public/scenes/            pipeline output (static)
docs/SOP.md                      capture procedure
docs/TOOLS.md                    verified commands
docs/diagrams/architecture.svg   existing diagram
docs/submission/                 submission PDFs
```

## 9. Roadmap boundaries

- **Built (Round 1):** capture SOP, reconstruction, metric alignment, walkability grid, free-roam viewer.
- **Planned for Round 2/3 (not built):** POIs, A* pathfinding on `grid.png`, AR. The grid and the metric world frame are designed so these can be added later.

## 10. Key design decisions

- **Visual/spatial split.** The splat is only rendered, never queried. All navigation logic runs on a plain 2D PNG, so collision, pathfinding and AR anchoring do not depend on the splat format.
- **Raw PLY stays in COLMAP's frame, with one matrix to the world.** Alignment can change without retraining, and switching trainers (Brush → gsplat) needed no changes downstream.
- **Static files only.** There is no server to scale: a scene is a folder on a CDN.
