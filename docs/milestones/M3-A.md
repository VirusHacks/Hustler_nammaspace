# M3-A: Production native capture application (hardware-independent)

**Status: M3-A COMPLETE (software); full M3 NOT complete. Awaiting orchestrator review.** Date: 30 Nov 2026.

**What this covers.** Under the orchestrator's conditional progression, the production capture app is implemented and verified with automated tests (macOS host and iOS Simulator) and synthetic inputs.

**What it does not cover.**

- **No physical device has run it.** M2-B (device validation) and a physical one-zone capture with a validated bundle remain mandatory for M3.
- M4 has not been started.

**Authority.** [ARCHITECTURE.md](../ARCHITECTURE.md) v1.1 (unchanged) and [decisions/M0-CONTRACTS.md](../decisions/M0-CONTRACTS.md).

**Classifications.**

- **IMPLEMENTED AND SOFTWARE VERIFIED**: code exists and automated tests or builds executed in this session prove the logic.
- **IMPLEMENTED — AWAITING DEVICE VALIDATION**: code exists, but its correctness depends on real ARKit or hardware behaviour that has not been observed.
- **BLOCKED**
- **NOT IMPLEMENTED**

**No synthetic result in this report is a sensor measurement.**

## 1. Baseline verification: PASS

Before any change:

| Check | Result |
|---|---|
| Python | 345 |
| JavaScript | 383 |
| Swift | 33 |
| Analyser self-test | 12/12 |
| Browser smoke | 54/54 |
| Typecheck, build (`index-DWqbTFFs.js`) | PASS |
| Simulator build, unsigned device build | PASS |
| Old repo vs original pre-M0 snapshot | equal |
| Git | 0 commits |

All values match the expected baseline; there were no discrepancies.

## 2. M2-A approval recording: PASS

[M2-A.md](M2-A.md) records:

- the approved software preparation, referencing M2.md without repeating or inventing results;
- that **M2-B remains mandatory**, with the list of still-BLOCKED experiments;
- that CAP-P1, CAP-P2 and CAP-P3 are **still provisional**.

## 3. WEB-9 correction and evidence: IMPLEMENTED AND SOFTWARE VERIFIED

**Code.** `viewer/src/nav/route.js`:

- `snapStart` enumerates candidates: safe cells (R2) within 1 m, ordered by distance, then cell index.
- `connectorClear` validates the leg from the player to a candidate: the **swept player footprint** under the existing collision model (centre plus the 8 `RING` points at 0.25 m, now exported from `collision.js`).
- `segmentCells` is an exact, conservative cell traversal. Closed squares count; nothing is sampled.
- Every touched cell must be walkable and inside the grid, so blocked, unknown and out-of-grid cells and walls are never crossed. A candidate is only accepted when the player can walk to it, so it is never in a disconnected region.
- The player's position is preserved. The connector is the route's first leg (`route.connector`).

**Results.**

- `no-start`: no safe cell within 1 m (unchanged).
- **`invalid-start`**: safe cells exist but none has a safe connection, including an unsafe starting footprint.

**Messages.** New `invalid-start` user message in `core/navigation.js`. Viewer guide updated.

**Unchanged.** Agent radius, A* cost, tie-breaking, smoothing and shared fixtures. The A* fixtures still pass exactly.

**Tests.** `viewer/tests/nav-start-snap.test.js`, 10 tests, all passing:

| Required case | Test |
|---|---|
| Nearby safe cell across a wall | The real configuration: a 1-cell wall that the 8-point ring straddles. The M1 snap would pick a cell 0.52 m away east of the wall; now `invalid-start`. |
| Disconnected region | Sealed closet: the M1 snap would relocate outside; now `invalid-start`. |
| Unsafe start | Footprint overlapping a block, and a start inside it, give `invalid-start`. |
| Valid approach | Own cell chosen, `tried = 1`, connector is `points[0→1]`, player unmoved. |
| Beyond 1 m | `no-start`, 0 candidates. |
| Unknown / edge | Unknown band and grid edge: ring points that would leave the grid are rejected. |
| Deterministic | Equidistant tie gives the lowest index; repeated calls are identical. |
| Collision-valid segment | Seeded property test, 12 cluttered rooms × 120 positions, against an independent reference policy. `circleWalkable` holds along every connector; all 9 footprint paths stay walkable; the start is in the player's walkable component. Some nearer candidates are rejected and farther ones accepted. |

