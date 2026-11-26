import Combine
import Foundation
import NammaCore
import NammaDiagnostics

/// Options of one production capture. `synthetic` is set ONLY by automated tests (the manifest then says
/// `synthetic: true`); the app never sets it.
public struct CaptureOptions {
    public var recordVideo = true
    public var keyframes = KeyframePolicy()
    public var qa = QAThresholds()
    public var poi = DropPOI.Policy()
    public var cameraSettleSeconds = 3.0       // (P) M2 baseline: auto exposure settles before the per-segment lock
    public var maxMeshVertices = 3_000_000     // (P)
    public var publishInterval = 0.2           // UI refresh (s of capture time)
    public var synthetic = false
    public var appVersion = "NammaCapture"
    public init() {}
}

/// Top-down coverage for the UI (a bounded copy of CoverageMap).
public struct CoverageSnapshot: Equatable {
    public var cellSize = 0.25
    public var cells: [CoverageMap.Cell] = []
    public var trajectory: [SIMD2<Double>] = []
    public var heading = 0.0
    public var observedAreaM2 = 0.0
    public var pathLength = 0.0
    public init() {}
    public init(cellSize: Double, cells: [CoverageMap.Cell], trajectory: [SIMD2<Double>], heading: Double, observedAreaM2: Double, pathLength: Double) {
        self.cellSize = cellSize; self.cells = cells; self.trajectory = trajectory; self.heading = heading
        self.observedAreaM2 = observedAreaM2; self.pathLength = pathLength
    }
}

/// Everything the capture screens show, published on the main thread.
public struct CaptureViewState: Equatable {
    public var state: CaptureState = .idle
    public var identity: CaptureIdentity?
    public var capabilities: SensorCapabilities
    public var permission: PermissionStatus = .notDetermined
    public var segment = 0
    public var lastSegmentReason: String?
    public var metrics = QAMetrics()
    public var warnings: [QAWarning] = []
    public var markers: [MarkerTracker.MarkerStatus] = []
    public var coverage = CoverageSnapshot()
    public var cameraLock: CameraLockReport?
    public var video: VideoRecorder.Stats?
    public var frameSink: FrameSink.Stats?
    public var pendingPOI: PendingPOI?
    public var poiMessage: String?
    public var pois: [CapturePOI] = []
    public var gates: [QAGate] = []
    public var overrides: [QAOverride] = []
    public var blockingGates: [QAGate] = []
    public var result: CompletedBundle?
    public var notes: [String] = []           // finalisation notes (omitted artefacts and why)
    public var stagingURL: URL?
    public var message: String?
    public var markersEnabled = true
}

/// Owns the production capture lifecycle (M3-A.3) and composes the capture components. All engine state lives on
/// `queue` (the sensor delivers frames there too), so there is exactly one writer; public methods hop onto it.
/// The UI never touches ARKit: it reads `view` and calls these methods.
public final class CaptureCoordinator: ObservableObject, CaptureSensorDelegate, @unchecked Sendable {
    @Published public private(set) var view: CaptureViewState

    public let queue = DispatchQueue(label: "namma.capture.engine", qos: .userInitiated)
    public let sensor: CaptureSensor
    public let storageRoot: URL
    private let conditions: DeviceConditions
    private let encoder: KeyframeEncoder
    private var options: CaptureOptions
    public private(set) var registry: MarkerRegistry

    // engine state (queue only)
    private var state: CaptureState = .idle
    private var identity: CaptureIdentity?
    private var staging: BundleStaging?
    private var sink: FrameSink?
    private var video: VideoRecorder?
    private var mesh = MeshExporter()
    private var tracker = MarkerTracker(registry: MarkerRegistry([]))
    private var qa = QAMonitor()
    private var segmenter = CaptureSegmenter()
    private var coverage = CoverageMap()
    private var lastTracking: TrackingState?
    private var lastFrameT: Double = 0
    private var haveFrame = false
    private var lastPublishT = -Double.infinity
    private var lastDeviceCheckT = -Double.infinity
    private var poiRequested = false
    private var pending: PendingPOI?
    private var pois: [CapturePOI] = []
    private var written = Set<String>()
    private var overrides: [QAOverride] = []
    private var cameraLock: CameraLockReport?
    private var segmentReason: String?
    private var notes: [String] = []
    private var result: CompletedBundle?
    private var poiMessage: String?
    private var message: String?
    private var gates: [QAGate] = []

