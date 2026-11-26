import Foundation
import NammaCaptureEngine
import NammaCore
import Testing

// M3-A bundle writer and SYNTHETIC end-to-end capture tests. The end-to-end bundle is labelled `synthetic: true`;
// device-only artefacts (worldmap.arworldmap, video.mov) are never fabricated and appear in `omitted`.

/// I/O that fails on a chosen file (storage failures, interrupted finalisation).
final class FailingIO: StagingIO {
    let inner = FileStagingIO()
    var failWritesTo: String?
    var failMove = false
    struct Boom: Error, LocalizedError { var errorDescription: String? { "SYNTHETIC disk failure" } }
    func createDirectory(_ url: URL) throws { try inner.createDirectory(url) }
    func write(_ data: Data, to url: URL) throws { try inner.write(data, to: url) }
    func append(_ data: Data, to url: URL) throws { if let f = failWritesTo, url.lastPathComponent == f { throw Boom() }; try inner.append(data, to: url) }
    func close(_ url: URL) throws { try inner.close(url) }
    func move(_ from: URL, to: URL) throws { if failMove { throw Boom() }; try inner.move(from, to: to) }
}

@Suite("M3-A bundle writer and validator")
struct BundleWriterTests {
    let id = CaptureIdentity(venue: "synthetic-room", zone: "zone-1")

    /// A small staged bundle written through FrameSink (2 keyframes, 1 marker, 1 POI).
    func staged(_ io: StagingIO = FileStagingIO()) throws -> BundleStaging {
        let s = try BundleStaging(root: Synth.tempDir("bundle"), identity: id, io: io)
        var p = KeyframePolicy(); p.candidateWindowFrames = 1
        let sink = FrameSink(policy: p, staging: s)
        let marker = MarkerSighting(markerId: "namma-marker-A", worldFromMarker: [1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 1, -2, 1], size: [0.15, 0.15], isTracked: true)
        sink.consume(SyntheticFrame(meta: Synth.meta(t: 1, pose: Synth.pose(x: 0, z: 0), markers: [marker])), segment: 0, newMarker: true)
        sink.consume(SyntheticFrame(meta: Synth.meta(t: 2, pose: Synth.pose(x: 0.3, z: 0))), segment: 0, newMarker: false)
        sink.drain()
        s.appendPOI(CapturePOI(id: "main-whiteboard", label: "Main whiteboard", keyframeId: "kf_0001", offsetCam: [0, 0, -2], t: 2, category: nil))
        s.log(CaptureLogEntry(t: 2, event: "note", detail: "a, \"quoted\" detail"))
        return s
    }

    let inputs = FinaliseInputs(synthetic: true, device: .init(model: "SYNTHETIC", os: "test", app: "tests"),
                                omitted: [.init(path: "worldmap.arworldmap", reason: "synthetic test"), .init(path: "video.mov", reason: "synthetic test")])

