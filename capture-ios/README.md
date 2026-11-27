# capture-ios/: NammaCapture

The native iOS app (Swift, SwiftUI, ARKit, RealityKit, AVFoundation, iOS 17+, LiDAR). Its jobs are **Capture** and later **Navigate** (Architecture §6.1).

## Status: M5-A

- **M3-A:** the production zone-capture app, software-verified on the Mac and the iOS Simulator. It has **not run on a physical device yet** (M2-B, then M3-B).
- **M2 diagnostics:** kept as a separate mode, opened from the Capture setup screen ("M2 device diagnostics").
- **M5-A (this build):** tabs **Capture · Scenes · Navigate**. Scenes is the scene package library (`NammaCapture/Library`, SwiftPM target `NammaLibrary`): scene list, versioned downloads, ZIP import, verification, atomic install, offline use, and Explore in Safari. Navigate resolves `nammacapture://navigate?scene=…&poi=…[&v=…&hash=…]` links against installed packages. **AR navigation (relocalisation, routing, RealityKit guidance) is M8 and is shown as unavailable.**

Operator guide: [OPERATOR.md](OPERATOR.md). Device experiments: [SPIKES.md](SPIKES.md). Report: [docs/milestones/M3-A.md](../docs/milestones/M3-A.md).

```text
capture-ios/
  Package.swift                 SwiftPM: NammaCore, NammaDiagnostics, NammaCaptureEngine + NammaCaptureTests
  NammaCapture.xcodeproj/       app target "NammaCapture" (display name "Namma Capture"), iOS 17, iPhone + iPad
  NammaCapture/
    App/                        NammaCaptureApp (@main, RootView), AppModel (composition, navigation, lifecycle),
                                SyntheticUIStates (DEBUG-only, labelled screenshot states)
    Core/Contracts/             shared contracts, CameraModel (ARKit↔CV, projection, depth-K, unproject), DepthEncoding
    Capture/                    NammaCaptureEngine (package target):
      CaptureCoordinator.swift    lifecycle owner; composes everything below; one serial engine queue
      CaptureState.swift          explicit state machine (idle … completed / failed / cancelled)
      CaptureSession.swift        the ARKit sensor (iOS only): single ARSession owner
      CaptureTypes.swift          sensor protocols and value types (all physical inputs are injectable)
      FrameSink.swift             frame ownership, keyframe selection (10 cm / 5°, Laplacian), persistence
      VideoRecorder.swift         HEVC video.mov via AVAssetWriter
      MarkerTracker.swift         measured marker registry, visibility, repeat-visit evidence
      MeshExporter.swift          mesh anchors → mesh.ply (final transforms)
      DropPOI.swift               centre-ray depth hit, slug ids
      QAHUD.swift                 live QA metrics, warnings, end-of-zone gates, overrides
      Coverage.swift              observed-surface map + trajectory
      CaptureSegmenter.swift      segment splits (limited→normal, > 0.10 m jump)
      BundleWriter.swift          staging, capture_log.csv, manifest + SHA-256, validator, atomic promotion, zip
    Diagnostics/Shared|Device/  the M2 experiments (unchanged behaviour; share PixelBufferCopy with the engine)
    UI/Screens/                 CaptureSetupScreen, LiveCaptureScreen (+ FinishGatesSheet), CaptureReviewScreen,
                                CaptureExportScreen (in CaptureReviewScreen.swift), DiagnosticsScreen
    UI/Components/              CaptureComponents, QAHUDView (+ CoverageMapView), MetricRow, ARPreview
    UI/Theme/                   Theme tokens
    Resources/                  namma-marker-A.png … namma-marker-L.png (12 reference markers)
    Library/                    NammaLibrary (M5-A): SceneIndex, ScenePackages (store, verifier, downloader, POI merge),
                                ZipArchive (safe import), DeepLinks (parser + destination resolver), SceneLibrary (model)
  NammaCaptureTests/            Swift Testing: contracts, diagnostics, and the M3-A engine (synthetic inputs)
  markers/                      marker generator, registry.json (ids, checksums, design checks), 12 printable PDFs
```

## How the capture works