    public init(sensor: CaptureSensor, storageRoot: URL, registry: MarkerRegistry, conditions: DeviceConditions,
                options: CaptureOptions = CaptureOptions(), encoder: KeyframeEncoder = CoreImageJPEGEncoder()) {
        self.sensor = sensor; self.storageRoot = storageRoot; self.registry = registry; self.conditions = conditions
        self.options = options; self.encoder = encoder
        view = CaptureViewState(capabilities: sensor.capabilities, permission: sensor.permissionStatus())
        sensor.delegate = self
    }

    // MARK: - setup checks (also shown as the setup checklist)

    public struct Readiness: Equatable {
        public var identityProblems: [CaptureIdentity.Problem]
        public var unsupported: [String]
        public var unmeasuredMarkers: [String]
        public var freeBytes: Int64?
        public var requiredBytes: Int64
        public var permission: PermissionStatus
        public var storageOK: Bool { (freeBytes ?? 0) >= requiredBytes }
        public var canStart: Bool { identityProblems.isEmpty && unsupported.isEmpty && unmeasuredMarkers.isEmpty && storageOK && permission != .denied }
    }

    public func readiness(_ identity: CaptureIdentity, registry r: MarkerRegistry? = nil) -> Readiness {
        Readiness(identityProblems: identity.problems, unsupported: sensor.capabilities.unsupportedReasons,
                  unmeasuredMarkers: (r ?? registry).unmeasured, freeBytes: conditions.freeBytes(),
                  requiredBytes: options.qa.minFreeBytesToStart, permission: sensor.permissionStatus())
    }

    /// Raw video on/off for the next capture (ignored while a capture is active).
    public func setRecordVideo(_ on: Bool) { queue.async { [self] in if !state.isActive { options.recordVideo = on } } }

    public func updateRegistry(_ r: MarkerRegistry) { queue.async { [self] in registry = r }; registry = r }

    // MARK: - lifecycle (callable from any thread)

    /// idle → configuring → (awaitingPermissions) → ready, or failed with the reason.
    public func configure(_ identity: CaptureIdentity) {
        queue.async { [self] in
            guard transition(.configure) else { return }
            self.identity = identity
            let r = readiness(identity)
            if !r.identityProblems.isEmpty { transition(.configurationFailed(.invalidIdentity(r.identityProblems))); return }
            if !r.unsupported.isEmpty { transition(.configurationFailed(.unsupportedDevice(r.unsupported))); return }
            if !r.unmeasuredMarkers.isEmpty { transition(.configurationFailed(.markersNotMeasured(r.unmeasuredMarkers))); return }
            if !r.storageOK { transition(.configurationFailed(.insufficientStorage(availableBytes: r.freeBytes ?? 0, requiredBytes: r.requiredBytes))); return }
            switch sensor.permissionStatus() {
            case .granted: transition(.permissionGranted)
            case .denied: transition(.permissionDenied)
            case .notDetermined:
                transition(.needPermission)
                sensor.requestPermission { [self] status in
                    queue.async { [self] in transition(status == .granted ? .permissionGranted : .permissionDenied) }
                }
            }
        }
    }

