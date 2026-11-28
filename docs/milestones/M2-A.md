# M2-A: Approved hardware-independent software preparation

**Status: APPROVED by the external orchestrator (conditional progression).** Recorded 30 Nov 2026, at the start of M3-A.

**What this is.** M2 was split by the orchestrator:

- **M2-A**, the software preparation, is approved. It is summarised here.
- **M2-B**, the physical device validation, **remains mandatory and has not been executed.**

The full evidence is in [M2.md](M2.md); this page does not repeat or extend it. **No physical experiment result exists**, and none is implied by this approval.

## Approved scope (M2-A)

| Item | Where | Evidence (M2.md) |
|---|---|---|
| Native diagnostic app: Xcode project, iOS 17, SwiftUI/ARKit/RealityKit/AVFoundation, camera permission only | `capture-ios/NammaCapture.xcodeproj`, `NammaCapture/` | §6, §32 |
| Shared camera model and depth encodings (`CameraModel`, `DepthEncoding`), tested against `shared/fixtures/reprojection` | `NammaCapture/Core/Contracts/CameraModel.swift` | §31 |
| Diagnostic metrics and records (`NammaDiagnostics`) | `NammaCapture/Diagnostics/Shared/` | §31 |
| Device experiments E1–E4 (streams/conventions, 10-minute sustained, marker and 50 m loop, raw video) | `NammaCapture/Diagnostics/Device/` | §7–§22 (implementation only) |
| Diagnostic export (`namma-diagnostic-export`, never a capture bundle) | `ExportFolder` | §25 |
| Mac-side analyser, synthetic self-test 12/12 | `scripts/dev/m2_analyze.py` | §25 |
| Mobile Safari instrumentation (`?debug` median/p5 FPS, load time, `namma.frameStats`) | `viewer/src/rendering/render-loop.js`, `ui/hud.js` | §23 |
| Procedures for the owner | [capture-ios/SPIKES.md](../../capture-ios/SPIKES.md) | — |

Totals at approval: Python 345, JavaScript 383, Swift 33 (macOS host and iOS Simulator), analyser self-test 12, browser smoke 54. Typecheck and build pass. The app builds for the Simulator and the unsigned device SDK.

## Still open: M2-B (mandatory)

Each of these needs a physical LiDAR iPhone, a signing identity and a physical phone for Safari. All are still **BLOCKED**:

- device inventory;
- approved 1920×1440 format;
- simultaneous RGB, depth, pose and mesh;
- synchronisation;
- camera control;
- the 10-minute sustained run;
- thermal and memory behaviour;
- marker conventions;
- **CAP-P1, CAP-P2, CAP-P3 (still provisional)**;
- real-world reprojection;
- 50 m loop drift;
- tracking interruption;
- raw video;
- physical Safari performance (≥ 30 FPS on the oldest phone) and interactions.

Procedure: SPIKES.md §1–§4; open items: M2.md §35–§37.

**M3-A** (the hardware-independent production capture app) proceeds under this conditional approval. **Full M3 approval needs M2-B plus a physical one-zone capture whose bundle validates.**