**Decision record.** WEB-9 in M0-CONTRACTS.md now describes the implementation and evidence.

**Limit.** The full disk between ring points is not modelled. That is WEB-10, still assigned to M7/M8.

## 4. Actual native folder structure: IMPLEMENTED AND SOFTWARE VERIFIED

Listed in full in [capture-ios/README.md](../../capture-ios/README.md).

- **`App/`**: NammaCaptureApp with RootView, AppModel, and the DEBUG-only SyntheticUIStates.
- **`Core/Contracts/`**
- **`Capture/`**: the `NammaCaptureEngine` package target. It holds all 9 architecture-named files, `CaptureCoordinator`, `CaptureSession`, `FrameSink`, `VideoRecorder`, `MarkerTracker`, `MeshExporter`, `DropPOI`, `QAHUD` and `BundleWriter`, plus `CaptureState`, `CaptureTypes`, `CaptureSegmenter` and `Coverage`.
- **`Diagnostics/`**: unchanged.
- **`UI/Screens`**: Setup, Live (with the gates sheet), Review, Export, and Diagnostics.
- **`UI/Components`**, **`UI/Theme`**, **`Resources/`**
- **`NammaCaptureTests/`**

**Not created.** `Library/` and `Navigate/` do not exist, and there are no buttons for them.

**Platform split.** The engine is platform-neutral except `CaptureSession.swift`, which compiles only for iOS (`#if os(iOS) && canImport(ARKit)`).

**Additive changes to NammaCore (no contract change):**

- `Encodable` conformance and public inits for `FrameRecord`, `MarkerObservation`, `CapturePOI` and `BundleManifest`;
- a public `Identifiers` helper;
- `CameraModel.unproject(u:v:z:)`.

`PixelBufferCopy` moved from the M2 app code into the engine and is shared by both modes.

## 5. Capture lifecycle implementation: IMPLEMENTED AND SOFTWARE VERIFIED

**State machine.** `CaptureLifecycle.next` is a pure transition table over 10 states: idle, configuring, awaitingPermissions, ready, capturing, paused(reason), finalising, completed, failed, cancelled.

**Concurrency.** `CaptureCoordinator` owns every resource on one serial engine queue, which is also the ARKit delegate queue. The UI only reads the published `CaptureViewState` and calls coordinator methods.

**Behaviours:**

- **Configuration checks:** identity (venue slug, `zone-<n>`), unsupported device, unmeasured markers, storage < 2 GB (P), and permission (not determined → requested; denied → failed with Settings instructions).
- **Repeated start:** guarded, one session (test).
- **Pause:** pause and resume.
- **Interruption or background:** pauses and **never auto-resumes**.
- **Thermal:** "serious" or "critical" pauses with `.thermal`, and resume is refused until the phone cools (test).
- **Cancel:** stops the sensor, finishes video, drains the keyframe queue and keeps the data as `.partial`.
- **Finish:** blocked by gates until overridden; then finalisation; then completed or failed.
- **Failure:** every failure is an explicit state with an actionable message.

The Simulator shows true capability limits and never a fabricated capture state (§21).

## 6. ARKit session implementation: IMPLEMENTED — AWAITING DEVICE VALIDATION

`ARKitCaptureSession` is the single ARSession owner. Configuration:

- **Format:** the approved back-camera 1920×1440 (via `FormatSelection`), or **refusal with the list of offered formats**; nothing is substituted.
- **Depth:** `.sceneDepth` only.
- **Mesh:** `.mesh` when supported.
- **World alignment:** gravity.
- **Markers:** detection images from **measured** widths, with automatic scale estimation off.