    /// ready → capturing. A second call, or a call in any other state, does nothing.
    public func start() {
        queue.async { [self] in
            guard state == .ready, let identity else { return }
            let s: BundleStaging
            do { s = try BundleStaging(root: storageRoot, identity: identity) } catch {
                fail(error as? CaptureFailure ?? .storageWrite(error.localizedDescription), from: .start); return
            }
            staging = s
            sink = FrameSink(policy: options.keyframes, staging: s, encoder: encoder) { [weak self] k in self?.queue.async { self?.keyframeWritten(k) } }
            video = options.recordVideo ? VideoRecorder(url: s.url("video.mov")) : nil
            mesh = MeshExporter(maxVertices: options.maxMeshVertices)
            tracker = MarkerTracker(registry: registry)
            qa = QAMonitor(thresholds: options.qa)
            segmenter = CaptureSegmenter(); coverage = CoverageMap()
            pois = []; written = []; overrides = []; notes = []; pending = nil; poiRequested = false; result = nil; gates = []
            cameraLock = nil; segmentReason = nil; lastTracking = nil; haveFrame = false; lastFrameT = 0; lastPublishT = -Double.infinity; lastDeviceCheckT = -Double.infinity; poiMessage = nil; message = nil
            let caps = sensor.capabilities
            log("session_start", detail: "venue=\(identity.venue) zone=\(identity.zone) device=\(caps.deviceModel) os=\(caps.systemVersion) app=\(options.appVersion)" + (options.synthetic ? " SYNTHETIC-TEST" : ""))
            log("config", detail: "keyframes: " + options.keyframes.logDescription)
            log("config", detail: "qa: " + options.qa.logDescription)
            log("config", detail: "markers: " + registry.enabled.map { "\($0.id) measuredWidth=\($0.measuredWidthMetres.map { String(format: "%.4f", $0) } ?? "none")m" }.joined(separator: " "))
            log("config", detail: "video=\(options.recordVideo) cameraSettle=\(options.cameraSettleSeconds)s(P) poiPatch=\(options.poi.patch)(P) poiHighConfidence>=\(options.poi.minHighConfidenceFraction)(P) poiDepth=\(options.poi.minDepth)-\(options.poi.maxDepth)m(P)")
            do { try sensor.start(markers: registry.enabled, queue: queue) } catch {
                fail(.sessionFailed((error as? CaptureFailure)?.message ?? error.localizedDescription), from: .start); return
            }
            guard transition(.start) else { return }
            log("segment_start", detail: "segment=0 reason=sessionStart")
            requestCameraLock()
        }
    }

    public func pause() { queue.async { [self] in pauseOnQueue(.operatorRequest) } }

    public func resume() {
        queue.async { [self] in
            guard case let .paused(reason) = state else { return }
            if conditions.thermal().requiresRest {
                message = "The phone is still too warm (\(conditions.thermal().rawValue)). Let it rest before resuming."
                publish(); return
            }
            guard transition(.resume) else { return }
            qa.resetClock()
            message = nil
            log("resume", detail: "after \(reason)")
        }
    }

    /// Evaluate the end-of-zone gates. Finishing is allowed when nothing blocks (or every overridable failure has an
    /// operator override). Returns via `view.gates` / `view.blockingGates`.
    public func evaluateGates() { queue.async { [self] in refreshGates(); publish() } }

    /// Record an explicit override for a failed, overridable gate.
    public func override(_ gate: QAGate.ID, reason: String) {
        queue.async { [self] in
            refreshGates()
            let r = reason.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !r.isEmpty, let g = gates.first(where: { $0.id == gate }), !g.passed, g.overridable,
                  !overrides.contains(where: { $0.gate == gate }) else { return }
            let o = QAOverride(gate: gate, reason: r, t: lastFrameT, measured: g.measured, limit: g.limit)
            overrides.append(o)
            log("qa_override", detail: o.logDetail)
            refreshGates(); publish()
        }
    }

    /// capturing/paused → finalising → completed | failed. Refused while a gate blocks.
    public func finish() {
        queue.async { [self] in
            guard state == .capturing || state.isPaused else { return }
            refreshGates()
            if !QAGateCheck.blocking(gates, overrides: overrides).isEmpty { publish(); return }
            guard transition(.finish) else { return }
            if pending != nil { log("poi_cancelled", detail: "capture finished while a POI was pending"); pending = nil }
            sink?.flushWindow()
            queue.async { [self] in
                sink?.drain()                    // keyframe callbacks are queued behind this block
                queue.async { [self] in
                    refreshGates()               // final measurements, after the last keyframe
                    for g in gates { log("qa_gate", detail: "gate=\(g.id.rawValue) passed=\(g.passed) measured=\(g.measured) limit=\(g.limit)\(g.provisional ? " (P)" : "")") }
                    finalise()
                }
            }
        }
    }

