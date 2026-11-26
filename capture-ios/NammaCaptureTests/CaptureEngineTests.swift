import CoreVideo
import Foundation
import NammaCaptureEngine
import NammaCore
import NammaDiagnostics
import Testing

// M3-A unit tests of the production capture engine. All inputs are SYNTHETIC (SyntheticCapture.swift); these tests
// prove the processing logic, not physical sensor behaviour.

@Suite("M3-A capture lifecycle (state machine)")
struct LifecycleTests {
    @Test func validPathAndTerminalReset() {
        var s = CaptureState.idle
        for e: CaptureEvent in [.configure, .needPermission, .permissionGranted, .start, .pause(.operatorRequest), .resume, .finish, .finalised] {
            let n = CaptureLifecycle.next(s, e)
            #expect(n != nil, "\(e) from \(s)")
            s = n!
        }
        #expect(s == .completed)
        #expect(CaptureLifecycle.next(s, .reset) == .idle)
    }

    @Test func invalidTransitionsAreRejected() {
        #expect(CaptureLifecycle.next(.idle, .start) == nil)            // cannot start unconfigured
        #expect(CaptureLifecycle.next(.capturing, .start) == nil)       // repeated start
        #expect(CaptureLifecycle.next(.capturing, .finalised) == nil)   // cannot complete without finalising
        #expect(CaptureLifecycle.next(.completed, .pause(.operatorRequest)) == nil)
        #expect(CaptureLifecycle.next(.finalising, .cancel) == nil)     // finalisation is never torn down half-way
        #expect(CaptureLifecycle.next(.idle, .resume) == nil)
        #expect(CaptureLifecycle.next(.cancelled, .finish) == nil)
    }

    @Test func failuresAndCancellation() {
        #expect(CaptureLifecycle.next(.awaitingPermissions, .permissionDenied) == .failed(.permissionDenied))
        #expect(CaptureLifecycle.next(.configuring, .configurationFailed(.unsupportedDevice(["x"]))) == .failed(.unsupportedDevice(["x"])))
        #expect(CaptureLifecycle.next(.finalising, .finalisationFailed(.noKeyframes)) == .failed(.noKeyframes))
        for s: CaptureState in [.configuring, .awaitingPermissions, .ready, .capturing, .paused(.interruption)] {
            #expect(CaptureLifecycle.next(s, .cancel) == .cancelled)
        }
        #expect(CaptureLifecycle.next(.paused(.operatorRequest), .pause(.thermal)) == .paused(.thermal))
    }
}

@Suite("M3-A coordinator lifecycle (synthetic sensor)")
struct CoordinatorLifecycleTests {
    func make(_ sensor: SyntheticSensor = SyntheticSensor(), registry: MarkerRegistry = measuredRegistry(),
              conditions: DeviceConditions = normalConditions()) -> (CaptureCoordinator, SyntheticSensor, URL) {
        let root = Synth.tempDir("life")
        var o = CaptureOptions(); o.synthetic = true; o.recordVideo = false
        return (CaptureCoordinator(sensor: sensor, storageRoot: root, registry: registry, conditions: conditions, options: o), sensor, root)
    }
    let id = CaptureIdentity(venue: "synthetic-room", zone: "zone-1")

    @Test func repeatedStartCreatesOneSession() {
        let (c, s, _) = make()
        c.configure(id)
        #expect(waitUntil { c.currentView().state == .ready })
        c.start(); c.start(); c.start()
        #expect(waitUntil { c.currentView().state == .capturing })
        c.sync()
        #expect(s.startCount == 1)
        c.cancel(); c.sync()
    }

    @Test func pauseResumeAndCancelKeepsIncompleteData() {
        let (c, s, _) = make()
        c.configure(id); _ = waitUntil { c.currentView().state == .ready }
        c.start(); _ = waitUntil { c.currentView().state == .capturing }
        c.pause()
        #expect(waitUntil { c.currentView().state == .paused(.operatorRequest) })
        c.resume()
        #expect(waitUntil { c.currentView().state == .capturing })
        c.cancel()
        #expect(waitUntil { c.currentView().state == .cancelled })
        c.sync(); c.sync()
        let staging = c.currentView().stagingURL!
        #expect(staging.lastPathComponent.hasSuffix(BundleStaging.suffix))
        #expect(FileManager.default.fileExists(atPath: staging.appendingPathComponent("capture_log.csv").path))
        #expect(!FileManager.default.fileExists(atPath: staging.appendingPathComponent("manifest.json").path))
        #expect(s.stopCount >= 1)
    }

