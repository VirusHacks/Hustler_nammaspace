import Foundation
import simd
import Testing
@testable import NammaCore
@testable import NammaDiagnostics

/// The Swift camera model must reproduce the shared known-answer data exactly like the Python pipeline does
/// (synthetic: this checks the code against the documented conventions, not real-world ARKit accuracy).
@Suite("Camera model vs shared reprojection fixture (synthetic)")
struct CameraModelKAT {
    let expected = try! Repo.json("shared/fixtures/reprojection/expected.json") as! [String: Any]
    let frames: [FrameRecord] = try! JSONLines.decode(FrameRecord.self, from: Repo.data("shared/fixtures/arkit/synthetic-zone-1/frames.jsonl"), contract: "frame")

    func frame(_ id: String) -> FrameRecord { frames.first { $0.id == id }! }

    @Test func markerCornersWithinOnePixel() {
        var worst = 0.0, n = 0
        for m in expected["markers"] as! [[String: Any]] {
            let f = frame(m["frameId"] as! String)
            for (w, px) in zip(m["cornersWorld"] as! [[Double]], m["cornersPx"] as! [[Double]]) {
                let p = CameraModel.project(SIMD3(w[0], w[1], w[2]), transform: f.worldFromCamera, intrinsics: f.intrinsics)!
                worst = max(worst, hypot(p.u - px[0], p.v - px[1])); n += 1
            }
        }
        #expect(n == 20)
        #expect(worst < 1e-6)
    }

    @Test func lidarPointsWithinOnePixel() throws {
        var worst = 0.0, n = 0
        for item in expected["lidar"] as! [[String: Any]] {
            let f = frame(item["frameId"] as! String)
            let depth = try DepthEncoding.decodeDepth(Repo.data("shared/fixtures/arkit/synthetic-zone-1/\(f.depth!)"))!
            let ij = item["depthPixel"] as! [Int]
            let kd = CameraModel.scaledIntrinsics(f.intrinsics, from: (f.width, f.height), to: (256, 192))
            let cam = CameraModel.unprojectDepthPixel(i: ij[0], j: ij[1], z: Double(depth[ij[1] * 256 + ij[0]]), depthIntrinsics: kd)
            let world = CameraModel.cameraToWorld(cam, transform: f.worldFromCamera)
            let w = item["world"] as! [Double]
            #expect(simd_distance(world, SIMD3(w[0], w[1], w[2])) < 1e-4)
            for ob in item["observations"] as! [[String: Any]] {
                let o = frame(ob["frameId"] as! String)
                let p = CameraModel.project(world, transform: o.worldFromCamera, intrinsics: o.intrinsics)!
                let px = ob["px"] as! [Double]
                worst = max(worst, hypot(p.u - px[0], p.v - px[1])); n += 1
            }
        }
        #expect(n == 580)
        #expect(worst < 1.0)
    }

