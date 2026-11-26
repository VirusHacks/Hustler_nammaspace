import ARKit
import AVFoundation
import CoreImage
import CryptoKit
import Foundation
import NammaCaptureEngine
import NammaCore
import NammaDiagnostics
import UIKit

/// The M2 experiments this app can run. Diagnostic only: none of this is the production capture pipeline (M3).
enum Experiment: String, CaseIterable, Identifiable, Codable {
    case streams = "streams"          // M2.2/M2.3: capability, simultaneous streams, synchronisation, conventions
    case sustained = "sustained-10min" // M2.4: 10-minute stress run with camera lock
    case markerLoop = "marker-loop"   // M2.5: marker conventions + measured loop drift + tracking interruption
    case video = "raw-video"          // M2.6: HEVC recording while ARKit keeps running
    var id: String { rawValue }
    var title: String {
        switch self {
        case .streams: return "Streams & conventions"
        case .sustained: return "10-minute sustained"
        case .markerLoop: return "Marker & 50 m loop"
        case .video: return "Raw video"
        }
    }
    var targetDuration: Double? { self == .sustained ? 600 : nil }
}

/// Live values for the UI (published on the main thread, ~4 Hz).
struct LiveStatus: Equatable {
    var running = false
    var experiment: Experiment = .streams
    var elapsed: Double = 0
    var frames = 0
    var fps: Double = 0
    var gaps = 0
    var droppedSamples = 0
    var queueDepth = 0
    var tracking = "—"
    var thermal: ThermalLevel = .nominal
    var memoryMB: Double = 0
    var rgb = "—"
    var depth = "—"
    var format = "—"
    var meshAnchors = 0
    var markerSeen = false
    var markerObservations = 0
    var lastMarkerCheck = "—"
    var cameraLock = "—"
    var videoFrames = 0
    var message = ""
    var exportURL: URL?
}

/// Owns the ARSession and every resource of one experiment run. ARKit callbacks arrive on `arQueue`; anything
/// expensive goes to the bounded `workQueue` (drop-and-count, never an unbounded backlog); UI updates on main.
final class DiagnosticSession: NSObject, ObservableObject, ARSessionDelegate, @unchecked Sendable {
    @Published private(set) var status = LiveStatus()
    @Published private(set) var capability: CapabilityReport = DeviceProbe.capabilityReport()

    let session = ARSession()
    private let arQueue = DispatchQueue(label: "namma.diag.ar", qos: .userInteractive)
    private let workQueue = DispatchQueue(label: "namma.diag.work", qos: .utility)
    private let videoQueue = DispatchQueue(label: "namma.diag.video", qos: .userInitiated)
    private static let maxQueueDepth = 6
    private let ciContext = CIContext()

    // per-run state (touched on arQueue unless noted)
    private var experiment: Experiment = .streams
    private var folder: ExportFolder?
    private var timing = FrameTimingAnalyzer()
    private var discontinuities = DiscontinuityDetector()
    private var seq = 0
    private var startMedia: Double = 0
    private var lastTracking: String = ""
    private var trackingLog: [[String: String]] = []
    private var pending = 0             // workQueue items in flight (arQueue-owned counter)
    private var dropped = 0
    private var latencies: [Double] = []
    private var meshUpdates = 0
    private var meshAnchorCount = 0
    private var meshLastLogged: [UUID: Double] = [:]
    private var markerObs = 0
    private var markerSeen = false
    private var lastMarkerCheck = "—"
    private var cameraLock = "—"
    private var video: VideoProbe?
    private var metricsTimer: DispatchSourceTimer?
    private var sampleEvery = 30        // frames between full samples (RGB + depth + confidence)
    private var lastFrameInfo: (w: Int, h: Int, dw: Int?, dh: Int?) = (0, 0, nil, nil)

    override init() {
        super.init()
        session.delegate = self
        session.delegateQueue = arQueue
    }