    @Test func finaliseWritesManifestValidatesAndPromotes() throws {
        let s = try staged()
        let b = try BundleFinaliser.finalise(s, inputs)
        #expect(b.url == s.finalURL && !b.url.lastPathComponent.hasSuffix(".partial"))
        #expect(!FileManager.default.fileExists(atPath: s.stagingURL.path))
        #expect(BundleValidator.validate(b.url).isEmpty)
        #expect(b.manifest.counts == .init(keyframes: 2, markerObservations: 1, pois: 1, segments: 1))
        #expect(b.manifest.synthetic && b.manifest.omitted?.count == 2)
        #expect(b.manifest.files.map(\.path) == ["capture_log.csv", "depth/kf_0000.conf", "depth/kf_0000.f32", "depth/kf_0001.conf", "depth/kf_0001.f32",
                                                  "frames.jsonl", "keyframes/kf_0000.jpg", "keyframes/kf_0001.jpg", "markers.jsonl", "pois.jsonl"])
        let log = try String(contentsOf: b.url.appendingPathComponent("capture_log.csv"), encoding: .utf8)
        #expect(log.hasPrefix("t,event,frameId,tracking,detail\n"))
        #expect(log.contains("\"a, \"\"quoted\"\" detail\""))
    }

    @Test func validatorAgreesWithTheSharedSyntheticFixture() throws {
        let fixture = Repo.fixtures.appendingPathComponent("arkit/synthetic-zone-1")
        #expect(BundleValidator.validate(fixture).isEmpty)
        // tampering is caught exactly like `namma bundle-check`
        let copy = Synth.tempDir("fixture").appendingPathComponent("b")
        try FileManager.default.copyItem(at: fixture, to: copy)
        var conf = try Data(contentsOf: copy.appendingPathComponent("depth/kf_0000.conf"))
        conf[0] = conf[0] == 1 ? 2 : 1
        try conf.write(to: copy.appendingPathComponent("depth/kf_0000.conf"))
        try Data("x".utf8).write(to: copy.appendingPathComponent("stray.txt"))
        let problems = BundleValidator.validate(copy).map(\.description)
        #expect(problems.contains("depth/kf_0000.conf: sha256 does not match manifest.json"))
        #expect(problems.contains("stray.txt: present but not listed in manifest.json"))
    }

    @Test func missingArtefactsDuplicateIdsAndInvalidReferencesFailValidation() throws {
        let s = try staged()
        s.appendPOI(CapturePOI(id: "main-whiteboard", label: "Again", keyframeId: "kf_0001", offsetCam: [0, 0, -1], t: 3, category: nil)) // duplicate id
        s.appendPOI(CapturePOI(id: "ghost", label: "Ghost", keyframeId: "kf_0099", offsetCam: [0, 0, -1], t: 3, category: nil))          // unknown keyframe
        do { _ = try BundleFinaliser.finalise(s, inputs); Issue.record("expected validation failure") } catch let CaptureFailure.validation(p) {
            #expect(p.contains("pois.jsonl:2.id: duplicate POI id 'main-whiteboard'"))
            #expect(p.contains("pois.jsonl:3.keyframeId: unknown keyframe kf_0099"))
        }
        #expect(FileManager.default.fileExists(atPath: s.stagingURL.path))   // recoverable data kept, still .partial
        #expect(!FileManager.default.fileExists(atPath: s.finalURL.path))
        // a listed file that disappears
        let ok = try BundleFinaliser.finalise(try staged(), inputs)
        try FileManager.default.removeItem(at: ok.url.appendingPathComponent("keyframes/kf_0000.jpg"))
        #expect(BundleValidator.validate(ok.url).map(\.description).contains("keyframes/kf_0000.jpg: listed in manifest.json but missing"))
    }

    @Test func storageFailureAndInterruptedFinalisationKeepIncompleteCapture() throws {
        let io = FailingIO(); io.failWritesTo = "markers.jsonl"
        let s = try staged(io)
        #expect(s.firstError != nil)
        #expect(throws: CaptureFailure.self) { try BundleFinaliser.finalise(s, inputs) }
        #expect(FileManager.default.fileExists(atPath: s.stagingURL.appendingPathComponent("frames.jsonl").path))

        let io2 = FailingIO(); io2.failMove = true      // crash between manifest and promotion
        let s2 = try staged(io2)
        #expect(throws: CaptureFailure.self) { try BundleFinaliser.finalise(s2, inputs) }
        #expect(s2.stagingURL.lastPathComponent.hasSuffix(".partial"))
        #expect(FileManager.default.fileExists(atPath: s2.stagingURL.appendingPathComponent("manifest.json").path))
        #expect(!FileManager.default.fileExists(atPath: s2.finalURL.path))
    }

    @Test func aRejectedRecordIsSkippedAndLoggedNotFatal() throws {
        // first device capture: one contract-rejected record destroyed a 2:37 zone ("Could not write capture data …
        // CaptureFailure error 8"). Now the record is skipped, its reason logged, and the bundle still finalises.
        let s = try staged()
        #expect(!s.appendPOI(CapturePOI(id: "Not A Slug", label: "Bad", keyframeId: "kf_0000", offsetCam: [0, 0, -1], t: 1, category: nil)))
        var bad = Array(repeating: 0.0, count: 16); bad[15] = 2
        #expect(!s.appendFrame(FrameRecord(id: "kf_0999", t: 999, image: "keyframes/kf_0999.jpg", depth: nil, confidence: nil, width: 1920,
                                           height: 1440, intrinsics: [1, 1, 1, 1], transform: bad, tracking: .normal, trackingReason: nil, segment: 0),
                               depthSize: nil))
        #expect(s.firstError == nil && s.rejected.count == 2)
        #expect(s.rejected[0].contains("POI Not A Slug") && s.rejected[0].contains("lowercase slug"))
        #expect(s.rejected[1].contains("frame kf_0999") && s.rejected[1].contains("not an affine"))
        let done = try BundleFinaliser.finalise(s, inputs)
        #expect(BundleValidator.validate(done.url).isEmpty)
        let log = try String(contentsOf: done.url.appendingPathComponent("capture_log.csv"), encoding: .utf8)
        #expect(log.components(separatedBy: "record_rejected").count == 3)
    }

    @Test func deviceFloatNoiseInTheBottomRowIsAcceptedButARealProjectionIsNot() {
        // first real capture: ARKit bottom rows like 0, 0, 0, 0.99999994 rejected 107 of 264 keyframes
        func rec(_ v: [Double]) -> FrameRecord {
            var m: [Double] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0.5, 1.2, -2, 1]
            for (k, x) in zip([3, 7, 11, 15], v) { m[k] = x }
            return FrameRecord(id: "kf_0001", t: 1, image: "keyframes/kf_0001.jpg", depth: nil, confidence: nil, width: 1920, height: 1440,
                               intrinsics: [1400, 1400, 960, 720], transform: m, tracking: .normal, trackingReason: nil, segment: 0)
        }
        #expect(rec([1e-8, -3e-8, 0, 0.99999994]).problems().isEmpty)
        #expect(!rec([0, 0, 0.01, 1]).problems().isEmpty)
        #expect(!rec([0, 0, 0, 1.01]).problems().isEmpty)
    }

    @Test func noKeyframesIsNeverABundle() throws {
        let s = try BundleStaging(root: Synth.tempDir("empty"), identity: id)
        #expect(throws: CaptureFailure.noKeyframes) { try BundleFinaliser.finalise(s, inputs) }
    }
}