    @Test func hardCodedConventions() {
        // Identity ARKit pose looks down world -Z: a point above the axis appears ABOVE the centre (smaller v).
        let id = matrix_identity_double4x4
        let p = CameraModel.project(SIMD3(0.5, 0.25, -2), transform: id, intrinsics: [1000, 1000, 960, 720])!
        #expect(abs(p.u - 1210) < 1e-9 && abs(p.v - 595) < 1e-9 && abs(p.depth - 2) < 1e-12)
        #expect(CameraModel.project(SIMD3(0, 0, 2), transform: id, intrinsics: [1000, 1000, 960, 720]) == nil) // behind
        let kd: [Double] = CameraModel.scaledIntrinsics([1452.3, 1452.3, 957.5, 721.3], from: (1920, 1440), to: (256, 192))
        let want: [Double] = [193.64, 193.64, 127.66666666666667, 96.17333333333333]
        for k in 0..<4 { #expect(abs(kd[k] - want[k]) < 1e-9) }
    }
}

@Suite struct DepthEncodingTests {
    @Test func roundTripLittleEndian() {
        let v: [Float] = [0, 1.5, 3.25, .infinity, 0.001]
        let d = DepthEncoding.encodeDepth(v)
        #expect(d.count == 20)
        #expect(Array(d.prefix(8)) == [0, 0, 0, 0, 0x00, 0x00, 0xC0, 0x3F]) // 1.5f little-endian
        #expect(DepthEncoding.decodeDepth(d) == v)
        #expect(DepthEncoding.decodeDepth(Data([1, 2, 3])) == nil)
    }
    @Test func confidenceValues() {
        #expect(DepthEncoding.firstInvalidConfidence(Data([0, 1, 2, 2, 0])) == nil)
        #expect(DepthEncoding.firstInvalidConfidence(Data([0, 1, 3, 2])) == 2)
        #expect(DepthEncoding.expectedBytes(width: 256, height: 192) == (196_608, 49_152))
    }
    @Test func syntheticBundleConfidenceIsValid() throws {
        #expect(DepthEncoding.firstInvalidConfidence(try Repo.data("shared/fixtures/arkit/synthetic-zone-1/depth/kf_0000.conf")) == nil)
    }
}

@Suite struct TimingTests {
    @Test func intervalsGapsAndRates() {
        var a = FrameTimingAnalyzer()
        for i in 0..<61 where i != 30 && i != 31 { a.add(Double(i) / 60) } // frames 30 and 31 missing
        let accepted = a.add(0.2) // non-monotonic is rejected and counted
        #expect(!accepted)
        let r = a.report()
        #expect(r.frames == 59 && r.nonMonotonic == 1)
        #expect(abs(r.medianFPS! - 60) < 1e-6)
        #expect(r.gaps == 1 && r.estimatedMissedFrames == 2)
        #expect(abs(r.duration - 1) < 1e-12)
        #expect(abs(r.averageFPS! - 58) < 1e-9) // 58 intervals over 1 s
    }
    @Test func percentilesAndHistogram() {
        #expect(Stats.percentile([], 50) == nil)
        #expect(Stats.percentile([4, 1, 3, 2], 50) == 2.5)
        #expect(Stats.percentile([1, 2, 3, 4, 5], 0) == 1 && Stats.percentile([1, 2, 3, 4, 5], 100) == 5)
        #expect(Stats.histogram([0.2, 0.7, 1.5, 25], edges: [0, 0.5, 1, 2, 20]) == [1, 1, 1, 0, 1])
    }
}

@Suite struct DiscontinuityAndDriftTests {
    @Test func detectsRecoveryAndPoseJump() {
        var d = DiscontinuityDetector()
        d.add(t: 0, tracking: .normal, position: SIMD3(0, 0, 0))
        d.add(t: 1, tracking: .normal, position: SIMD3(0.05, 0, 0))    // 5 cm: fine
        d.add(t: 2, tracking: .limited, position: SIMD3(0.06, 0, 0))
        d.add(t: 3, tracking: .normal, position: SIMD3(0.5, 0, 0))     // recovery (jump during limited is not double counted)
        d.add(t: 4, tracking: .normal, position: SIMD3(0.75, 0, 0))    // 25 cm jump while normal
        #expect(d.events == [.trackingRecovered(at: 3), .poseJump(at: 4, metres: 0.25)])
    }
    @Test func markerDriftTranslationAndRotation() {
        let a = matrix_identity_double4x4
        var b = simd_double4x4(simd_quatd(angle: .pi / 18, axis: SIMD3(0, 1, 0))) // 10 degrees about Y
        b.columns.3 = SIMD4(0.03, 0, 0.04, 1)
        let r = MarkerDrift.between(a, b)
        #expect(abs(r.translationMetres - 0.05) < 1e-12)
        #expect(abs(r.rotationDegrees - 10) < 1e-9)
        let spread = MarkerDrift.centreSpread([a, b])
        #expect(abs(spread.max! - 0.025) < 1e-12)
    }
    @Test func reprojectionReportShowsSystematicOffset() {
        let r = ReprojectionStats.report(observed: [(10, 10), (20, 20), (30, 30)], predicted: [(10.5, 10.5), (20.5, 20.5), (30.5, 30.5)])
        #expect(r.observations == 3)
        #expect(abs(r.errorsPx.median! - 0.7071067811865476) < 1e-12)
        #expect(r.meanOffsetPx == [0.5, 0.5])
        #expect(r.histogram[1] == 3) // all in [0.5, 1)
    }
}

@Suite struct RecordTests {
    @Test func thermalLevels() {
        #expect(ThermalLevel(rawValue: 0) == .nominal && ThermalLevel(rawValue: 3) == .critical && ThermalLevel(rawValue: 9) == .unknown)
        #expect(ThermalLevel.serious.requiresRest && !ThermalLevel.fair.requiresRest)
    }
    @Test func approvedFormatSelection() {
        let f = [CapabilityReport.VideoFormat(width: 1920, height: 1080, framesPerSecond: 60),
                 CapabilityReport.VideoFormat(width: 1920, height: 1440, framesPerSecond: 30),
                 CapabilityReport.VideoFormat(width: 1920, height: 1440, framesPerSecond: 60),
                 CapabilityReport.VideoFormat(width: 3840, height: 2880, framesPerSecond: 30)]
        #expect(FormatSelection.approvedFormatIndex(f) == 2)
        #expect(FormatSelection.approvedFormatIndex(Array(f.prefix(1))) == nil) // not silently substituted
    }
    @Test func frameRecordConsistency() {
        var r = DiagnosticFrame(seq: 1, t: 1, transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1], intrinsics: [1450, 1450, 960, 720],
                                imageWidth: 1920, imageHeight: 1440, depthWidth: 256, depthHeight: 192, confidenceWidth: 256, confidenceHeight: 192,
                                depthAvailable: true, confidenceAvailable: true, tracking: .normal)
        #expect(r.problems().isEmpty)
        r.confidenceWidth = 128
        #expect(r.problems() == ["depth and confidence sizes differ"])
        r.depthWidth = nil
        #expect(r.problems().contains("depth flag and depth size disagree"))
        let data = try! JSONEncoder().encode(r)
        #expect(try! JSONDecoder().decode(DiagnosticFrame.self, from: data) == r)
    }
    @Test func exportManifestIsNeverABundle() {
        let m = DiagnosticExportManifest(experiment: "sustained-10min", createdAt: "2026-11-30T10:00:00Z", synthetic: true, device: nil,
                                         files: [.init(path: "frames.jsonl", bytes: 10, sha256: String(repeating: "a", count: 64))])
        #expect(m.problems().isEmpty && m.format == "namma-diagnostic-export" && !m.isCaptureBundle)
        var bad = m
        bad.isCaptureBundle = true
        bad.files.append(.init(path: "../x", bytes: 1, sha256: "zz"))
        #expect(bad.problems().count == 3)
        // and it is rejected by the capture-bundle contract
        #expect(!Contracts.validate(.bundleManifest, data: try! JSONEncoder().encode(m)).isEmpty)
    }
}