    @Test func permissionDeniedUnsupportedStorageIdentityAndMarkers() {
        let denied = SyntheticSensor(); denied.permission = .notDetermined; denied.permissionAnswer = .denied
        let (c1, _, _) = make(denied); c1.configure(id)
        #expect(waitUntil { c1.currentView().state == .failed(.permissionDenied) })

        let (c2, _, _) = make(SyntheticSensor(supported: false)); c2.configure(id)
        #expect(waitUntil { if case .failed(.unsupportedDevice) = c2.currentView().state { return true }; return false })

        let (c3, _, _) = make(conditions: normalConditions(free: 100_000_000)); c3.configure(id)
        #expect(waitUntil { if case .failed(.insufficientStorage) = c3.currentView().state { return true }; return false })

        let (c4, _, _) = make(); c4.configure(CaptureIdentity(venue: "Bad Venue", zone: "zone-A"))
        #expect(waitUntil { c4.currentView().state == .failed(.invalidIdentity([.venueNotSlug, .zoneInvalid])) })

        let (c5, _, _) = make(registry: .bundled); c5.configure(id)
        #expect(waitUntil { c5.currentView().state == .failed(.markersNotMeasured(["namma-marker-A"])) })
    }

    @Test func backgroundAndInterruptionPauseWithoutAutoResume() {
        let (c, s, _) = make()
        c.configure(id); _ = waitUntil { c.currentView().state == .ready }
        c.start(); _ = waitUntil { c.currentView().state == .capturing }
        s.interrupt()
        #expect(c.currentView().state == .paused(.interruption))
        s.endInterruption()
        #expect(c.currentView().state == .paused(.interruption))   // never resumes by itself
        c.resume(); #expect(waitUntil { c.currentView().state == .capturing })
        c.appDidEnterBackground(); #expect(waitUntil { c.currentView().state == .paused(.background) })
        c.cancel(); c.sync()
    }

    @Test func thermalRestPausesAndBlocksResume() {
        var hot = ThermalLevel.nominal
        let (c, s, _) = make(conditions: DeviceConditions(thermal: { hot }, freeBytes: { 50_000_000_000 }))
        c.configure(id); _ = waitUntil { c.currentView().state == .ready }
        c.start(); _ = waitUntil { c.currentView().state == .capturing }
        hot = .serious
        s.deliver([SyntheticFrame(meta: Synth.meta(t: 10, pose: Synth.pose(x: 0, z: 0)))])
        #expect(c.currentView().state == .paused(.thermal))
        c.resume(); c.sync()
        #expect(c.currentView().state == .paused(.thermal))
        hot = .fair
        c.resume(); #expect(waitUntil { c.currentView().state == .capturing })
        c.cancel(); c.sync()
    }

    @Test func startFailureIsAReportedFailedState() {
        let s = SyntheticSensor(); s.startError = CaptureFailure.sessionFailed("SYNTHETIC start failure")
        let (c, _, _) = make(s)
        c.configure(id); _ = waitUntil { c.currentView().state == .ready }
        c.start()
        #expect(waitUntil { if case .failed = c.currentView().state { return true }; return false })
    }
}

@Suite("M3-A keyframe selection")
struct KeyframeSelectorTests {
    var policy: KeyframePolicy { var p = KeyframePolicy(); p.candidateWindowFrames = 3; return p }

    @Test func firstValidFrameOfSegmentIsImmediate() {
        var s = KeyframeSelector(policy: policy)
        let limited = s.offer(Synth.meta(t: 0, pose: Synth.pose(x: 0, z: 0), tracking: .limited, reason: "initializing"), segment: 0) { 1 }
        #expect(limited == .init())
        let d = s.offer(Synth.meta(t: 0.1, pose: Synth.pose(x: 0, z: 0)), segment: 0) { 1 }
        #expect(d.hold && d.emit && d.reason == .firstOfSegment)
        s.didEmit(transform: Synth.pose(x: 0, z: 0))
        let d2 = s.offer(Synth.meta(t: 0.2, pose: Synth.pose(x: 0, z: 0)), segment: 1) { 1 }   // new segment
        #expect(d2.reason == .firstOfSegment)
    }