    /// Stop safely and keep the staged data as an incomplete capture (never a bundle).
    public func cancel() {
        queue.async { [self] in
            let wasActive = state.isActive
            guard transition(.cancel) else { return }
            guard wasActive, let s = staging else { return }
            sensor.stop()
            sink?.flushWindow()
            let done = { [self] in
                queue.async { [self] in
                    sink?.drain()
                    log("cancelled", detail: "operator cancelled; data kept as an incomplete capture (\(BundleStaging.suffix))")
                    s.close(); publish()
                }
            }
            if let v = video { v.finish { _ in done() } } else { done() }
        }
    }

    /// completed / failed / cancelled / ready → idle.
    public func reset() {
        queue.async { [self] in
            guard transition(.reset) else { return }
            staging = nil; sink = nil; video = nil; identity = nil; result = nil; pending = nil; message = nil
            publish()
        }
    }

    public func appDidEnterBackground() { queue.async { [self] in pauseOnQueue(.background) } }

    // MARK: - Drop POI

    /// Ask for a POI at the centre reticle; resolved on the next frame (the frame itself becomes its keyframe).
    public func dropPOI() {
        queue.async { [self] in
            guard state == .capturing else { poiMessage = DropPOI.Failure.notCapturing.message; publish(); return }
            guard pending == nil else { return }
            poiRequested = true
        }
    }

    public func confirmPOI(label: String, category: String? = nil) {
        queue.async { [self] in
            guard let p = pending else { return }
            let l = label.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !l.isEmpty else { poiMessage = DropPOI.Failure.emptyLabel.message; publish(); return }
            sink?.drain()                                      // its keyframe is on disk before the POI points at it
            finishConfirm(p, label: l, category: category)
        }
    }

    private func finishConfirm(_ p: PendingPOI, label l: String, category: String?) {
        // keyframeWritten() runs as queue.async after the write: process those first.
        queue.async { [self] in
            guard pending?.id == p.id else { return }
            guard written.contains(p.keyframeId) else {
                poiMessage = DropPOI.Failure.keyframeUnavailable.message
                log("poi_rejected", frameId: p.keyframeId, detail: "source keyframe was not written")
                pending = nil; publish(); return
            }
            let id = DropPOI.slug(for: l, taken: Set(pois.map(\.id)))
            let c = category?.trimmingCharacters(in: .whitespacesAndNewlines)
            let poi = CapturePOI(id: id, label: l, keyframeId: p.keyframeId, offsetCam: p.hit.offsetCam, t: p.t, category: c?.isEmpty == false ? c : nil)
            guard staging?.appendPOI(poi) != false else {
                poiMessage = "That POI could not be saved (see the capture log). Try again."
                pending = nil; publish(); return
            }
            pois.append(poi)
            log("poi", frameId: p.keyframeId, detail: String(format: "%@ depth=%.3fm highConfidence=%.0f%%", id, p.hit.depth, p.hit.highConfidenceFraction * 100))
            pending = nil
            poiMessage = "Saved “\(l)”"
            publish()
        }
    }

    public func cancelPOI() {
        queue.async { [self] in
            guard let p = pending else { return }
            log("poi_cancelled", frameId: p.keyframeId, detail: "operator cancelled the label")
            pending = nil; publish()
        }
    }

    // MARK: - sensor delegate (queue)