@Suite("M3-A synthetic end-to-end capture")
struct EndToEndTests {
    let id = CaptureIdentity(venue: "synthetic-room", zone: "zone-1")

    func coordinator(_ sensor: SyntheticSensor, root: URL, registry: MarkerRegistry = measuredRegistry()) -> CaptureCoordinator {
        var o = CaptureOptions()
        o.synthetic = true                 // manifest says synthetic: true
        o.recordVideo = false              // no fabricated production video
        o.appVersion = "NammaCapture tests"
        return CaptureCoordinator(sensor: sensor, storageRoot: root, registry: registry, conditions: normalConditions(), options: o)
    }

    /// 240 frames at 60 fps walking 0.5 m/s with a marker visit at the start and on return, tracking lost and
    /// recovered (segment 1), a 0.3 m pose jump (segment 2), a POI drop and mesh anchors.
    func frames() -> [SyntheticFrame] {
        let marker = MarkerSighting(markerId: "namma-marker-A", worldFromMarker: [1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 1.2, -2.5, 1], size: [0.1503, 0.1503], isTracked: true)
        return (0..<240).map { i in
            let t = 1000 + Double(i) / 60
            var x = Double(i) / 120               // 0.5 m/s
            if i >= 180 { x += 0.3 }              // pose discontinuity at frame 180
            let limited = (120..<132).contains(i)
            let sees = (20..<50).contains(i) || (215..<235).contains(i)
            return SyntheticFrame(meta: Synth.meta(t: t, pose: Synth.pose(x: x, z: 0, yaw: Double(i) * 0.001),
                                                   tracking: i < 3 ? .limited : (limited ? .limited : .normal),
                                                   reason: i < 3 ? "initializing" : (limited ? "insufficientFeatures" : nil),
                                                   markers: sees ? [marker] : []),
                                  sharp: i % 3 != 1)
        }
    }