    @Test func translationAndRotationThresholds() {
        var s = KeyframeSelector(policy: policy)
        s.didEmit(transform: Synth.pose(x: 0, z: 0))
        #expect(!s.offer(Synth.meta(t: 1, pose: Synth.pose(x: 0.099, z: 0)), segment: 0) { 1 }.hold)
        #expect(!s.offer(Synth.meta(t: 1.1, pose: Synth.pose(x: 0, z: 0, yaw: 4.9 * .pi / 180)), segment: 0) { 1 }.hold)
        #expect(s.offer(Synth.meta(t: 1.2, pose: Synth.pose(x: 0.1, z: 0)), segment: 0) { 1 }.hold)
        var r = KeyframeSelector(policy: policy)
        r.didEmit(transform: Synth.pose(x: 0, z: 0))
        #expect(r.offer(Synth.meta(t: 1, pose: Synth.pose(x: 0, z: 0, yaw: 5.01 * .pi / 180)), segment: 0) { 1 }.hold)
    }

    @Test func sharpestCandidateOfTheWindowWins() {
        var s = KeyframeSelector(policy: policy)
        s.didEmit(transform: Synth.pose(x: 0, z: 0))
        let a = s.offer(Synth.meta(t: 1, pose: Synth.pose(x: 0.2, z: 0)), segment: 0) { 5 }   // opens window, held
        let b = s.offer(Synth.meta(t: 1.1, pose: Synth.pose(x: 0.21, z: 0)), segment: 0) { 9 } // sharper: replaces
        let c = s.offer(Synth.meta(t: 1.2, pose: Synth.pose(x: 0.22, z: 0)), segment: 0) { 2 } // blurrier: kept b; window full
        #expect(a.hold && !a.emit)
        #expect(b.hold && !b.emit)
        #expect(!c.hold && c.emit && c.reason == .motion)
    }

    @Test func limitedTrackingClosesWindowEarlyAndNeverSelects() {
        var s = KeyframeSelector(policy: policy)
        s.didEmit(transform: Synth.pose(x: 0, z: 0))
        _ = s.offer(Synth.meta(t: 1, pose: Synth.pose(x: 0.2, z: 0)), segment: 0) { 5 }
        let d = s.offer(Synth.meta(t: 1.1, pose: Synth.pose(x: 0.3, z: 0), tracking: .limited, reason: "excessiveMotion"), segment: 0) { 9 }
        #expect(!d.hold && d.emit)
        #expect(!s.windowOpen)
    }

    @Test func markerTriggerOpensWindowWithoutMotion() {
        var s = KeyframeSelector(policy: policy)
        s.didEmit(transform: Synth.pose(x: 0, z: 0))
        let d = s.offer(Synth.meta(t: 1, pose: Synth.pose(x: 0.01, z: 0)), segment: 0, markerTrigger: true) { 1 }
        #expect(d.hold && s.windowReason == .marker)
    }

    @Test func laplacianVarianceRanksSharpOverSmooth() {
        let sharp = Sharpness.of(Synth.image(sharp: true, width: 320, height: 240), stride: 2)!
        let smooth = Sharpness.of(Synth.image(sharp: false, width: 320, height: 240), stride: 2)!
        #expect(sharp > 100 * max(smooth, 1))
    }
}

@Suite("M3-A FrameSink, depth and confidence")
struct FrameSinkTests {
    final class SlowEncoder: KeyframeEncoder {
        let gate = DispatchSemaphore(value: 0)
        func jpeg(_ image: CVPixelBuffer, quality: Double) throws -> Data { gate.wait(); return Data([0xFF, 0xD8, 0xFF, 0xD9]) }
    }

    func staging(_ io: StagingIO = FileStagingIO()) throws -> BundleStaging {
        try BundleStaging(root: Synth.tempDir("sink"), identity: CaptureIdentity(venue: "synthetic-room", zone: "zone-1"), io: io)
    }