Also implemented:

- per-segment `configurableCaptureDeviceForPrimaryCamera` unlock → settle → lock → read-back;
- interruption callbacks, and relocalisation allowed;
- final mesh snapshot;
- `getCurrentWorldMap` with secure archiving.

There is no AVCaptureSession and no RoomPlan. The code compiles for the device and Simulator SDKs. **No real ARKit frame has been processed.**

## 7. FrameSink implementation: IMPLEMENTED AND SOFTWARE VERIFIED

- **No retained ARFrames.** Sources are valid only during the callback. Sharpness is computed in place on the luma plane. Image and depth are deep-copied only for the held candidate, so the ARFrame is released when the callback returns.
- **Bounded queue.** Encoding and writes run on a serial work queue with **capacity 6 (P, the configurable M2 baseline)**. A full queue drops the keyframe, counts it and logs `keyframe_dropped`, and does not advance the motion reference.
- **Ordering.** Stable `kf_NNNN` ids are assigned in emission order.
- **Tests:** a bounded-queue test with a blocking encoder (2 accepted, 4 dropped and logged, ids `kf_0000`/`kf_0001` keep their own t and pose), plus ownership via synthetic copy counters.
- **Not verified:** device latency and memory.

## 8. Keyframe selection: IMPLEMENTED AND SOFTWARE VERIFIED

`KeyframeSelector` is pure. Its rules:

1. The first normal-tracking frame of each segment is kept immediately.
2. After that, ≥ 10 cm or ≥ 5° (A) from the last keyframe opens a **candidate window of 6 frames (P)**, and the highest Laplacian variance (stride 4, P) is kept.
3. **There is no absolute blur threshold.** Every window yields a keyframe, so blur never silently discards capture.
4. Limited tracking never yields keyframes and closes an open window early.
5. A newly tracked marker opens a window, at most every 0.5 s (P), so markers get keyframe observations.

**Tests:** 0.099 m / 4.9° rejected, 0.10 m / 5.01° accepted; first-of-segment; sharpest-in-window; limited tracking; marker trigger; Laplacian ranks sharp > smooth.

**Proposed policy for review:** the window size and the marker trigger (§31).

## 9. Depth and confidence persistence: IMPLEMENTED AND SOFTWARE VERIFIED

Format:

- `depth/kf_NNNN.f32`: little-endian float32 metres;
- `depth/kf_NNNN.conf`: uint8 0/1/2.

Both are packed with row stride removed (`PixelBufferCopy.packRows`, tested with padded rows) and copied from the **same** frame as the image and pose.

Validation (`OwnedDepth.problems`):

- byte lengths;
- confidence values;
- dimensions against the first keyframe's;
- a missing confidence map.

Failures are logged (`depth_invalid`), and that keyframe has no depth. Missing depth is logged (`depth_missing`). ARKit invalid values (NaN) are kept as they are.

The RGB-to-depth intrinsics conversion goes only through `CameraModel`. **CAP-P3 is unchanged and provisional.**

## 10. Mesh export: IMPLEMENTED AND SOFTWARE VERIFIED

- **Anchor store.** Keyed by UUID: add/update replaces, removal deletes. At finish the session's final anchor set replaces the store (removed anchors excluded).
- **Vertex conversion.** Vertices are transformed with **each anchor's final transform**.
- **Buffer copies.** Offset and stride are honoured; 16- and 32-bit indices are supported (tested with strided buffers).
- **Face validation.** Invalid faces are skipped and counted.
- **Memory.** Capped at 3 M vertices (P).
- **Output.** `mesh.ply` is `binary_little_endian 1.0` with the fixture's elements (`vertex` float xyz, `face` list uchar int). `plyfile` reads the Swift output (16 vertices, 24 faces in the end-to-end run).
- **Not done:** no TSDF fusion. The mesh stays hints only.
- **Format decision:** binary rather than the fixture's ASCII, for size. Flagged in §32.

## 11. Video recording: IMPLEMENTED — AWAITING DEVICE VALIDATION (logic software verified)