    var isSupported: Bool { ARWorldTrackingConfiguration.isSupported }

    // MARK: run / stop

    func start(_ exp: Experiment) {
        guard isSupported else { publish { $0.message = "ARKit world tracking is not available on this device (simulator or unsupported hardware)." }; return }
        guard AVCaptureDevice.authorizationStatus(for: .video) != .denied else {
            publish { $0.message = "Camera access is denied. Enable it in Settings › Privacy › Camera › NammaCapture." }
            return
        }
        AVCaptureDevice.requestAccess(for: .video) { [weak self] granted in
            guard let self else { return }
            guard granted else { self.publish { $0.message = "Camera permission was not granted." }; return }
            self.arQueue.async { self.begin(exp) }
        }
    }

    private func begin(_ exp: Experiment) {
        experiment = exp
        timing = FrameTimingAnalyzer(); discontinuities = DiscontinuityDetector()
        seq = 0; pending = 0; dropped = 0; latencies = []; meshUpdates = 0; meshAnchorCount = 0; meshLastLogged = [:]
        markerObs = 0; markerSeen = false; trackingLog = []; lastTracking = ""; cameraLock = "—"
        sampleEvery = exp == .sustained ? 60 : 30
        do { folder = try ExportFolder(experiment: exp.rawValue) } catch {
            publish { $0.message = "Cannot create the export folder: \(error.localizedDescription)" }; return
        }
        let cfg = ARWorldTrackingConfiguration()
        let formats = ARWorldTrackingConfiguration.supportedVideoFormats
        let reports = formats.map(DeviceProbe.videoFormat)
        if let i = FormatSelection.approvedFormatIndex(reports) { cfg.videoFormat = formats[i] }
        else { folder?.note("The approved 1920 × 1440 back-camera format is NOT available; using ARKit's default. See capability.json.") }
        if ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) { cfg.frameSemantics.insert(.sceneDepth) }
        if ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh) { cfg.sceneReconstruction = .mesh }
        cfg.environmentTexturing = .none
        if exp == .markerLoop || exp == .streams {
            cfg.detectionImages = MarkerProbe.referenceImages()
            cfg.maximumNumberOfTrackedImages = 1
            cfg.automaticImageScaleEstimationEnabled = true
        }
        folder?.writeJSON("capability.json", capability)
        folder?.writeJSON("config.json", [
            "experiment": exp.rawValue,
            "videoFormat": "\(Int(cfg.videoFormat.imageResolution.width))x\(Int(cfg.videoFormat.imageResolution.height))@\(cfg.videoFormat.framesPerSecond)",
            "sceneDepth": "\(cfg.frameSemantics.contains(.sceneDepth))",
            "smoothedSceneDepth": "false (primary depth is sceneDepth; smoothed is not mixed in)",
            "sceneReconstruction": "\(cfg.sceneReconstruction == .mesh ? "mesh" : "none")",
            "markerMeasuredWidthMetres": "\(MarkerProbe.measuredWidth)", "markerWidthMeasuredByOperator": "\(MarkerProbe.isMeasured)",
            "sampleEveryNFrames": "\(sampleEvery)", "metricsIntervalSeconds": "1"])
        if exp == .video, let f = folder { video = VideoProbe(url: f.url.appendingPathComponent("video.mov")) } else { video = nil }
        startMedia = CACurrentMediaTime()
        session.run(cfg, options: [.resetTracking, .removeExistingAnchors])
        if exp == .sustained { lockCamera() }
        startMetrics()
        publish { s in
            s = LiveStatus(); s.running = true; s.experiment = exp
            s.format = "\(Int(cfg.videoFormat.imageResolution.width))×\(Int(cfg.videoFormat.imageResolution.height)) @ \(cfg.videoFormat.framesPerSecond) fps"
        }
    }

    func stop() {
        arQueue.async { [self] in
            guard folder != nil else { return }
            session.pause()
            metricsTimer?.cancel(); metricsTimer = nil
            let finishVideo: (@escaping () -> Void) -> Void = { done in
                guard let v = self.video else { done(); return }
                self.videoQueue.async { v.finish { stats in self.folder?.writeJSON("video-stats.json", stats); done() } }
            }
            finishVideo {
                self.workQueue.async { // after all queued samples are written
                    self.folder?.writeJSON("timing.json", self.timing.report())
                    self.folder?.writeJSON("discontinuities.json", self.discontinuities.events)
                    self.folder?.writeJSON("tracking-transitions.json", self.trackingLog)
                    self.folder?.writeJSON("summary.json", self.summary())
                    let url = try? self.folder?.finish(device: self.capability)
                    self.folder = nil
                    self.publish { $0.running = false; $0.exportURL = url; $0.message = url == nil ? "Export failed" : "Saved \(url!.lastPathComponent)" }
                }
            }
        }
    }

    private func summary() -> [String: String] {
        let r = timing.report()
        return ["experiment": experiment.rawValue, "frames": "\(r.frames)", "durationSeconds": String(format: "%.1f", r.duration),
                "averageFPS": r.averageFPS.map { String(format: "%.2f", $0) } ?? "n/a", "medianFPS": r.medianFPS.map { String(format: "%.2f", $0) } ?? "n/a",
                "p5FPS": r.p5FPS.map { String(format: "%.2f", $0) } ?? "n/a", "gaps": "\(r.gaps)", "estimatedMissedFrames": "\(r.estimatedMissedFrames)",
                "droppedDiagnosticSamples": "\(dropped)", "meshUpdates": "\(meshUpdates)", "markerObservations": "\(markerObs)",
                "cameraLock": cameraLock, "discontinuities": "\(discontinuities.events.count)",
                "note": "Diagnostic export (namma-diagnostic-export); not a capture bundle."]
    }

    // MARK: ARSessionDelegate (arQueue)

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        let t = frame.timestamp
        timing.add(t)
        seq += 1
        let cam = frame.camera
        let tracking = Self.trackingString(cam.trackingState)
        let reason = Self.reasonString(cam.trackingState)
        let transform = MarkerProbe.columnMajor(cam.transform)
        let k = cam.intrinsics
        let intr = [Double(k[0][0]), Double(k[1][1]), Double(k[2][0]), Double(k[2][1])]
        let img = frame.capturedImage
        let depth = frame.sceneDepth
        let rec = DiagnosticFrame(
            seq: seq, t: t, transform: transform, intrinsics: intr,
            imageWidth: CVPixelBufferGetWidth(img), imageHeight: CVPixelBufferGetHeight(img),
            depthWidth: depth.map { CVPixelBufferGetWidth($0.depthMap) }, depthHeight: depth.map { CVPixelBufferGetHeight($0.depthMap) },
            confidenceWidth: depth?.confidenceMap.map { CVPixelBufferGetWidth($0) }, confidenceHeight: depth?.confidenceMap.map { CVPixelBufferGetHeight($0) },
            depthAvailable: depth != nil, confidenceAvailable: depth?.confidenceMap != nil,
            tracking: TrackingState(rawValue: tracking) ?? .notAvailable, trackingReason: reason,
            exposureDuration: cam.exposureDuration, exposureOffset: Double(cam.exposureOffset))
        lastFrameInfo = (rec.imageWidth, rec.imageHeight, rec.depthWidth, rec.depthHeight)
        discontinuities.add(t: t, tracking: rec.tracking, position: SIMD3(transform[12], transform[13], transform[14]))
        if tracking != lastTracking {
            trackingLog.append(["t": String(format: "%.6f", t), "seq": "\(seq)", "tracking": tracking, "reason": reason ?? ""])
            lastTracking = tracking
        }
        let markers = frame.anchors.compactMap { $0 as? ARImageAnchor }
        let wantSample = seq % sampleEvery == 0 || (markers.contains(where: \.isTracked) && seq % 10 == 0)

        // Every frame: the timing/pose/intrinsics record (small). Samples: copies of RGB + depth + confidence.
        folder?.appendLine("frames.jsonl", rec)
        if let video { // copy into the writer's pool on the video queue (the copy happens before this frame is released)
            let probe = video
            videoQueue.sync { probe.append(img, timestamp: t) }
        }
        guard wantSample else { return }
        guard pending < Self.maxQueueDepth else { dropped += 1; return }
        guard let rgbCopy = PixelBufferCopy.copy(img) else { dropped += 1; return }
        let depthData = depth.map { PixelBufferCopy.packedBytes($0.depthMap, bytesPerPixel: 4) }
        let confData = depth?.confidenceMap.map { PixelBufferCopy.packedBytes($0, bytesPerPixel: 1) }
        let markerInfo: [(ARImageAnchor, [SIMD3<Double>], [[Double]])] = markers.filter(\.isTracked).map {
            let corners = MarkerProbe.contractCorners($0)
            return ($0, corners, MarkerProbe.arkitProjected(corners, camera: cam))
        }
        let s = seq, queuedAt = CACurrentMediaTime()
        pending += 1
        // `frame` is not captured below: only owned copies and value types cross to the work queue.
        workQueue.async { [weak self] in
            guard let self else { return }
            self.processSample(seq: s, rec: rec, rgb: rgbCopy, depth: depthData, confidence: confData, markers: markerInfo)
            let latency = (CACurrentMediaTime() - queuedAt) * 1000
            self.arQueue.async { self.pending -= 1; self.latencies.append(latency) }
        }
    }

    func session(_ session: ARSession, didAdd anchors: [ARAnchor]) { meshEvents(anchors, kind: "add") }
    func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) { meshEvents(anchors, kind: "update") }
    func session(_ session: ARSession, didRemove anchors: [ARAnchor]) { meshEvents(anchors, kind: "remove") }

    func session(_ session: ARSession, didFailWithError error: Error) {
        folder?.note("Session failed: \(error.localizedDescription)")
        publish { $0.message = "AR session failed: \(error.localizedDescription)" }
    }

    func sessionWasInterrupted(_ session: ARSession) {
        trackingLog.append(["t": String(format: "%.3f", CACurrentMediaTime() - startMedia), "event": "interrupted"])
    }

    func sessionInterruptionEnded(_ session: ARSession) {
        trackingLog.append(["t": String(format: "%.3f", CACurrentMediaTime() - startMedia), "event": "interruptionEnded"])
    }

    // MARK: work queue

    private func processSample(seq: Int, rec: DiagnosticFrame, rgb: CVPixelBuffer, depth: Data?, confidence: Data?,
                               markers: [(ARImageAnchor, [SIMD3<Double>], [[Double]])]) {
        guard let folder else { return }
        let name = String(format: "%07d", seq)
        let ci = CIImage(cvPixelBuffer: rgb)
        if let jpg = ciContext.jpegRepresentation(of: ci, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!, options: [:]) {
            folder.write("samples/\(name).jpg", jpg)
        }
        if let depth { folder.write("samples/\(name).depth.f32", depth) }
        if let confidence {
            folder.write("samples/\(name).conf.u8", confidence)
            if let bad = DepthEncoding.firstInvalidConfidence(confidence) { folder.note("Frame \(seq): confidence value > 2 at byte \(bad)") }
        }
        folder.appendLine("samples.jsonl", rec)
        for (anchor, corners, arkitPx) in markers {
            let t = Matrix.fromColumnMajor(rec.transform)
            let predicted = corners.compactMap { CameraModel.project($0, transform: t, intrinsics: rec.intrinsics) }.map { [$0.u, $0.v] }
            let detected = predicted.count == 4 ? MarkerProbe.detectSquare(in: rgb, near: predicted) : nil
            let check = MarkerConventionCheck.evaluate(anchor: anchor, frame: rec, image: rgb)
            let plane = depth.flatMap { depthPlaneResidual(depth: $0, rec: rec, anchor: anchor) }
            let size = anchor.referenceImage.physicalSize
            let obs = DiagnosticMarker(markerId: anchor.referenceImage.name ?? MarkerProbe.markerId, frameSeq: seq, t: rec.t,
                                       declaredSize: [Double(size.width), Double(size.height)], estimatedScaleFactor: Double(anchor.estimatedScaleFactor),
                                       worldFromMarker: MarkerProbe.columnMajor(anchor.transform), isTracked: anchor.isTracked,
                                       predictedCornersPx: predicted.count == 4 ? predicted : nil, arkitProjectedCornersPx: arkitPx, detectedCornersPx: detected)
            folder.appendLine("markers.jsonl", obs)
            folder.appendLine("marker-checks.jsonl", MarkerCheckLine(frameSeq: seq, check: check, depthPlane: plane))
            arQueue.async {
                self.markerObs += 1; self.markerSeen = true
                self.lastMarkerCheck = check.redAtContractTL ? "TL red ✓ (\(check.redElsewhere) other red)" : "TL not red ✗"
            }
        }
    }

    /// CAP-P3 evidence: back-project depth pixels that fall inside the projected marker and measure their distance to
    /// the marker plane (ARImageAnchor), using depth intrinsics scaled from this frame's image intrinsics.
    private func depthPlaneResidual(depth: Data, rec: DiagnosticFrame, anchor: ARImageAnchor) -> Stats.Summary? {
        guard let dw = rec.depthWidth, let dh = rec.depthHeight, let values = DepthEncoding.decodeDepth(depth), values.count == dw * dh else { return nil }
        let kd = CameraModel.scaledIntrinsics(rec.intrinsics, from: (rec.imageWidth, rec.imageHeight), to: (dw, dh))
        let t = Matrix.fromColumnMajor(rec.transform)
        let m = simd_double4x4(anchor.transform)
        let centre = SIMD3(m.columns.3.x, m.columns.3.y, m.columns.3.z), normal = simd_normalize(SIMD3(m.columns.1.x, m.columns.1.y, m.columns.1.z))
        let xAxis = SIMD3(m.columns.0.x, m.columns.0.y, m.columns.0.z), zAxis = SIMD3(m.columns.2.x, m.columns.2.y, m.columns.2.z)
        let half = Double(anchor.referenceImage.physicalSize.width) * Double(anchor.estimatedScaleFactor) * 0.4 // stay inside the print
        var residuals: [Double] = []
        for j in stride(from: 0, to: dh, by: 2) {
            for i in stride(from: 0, to: dw, by: 2) {
                let z = Double(values[j * dw + i])
                guard z > 0.1, z < 4 else { continue }
                let w = CameraModel.cameraToWorld(CameraModel.unprojectDepthPixel(i: i, j: j, z: z, depthIntrinsics: kd), transform: t)
                let d = w - centre
                if abs(simd_dot(d, xAxis)) < half, abs(simd_dot(d, zAxis)) < half { residuals.append(abs(simd_dot(d, normal))) }
            }
        }
        return residuals.isEmpty ? nil : Stats.summary(residuals)
    }

    private func meshEvents(_ anchors: [ARAnchor], kind: String) {
        let meshes = anchors.compactMap { $0 as? ARMeshAnchor }
        guard !meshes.isEmpty else { return }
        if kind == "add" { meshAnchorCount += meshes.count }
        if kind == "remove" { meshAnchorCount -= meshes.count }
        meshUpdates += meshes.count
        let now = CACurrentMediaTime()
        for a in meshes where kind != "update" || now - (meshLastLogged[a.identifier] ?? 0) > 2 {
            meshLastLogged[a.identifier] = now
            folder?.appendLine("mesh.jsonl", MeshLine(anchor: a, kind: kind, t: now - startMedia))
        }
    }

    // MARK: camera control (M2.4)

    private func lockCamera() {
        guard #available(iOS 16.0, *), let device = ARWorldTrackingConfiguration.configurableCaptureDeviceForPrimaryCamera else {
            cameraLock = "unavailable"; folder?.note("configurableCaptureDeviceForPrimaryCamera returned nil"); return
        }
        arQueue.asyncAfter(deadline: .now() + 3) { [self] in // let auto-exposure settle on the scene first
            let before = CameraSettings(device)
            var errors: [String] = []
            do {
                try device.lockForConfiguration()
                if device.isExposureModeSupported(.locked) { device.exposureMode = .locked } else { errors.append("exposure .locked unsupported") }
                if device.isFocusModeSupported(.locked) { device.focusMode = .locked } else { errors.append("focus .locked unsupported") }
                if device.isWhiteBalanceModeSupported(.locked) { device.whiteBalanceMode = .locked } else { errors.append("white balance .locked unsupported") }
                device.unlockForConfiguration()
            } catch { errors.append("lockForConfiguration: \(error.localizedDescription)") }
            arQueue.asyncAfter(deadline: .now() + 1) { [self] in // read back what the device actually did
                let after = CameraSettings(device)
                folder?.writeJSON("camera-control.json", CameraControlReport(before: before, after: after, errors: errors))
                cameraLock = after.exposureMode == "locked" && after.focusMode == "locked" ? "exposure+focus locked" : "requested; read back \(after.exposureMode)/\(after.focusMode)"
                schedule(after: 60) { [self] in folder?.writeJSON("camera-control-60s.json", CameraSettings(device)) } // still locked later?
            }
        }
    }

    private func schedule(after s: Double, _ f: @escaping () -> Void) { arQueue.asyncAfter(deadline: .now() + s, execute: f) }

    // MARK: metrics (fixed 1 s interval, every period logged)

    private func startMetrics() {
        UIDevice.current.isBatteryMonitoringEnabled = true
        let timer = DispatchSource.makeTimerSource(queue: arQueue)
        timer.schedule(deadline: .now() + 1, repeating: 1)
        timer.setEventHandler { [weak self] in self?.tickMetrics() }
        timer.resume()
        metricsTimer = timer
    }

    private func tickMetrics() {
        let elapsed = CACurrentMediaTime() - startMedia
        let thermal = ThermalLevel(rawValue: ProcessInfo.processInfo.thermalState.rawValue)
        let battery = UIDevice.current.batteryLevel
        let mem = DeviceProbe.memoryFootprintMB()
        let recent = Array(timing.rates.suffix(60))
        let sample = MetricSample(t: elapsed, frames: timing.timestamps.count, droppedSamples: dropped, queueDepth: pending,
                                  processingLatencyMs: latencies.last, memoryFootprintMB: mem, thermal: thermal,
                                  batteryLevel: battery >= 0 ? Double(battery) : nil,
                                  tracking: TrackingState(rawValue: lastTracking) ?? .notAvailable, meshAnchors: meshAnchorCount, meshUpdatesTotal: meshUpdates)
        folder?.appendLine("metrics.jsonl", sample)
        let report = timing.report()
        let info = lastFrameInfo
        let vf = video?.stats.appended ?? 0
        let snapshot = (markerSeen, markerObs, lastMarkerCheck, cameraLock)
        publish { s in
            s.elapsed = elapsed; s.frames = report.frames; s.fps = Stats.percentile(recent, 50) ?? 0; s.gaps = report.gaps
            s.droppedSamples = sample.droppedSamples; s.queueDepth = sample.queueDepth; s.tracking = self.lastTracking
            s.thermal = thermal; s.memoryMB = mem; s.rgb = "\(info.w)×\(info.h)"
            s.depth = info.dw.map { "\($0)×\(info.dh ?? 0)" } ?? "none"; s.meshAnchors = sample.meshAnchors
            s.markerSeen = snapshot.0; s.markerObservations = snapshot.1; s.lastMarkerCheck = snapshot.2; s.cameraLock = snapshot.3; s.videoFrames = vf
        }
        if let target = experiment.targetDuration, elapsed >= target { stop() }
    }

    // MARK: helpers

    private func publish(_ change: @escaping (inout LiveStatus) -> Void) {
        DispatchQueue.main.async { var s = self.status; change(&s); self.status = s }
    }

    static func trackingString(_ s: ARCamera.TrackingState) -> String {
        switch s { case .normal: return "normal"; case .limited: return "limited"; case .notAvailable: return "notAvailable" }
    }

    static func reasonString(_ s: ARCamera.TrackingState) -> String? {
        guard case let .limited(r) = s else { return nil }
        switch r {
        case .initializing: return "initializing"
        case .excessiveMotion: return "excessiveMotion"
        case .insufficientFeatures: return "insufficientFeatures"
        case .relocalizing: return "relocalizing"
        @unknown default: return "unknown"
        }
    }
}