    @Test func boundedQueueDropsAndCountsWithStableIds() throws {
        let enc = SlowEncoder()
        var p = KeyframePolicy(); p.queueCapacity = 2; p.candidateWindowFrames = 1
        let s = try staging()
        let sink = FrameSink(policy: p, staging: s, encoder: enc)
        let counter = SyntheticFrame.Counter()
        for i in 0..<6 { sink.consume(SyntheticFrame(meta: Synth.meta(t: Double(i), pose: Synth.pose(x: Double(i) * 0.2, z: 0)), copies: counter), segment: 0, newMarker: false) }
        let st = sink.snapshot
        #expect(st.keyframesAccepted == 2)
        #expect(st.droppedQueueFull == 4)
        #expect(st.maxQueueDepth == 2)
        for _ in 0..<2 { enc.gate.signal() }
        sink.drain()
        let frames = try JSONLines.decode(FrameRecord.self, from: Data(contentsOf: s.url("frames.jsonl")), contract: "frame")
        #expect(frames.map(\.id) == ["kf_0000", "kf_0001"])
        #expect(frames.map(\.t) == [0, 1])                     // each record keeps its own frame's time and pose
        #expect(frames[1].transform == Synth.pose(x: 0.2, z: 0))
        let log = try String(contentsOf: s.url("capture_log.csv"), encoding: .utf8)
        #expect(log.components(separatedBy: "keyframe_dropped").count - 1 == 4)
    }

    @Test func depthAndConfidenceAreWrittenFromTheSameFrame() throws {
        let s = try staging()
        let sink = FrameSink(staging: s)
        var d = Synth.depth(distance: 1.25, lowConfidenceRows: 3)
        sink.consume(SyntheticFrame(meta: Synth.meta(t: 5, pose: Synth.pose(x: 0, z: 0)), depth: d), segment: 0, newMarker: false)
        // a frame without depth: recorded explicitly missing
        let noDepth = Synth.meta(t: 6, pose: Synth.pose(x: 0, z: 0), depth: false)
        _ = sink.forceKeyframe(SyntheticFrame(meta: noDepth), segment: 0)
        // invalid confidence (value 3) and a wrong-size depth: never written
        d = OwnedDepth(width: 256, height: 192, depth: Synth.depth().depth, confidence: Data([UInt8](repeating: 3, count: 256 * 192)))
        _ = sink.forceKeyframe(SyntheticFrame(meta: Synth.meta(t: 7, pose: Synth.pose(x: 0, z: 0)), depth: d), segment: 0)
        _ = sink.forceKeyframe(SyntheticFrame(meta: Synth.meta(t: 8, pose: Synth.pose(x: 0, z: 0)),
                                              depth: OwnedDepth(width: 128, height: 96, depth: Data(count: 128 * 96 * 4), confidence: Data(count: 128 * 96))), segment: 0)
        sink.drain()
        let frames = try JSONLines.decode(FrameRecord.self, from: Data(contentsOf: s.url("frames.jsonl")), contract: "frame")
        #expect(frames.map(\.depth) == ["depth/kf_0000.f32", nil, nil, nil])
        let raw = try Data(contentsOf: s.url("depth/kf_0000.f32"))
        #expect(raw.count == 256 * 192 * 4)
        #expect(DepthEncoding.decodeDepth(raw)!.allSatisfy { $0 == 1.25 })
        let conf = try Data(contentsOf: s.url("depth/kf_0000.conf"))
        #expect(conf.count == 256 * 192 && conf.prefix(256 * 3).allSatisfy { $0 == 1 } && conf.suffix(256).allSatisfy { $0 == 2 })
        let st = sink.snapshot
        #expect(st.depthMissing == 1 && st.depthInvalid == 2)
    }

    @Test func rowStridePackingDropsPadding() {
        // 3 × 2 Float32 depth rows with 8 bytes of padding per row
        let w = 3, h = 2, bpr = w * 4 + 8
        var raw = [UInt8](repeating: 0xEE, count: bpr * h)
        let values: [Float] = [1, 2, 3, 4, 5, 6]
        for r in 0..<h { for c in 0..<w { withUnsafeBytes(of: values[r * w + c].bitPattern.littleEndian) { for (k, b) in $0.enumerated() { raw[r * bpr + c * 4 + k] = b } } } }
        let packed = raw.withUnsafeBytes { PixelBufferCopy.packRows(base: $0.baseAddress!, width: w, height: h, bytesPerRow: bpr, bytesPerPixel: 4) }
        #expect(DepthEncoding.decodeDepth(packed) == values)
    }