`VideoRecorder` writes HEVC `video.mov` from the ARKit captured image, copied into the writer's pool. There is no second camera session and no audio.

- **Timing contract:** **PTS = ARKit timestamp − t0**, with t0 logged as `video_start`. Pauses remain gaps, nothing is compressed, and the mapping is documented in the log.
- **Monotonicity:** checked against the last *offered* source timestamp.
- **Backpressure:** frames are dropped when the input is not ready, and counted.
- **Finalisation:** asynchronous. A failed or empty recording is **removed** and listed in `omitted` with its reason.

**Test result.** On both the macOS host and the iOS Simulator, a real HEVC file was produced from synthetic buffers. In the tight test loop, 7 frames were appended, 33 were dropped as not ready and 1 was refused as non-monotonic, all counted.

**Not verified:** device performance and thermal impact. App video is **not** claimed to satisfy the raw-video rule; the phone-camera backup stays mandatory (OPERATOR.md).

## 12. Marker tracking: IMPLEMENTED — AWAITING DEVICE VALIDATION (logic software verified)

**Registry.** Ids are unique. A measured width within 50 % of the design size is required before start (catches mm/m slips). There is support for any number of markers; one asymmetric marker is bundled. The marker width is shared with the M2 diagnostics, so the print is measured once.

**Tracker.** Tracks visibility, frames tracked, episodes (repeat visits) and keyframe observations, and ignores unknown ids.

**Observations.** Written to `markers.jsonl` at keyframes. The contract requires `frameId` to be a keyframe, and the validator checks it. The size is the measured size.

**Conventions.** The engine applies **no** corner or axis conventions. They stay in NammaCore, and **CAP-P1 and CAP-P2 remain provisional**.

## 13. Capture segmentation: IMPLEMENTED AND SOFTWARE VERIFIED (camera lock awaiting device)

`CaptureSegmenter` wraps the M2 `DiscontinuityDetector`:

- limited/notAvailable → normal, or a jump > 0.10 m (threshold unchanged), starts a new segment;
- the first tracking start at session start is **not** a split;
- the reason and detail of every transition are logged;
- poses are never modified and the world origin is never reset.

**Across interruptions** the log records `continuity_uncertain`. The approved rules alone decide the split; no new trigger was invented.

**Per-segment exposure.** Unlock, settle 3 s (P), lock and **read back**. The log says LOCKED or NOT locked with the read-back values.

**Test:** splits at exactly the recovery and the 0.23 m jump, not at 0.10 m or at the initial start. In the end-to-end run, 3 segments and 3 lock requests.

## 14. Drop POI: IMPLEMENTED AND SOFTWARE VERIFIED (depth reliability awaiting device)

**Hit.** Taken at the image centre:

- a 4×4 depth patch (P), requiring ≥ 75 % high confidence (P) and a depth of 0.2–5 m (P);
- the median depth is used, unprojected through the frame's own intrinsics via `CameraModel.unproject`;
- `offsetCam` is in ARKit camera coordinates.

**Keyframe.** That exact frame is **forced to be a keyframe immediately**, so the POI never borrows an earlier pose. The label is entered afterwards while capture continues.

**Saving.** Confirming first waits for the keyframe to be on disk. The slug id is unique and stable.

**Rejections.** Missing, unreliable or out-of-range depth and limited tracking are rejected with a reason; nothing is fabricated.

**Tests:** camera-relative offset; world position follows the keyframe pose through `CapturePOI.world(in:)`; all rejection reasons; slugs. In the end-to-end run, the POI's keyframe is the tap frame (t equal), with `offsetCam.z` = −2.0 m.

## 15. Capture QA: IMPLEMENTED AND SOFTWARE VERIFIED

`QAMonitor` measures:

- tracking state and the share of normal frames;
- speed over 1 s;
- depth availability, recent and total;
- high-confidence share per keyframe;
- frame gaps and estimated missed frames;
- dropped keyframes;
- thermal state (current and maximum);
- free storage and interruptions;
- marker visibility, observations and revisits.