// MARK: - export records

struct MarkerCheckLine: Codable { var frameSeq: Int; var check: MarkerConventionCheck.Result; var depthPlane: Stats.Summary? }

/// One ARMeshAnchor event: id, buffer formats, counts, transform, and one vertex taken local → world with the
/// anchor transform of THIS update (mesh vertices are anchor-local, never world).
struct MeshLine: Codable {
    var kind: String, t: Double, id: String, vertexCount: Int, faceCount: Int, vertexFormat: String, vertexStride: Int
    var transform: [Double], firstVertexLocal: [Double]?, firstVertexWorld: [Double]?
    init(anchor a: ARMeshAnchor, kind: String, t: Double) {
        self.kind = kind; self.t = t; id = a.identifier.uuidString
        let g = a.geometry
        vertexCount = g.vertices.count; faceCount = g.faces.count; vertexStride = g.vertices.stride
        vertexFormat = g.vertices.format == .float3 ? "float3" : "MTLVertexFormat(\(g.vertices.format.rawValue))"
        transform = MarkerProbe.columnMajor(a.transform)
        if g.vertices.count > 0 {
            let p = (g.vertices.buffer.contents() + g.vertices.offset).assumingMemoryBound(to: SIMD3<Float>.self).pointee
            firstVertexLocal = [Double(p.x), Double(p.y), Double(p.z)]
            let w = a.transform * SIMD4(p, 1)
            firstVertexWorld = [Double(w.x), Double(w.y), Double(w.z)]
        }
    }
}