| Area | Behaviour | Status |
|---|---|---|
| **Lifecycle** | `CaptureLifecycle.next` is a pure transition table. Invalid events are rejected, so repeated Start does nothing. Pause/resume is explicit. Interruptions and backgrounding pause and never auto-resume. Thermal "serious" pauses and blocks resume until the phone cools. Cancel keeps the data as an incomplete capture. | software verified |
| **Session** | `ARKitCaptureSession` is the only ARSession owner. It requires the back-camera 1920×1440 format and refuses to start (listing every offered format) if absent. Depth is `sceneDepth`, never smoothed. Mesh is used when supported. Gravity alignment. No AVCaptureSession, no RoomPlan, no audio. | awaiting device |
| **Frame ownership** | A frame source is valid only during its callback. Sharpness is computed in place. The image and depth are deep-copied only for the held candidate. Encoding runs on a work queue with **at most 6 jobs** (P): a full queue drops the keyframe, counts it and logs it. | software verified |
| **Keyframes** | The first normal-tracking frame of every segment is kept. After that, ≥ 10 cm or ≥ 5° (A) opens a 6-frame window (P), and its highest Laplacian variance (stride 4, P) wins. There is no absolute blur threshold. Limited-tracking frames are never keyframes. Ids are `kf_NNNN` in order. Depth always comes from the same frame. | software verified |
| **Depth** | Little-endian f32 metres and u8 confidence 0/1/2, row stride removed. Sizes are checked against the first keyframe's. Invalid or missing depth is logged (`depth_invalid`, `depth_missing`) and that keyframe carries no depth; nothing is fabricated. | software verified |
| **Mesh** | Anchors keyed by id with add/update/remove. The session's final anchor set replaces the store. Local vertices are transformed with each anchor's final transform. Offset and stride are honoured. Invalid faces are skipped and counted. `mesh.ply` is binary little-endian with the fixture's elements. Memory is capped at 3 M vertices (P). | software verified |
| **Video** | HEVC `video.mov`. **PTS = ARKit timestamp − t0**, with t0 logged as `video_start`; pauses stay as gaps. A broken or empty file is removed and listed in `omitted`. | software verified; device performance awaiting device |
| **Markers** | Measured width required (within 50 % of design). ARKit scale estimation is off. Observations are written at keyframes (`markers.jsonl` needs a keyframe id), and a newly seen marker opens a selection window (P). Corner and axis conventions stay in NammaCore (CAP-P1/P2 still provisional). | software verified; conventions awaiting device |
| **Segments** | `DiscontinuityDetector` (M2) decides: limited→normal, or a jump > 0.10 m. The first tracking start is not a split. Poses are never edited and the world origin is never reset. Exposure, focus and white balance are re-settled (3 s, P) and locked per segment, then **read back**. | software verified (lock awaiting device) |
| **Drop POI** | Centre 4×4 depth patch, ≥ 75 % high confidence (P), 0.2–5 m (P), median depth, unprojected through CameraModel. That exact frame becomes a keyframe at once; the label is entered afterwards. Slug ids are unique and stable. Rejections give a reason. | software verified |
| **QA** | Tracking, speed, depth availability and confidence, gaps, dropped work, markers, thermal, storage, duration, coverage. Thermal "serious" ⇒ rest and the 5-minute zone limit are (A); all other thresholds are (P). Failed gates need a reasoned override, which is recorded and never turned into a pass. | software verified |
| **Bundle** | Staged in `<venue>/<zone>-<stamp>.partial/`. Finalising: drain keyframes → mesh → world map → video → `session_end` → close → SHA-256 manifest → **BundleValidator** (Swift form of `namma bundle-check`) → atomic rename. Failures keep `.partial` data. World map or video failures are listed in `omitted` with a reason. | software verified (world map awaiting device) |
| **Export** | Share sheet `.zip` (AirDrop/Files) of completed bundles only. The folders are also visible in Files and Finder. | software verified in code; on-device sharing awaiting device |

(A) = Architecture v1.1 requirement; (P) = provisional implementation parameter, recorded in each bundle's `capture_log.csv` (`config` rows) and in the M3-A report §31.

## Build and test

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer   # per shell; no system change

swift test                                     # host: 121 tests (contracts, diagnostics, M3-A engine, M5-A library)
xcodebuild build -project NammaCapture.xcodeproj -scheme NammaCapture -destination 'generic/platform=iOS Simulator'
xcodebuild build -project NammaCapture.xcodeproj -scheme NammaCapture -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO

# the same tests on the iOS Simulator (the package scheme is visible from a workspace that references the folder)
mkdir -p /tmp/nammaws.xcworkspace && cat > /tmp/nammaws.xcworkspace/contents.xcworkspacedata <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<Workspace version = "1.0"><FileRef location = "absolute:$PWD"></FileRef></Workspace>
EOF
xcodebuild test -workspace /tmp/nammaws.xcworkspace -scheme NammaCaptureTests -destination 'platform=iOS Simulator,name=iPhone 17 Pro'

# synthetic end-to-end bundle checked by the Python pipeline
../scripts/dev/m3a_e2e.sh
```

**Synthetic testing.** Test-only sensors and frames (`NammaCaptureTests/SyntheticCapture.swift`) drive the real engine through the same protocols as ARKit. They prove the processing logic, **not** sensor behaviour. The end-to-end bundle says `synthetic: true` and omits the world map and video (never fabricated). Simulator screenshots of the live, review and export screens use DEBUG-only `-NammaUIState <name>` states with a visible "SYNTHETIC UI STATE" banner.

## Signing

See [OPERATOR.md](OPERATOR.md) §1 (Apple ID in Xcode, Team on the target, Developer Mode, trust). No TestFlight, and the team ID is never committed.