**Warnings** appear only from measured state.

**Thresholds.** Only thermal "serious" ⇒ rest and the 5-minute zone limit are Architecture values. All others are **(P)** and shown as such.

**End-of-zone gates:**

- keyframes ≥ 1 (not overridable);
- tracking, depth, confidence, missed frames, dropped work, marker, thermal, duration.

**Overrides** need an explicit reason. They are logged as `qa_override` with the measurement, and the gate stays failed. Test: a marker-gate failure blocks finish, an empty reason is ignored, the override is logged, the gate is still `passed=false` and the bundle completes.

## 16. Coverage representation: IMPLEMENTED AND SOFTWARE VERIFIED (appearance awaiting device)

`CoverageMap` is built from real keyframe depth and poses:

- high-confidence samples (every 8th pixel) are back-projected through CameraModel into 0.25 m top-down cells;
- the trajectory is recorded with a heading arrow;
- the UI shows observed area and distance walked.

It is labelled "observed, not reconstructed". There is no completion percentage, unknown cells are never drawn as walkable, and no grid or TSDF is built on the phone.

## 17. Bundle writer: IMPLEMENTED AND SOFTWARE VERIFIED

**Staging.** Everything is written to `<venue>/<zone>-<stamp>.partial/`. JSONL records are validated against the shared contracts before writing. `capture_log.csv` uses `t,event,frameId,tracking,detail` with RFC 4180 quoting.

**Finalisation order:**

1. drain keyframes;
2. mesh;
3. world map;
4. video;
5. `session_end`;
6. close files;
7. SHA-256 manifest (existing schema, no new fields);
8. **`BundleValidator`**, the Swift form of `namma bundle-check` with the same checks;
9. **atomic rename**.

**On failure** the `.partial` folder stays with all data.

**Tests:**

- promotion;
- the validator accepts the shared fixture and catches a tampered byte and an unlisted file;
- duplicate POI ids and unknown keyframe references;
- a listed-but-missing file;
- an injected write failure;
- a failed rename after the manifest (stays `.partial`);
- no keyframes means never a bundle.

## 18. World-map handling: IMPLEMENTED — AWAITING DEVICE VALIDATION

At finish, `getCurrentWorldMap` is archived with secure coding to `worldmap.arworldmap`. On failure the reason goes into `omitted` and the log. The synthetic test sensor returns no map, so the end-to-end bundle omits it. **No world map was created or faked.** Relocalisation is not implemented (M8).

## 19. Export workflow: IMPLEMENTED AND SOFTWARE VERIFIED (on-device sharing awaiting device)

`BundleExport.zip` (NSFileCoordinator, completed bundles only) feeds a `ShareLink` (AirDrop/Files). Bundle folders are visible in Files and Finder through the existing file sharing. There is no cloud and no backend. Incomplete captures are listed on the setup screen with delete.

## 20. Production UI: IMPLEMENTED AND SOFTWARE VERIFIED (Simulator); usability AWAITING DEVICE

**Look.** Camera-first and dark, with one accent and semantic colours. The capture screen has no dashboard cards.

**Screens:**

- **Setup:** identity, venue/zone validation, marker measurement, checklist, video toggle, incomplete captures, diagnostics entry. Start is disabled until all prerequisites are met.
- **Live:** full-screen ARView borrowing the coordinator's session, compact pills and warnings, centre reticle, Drop POI, coverage map, pause/resume, cancel (with confirmation) and Finish.
- **Details:** an expandable panel of raw metrics.
- **POI:** label sheet.
- **Finish:** gates and overrides sheet.
- **Review:** status, counts, quality and notes.
- **Export:** readiness, id, size, omitted items, share, next zone.

**Interaction:**

- haptics on POI saved and the thermal warning;
- motion follows Reduce Motion;
- accessibility labels;
- ≥ 44 pt targets;
- safe-area layouts;
- landscape enabled for iPhone.

**Not checked:** the landscape layout was not screenshot-verified (`simctl` cannot rotate).