struct CameraSettings: Codable {
    var exposureMode: String, focusMode: String, whiteBalanceMode: String
    var iso: Double, exposureDurationSeconds: Double, lensPosition: Double, whiteBalanceGains: [Double]
    init(_ d: AVCaptureDevice) {
        func em(_ m: AVCaptureDevice.ExposureMode) -> String { switch m { case .locked: "locked"; case .autoExpose: "autoExpose"; case .continuousAutoExposure: "continuousAutoExposure"; case .custom: "custom"; @unknown default: "unknown" } }
        func fm(_ m: AVCaptureDevice.FocusMode) -> String { switch m { case .locked: "locked"; case .autoFocus: "autoFocus"; case .continuousAutoFocus: "continuousAutoFocus"; @unknown default: "unknown" } }
        func wm(_ m: AVCaptureDevice.WhiteBalanceMode) -> String { switch m { case .locked: "locked"; case .autoWhiteBalance: "autoWhiteBalance"; case .continuousAutoWhiteBalance: "continuousAutoWhiteBalance"; @unknown default: "unknown" } }
        exposureMode = em(d.exposureMode); focusMode = fm(d.focusMode); whiteBalanceMode = wm(d.whiteBalanceMode)
        iso = Double(d.iso); exposureDurationSeconds = d.exposureDuration.seconds; lensPosition = Double(d.lensPosition)
        let g = d.deviceWhiteBalanceGains
        whiteBalanceGains = [Double(g.redGain), Double(g.greenGain), Double(g.blueGain)]
    }
}