    @Test func ownedDepthValidation() {
        let ok = Synth.depth()
        #expect(ok.problems.isEmpty)
        #expect(OwnedDepth(width: 4, height: 4, depth: Data(count: 60), confidence: Data(count: 16)).problems == [.depthLength(60)])
        #expect(OwnedDepth(width: 2, height: 2, depth: Data(count: 16), confidence: Data([0, 1, 2, 7])).problems == [.confidenceValue(index: 3)])
        let invalid = OwnedDepth(width: 1, height: 1, depth: DepthEncoding.encodeDepth([.nan]), confidence: Data([0]))
        #expect(invalid.depthAt(0, 0).isNaN)   // ARKit invalid depth is kept as-is, never replaced
    }
}

@Suite("M3-A mesh export")
struct MeshTests {
    @Test func addUpdateRemoveAndFinalTransform() {
        let m = MeshExporter()
        let a = boxAnchor(at: 0), b = boxAnchor(at: 3)
        m.update([a, b])
        m.update([MeshAnchorSnapshot(id: a.id, transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1], vertices: a.vertices, triangles: a.triangles)])
        m.remove([b.id])
        let st = m.snapshot
        #expect(st.adds == 2 && st.updates == 1 && st.removals == 1 && st.anchors == 1)
        let (v, f, invalid) = m.worldMesh()
        #expect(v.count == 8 && f.count == 36 && invalid == 0)
        #expect(v[0] == SIMD3<Float>(0.5, -0.5, -0.5))   // local (-0.5,-0.5,-0.5) moved by the updated transform (+1 x)
        // the session's final anchor set replaces the store (removed anchors excluded)
        let c = boxAnchor(at: -2)
        m.applyFinal([c])
        #expect(m.snapshot.anchors == 1)
        #expect(m.worldMesh().vertices[0] == SIMD3<Float>(-2.5, -0.5, -2.5))
    }

    @Test func invalidFacesAreSkippedAndBudgetIsBounded() {
        let m = MeshExporter(maxVertices: 10)
        let bad = MeshAnchorSnapshot(id: UUID(), transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                                     vertices: [[0, 0, 0], [1, 0, 0], [0, 1, 0]], triangles: [0, 1, 2, 0, 1, 9])
        m.update([bad])
        #expect(m.worldMesh().faces == [0, 1, 2])
        #expect(m.worldMesh().invalidFaces == 1)
        m.update([boxAnchor(at: 0)])                     // 8 more vertices would exceed 10
        #expect(m.snapshot.rejectedOverBudget == 1)
    }

    @Test func stridedVerticesAnd16BitIndices() {
        // stride 16 (float3 + 4 bytes padding), offset 4
        var raw = [UInt8](repeating: 0, count: 4 + 16 * 2)
        let vals: [Float] = [1, 2, 3, 4, 5, 6]
        for (i, v) in vals.enumerated() {
            let o = 4 + (i / 3) * 16 + (i % 3) * 4
            withUnsafeBytes(of: v.bitPattern.littleEndian) { for (k, b) in $0.enumerated() { raw[o + k] = b } }
        }
        let verts = raw.withUnsafeBytes { MeshExporter.copyVertices(from: $0.baseAddress!, offset: 4, stride: 16, count: 2) }
        #expect(verts == [SIMD3(1, 2, 3), SIMD3(4, 5, 6)])
        let idx: [UInt16] = [0, 1, 2, 2, 1, 0]
        let out = idx.withUnsafeBytes { MeshExporter.copyIndices(from: $0.baseAddress!, faceCount: 2, bytesPerIndex: 2) }
        #expect(out == [0, 1, 2, 2, 1, 0])
    }

    @Test func plyIsBinaryLittleEndianWithFixtureElements() {
        let data = MeshExporter.ply(vertices: [SIMD3(1, 2, 3), SIMD3(4, 5, 6), SIMD3(7, 8, 9)], faces: [0, 1, 2], comment: "test")
        let text = String(decoding: data.prefix(260), as: UTF8.self)
        #expect(text.hasPrefix("ply\nformat binary_little_endian 1.0\n"))
        #expect(text.contains("element vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n"))
        let header = text.range(of: "end_header\n")!
        let body = data.dropFirst(text.utf8.distance(from: text.utf8.startIndex, to: header.upperBound.samePosition(in: text.utf8)!))
        #expect(body.count == 3 * 12 + 13)
    }
}