## 21. Actual simulator screenshots: PASS (Simulator; synthetic states labelled)

All are in [M3-A-screens/](M3-A-screens/), iPhone 17 Pro, iOS 26.3.1.

**Real app behaviour:**

- `00-setup-simulator-real`: the real setup screen. "LiDAR capture supported" ✗ with the Simulator reason, and Start disabled.
- `01-diagnostics-simulator-real`: the real M2 diagnostics mode.

**Synthetic UI states.** `02`–`13` (setup-ready, permission-denied, live, live-warnings, paused, poi-label, finish-gates, finalising, review-completed, review-failed, export, cancelled) are **SYNTHETIC UI STATES**:

- produced by a DEBUG-only launch argument;
- each shows a yellow "SYNTHETIC UI STATE · … · not a capture" banner;
- fixed view data, no coordinator, nothing written;
- compiled out of release builds.

The camera area is grey because the Simulator has no camera.

## 22. M2 diagnostics preservation: IMPLEMENTED AND SOFTWARE VERIFIED

- **Preserved unchanged:** all M2 experiments, exports, the analyser (12/12) and the Safari instrumentation (smoke 54/54).
- **Access:** reached from setup; `‹ Capture` returns.
- **One AR session at a time:** diagnostics open only when no capture is active, and leaving stops a running experiment.
- **Shared code:** `PixelBufferCopy` is now the engine's (same API).
- **Marker width:** shared with production.

## 23. Synthetic end-to-end verification: PASS (synthetic)

`fullCaptureProducesAValidSyntheticBundle` drives the real coordinator through the injected sensor. The input is 240 frames at 60 fps (0.5 m/s), containing:

- initialisation;
- marker visits at the start and on return;
- a tracking loss and recovery;
- a 0.3 m pose jump;
- a POI drop with the label entered while capture continues;
- mesh add, update and remove, plus a final snapshot.

Result:

- **completed**;
- 19 keyframes, 4 marker observations, 1 POI, 3 segments;
- `synthetic: true`;
- world map and video in `omitted`;
- 62 files with SHA-256.

Checked from disk:

- ids `kf_0000…` in order, increasing t, non-decreasing segments;
- **each record's transform equals its source frame's**;
- depth on every keyframe;
- no limited-tracking keyframes;
- all expected log events present;
- `mesh.ply` holds the final anchors only.

**Cross-language check.** `scripts/dev/m3a_e2e.sh` exports that bundle, and **`namma bundle-check` (Python) reports OK**; `plyfile` reads the mesh.

**Other synthetic tests:**

- POI rejection paths;
- a gate override;
- no-keyframe captures cannot finish (non-overridable gate), and cancelling keeps the data.

## 24. Python test totals: PASS

- **345 passed**, unchanged.
- `bundle-check` on the shared synthetic fixture: OK.
- `contract-check` for demo and r1-sample: OK.

## 25. JavaScript test totals: PASS

- **393 passed** = 383 + 10 new WEB-9 tests.
- Typecheck clean.
- Build clean (`index-ywmxa8nP.js`; changed because the route code changed).

## 26. Swift test totals: PASS

**74 passed** in 21 suites: 33 existing + **41 new**. They ran on the **macOS host** (`swift test`) **and the iOS Simulator** (`xcodebuild test`, iPhone 17 Pro, iOS 26.3).

New suites:

- lifecycle state machine;
- coordinator lifecycle;
- keyframe selection;
- FrameSink, depth and confidence;
- mesh;
- markers, segments and POI;
- video recorder;
- bundle writer and validator;
- synthetic end-to-end.

## 27. Native build results: PASS

`xcodebuild build -scheme NammaCapture`:

- iOS Simulator: **BUILD SUCCEEDED**;
- unsigned device SDK (`generic/platform=iOS`, `CODE_SIGNING_ALLOWED=NO`): **BUILD SUCCEEDED**;
- 0 warnings in app or engine sources.

The app installs and launches in the Simulator. The display name is now "Namma Capture".