struct CameraControlReport: Codable { var before: CameraSettings; var after: CameraSettings; var errors: [String] }

/// A diagnostic export folder in Documents/diagnostics/ (visible in Files and Finder). Not a capture bundle.
final class ExportFolder: @unchecked Sendable {
    let url: URL
    let experiment: String
    private var notes: [String] = []
    private var handles: [String: FileHandle] = [:]
    private let lock = NSLock()
    private let encoder: JSONEncoder = { let e = JSONEncoder(); e.outputFormatting = [.sortedKeys]; return e }()

    init(experiment: String) throws {
        self.experiment = experiment
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let stamp = ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "")
        url = docs.appendingPathComponent("diagnostics/\(stamp)-\(experiment)", isDirectory: true)
        try FileManager.default.createDirectory(at: url.appendingPathComponent("samples"), withIntermediateDirectories: true)
    }

    func note(_ s: String) { lock.lock(); notes.append(s); lock.unlock() }

    func write(_ rel: String, _ data: Data) { try? data.write(to: url.appendingPathComponent(rel), options: .atomic) }

    func writeJSON<T: Encodable>(_ rel: String, _ v: T) {
        let e = JSONEncoder(); e.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let d = try? e.encode(v) { write(rel, d) }
    }

    func appendLine<T: Encodable>(_ rel: String, _ v: T) {
        guard var d = try? encoder.encode(v) else { return }
        d.append(0x0A)
        lock.lock(); defer { lock.unlock() }
        if handles[rel] == nil {
            let p = url.appendingPathComponent(rel)
            FileManager.default.createFile(atPath: p.path, contents: nil)
            handles[rel] = try? FileHandle(forWritingTo: p)
        }
        handles[rel]?.write(d)
    }

    /// Close files, write manifest.json (sha256 of every file) and return a .zip for the share sheet.
    func finish(device: CapabilityReport) throws -> URL {
        lock.lock(); handles.values.forEach { try? $0.close() }; handles = [:]; let n = notes; lock.unlock()
        var files: [DiagnosticExportManifest.File] = []
        let base = url.path + "/"
        guard let walker = FileManager.default.enumerator(at: url, includingPropertiesForKeys: [.isRegularFileKey]) else { throw CocoaError(.fileReadUnknown) }
        for case let f as URL in walker {
            guard (try? f.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true, f.lastPathComponent != "manifest.json" else { continue }
            let data = try Data(contentsOf: f)
            files.append(.init(path: String(f.path.dropFirst(base.count)), bytes: data.count, sha256: SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()))
        }
        let manifest = DiagnosticExportManifest(experiment: experiment, createdAt: ISO8601DateFormatter().string(from: Date()), synthetic: false,
                                                device: device, files: files.sorted { $0.path < $1.path }, notes: n)
        writeJSON("manifest.json", manifest)
        return try zip()
    }

    /// Zip the folder with NSFileCoordinator (.forUploading produces a zip of a directory; no extra dependency).
    private func zip() throws -> URL {
        var result: URL?, coordError: NSError?, copyError: Error?
        NSFileCoordinator().coordinate(readingItemAt: url, options: .forUploading, error: &coordError) { tmp in
            let dst = url.deletingLastPathComponent().appendingPathComponent(url.lastPathComponent + ".zip")
            do { try? FileManager.default.removeItem(at: dst); try FileManager.default.copyItem(at: tmp, to: dst); result = dst } catch { copyError = error }
        }
        if let e = coordError ?? copyError { throw e }
        return result!
    }
}
