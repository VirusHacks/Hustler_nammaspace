#if DEBUG
import Foundation
import NammaCaptureEngine
import NammaCore
import NammaDiagnostics

/// DEBUG-only fixed view states for Simulator screenshots of screens the Simulator cannot reach (it has no camera,
/// LiDAR or tracking). Every value here is SYNTHETIC, the app shows a "SYNTHETIC UI STATE" banner while one is
/// active, nothing is written to disk, and release builds do not contain this file's code.
/// Launch: `xcrun simctl launch <device> space.namma.NammaCaptureDiagnostics -NammaUIState <name>`.
enum SyntheticUIStates {
    struct Result { var view: CaptureViewState; var showExport = false; var measured = true }

    static let names = ["setup-ready", "permission-denied", "live", "live-warnings", "paused", "poi-label", "finish-gates",
                        "finalising", "review-completed", "review-failed", "export", "cancelled"]

    static func make(_ name: String, base: CaptureViewState) -> Result? {
        guard names.contains(name) else { return nil }
        var v = base
        v.capabilities = SensorCapabilities(worldTracking: true, sceneDepth: true, sceneReconstruction: true, imageTracking: true, approvedFormatAvailable: true,
                                            availableFormats: ["1920x1440@60 (synthetic)"], configurableCamera: true, isSimulator: false,
                                            deviceModel: "SYNTHETIC UI STATE", systemVersion: "—")
        v.permission = .granted
        v.identity = CaptureIdentity(venue: "demo-venue", zone: "zone-1")
        v.markersEnabled = true
        var m = QAMetrics()
        m.elapsed = 84; m.frames = 5040; m.trackingNormalFrames = 4990; m.tracking = .normal
        m.speed = 0.42; m.depthAvailabilityRecent = 1; m.depthFramesTotal = 5040
        m.highConfidenceLastKeyframe = 0.81; m.highConfidenceMeanKeyframes = 0.78
        m.keyframes = 212; m.keyframesWithDepth = 212; m.freeBytes = 48_000_000_000
        m.markerKeyframeObservations = 6; m.markersRevisited = 1
        v.metrics = m
        v.markers = [MarkerTracker.MarkerStatus(id: "namma-marker-A", visible: false, framesTracked: 310, episodes: 2, keyframeObservations: 6, firstSeen: 1, lastSeen: 80)]
        v.coverage = coverage()
        v.cameraLock = CameraLockReport(available: true, exposureMode: "locked", focusMode: "locked", whiteBalanceMode: "locked", iso: 200,
                                        exposureSeconds: 0.008, lensPosition: 0.62, errors: [])
        v.segment = 0
        var r = Result(view: v)
        switch name {
        case "setup-ready": r.view.state = .idle
        case "permission-denied": r.view.state = .failed(.permissionDenied); r.view.message = CaptureFailure.permissionDenied.message
        case "live": r.view.state = .capturing
        case "live-warnings":
            r.view.state = .capturing
            r.view.metrics.tracking = .limited; r.view.metrics.trackingReason = "excessiveMotion"; r.view.metrics.speed = 1.4
            r.view.metrics.thermal = .serious; r.view.segment = 1
            r.view.warnings = [.trackingLimited, .moveSlower, .thermalRest]
        case "paused": r.view.state = .paused(.operatorRequest)
        case "poi-label":
            r.view.state = .capturing
            r.view.pendingPOI = PendingPOI(keyframeId: "kf_0213", t: 84, hit: DropPOI.Hit(offsetCam: [0, 0, -2.31], depth: 2.31, highConfidenceFraction: 1))
        case "finish-gates":
            r.view.state = .capturing
            r.view.metrics.markerKeyframeObservations = 0
            r.view.gates = [
                QAGate(id: .keyframes, title: "Keyframes captured", measured: "212", limit: "≥ 1", passed: true, overridable: false, provisional: false),
                QAGate(id: .tracking, title: "Tracking normal", measured: "99%", limit: "≥ 90%", passed: true, overridable: true, provisional: true),
                QAGate(id: .marker, title: "Marker observed", measured: "0 observation(s)", limit: "≥ 1", passed: false, overridable: true, provisional: true),
                QAGate(id: .duration, title: "Zone duration", measured: "84 s", limit: "≤ 300 s", passed: true, overridable: true, provisional: false),
            ]
            r.view.blockingGates = r.view.gates.filter { !$0.passed }
        case "finalising": r.view.state = .finalising; r.view.stagingURL = URL(fileURLWithPath: "/synthetic/demo-venue/zone-1-20261130T120000Z.partial")
        case "review-completed", "export":
            r.view.state = .completed
            r.view.pois = [CapturePOI(id: "main-whiteboard", label: "Main whiteboard", keyframeId: "kf_0040", offsetCam: [0, 0, -2.3], t: 20, category: "board")]
            r.view.notes = ["worldmap.arworldmap omitted: SYNTHETIC UI STATE"]
            r.view.result = CompletedBundle(url: URL(fileURLWithPath: "/synthetic/demo-venue/zone-1-20261130T120000Z"), manifest: BundleManifest(
                synthetic: true, venue: "demo-venue", zone: "zone-1", createdAt: "2026-11-30T12:00:00Z", device: nil,
                image: .init(width: 1920, height: 1440), depth: .init(width: 256, height: 192),
                counts: .init(keyframes: 212, markerObservations: 6, pois: 1, segments: 1), files: [], omitted: nil), totalBytes: 412_000_000)
            r.view.gates = [QAGate(id: .tracking, title: "Tracking normal", measured: "99%", limit: "≥ 90%", passed: true, overridable: true, provisional: true)]
            r.showExport = name == "export"
        case "review-failed":
            r.view.state = .failed(.validation(["frames.jsonl:kf_0007.depth: expected 196608 bytes for 256x192"]))
            r.view.stagingURL = URL(fileURLWithPath: "/synthetic/demo-venue/zone-1-20261130T120000Z.partial")
            r.view.notes = ["bundle kept as incomplete capture: zone-1-20261130T120000Z.partial"]
        case "cancelled": r.view.state = .cancelled; r.view.stagingURL = URL(fileURLWithPath: "/synthetic/demo-venue/zone-1-20261130T120000Z.partial")
        default: return nil
        }
        return r
    }

    /// A synthetic walk around a 6 × 4 m room (for the coverage view only).
    private static func coverage() -> CoverageSnapshot {
        var c = CoverageSnapshot()
        c.cellSize = 0.25
        var cells: [CoverageMap.Cell] = []
        for x in -12...12 { for z in -8...8 where abs(x) > 9 || abs(z) > 5 || (x + z) % 5 == 0 { cells.append(.init(x: x, z: z)) } }
        c.cells = cells
        c.trajectory = (0..<120).map { i in let a = Double(i) / 120 * 2 * .pi * 0.8; return SIMD2(1.6 * cos(a), 1.0 * sin(a)) }
        c.heading = 1.2; c.observedAreaM2 = Double(cells.count) * 0.0625; c.pathLength = 9.4
        return c
    }
}
#endif