@Suite("M3-A markers, segments and Drop POI")
struct MarkerSegmentPOITests {
    let wfm = [1.0, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0.5, 1.2, -3, 1]

    @Test func registryRequiresMeasuredUniqueMarkers() {
        var r = MarkerRegistry([MarkerDefinition(id: "m", imageName: "m", nominalWidthMetres: 0.15), MarkerDefinition(id: "m", imageName: "x", nominalWidthMetres: 0.2)])
        #expect(r.markers.count == 1)                        // ids are unique
        #expect(r.unmeasured == ["m"])
        r.setMeasuredWidth("m", metres: 1.5)                 // implausible (metres typed as decimetres)
        #expect(r.unmeasured == ["m"])
        r.setMeasuredWidth("m", metres: 0.1497)
        #expect(r.unmeasured.isEmpty)
        #expect(r.markers[0].measuredSize == [0.1497, 0.1497])
    }

    @Test func trackerCountsEpisodesAndIgnoresUnknownIds() {
        var t = MarkerTracker(registry: measuredRegistry())
        let seen = MarkerSighting(markerId: "namma-marker-A", worldFromMarker: wfm, size: [0.15, 0.15], isTracked: true)
        let other = MarkerSighting(markerId: "someone-else", worldFromMarker: wfm, size: [0.15, 0.15], isTracked: true)
        t.update([seen, other], t: 1); #expect(t.newlyTracked == ["namma-marker-A"])
        t.update([seen], t: 2); #expect(t.newlyTracked.isEmpty)
        t.update([], t: 3)
        t.update([seen], t: 4)
        let s = t.status["namma-marker-A"]!
        #expect(s.episodes == 2 && s.framesTracked == 3 && s.firstSeen == 1 && s.lastSeen == 4)
        #expect(t.status["someone-else"] == nil)
        #expect(t.revisitedIds == ["namma-marker-A"])
    }

    @Test func segmentsSplitOnRecoveryAndPoseJumpOnly() {
        var seg = CaptureSegmenter()
        let frames: [FrameMeta] = [
            Synth.meta(t: 0, pose: Synth.pose(x: 0, z: 0), tracking: .limited, reason: "initializing"),
            Synth.meta(t: 1, pose: Synth.pose(x: 0, z: 0)),                       // first normal: NOT a split
            Synth.meta(t: 2, pose: Synth.pose(x: 0.05, z: 0)),
            Synth.meta(t: 3, pose: Synth.pose(x: 0.06, z: 0), tracking: .limited, reason: "excessiveMotion"),
            Synth.meta(t: 4, pose: Synth.pose(x: 0.07, z: 0)),                    // limited → normal: segment 1
            Synth.meta(t: 5, pose: Synth.pose(x: 0.17, z: 0)),                    // 0.10 m exactly: not > 0.10
            Synth.meta(t: 6, pose: Synth.pose(x: 0.40, z: 0)),                    // 0.23 m jump: segment 2
        ]
        let changes = frames.compactMap { seg.update($0) }
        #expect(changes.map(\.segment) == [1, 2])
        #expect(changes.map(\.reason) == ["trackingRecovered", "poseJump"])
        #expect(changes.map(\.t) == [4, 6])
    }

    @Test func centreRayHitIsCameraRelative() throws {
        let m = Synth.meta(t: 1, pose: Synth.pose(x: 5, z: 5, yaw: 1))
        let hit = try DropPOI.centreHit(depth: Synth.depth(distance: 2.5), meta: m).get()
        #expect(abs(hit.depth - 2.5) < 1e-6)
        #expect(abs(hit.offsetCam[0]) < 1e-9 && abs(hit.offsetCam[1]) < 1e-9 && abs(hit.offsetCam[2] + 2.5) < 1e-6) // −Z ahead, camera frame
        // the POI follows the keyframe pose: world = worldFromCamera × offsetCam
        let poi = CapturePOI(id: "x", label: "X", keyframeId: "kf_0000", offsetCam: hit.offsetCam, t: 1, category: nil)
        let rec = FrameRecord(id: "kf_0000", t: 1, image: "keyframes/kf_0000.jpg", depth: nil, confidence: nil, width: 1920, height: 1440,
                              intrinsics: Synth.intrinsics, transform: m.transform, tracking: .normal, trackingReason: nil, segment: 0)
        let w = poi.world(in: rec)
        #expect(abs(w.x - (5 - 2.5 * sin(1))) < 1e-6 && abs(w.z - (5 - 2.5 * cos(1))) < 1e-6)
    }

