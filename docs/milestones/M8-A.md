# M8-A: native AR navigation (hardware-independent)

**Status: M8-A COMPLETE (software; host and Simulator tests; app builds).** **Physical acceptance is NOT RUN:** relocalisation in under 10 s and destination error under 0.5 m on 3 routes are M8-B. No claim of AR accuracy is made. Date: 1 Dec 2026.

**Authority.** The decisions are recorded as **D-M8A** (M8A-1…3) and **M9A-1** in [M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md).

## 1. Modules

The modules live in the SwiftPM target `NammaNavigation` (`capture-ios/NammaCapture/Navigate`), linked into the app.

| File | Content |
|---|---|
| `Height.swift` | Height field, stair mask, H-3/H-4 step rule (`NAV_EPS` as in JS). |
| `AStar.swift` | `NavConfig`, the squared distance field (clearance), `NavGraph`:<br>• WEB-10 footprint, edge rule, cost (clearance and height weights);<br>• A* with a binary heap;<br>• reachability, nearest walkable cell;<br>• supercover, line of sight, smoothing;<br>• `floorAt`. |
| `Route.swift` | Start snapping, `planRoute`, turn instructions (room-aware), distance and ETA (1.2 m/s), progress along the route. |
| `Relocalizer.swift` | Marker fit (yaw + translation, gravity-aligned), conflicts, world maps, user-assisted tap, tracking loss and interruptions, confidence. |
| `ARRoute.swift` | `GuidanceSession` (replans when > 1.5 m off route, at most once per 1 s; arrives within 0.4 m), floor-following ribbon, chevrons and destination geometry, `TransformSmoother`. |
| `SceneNavigation.swift` | Loads a verified package: grid, height, stairs, merged POIs with approach points, `ar/markers.json`, `ar.zones` world maps, pose-set source. Missing data is reported, never invented. |
| `NavigationRunLog.swift` (M9-A) | M8-B evidence: one JSON record per run. |

**Parity.** All 19 shared fixtures produce exact paths and bit-identical costs against JS and Python.

## 2. Relocalisation: PASS (injected observations)

The order is markers → world map → user-assisted.

**Markers:**

- 2 or more consistent markers give **high** confidence; 1 gives **medium**.
- A marker seen far from its packaged pose is dropped as a **conflict**.
- Inconsistent repeated observations of one marker are not trusted.

**World maps:**

- An ARWorldMap is trusted **only when the package's pose set is the registered ARKit set**.
- With refined poses, a marker must confirm it. World-map coordinates are never assumed to match a corrected pose set.

**Tracking:**

- Tracking loss **pauses** guidance and keeps the alignment.
- An interruption or session failure **discards** the alignment.
- There is one ARSession, and capture is blocked while navigation runs (`AppModel.navigationActive`).

**User-assisted tap:**

- The operator taps their position on the map and turns an arrow to set their heading.
- The result is labelled **approximate**, low confidence.

**Injectable providers.** Observations, tracking and time are passed in, so every state is host-testable.

## 3. Guidance: PASS (injected)

- Planning, progress, decreasing remaining distance, and arrival.
- Replanning when more than 1.5 m off route, at the 1-second cadence.
- Failure states: unreachable, off the grid.
- Instructions and ETA.
- RealityKit draws a translucent ribbon, chevrons, and a destination pin and ring. They sit in the scene frame under one anchor carrying the smoothed alignment.

## 4. UI: PASS (Simulator build; states by code)

The camera-first `ARNavigationView` is started from Navigate → **Start AR navigation**. It handles these states:

- checking;
- unsupported device: "This device does not support ARKit world tracking…";
- camera permission denied, with a Settings link;
- missing scene data;
- running, with localisation status, a tracking note, an approximate badge, instructions with distance and ETA, and arrival;
- interruption;
- "Tap where you are" sheet.

**Offline.** Everything uses the installed package. No network is needed.

**Simulator limits.** The Simulator cannot run ARKit world tracking, so only the unsupported path can be observed there.

## 5. Tests: PASS

| Suite | Tests | Covers |
|---|---|---|
| `NavigationEngineTests` | 8 | Fixture parity, step and footprint |
| `NavigationARTests` | 14 | Relocaliser, guidance, geometry, smoother, loader |
| `NavigationRunLogTests` (M9-A) | 2 | Run log |
| `RehearsalPackageTests` (M9-A) | 1, env-gated | The harness package |

`RehearsalPackageTests` does the following:

1. imports the real harness ZIP;
2. verifies it;
3. routes to every destination;
4. relocalises on the package's own markers under a known offset (error 6e-16);
5. runs a guided walk to arrival.

**Full Swift suite:** 146/146 on the macOS host and 146/146 on the iPhone 17 Pro Simulator.

## 6. Physical acceptance (M8-B): NOT RUN

- **Needs:** a signed build on a LiDAR iPhone, a real package with markers, and 3 measured routes.
- **Procedure and run sheet:** [PHYSICAL_TESTING.md](../PHYSICAL_TESTING.md) §M8-B.
- **Timings:** each run writes `Documents/navigation/<stamp>-<destination>.json`. It gives the time to the first guidance-allowing alignment and the arrival time.
- **Destination error** is measured with a tape. The app does not claim it.
