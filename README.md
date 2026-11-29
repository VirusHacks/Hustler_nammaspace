<p align="center">
  <img src="docs/assets/namma-space-hero.jpg" alt="Namma Space: capture a space, explore it, navigate it" width="100%">
</p>

# Namma Space

**Capture a real indoor space with an iPhone, reconstruct it as a photorealistic 3D scene, explore it in the browser, and navigate it on foot, on screen or in AR.**

Team **Hustlers** (TM-E216DCA14A2) · IIT Bombay Techfest, Namma Space Round 2

| | |
|---|---|
| Live web app | [Bedroom viewer](https://hustlers-namma-space.vercel.app/) |
| Repository | https://github.com/VirusHacks/Hustler_nammaspace (Round 2 branch: [`round-2`](https://github.com/VirusHacks/Hustler_nammaspace/tree/round-2)) |
| Architecture | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (v1.1) · decisions in [docs/decisions/M0-CONTRACTS.md](docs/decisions/M0-CONTRACTS.md) |

## The problem and our approach

Indoor spaces such as campuses, offices and homes have no GPS and rarely an up-to-date map. Video walkthroughs look real but cannot be searched or navigated. Floor plans can be navigated but look nothing like the place.

Namma Space joins the two. A phone app records the space with the camera, LiDAR depth and ARKit tracking. A Mac pipeline turns the recording into:
- a Gaussian-splat model that looks real;
- a metric 2.5D occupancy and height grid that you can navigate;
- named places (POIs).

The result is a versioned, checksummed **scene package**. The same package drives:
- a static **web viewer**: walk with WASD and the mouse, search, see the minimap, follow obstacle-aware routes;
- the **iOS app's AR navigation**: marker relocalisation and a RealityKit route on the real floor.

The production viewer serves static files. The released model was trained on Kaggle, and a separate SageMaker run used the same training profile for comparison.

<p align="center"><img src="docs/assets/end-to-end-workflow.jpg" alt="Capture, reconstruct, explore, navigate" width="100%"></p>

## What it does

- **Guided LiDAR capture (iOS).**
  - Records 1920×1440 keyframes, LiDAR depth and confidence, ARKit camera poses, printed-marker observations and POIs dropped on the spot.
  - Live quality checks while you walk: tracking, depth, motion, marker visibility, thermal state and storage.
  - Every bundle carries a manifest with SHA-256 checksums, and is validated on the phone and again on the Mac.
- **Reconstruction pipeline (Python).**
  - Bundle ingest and quality analysis.
  - Multi-zone registration on shared markers, with gravity preserved, ICP refinement and scale-mismatch rejection.
  - COLMAP model check, and prior-constrained bundle adjustment behind a drift gate.
  - Gaussian splatting with gsplat on a Kaggle GPU.
  - TSDF fusion of LiDAR depth and metric alignment.
  - 2.5D occupancy and height grid, POI placement and room suggestion.
  - An immutable package with a quality gate and release labels.
- **Web viewer (three.js + Spark).**
  - Desktop WASD and mouse, or mobile touch, with collision against the grid.
  - Fuzzy search over places, click-to-select labels and rooms, and a live minimap.
  - A* routes that keep a 0.25 m body clearance, follow the floor height, and can walk you there.
  - Local editor mode for POIs, blockers and stair areas.
- **AR navigation (iOS).**
  - Downloads or imports a package for offline use.
  - Relocalises on printed markers, falls back to the ARKit world map, and lets you tap your position as a last resort.
  - Draws the same A* route as a RealityKit ribbon with chevrons. The Swift navigation engine gives bit-identical costs to the JS and Python engines on 19 shared fixtures.

## Architecture

<p align="center"><img src="docs/assets/system-architecture.jpg" alt="System architecture" width="100%"></p>

| Stage | Our code | Open source used as-is |
|---|---|---|
| Capture | `capture-ios/` (SwiftUI app, capture engine, bundle writer, QA) | Apple ARKit, AVFoundation |
| Reconstruction | `pipeline/namma/` (ingest, registration, drift gate, grid/height, POIs, package, release), `scripts/reconstruct.sh` | COLMAP 4.2.1 / pycolmap, gsplat 1.5.3, Open3D 0.20 |
| Distribution | `scenes/<venue>/v<N>/` packages, `viewer/public/scenes/index.json`, `vercel.json` | static hosting |
| Web viewer | `viewer/src/` (navigation, search, minimap, editor, package verification) | three.js 0.180, Spark 2.3.1, Fuse.js |
| AR navigation | `capture-ios/NammaCapture/Navigate/` | ARKit, RealityKit |

### Capture

<p align="center"><img src="docs/assets/capture-pipeline.jpg" alt="Capture pipeline" width="100%"></p>

The operator walks each zone once, under 5 minutes. They look at a printed marker at the start and the end, and drop POIs at named objects. The SOP is in [capture-ios/OPERATOR.md](capture-ios/OPERATOR.md).

### Reconstruction

<p align="center"><img src="docs/assets/reconstruction-pipeline.jpg" alt="Reconstruction pipeline" width="100%"></p>

```bash
TRAINER=gsplat-kaggle ./scripts/reconstruct.sh --bundle data/<venue>/zone-1 [data/<venue>/zone-2 …] <venue>
```

Every stage records provenance. A rerun skips unchanged stages, and a pose change rebuilds everything that depends on it. A splat that fails the quality gate, or a synthetic input, can never be released to production.

### Navigation

<p align="center"><img src="docs/assets/navigation-grid-astar.jpg" alt="Occupancy grid, height field and A* route" width="100%"></p>

The floor is the lowest supported surface in each 5 cm cell. Obstacles are measured 0.15–1.8 m above that floor, and unknown space is blocked.

An edge is walkable only if the 0.25 m body footprint fits at both cell centres and at the midpoint, and the rise between cells is legal. Stairs are allowed only inside stair areas drawn in the editor.

The same rules are implemented in JavaScript (viewer), Python (pipeline) and Swift (app), and are checked against shared fixtures.

### AR navigation

<p align="center"><img src="docs/assets/ar-navigation.jpg" alt="AR navigation" width="100%"></p>

## Screenshots

**iPhone capture app**

| Setup checklist | Live capture | Drop POI |
|---|---|---|
| <img src="docs/assets/screens/app-setup-checklist.jpg" alt="Capture setup checklist" width="235"> | <img src="docs/assets/screens/app-live-capture.jpg" alt="Live LiDAR capture and quality indicators" width="235"> | <img src="docs/assets/screens/app-drop-poi.jpg" alt="Naming a point of interest during the capture" width="235"> |

| Finish-zone checks | Finalising the bundle | Bundle export |
|---|---|---|
| <img src="docs/assets/screens/app-finish-zone-gates.jpg" alt="Capture quality checks when finishing the zone" width="235"> | <img src="docs/assets/screens/app-finalising-summary.jpg" alt="Capture bundle summary" width="235"> | <img src="docs/assets/screens/app-export-bundle.jpg" alt="Validated bundle ready to export" width="235"> |

**Production web viewer**

| Desktop bedroom | Desktop route | Route at phone width |
|---|---|---|
| <img src="docs/assets/screens/web-bedroom.jpg" alt="Bedroom v5 with point labels and a minimap" width="315"> | <img src="docs/assets/screens/web-desktop-route.jpg" alt="Bedside table route on the desktop viewer" width="315"> | <img src="docs/assets/screens/web-mobile-route.jpg" alt="Wardrobe route and minimap at phone width" width="145"> |

## Run it

**Requirements:**
- macOS;
- Python 3.12 with [uv](https://github.com/astral-sh/uv);
- Node 22+;
- Xcode 26 (for the iOS app);
- COLMAP 4.x and FFmpeg;
- a Kaggle account for GPU training.

```bash
# web viewer
cd viewer && npm ci && npm run dev                 # http://localhost:5173/
cd viewer && npm run build                         # static site in viewer/dist (what is deployed)

# tests
cd pipeline && uv sync --frozen && uv run pytest -q
cd viewer && npm test && npm run typecheck
cd capture-ios && swift test

# reconstruct a capture bundle exported from the app (AirDrop the zip, unzip into data/<venue>/zone-1)
uv run --project pipeline namma bundle-check data/<venue>/zone-1
export KAGGLE_API_TOKEN=…                          # your own token; never commit it
TRAINER=gsplat-kaggle ./scripts/reconstruct.sh --bundle data/<venue>/zone-1 <venue>
uv run --project pipeline namma release publish --venue <venue> --version 1
./scripts/release-check.sh                         # release validation + local static-hosting check

# end-to-end rehearsal on labelled synthetic data (no GPU needed)
./scripts/dev/rehearsal.sh work/rehearsal-1
```

**Sample data:**
- `test/sample/`: a precomputed test scene;
- `shared/fixtures/arkit/`: synthetic test capture bundles;
- `uv run --project pipeline namma demo-scene <dir>`: regenerates the synthetic demo room.

**iOS app:**
- Build it with Xcode from `capture-ios/NammaCapture.xcodeproj`, or install it through TestFlight ([docs/TESTFLIGHT.md](docs/TESTFLIGHT.md)).
- How to capture: [capture-ios/OPERATOR.md](capture-ios/OPERATOR.md).

## Repository layout

```
capture-ios/   iOS app: capture engine, bundle writer, QA, scene library, AR navigation (SwiftPM + Xcode)
pipeline/      Python 3.12 `namma` package: ingest → registration → drift gate → grid/height → POIs → package → release
viewer/        Vite + three.js + Spark web viewer: navigation, search, minimap, editor, package verification
scripts/       reconstruct.sh (orchestrator), train/ (Kaggle gsplat job), dev/ (browser smoke, hosting check, rehearsal)
shared/        JSON Schema contracts and cross-language fixtures (navigation, height, bundles, scene index)
scenes/        immutable scene packages scenes/<venue>/v<N>/
docs/          architecture, decisions, milestone reports, physical-testing and TestFlight guides, assets/
test/sample/   sample scene for a quick check
```

## Results and validation status

The only scene in the Round 2 build is [bedroom v5](scenes/bedroom/v5/report.md), captured by the team on an iPhone 14 Pro on 1 December 2026. The release is labelled **partial**.

| Measurement | Result | How it was measured |
|---|---|---|
| Capture input | 2:50 camera video, 157 keyframes used | Original HEVC duration and bundle ingest |
| COLMAP model | 157/157 registered, 158,316 LiDAR points, mean track length 9.34, reprojection error 8.76 × 10⁻⁵ px | COLMAP converter and analyzer on supplied ARKit poses and LiDAR tracks |
| Released model, Kaggle T4 | 22.19 dB PSNR, 0.739 SSIM, 0.330 LPIPS, 58 min training | gsplat 1.5.3 MCMC, video profile, 30,000 steps, every eighth image held out |
| SageMaker L40S comparison | 22.19 dB PSNR, 0.740 SSIM, 0.331 LPIPS, 28 min training | Same trainer, profile, steps and held-out split |
| Gaussians and assets | 1,000,000 trained, 669,677 after cleaning, 19.0 MB desktop SPZ, 9.9 MB mobile SPZ | Training output, pipeline clean count and packaged file sizes |
| Final navigation grid | 6.59 m² walkable, 12.38 m² with measured floor, 12.95 m² observed free in the obstacle band, 7/7 POIs reachable | Counts of 5 cm grid cells after blocking the bed footprint and checking each POI approach |

| Area | Evidence type | Status |
|---|---|---|
| Pipeline, viewer and app logic | Python, JavaScript and Swift host suites | 585 Python, 481 JavaScript and 148 Swift tests passed. Rehearsal-only checks run in the separate harness. |
| End-to-end chain with injected failures | Synthetic: `scripts/dev/rehearsal.sh`, 24/24 | Passing ([docs/milestones/M9-A.md](docs/milestones/M9-A.md)) |
| Production release | Package validation, static build and hosting checks | Passing, including 37/37 local hosting checks |
| Public browser checks | Fresh browser profile, desktop and phone width | 27/29 on the first run. The bare URL missed the first load deadline and worked on retest. The Bedroom room label was outside the tested view. Wardrobe search, routes and the minimap worked. |
| Real capture → validated bundle → GPU training | Physical: our own capture on an iPhone 14 Pro | See above |
| AR relocalisation < 10 s and destination error < 0.5 m on 3 routes | Physical | **Not yet run** ([docs/PHYSICAL_TESTING.md](docs/PHYSICAL_TESTING.md) §M8-B) |
| Multi-zone venue with real seams | Physical | **Not yet run** (§M6-B) |

**Known limitations:**
- The release covers one bedroom. The bed footprint is blocked manually, and the narrow doorway required moving the start into the room.
- The printed marker was not detected in our first real capture, so scale is from ARKit and LiDAR only, with no tape check yet.
- The ARKit training profile (depth loss and pose optimisation) diverged on real data. The model was trained with the standard gsplat profile.
- Build 2 rejected 107 of 264 keyframe candidates due to floating-point noise, and the write queue dropped 268 keyframes. TestFlight build 3 contains the float-noise fix.
- Prior-constrained bundle adjustment made synthetic geometry worse, so it stays behind the drift gate.

The [TestFlight release log](docs/milestones/TESTFLIGHT-B.md) records uploads for version 0.2 builds 1–3. Processing and device installation for build 3 are pending confirmation.

## Team Hustlers

| Member | Institute | Current year & programme |
|---|---|---|
| Vinay Vora (team lead) | D. J. Sanghvi College of Engineering | 4th year, BE Information Technology |
| Vinisha Bhagwani | Sardar Patel Institute of Technology | 4th year, BE Computer Engineering |
| Daksh Jain | Sardar Patel Institute of Technology | 4th year, BE Computer Engineering |

## Credits and licences

Third-party code is installed as tools or dependencies. Provider services are governed by their plan terms.

| Tool | Use | Licence |
|---|---|---|
| [COLMAP](https://colmap.github.io/) 4.2.1 and [pycolmap](https://github.com/colmap/colmap) 4.2.1 | Camera model checks, prior-constrained bundle adjustment | BSD-3-Clause |
| [gsplat](https://github.com/nerfstudio-project/gsplat) 1.5.3 | Gaussian splat training (Kaggle GPU) | Apache-2.0 |
| [Open3D](https://www.open3d.org/) 0.20 | TSDF fusion of LiDAR depth, ICP | MIT |
| [Spark](https://sparkjs.dev/) 2.3.1 | Gaussian splat rendering in three.js | MIT |
| [three.js](https://threejs.org/) 0.180.0 | 3D engine | MIT |
| [Fuse.js](https://www.fusejs.io/) 7.5.0 | Fuzzy place search | Apache-2.0 |
| [splat-transform](https://github.com/playcanvas/splat-transform) | PLY → SPZ compression | MIT |
| [Brush](https://github.com/ArthurBrussee/brush) 0.3.0 | Optional offline training on the Mac | Apache-2.0 |
| [FFmpeg](https://ffmpeg.org/) | Video frames (Tier 3 video path) | LGPL-2.1+ / GPL |
| [Vite](https://vite.dev/), [Vitest](https://vitest.dev/), [TypeScript](https://www.typescriptlang.org/) | Viewer build, tests, type checks | MIT, MIT, Apache-2.0 |
| [NumPy](https://numpy.org/), [SciPy](https://scipy.org/), [Pillow](https://python-pillow.org/), [plyfile](https://github.com/dranjan/python-plyfile), [jsonschema](https://github.com/python-jsonschema/jsonschema) | Pipeline | BSD-3, BSD-3, MIT-CMU, GPL-3.0+, MIT |
| [uv](https://github.com/astral-sh/uv), [pytest](https://pytest.org/), [Kaggle CLI](https://github.com/Kaggle/kaggle-api) | Tooling, remote GPU jobs | MIT/Apache-2.0, MIT, Apache-2.0 |
| Apple ARKit, RealityKit, AVFoundation, CryptoKit, Swift Testing | iOS app | Apple SDK licence / Apache-2.0 |
| Kaggle (GPU notebooks), Amazon SageMaker (comparison training), Vercel (static hosting) | Services | Provider terms |
| AWS CLI, Poppins, Chromium, ChatGPT | Training job tooling, abstract typography and PDF rendering, conceptual illustrations | Apache-2.0, OFL-1.1, BSD and bundled licences, provider terms |

ChatGPT generated the conceptual illustrations in `docs/assets/`. The screenshots show the running applications.

**References.** B. Kerbl et al., "3D Gaussian Splatting for Real-Time Radiance Field Rendering", *ACM TOG* 42(4), 2023. J. L. Schönberger, J.-M. Frahm, "Structure-from-Motion Revisited", *CVPR* 2016.