    @Test func centreRayRejectsMissingUnreliableAndOutOfRangeDepth() {
        let m = Synth.meta(t: 1, pose: Synth.pose(x: 0, z: 0))
        let low = OwnedDepth(width: 256, height: 192, depth: Synth.depth().depth, confidence: Data([UInt8](repeating: 1, count: 256 * 192)))
        #expect(DropPOI.centreHit(depth: low, meta: m) == .failure(.lowConfidence(fraction: 0)))
        #expect(DropPOI.centreHit(depth: OwnedDepth(width: 256, height: 192, depth: Synth.depth().depth, confidence: nil), meta: m) == .failure(.noConfidence))
        #expect(DropPOI.centreHit(depth: Synth.depth(distance: 7), meta: m) == .failure(.outOfRange(metres: 7)))
        #expect(DropPOI.centreHit(depth: Synth.depth(distance: 0.05), meta: m) == .failure(.outOfRange(metres: Double(Float(0.05)))))
    }

    @Test func poiSlugsAreStableUniqueAndValid() {
        #expect(DropPOI.slug(for: "Main Whiteboard", taken: []) == "main-whiteboard")
        #expect(DropPOI.slug(for: "Main Whiteboard", taken: ["main-whiteboard"]) == "main-whiteboard-2")
        #expect(DropPOI.slug(for: "Café — Room 101!", taken: []) == "cafe-room-101")
        #expect(DropPOI.slug(for: "!!!", taken: []) == "poi")
        let long = DropPOI.slug(for: String(repeating: "word ", count: 30), taken: [])
        #expect(Identifiers.isSlug(long) && long.count <= 64)
    }
}

@Suite("M3-A video recorder")
struct VideoRecorderTests {
    @Test func presentationTimesKeepPausesAsGaps() {
        #expect(VideoRecorder.presentationTime(t: 105.5, t0: 100) == 5.5)
    }

    @Test func recordsOrRemovesNeverLeavesABrokenFile() {
        let url = Synth.tempDir("video").appendingPathComponent("video.mov")
        let r = VideoRecorder(url: url)
        let img = Synth.image(sharp: true, width: 640, height: 480)
        for i in 0..<30 { r.append(img, timestamp: 100 + Double(i) / 30) }
        r.append(img, timestamp: 100.5)                             // non-monotonic: refused
        for i in 0..<10 { r.append(img, timestamp: 105 + Double(i) / 30) }  // after a 4 s pause: a gap, not compressed
        var done: VideoRecorder.Stats?
        r.finish { done = $0 }
        #expect(waitUntil { done != nil })
        let s = done!
        print("VideoRecorder test environment result: state=\(s.state) appended=\(s.appended) notReady=\(s.droppedNotReady) error=\(s.error ?? "-")")
        #expect(s.droppedNonMonotonic == 1)
        if s.state == "completed" {
            #expect(s.appended + s.droppedNotReady + s.droppedNoBuffer == 40)   // backpressure drops are counted, never hidden
            #expect(s.t0 == 100 && (s.lastPTS ?? 0) > 0 && (s.lastPTS ?? 99) <= 5 + 9.0 / 30 + 1e-9)
            #expect(FileManager.default.fileExists(atPath: url.path) && (s.fileBytes ?? 0) > 0)
        } else {
            #expect(!FileManager.default.fileExists(atPath: url.path))   // e.g. no HEVC encoder in this environment
        }
        #expect(!r.append(img, timestamp: 200))                         // nothing after finish
    }

    @Test func emptyRecordingLeavesNoFile() {
        let url = Synth.tempDir("video0").appendingPathComponent("video.mov")
        var done: VideoRecorder.Stats?
        VideoRecorder(url: url).finish { done = $0 }
        #expect(done?.state == "empty")
        #expect(!FileManager.default.fileExists(atPath: url.path))
    }
}