    public func sensor(didOutput frame: CaptureFrameSource) {
        let m = frame.meta
        guard state.isActive, state != .finalising else { return }
        lastFrameT = m.t; haveFrame = true
        tracker.update(m.markers, t: m.t)
        coverage.camera(m)
        if let change = segmenter.update(m) {
            segmentReason = change.reason
            log("segment_start", tracking: m.tracking, detail: "segment=\(change.segment) reason=\(change.reason); \(change.detail)")
            requestCameraLock()
        }
        if m.tracking != lastTracking {
            log("tracking_change", tracking: m.tracking, detail: m.trackingReason ?? "")
            lastTracking = m.tracking
        }
        if m.t - lastDeviceCheckT >= 1 {
            lastDeviceCheckT = m.t
            qa.device(thermal: conditions.thermal(), freeBytes: conditions.freeBytes())
            if qa.metrics.thermal.requiresRest, state == .capturing {
                log("thermal", detail: "thermal state \(qa.metrics.thermal.rawValue): rest required (Architecture §8)")
                pauseOnQueue(.thermal)
            }
        }
        guard state == .capturing, let sink else { publishThrottled(m.t); return }
        qa.frame(m)
        if let v = video, let src = frame.videoSource {
            let before = v.snapshot.t0
            v.append(src, timestamp: m.t)
            if before == nil, let t0 = v.snapshot.t0 {
                log("video_start", tracking: m.tracking, detail: String(format: "t0=%.6f; video PTS = ARKit timestamp - t0; pauses are kept as gaps", t0))
            }
        }
        if poiRequested {
            poiRequested = false
            handlePOI(frame, sink: sink)
        } else {
            sink.consume(frame, segment: segmenter.segment, newMarker: !tracker.newlyTracked.isEmpty)
        }
        qa.droppedKeyframes(sink.snapshot.droppedQueueFull)
        qa.markers(tracker)
        publishThrottled(m.t)
    }

    public func sensor(didUpdateMesh anchors: [MeshAnchorSnapshot], removed: [UUID]) {
        guard state.isActive else { return }
        if !anchors.isEmpty { mesh.update(anchors) }
        if !removed.isEmpty { mesh.remove(removed) }
    }

    public func sensorWasInterrupted() {
        guard state.isActive, state != .finalising else { return }
        qa.interrupted()
        log("interruption", detail: "AR session interrupted")
        pauseOnQueue(.interruption)
    }

    public func sensorInterruptionEnded() {
        guard state.isActive else { return }
        log("interruption_end", detail: "AR session resumed by ARKit; capture stays paused until the operator resumes")
        log("continuity_uncertain", detail: "continuity across the interruption is not established; the approved segment rules (limited→normal, jump > 0.10 m) decide segmentation")
        publish()
    }

    public func sensor(didFail error: CaptureFailure) {
        guard state.isActive else { return }
        log("session_failed", detail: error.message)
        sensor.stop()
        let s = staging
        if let v = video { v.finish { _ in } }
        sink?.drain()
        s?.close()
        fail(error, from: .sessionFailed(error))
    }

    // MARK: - internals (queue)

    @discardableResult
    private func transition(_ e: CaptureEvent) -> Bool {
        guard let next = CaptureLifecycle.next(state, e) else { return false }
        state = next
        publish()
        return true
    }

    /// Every failure goes through a lifecycle transition (start-time failures from `ready`, session failures while
    /// capturing or paused, finalisation failures while finalising).
    private func fail(_ f: CaptureFailure, from _: CaptureEvent) {
        if state == .finalising { transition(.finalisationFailed(f)) } else { transition(.sessionFailed(f)) }
    }

    private func pauseOnQueue(_ reason: CaptureState.PauseReason) {
        guard state == .capturing || state.isPaused else { return }
        let wasCapturing = state == .capturing
        guard transition(.pause(reason)) else { return }
        if wasCapturing { sink?.flushWindow() }
        qa.resetClock()
        log("pause", detail: "\(reason)")
    }

    private func handlePOI(_ frame: CaptureFrameSource, sink: FrameSink) {
        let m = frame.meta
        func reject(_ f: DropPOI.Failure) {
            poiMessage = f.message
            log("poi_rejected", tracking: m.tracking, detail: f.message)
            sink.consume(frame, segment: segmenter.segment, newMarker: !tracker.newlyTracked.isEmpty)
        }
        guard m.tracking == .normal else { reject(.trackingNotNormal(m.trackingReason ?? m.tracking.rawValue)); return }
        guard let depth = frame.copyDepth() else { reject(.noDepth); return }
        switch DropPOI.centreHit(depth: depth, meta: m, policy: options.poi) {
        case let .failure(f): reject(f)
        case let .success(hit):
            guard let kf = sink.forceKeyframe(frame, segment: segmenter.segment) else { reject(.keyframeUnavailable); return }
            pending = PendingPOI(keyframeId: kf, t: m.t, hit: hit)
            poiMessage = nil
            log("poi_hit", frameId: kf, tracking: m.tracking, detail: String(format: "offsetCam=[%.4f, %.4f, %.4f] depth=%.3fm", hit.offsetCam[0], hit.offsetCam[1], hit.offsetCam[2], hit.depth))
            publish()
        }
    }