    @Test func fullCaptureProducesAValidSyntheticBundle() throws {
        let root = Synth.tempDir("e2e")
        let sensor = SyntheticSensor()
        let wall = boxAnchor(at: 0), table = boxAnchor(at: 1.5), removed = boxAnchor(at: -3)
        sensor.finalMesh = [wall, table]
        let c = coordinator(sensor, root: root)
        c.configure(id); #expect(waitUntil { c.currentView().state == .ready })
        c.start(); #expect(waitUntil { c.currentView().state == .capturing })
        let all = frames()
        sensor.deliver(Array(all[0..<100]))
        sensor.deliverMesh([wall, removed]); sensor.deliverMesh([table], removed: [removed.id])
        c.dropPOI()
        sensor.deliver([all[100]])
        let pending = try #require(c.currentView().pendingPOI)
        sensor.deliver(Array(all[101..<110]))            // capture continues while the label is typed
        c.confirmPOI(label: "Main whiteboard", category: "board")
        #expect(waitUntil { c.currentView().pois.count == 1 })
        sensor.deliver(Array(all[110...]))
        c.evaluateGates(); c.sync()
        let v0 = c.currentView()
        #expect(v0.blockingGates.isEmpty, "\(v0.blockingGates)")
        #expect(v0.segment == 2)
        c.finish()
        #expect(waitUntil(60) { c.currentView().state.isTerminal })
        let v = c.currentView()
        #expect(v.state == .completed, "\(v.state) \(v.message ?? "")")
        let b = try #require(v.result)

        // Python-equivalent validation passed inside finalise; re-check from disk.
        #expect(BundleValidator.validate(b.url).isEmpty)
        let m = b.manifest
        #expect(m.synthetic && m.zone == "zone-1" && m.venue == "synthetic-room")
        #expect(m.image == .init(width: 1920, height: 1440) && m.depth == .init(width: 256, height: 192))
        #expect(Set(m.omitted?.map(\.path) ?? []) == ["worldmap.arworldmap", "video.mov"])
        #expect(m.files.contains { $0.path == "mesh.ply" })

        let frames = try JSONLines.decode(FrameRecord.self, from: Data(contentsOf: b.url.appendingPathComponent("frames.jsonl")), contract: "frame")
        #expect(frames.count == m.counts.keyframes && frames.count >= 15)
        #expect(frames.map(\.id) == (0..<frames.count).map(Identifiers.keyframeId))           // stable ids in order
        #expect(zip(frames, frames.dropFirst()).allSatisfy { $1.t > $0.t && $1.segment >= $0.segment })
        #expect(Set(frames.map(\.segment)) == [0, 1, 2] && m.counts.segments == 3)
        #expect(frames.allSatisfy { $0.tracking == .normal })                                 // no limited keyframes
        // pose preservation: each record's transform is exactly its source frame's
        let byT = Dictionary(uniqueKeysWithValues: all.map { ($0.meta.t, $0.meta.transform) })
        #expect(frames.allSatisfy { byT[$0.t] == $0.transform })
        #expect(frames.allSatisfy { $0.depth != nil && $0.confidence != nil })

        let pois = try JSONLines.decode(CapturePOI.self, from: Data(contentsOf: b.url.appendingPathComponent("pois.jsonl")), contract: "capture-poi")
        #expect(pois.count == 1 && pois[0].id == "main-whiteboard" && pois[0].keyframeId == pending.keyframeId)
        let poiFrame = try #require(frames.first { $0.id == pois[0].keyframeId })
        #expect(poiFrame.t == all[100].meta.t)                                               // the POI's own frame, not an earlier pose
        #expect(abs(pois[0].offsetCam[2] + 2.0) < 1e-6)

        let markers = try JSONLines.decode(MarkerObservation.self, from: Data(contentsOf: b.url.appendingPathComponent("markers.jsonl")), contract: "marker-observation")
        #expect(!markers.isEmpty && markers.allSatisfy { $0.markerId == "namma-marker-A" && $0.size == [0.1503, 0.1503] })
        #expect(Set(markers.map(\.frameId)).isSubset(of: Set(frames.map(\.id))))
        #expect(markers.contains { $0.t < 1001 } && markers.contains { $0.t > 1003.5 })      // start and return visits

        let log = try String(contentsOf: b.url.appendingPathComponent("capture_log.csv"), encoding: .utf8)
        for event in ["session_start", "segment_start", "tracking_change", "keyframe", "marker", "poi_hit", "poi", "camera_lock", "mesh_export", "worldmap", "video_end", "session_end", "qa_gate"] {
            #expect(log.contains(",\(event),"), "capture_log lacks \(event)")
        }
        #expect(log.contains("reason=trackingRecovered") && log.contains("reason=poseJump"))
        #expect(log.contains("SYNTHETIC-TEST"))
        #expect(sensor.lockRequests == 3)                                                    // one lock per segment

        let ply = try Data(contentsOf: b.url.appendingPathComponent("mesh.ply"))
        #expect(String(decoding: ply.prefix(300), as: UTF8.self).contains("element vertex 16\n"))  // final anchors only (2 × 8)

        // Hand the bundle to the Python checker when requested (scripts/dev/m3a_e2e.sh).
        if let out = ProcessInfo.processInfo.environment["NAMMA_E2E_OUT"] {
            let dst = URL(fileURLWithPath: out).appendingPathComponent(b.url.lastPathComponent)
            try? FileManager.default.removeItem(at: dst)
            try FileManager.default.createDirectory(at: dst.deletingLastPathComponent(), withIntermediateDirectories: true)
            try FileManager.default.copyItem(at: b.url, to: dst)
        }
    }