## 28. Browser verification: PASS

The production-build desktop smoke (headless Brave) gives **54 passed, 0 failed** after the WEB-9 change. This covers the M1 route, walk-me-there, re-plan and mobile emulation scenarios. Physical Safari remains BLOCKED (M2-B).

## 29. Old repository preservation: PASS

M3-A before/after snapshots (`m3_*`) were compared for four things:

- the file list (1078 files, size and mtime);
- HEAD;
- `git status`;
- refs.

All four are **unchanged**, and the file list still equals the original pre-M0 snapshot.

## 30. Repository independence: PASS

**Isolation copy** (no `node_modules`, `.venv`, `.build`, `.swiftpm`, `dist` or `.git`):

- Python 345
- Vitest 393
- typecheck PASS
- identical bundle hash `index-ywmxa8nP.js`
- Swift 74/74

**Links.** 0 symlinks. Old-repo paths appear in docs only. The Xcode project references only the local package (`relativePath = .`).

**Git.** 0 commits, 0 remotes, nothing staged. No credentials. Captures, derived data and screenshots-in-progress stay outside the repo; only 14 compressed screenshots were added under docs.

## 31. Provisional implementation parameters (P)

All are recorded in every bundle's `capture_log.csv` `config` rows.

| Parameter | Value | Why provisional |
|---|---|---|
| Keyframe candidate window | 6 frames | Architecture says "sharpest by Laplacian" but not over what window |
| Laplacian stride | 4 px | Device CPU cost unmeasured |
| Keyframe queue capacity | 6 | M2 baseline, not optimised |
| JPEG quality | 0.92 | No approved value |
| Marker-triggered window | ≥ 0.5 s apart | Ensures `markers.jsonl` gets keyframe observations |
| Camera settle before lock | 3 s | M2 baseline |
| Mesh per-anchor copy throttle / cap | 1 s / 3 M vertices | Memory bound |
| POI patch / high confidence / range | 4×4 / ≥ 75 % / 0.2–5 m | LiDAR reliability unmeasured |
| QA: speed / depth avail. / high conf. / tracking normal / missed frames / marker within | 1 m/s / 90 % / 50 % / 90 % / 2 % / 30 s | Bundle QA gates are M4 (CAP-9); none approved for the phone |
| Storage: start / warn | 2 GB / 1 GB | |
| Coverage cell / sampling | 0.25 m / every 8th depth px | Display only |

## 32. Unresolved decisions

1. **CAP-P1, CAP-P2, CAP-P3** remain provisional; M2-B is needed.
2. **Keyframe window and marker trigger policy** (§8): please confirm or replace.
3. **`mesh.ply` encoding**: binary little-endian, with the same elements as the ASCII fixture. Python (`plyfile`) reads it. Confirm or require ASCII.
4. **Limited-tracking frames are never keyframes.** The contract allows `tracking: limited` records; this implementation chooses not to persist unreliable poses. Confirm.
5. **QA thresholds** (§31) need approval or values from M2-B.
6. **App video and the raw-video rule**: still unconfirmed with the organisers.
7. **WEB-10** (disk vs 8-point footprint) stays assigned to M7/M8. WEB-9 is validated within the existing collision model.
8. **Bundled markers.** Only one marker design is bundled; the SOP needs several distinct markers per venue. The registry supports more, but new marker images must be designed and approved.

## 33. Physical-device blockers (all BLOCKED)

- **Hardware and signing:** no LiDAR iPhone, no signing identity (M2.md §36; OPERATOR.md §1).
- **Behaviour on a real device:** the approved format, real frames, depth, mesh, camera-lock read-back, HEVC performance, world-map serialisation, thermal and memory, keyframe throughput, POI depth reliability, marker conventions, landscape usability and on-device sharing are all unobserved.
- **M2-B:** must run first (SPIKES.md).
- **Then a physical one-zone capture:** follow OPERATOR.md, check the export with `namma bundle-check` on the Mac, and inspect `capture_log.csv` for read-back, drops and gates.