    private func keyframeWritten(_ k: WrittenKeyframe) {
        written.insert(k.id)
        qa.keyframe(k)
        if let d = k.depth { coverage.add(depth: d, meta: k.meta) }
        tracker.recordKeyframeObservations(k.meta.markers.filter(\.isTracked).map(\.markerId))
        qa.markers(tracker)
    }

    private func requestCameraLock() {
        guard sensor.capabilities.configurableCamera else {
            log("camera_lock", detail: "unavailable: configurableCaptureDeviceForPrimaryCamera not supported; exposure/focus stay automatic")
            return
        }
        let seg = segmenter.segment
        sensor.lockCamera(settle: options.cameraSettleSeconds) { [weak self] report in
            self?.queue.async { [weak self] in
                guard let self, state.isActive else { return }
                cameraLock = report
                log("camera_lock", detail: "segment=\(seg) readBack \(report.locked ? "LOCKED" : "NOT locked"): \(report.summary)")
                publish()
            }
        }
    }

    private func refreshGates() {
        qa.markers(tracker)
        gates = qa.gates(markersEnabled: !registry.enabled.isEmpty)
    }

    private func finalise() {
        guard let s = staging else { fail(.finalisation("no staging folder"), from: .finish); return }
        sensor.finalSnapshot { [self] snap in
            queue.async { [self] in
                sensor.stop()
                var omitted: [BundleManifest.Omitted] = []
                if let finalAnchors = snap.meshAnchors { mesh.applyFinal(finalAnchors) }
                if let r = mesh.export(to: s, usedFinalSnapshot: snap.meshAnchors != nil) {
                    log("mesh_export", detail: "anchors=\(r.anchors) vertices=\(r.vertices) faces=\(r.faces) invalidFacesSkipped=\(r.invalidFacesSkipped) finalSnapshot=\(r.usedFinalSnapshot)")
                } else {
                    let why = sensor.capabilities.sceneReconstruction ? "no scene reconstruction mesh anchors were received" : "scene reconstruction is not supported on this device"
                    omitted.append(.init(path: "mesh.ply", reason: why)); notes.append("mesh.ply omitted: \(why)")
                    log("mesh_export", detail: "omitted: \(why)")
                }
                switch snap.worldMap {
                case let .success(data):
                    s.writeFile("worldmap.arworldmap", data)
                    log("worldmap", detail: "saved \(data.count) bytes")
                case let .failure(f):
                    omitted.append(.init(path: "worldmap.arworldmap", reason: f.message)); notes.append("worldmap.arworldmap omitted: \(f.message)")
                    log("worldmap", detail: "omitted: \(f.message)")
                }
                let afterVideo = { [self] in
                    queue.async { [self] in
                        sink?.drain()
                        let st = sink?.snapshot
                        log("session_end", detail: "keyframes=\(st?.keyframesWritten ?? 0) droppedQueueFull=\(st?.droppedQueueFull ?? 0) copyFailed=\(st?.droppedCopyFailed ?? 0) depthMissing=\(st?.depthMissing ?? 0) depthInvalid=\(st?.depthInvalid ?? 0) segments=\(segmenter.segment + 1) overrides=\(overrides.count)")
                        let caps = sensor.capabilities
                        do {
                            if !s.rejected.isEmpty {
                                notes.append("\(s.rejected.count) record(s) skipped (failed the bundle contract; see capture_log.csv record_rejected): " + s.rejected.prefix(3).joined(separator: " | "))
                            }
                            result = try BundleFinaliser.finalise(s, FinaliseInputs(
                                synthetic: options.synthetic, device: .init(model: caps.deviceModel, os: caps.systemVersion, app: options.appVersion), omitted: omitted))
                            transition(.finalised)
                        } catch {
                            notes.append("bundle kept as incomplete capture: \(s.stagingURL.lastPathComponent)")
                            _ = transition(.finalisationFailed(error as? CaptureFailure ?? .finalisation(error.localizedDescription)))
                        }
                    }
                }
                if let v = video {
                    v.finish { [self] stats in
                        queue.async { [self] in
                            if stats.state == "completed" {
                                log("video_end", detail: String(format: "frames=%d droppedNotReady=%d droppedNoBuffer=%d nonMonotonic=%d t0=%.6f lastPTS=%.3fs size=%dx%d bytes=%lld",
                                                                stats.appended, stats.droppedNotReady, stats.droppedNoBuffer, stats.droppedNonMonotonic,
                                                                stats.t0 ?? 0, stats.lastPTS ?? 0, stats.width, stats.height, stats.fileBytes ?? 0))
                            } else {
                                let why = "video recording \(stats.state)" + (stats.error.map { ": \($0)" } ?? "")
                                omitted.append(.init(path: "video.mov", reason: why)); notes.append("video.mov omitted: \(why)")
                                log("video_end", detail: "omitted: \(why)")
                            }
                            afterVideo()
                        }
                    }
                } else {
                    omitted.append(.init(path: "video.mov", reason: "raw video recording was turned off for this capture"))
                    notes.append("video.mov omitted: recording off")
                    log("video_end", detail: "omitted: raw video recording was turned off for this capture")
                    afterVideo()
                }
            }
        }
    }