    @Test func failedGateNeedsAnExplicitOverrideThatKeepsTheMeasurement() throws {
        let sensor = SyntheticSensor()
        let c = coordinator(sensor, root: Synth.tempDir("gate"))
        c.configure(id); _ = waitUntil { c.currentView().state == .ready }
        c.start(); _ = waitUntil { c.currentView().state == .capturing }
        let noMarker = frames().prefix(100).map { f in
            let m = f.meta
            return SyntheticFrame(meta: Synth.meta(t: m.t, pose: m.transform, tracking: m.tracking, reason: m.trackingReason), sharp: f.sharp)
        }
        sensor.deliver(noMarker)                                                             // marker never seen
        c.finish(); c.sync()
        let v = c.currentView()
        #expect(v.state == .capturing)                                                       // refused
        #expect(v.blockingGates.map(\.id) == [.marker])
        c.override(.marker, reason: "  ")                                                    // empty reason: ignored
        c.override(.marker, reason: "Marker fell off the wall; re-taped for zone 2")
        c.finish()
        #expect(waitUntil(60) { c.currentView().state.isTerminal })
        let done = c.currentView()
        #expect(done.state == .completed)
        #expect(done.gates.first { $0.id == .marker }?.passed == false)                       // still failed, only overridden
        let log = try String(contentsOf: done.result!.url.appendingPathComponent("capture_log.csv"), encoding: .utf8)
        #expect(log.contains("qa_override") && log.contains("gate=marker; measured=0 observation(s); limit=≥ 1; reason=Marker fell off the wall; re-taped for zone 2"))
        #expect(log.contains("gate=marker passed=false"))
    }

    @Test func poiIsRejectedWithoutReliableDepthAndNeverFabricated() {
        let sensor = SyntheticSensor()
        let c = coordinator(sensor, root: Synth.tempDir("poi"))
        c.configure(id); _ = waitUntil { c.currentView().state == .ready }
        c.start(); _ = waitUntil { c.currentView().state == .capturing }
        sensor.deliver(Array(frames()[3..<10]))
        c.dropPOI()
        var f = SyntheticFrame(meta: Synth.meta(t: 2000, pose: Synth.pose(x: 0, z: 0)))
        f.depth = OwnedDepth(width: 256, height: 192, depth: Synth.depth().depth, confidence: Data(count: 256 * 192)) // all low confidence
        sensor.deliver([f])
        let v = c.currentView()
        #expect(v.pendingPOI == nil && v.poiMessage?.contains("unreliable") == true)
        c.dropPOI()
        sensor.deliver([SyntheticFrame(meta: Synth.meta(t: 2001, pose: Synth.pose(x: 0, z: 0), tracking: .limited, reason: "relocalizing"))])
        #expect(c.currentView().poiMessage?.contains("relocalizing") == true)
        c.cancel(); c.sync()
    }

    @Test func finalisationFailureKeepsRecoverableData() {
        let sensor = SyntheticSensor()
        let c = coordinator(sensor, root: Synth.tempDir("nokf"))
        c.configure(id); _ = waitUntil { c.currentView().state == .ready }
        c.start(); _ = waitUntil { c.currentView().state == .capturing }
        // tracking never normal: no keyframes. Keyframe gate is not overridable, so finish is refused.
        sensor.deliver((0..<30).map { SyntheticFrame(meta: Synth.meta(t: Double($0), pose: Synth.pose(x: 0, z: 0), tracking: .limited, reason: "initializing")) })
        c.finish(); c.sync()
        #expect(c.currentView().blockingGates.contains { $0.id == .keyframes && !$0.overridable })
        #expect(c.currentView().state == .capturing)
        c.cancel(); c.sync(); c.sync()
        #expect(c.currentView().state == .cancelled)
        #expect(c.currentView().stagingURL.map { FileManager.default.fileExists(atPath: $0.path) } == true)
    }
}