## 34. M3-A exit-criteria checklist

| Criterion | Status |
|---|---|
| WEB-9 corrected and tested | IMPLEMENTED AND SOFTWARE VERIFIED |
| Production native structure established | IMPLEMENTED AND SOFTWARE VERIFIED |
| Capture lifecycle | IMPLEMENTED AND SOFTWARE VERIFIED |
| Production ARKit session logic | IMPLEMENTED — AWAITING DEVICE VALIDATION |
| FrameSink | IMPLEMENTED AND SOFTWARE VERIFIED |
| Keyframe selection | IMPLEMENTED AND SOFTWARE VERIFIED |
| Depth and confidence persistence | IMPLEMENTED AND SOFTWARE VERIFIED |
| Mesh export | IMPLEMENTED AND SOFTWARE VERIFIED |
| Video recording | IMPLEMENTED — AWAITING DEVICE VALIDATION |
| Marker tracking | IMPLEMENTED — AWAITING DEVICE VALIDATION |
| Segment management | IMPLEMENTED AND SOFTWARE VERIFIED |
| Drop POI | IMPLEMENTED AND SOFTWARE VERIFIED |
| Capture QA | IMPLEMENTED AND SOFTWARE VERIFIED |
| Bundle writing and validation logic | IMPLEMENTED AND SOFTWARE VERIFIED |
| Native export | IMPLEMENTED — AWAITING DEVICE VALIDATION |
| Production UI | IMPLEMENTED AND SOFTWARE VERIFIED (Simulator) |
| M2 diagnostics remain functional | IMPLEMENTED AND SOFTWARE VERIFIED (device runs BLOCKED) |
| Hardware-independent tests pass | PASS (Swift 74, JS 393, Python 345, end-to-end checked by Python) |
| Simulator and unsigned device builds | PASS |
| Existing regression tests | PASS |
| Physical assumptions documented | PASS (§31–§33) |
| Old repository unchanged | PASS |
| New repository independent | PASS |
| **Full M3 (physical one-zone capture, validated bundle)** | **BLOCKED** |

**M3-A is complete as software. M3 is not complete.** Stopping here for orchestrator review. M4 has not been started.

## Files created and modified

**Created:**

- `capture-ios/NammaCapture/Capture/`: 13 engine files.
- `capture-ios/NammaCapture/App/AppModel.swift`, `SyntheticUIStates.swift`.
- `capture-ios/NammaCapture/UI/Screens/CaptureSetupScreen.swift`, `LiveCaptureScreen.swift`, `CaptureReviewScreen.swift`.
- `capture-ios/NammaCapture/UI/Components/CaptureComponents.swift`, `QAHUDView.swift`.
- `capture-ios/NammaCaptureTests/SyntheticCapture.swift`, `CaptureEngineTests.swift`, `BundleAndEndToEndTests.swift`.
- `capture-ios/OPERATOR.md`.
- `viewer/tests/nav-start-snap.test.js`.
- `scripts/dev/m3a_e2e.sh`.
- `docs/milestones/M2-A.md`, `M3-A.md`, `M3-A-screens/` (14 jpg).

**Modified:**

- `capture-ios/Package.swift`: engine target.
- `NammaCapture.xcodeproj/project.pbxproj`: engine product, landscape, display name.
- `Core/Contracts/CaptureBundle.swift`, `CameraModel.swift`: additive changes.
- `App/NammaCaptureApp.swift`, `UI/Theme/Theme.swift`.
- `Diagnostics/Device/DeviceProbe.swift`, `DiagnosticSession.swift`, `VideoProbe.swift`: shared `PixelBufferCopy`.
- `capture-ios/README.md`, `SPIKES.md`.
- `viewer/src/nav/route.js`, `nav/collision.js`, `core/navigation.js`.
- `docs/decisions/M0-CONTRACTS.md` (WEB-9), `docs/VIEWER.md`, root `README.md`.

**Not modified:** Architecture v1.1, shared schemas and fixtures, the pipeline, A*, smoothing and the navigation fixtures.