    /// capture_log.csv rows use the ARKit frame clock (the last frame's timestamp). Before the first frame of a
    /// capture there is no frame time yet; those rows use the system uptime clock and say so in `detail`.
    private func log(_ event: String, frameId: String? = nil, tracking: TrackingState? = nil, detail: String = "") {
        let t = haveFrame ? lastFrameT : ProcessInfo.processInfo.systemUptime
        let d = haveFrame ? detail : detail + (detail.isEmpty ? "" : " ") + "[t=uptime clock, before the first frame]"
        staging?.log(CaptureLogEntry(t: t, event: event, frameId: frameId, tracking: tracking ?? lastTracking, detail: d))
    }

    private func publishThrottled(_ t: Double) {
        guard t - lastPublishT >= options.publishInterval || t < lastPublishT else { return }
        lastPublishT = t
        publish()
    }

    private func publish() {
        let v = makeView()
        DispatchQueue.main.async { [weak self] in self?.view = v }
    }

    /// The current view state, built synchronously on the engine queue (tests; never call from that queue).
    public func currentView() -> CaptureViewState { queue.sync { makeView() } }

    private func makeView() -> CaptureViewState {
        var v = CaptureViewState(capabilities: sensor.capabilities, permission: sensor.permissionStatus())
        v.state = state; v.identity = identity
        v.segment = segmenter.segment; v.lastSegmentReason = segmentReason
        v.metrics = qa.metrics
        v.markersEnabled = !registry.enabled.isEmpty
        v.warnings = state == .capturing || state.isPaused ? qa.warnings(markersEnabled: v.markersEnabled) : []
        v.markers = tracker.status.values.sorted { $0.id < $1.id }
        v.coverage = CoverageSnapshot(cellSize: coverage.cellSize, cells: Array(coverage.observed.prefix(30_000)),
                                      trajectory: Array(coverage.trajectory.suffix(3000)), heading: coverage.heading,
                                      observedAreaM2: coverage.observedAreaM2, pathLength: coverage.pathLength)
        v.cameraLock = cameraLock; v.video = video?.snapshot; v.frameSink = sink?.snapshot
        v.pendingPOI = pending; v.poiMessage = poiMessage; v.pois = pois
        v.gates = gates; v.overrides = overrides; v.blockingGates = QAGateCheck.blocking(gates, overrides: overrides)
        v.result = result; v.notes = notes; v.stagingURL = staging?.stagingURL; v.message = message
        if case let .failed(f) = state, v.message == nil { v.message = f.message }
        return v
    }

    /// Wait for all engine work queued so far (tests).
    public func sync() { queue.sync {} }
}
