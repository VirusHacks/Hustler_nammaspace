import CryptoKit
import Foundation
import simd
import Testing
@testable import NammaCore

private let bundleDir = "shared/fixtures/arkit/synthetic-zone-1"

@Suite("Synthetic ARKit bundle")
struct SyntheticBundle {
    let manifest: BundleManifest

    init() throws {
        manifest = try Contracts.decode(BundleManifest.self, from: Repo.data("\(bundleDir)/manifest.json"), contract: "bundle-manifest")
    }

    @Test func isMarkedSynthetic() {
        #expect(manifest.synthetic)
        #expect(Set(manifest.omitted?.map(\.path) ?? []) == ["worldmap.arworldmap", "video.mov"])
    }

    @Test func everyFileMatchesItsSizeAndSHA256() throws {
        for f in manifest.files {
            let data = try Repo.data("\(bundleDir)/\(f.path)")
            #expect(data.count == f.bytes, "\(f.path)")
            let hex = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
            #expect(hex == f.sha256, "\(f.path)")
        }
    }

    @Test func recordsDecodeAndCountsMatch() throws {
        let frames = try JSONLines.decode(FrameRecord.self, from: Repo.data("\(bundleDir)/frames.jsonl"), contract: "frame")
        let markers = try JSONLines.decode(MarkerObservation.self, from: Repo.data("\(bundleDir)/markers.jsonl"), contract: "marker-observation")
        let pois = try JSONLines.decode(CapturePOI.self, from: Repo.data("\(bundleDir)/pois.jsonl"), contract: "capture-poi")
        #expect(frames.count == manifest.counts.keyframes)
        #expect(markers.count == manifest.counts.markerObservations)
        #expect(pois.count == manifest.counts.pois)
        #expect(frames.map(\.tracking).filter { $0 == .limited }.count == 1)
        #expect(zip(frames, frames.dropFirst()).allSatisfy { $0.t < $1.t })
        #expect(frames.allSatisfy { $0.width == 1920 && $0.height == 1440 })
    }

    /// Cross-platform check of the column-major / ARKit camera convention: Swift's simd transform of the dropped
    /// POIs and marker corners lands on the independently generated world points.
    @Test func keyframeAnchoredPOIsAndMarkerCornersMatchExpectedWorldPoints() throws {
        let frames = try JSONLines.decode(FrameRecord.self, from: Repo.data("\(bundleDir)/frames.jsonl"), contract: "frame")
        let pois = try JSONLines.decode(CapturePOI.self, from: Repo.data("\(bundleDir)/pois.jsonl"), contract: "capture-poi")
        let markers = try JSONLines.decode(MarkerObservation.self, from: Repo.data("\(bundleDir)/markers.jsonl"), contract: "marker-observation")
        let expected = try Repo.json("shared/fixtures/reprojection/expected.json") as! [String: Any]
        for e in expected["pois"] as! [[String: Any]] {
            let poi = try #require(pois.first { $0.id == e["id"] as! String })
            let frame = try #require(frames.first { $0.id == poi.keyframeId })
            let w = e["world"] as! [Double]
            let got = poi.world(in: frame)
            #expect(simd_distance(got, SIMD3(w[0], w[1], w[2])) < 1e-5)
        }
        let expMarkers = expected["markers"] as! [[String: Any]]
        #expect(expMarkers.count == markers.count)
        for (m, e) in zip(markers, expMarkers) {
            let corners = e["cornersWorld"] as! [[Double]]
            for (got, w) in zip(m.cornersWorld, corners) { #expect(simd_distance(got, SIMD3(w[0], w[1], w[2])) < 1e-9) }
        }
    }

    @Test func depthAndConfidenceHaveTheDocumentedLayout() throws {
        let depth = try Repo.data("\(bundleDir)/depth/kf_0000.f32")
        let conf = try Repo.data("\(bundleDir)/depth/kf_0000.conf")
        #expect(depth.count == 256 * 192 * 4 && conf.count == 256 * 192)
        let z = depth.withUnsafeBytes { raw in (0..<256 * 192).map { Float(bitPattern: UInt32(littleEndian: raw.load(fromByteOffset: $0 * 4, as: UInt32.self))) } }
        #expect(z.allSatisfy { $0 > 0.5 && $0 < 8 })
        #expect(Set(conf).isSubset(of: [0, 1, 2]))
    }
}

struct NavFixture: CustomTestStringConvertible, Sendable {
    let name: String
    var testDescription: String { name }
}

private let navNames: [NavFixture] = {
    guard let idx = try? Repo.json("shared/fixtures/navigation/index.json") as? [String: Any] else { return [] }
    return (idx["paths"] as! [String]).map(NavFixture.init)
}()

@Suite("Shared navigation fixtures (structure; A* conformance is M8)")
struct NavigationFixtures {
    @Test func indexIsLoaded() { #expect(navNames.count >= 19) }

    @Test(arguments: navNames)
    func gridPNGMatchesRowsAndPathIsWellFormed(_ f: NavFixture) throws {
        let fx = try Repo.json("shared/fixtures/navigation/\(f.name).json") as! [String: Any]
        let grid = try JSONDecoder().decode(GridMeta.self, from: JSONSerialization.data(withJSONObject: fx["grid"]!))
        #expect(grid.cellSize == 0.05)
        let png = try GrayImage(contentsOf: Repo.fixtures.appendingPathComponent("navigation/\(grid.url)"))
        #expect(png.width == grid.width && png.height == grid.height)
        let rows = fx["rows"] as! [String]
        for (r, row) in rows.enumerated() {
            for (c, ch) in row.enumerated() { #expect(GridMeta.isWalkable(png[c, r]) == (ch == "."), "\(c),\(r)") }
        }
        let expected = fx["expected"] as! [String: Any]
        guard expected["reachable"] as! Bool else { #expect(expected["path"] == nil); return }
        let path = expected["path"] as! [[Int]]
        let start = fx["start"] as! [String: Int], goal = fx["goal"] as! [String: Int]
        #expect(path.first! == [start["col"]!, start["row"]!] && path.last! == [goal["col"]!, goal["row"]!])
        for (a, b) in zip(path, path.dropFirst()) { #expect(max(abs(b[0] - a[0]), abs(b[1] - a[1])) == 1) }
        for p in path { #expect(GridMeta.isWalkable(png[p[0], p[1]])) }
        if let h = fx["height"] {
            let meta = try JSONDecoder().decode(HeightMeta.self, from: JSONSerialization.data(withJSONObject: h))
            let hp = try GrayImage(contentsOf: Repo.fixtures.appendingPathComponent("navigation/\(meta.url)"))
            let listed = (fx["heightValues"] as! [String]).flatMap { $0.split(separator: " ").map { UInt8($0)! } }
            #expect(hp.pixels == listed)
        }
    }
}

@Suite("Shared height fixtures")
struct HeightFixtures {
    @Test(arguments: ["decode-all-values", "ramp", "raked-tiers"])
    func decodesToExpectedHeights(_ name: String) throws {
        let fx = try Repo.json("shared/fixtures/height/\(name).json") as! [String: Any]
        let meta = try JSONDecoder().decode(HeightMeta.self, from: JSONSerialization.data(withJSONObject: fx["height"]!))
        let png = try GrayImage(contentsOf: Repo.fixtures.appendingPathComponent("height/\(meta.url)"))
        #expect(png.width == fx["width"] as! Int && png.height == fx["rows"] as! Int)
        for s in fx["samples"] as! [[String: Any]] {
            let v = png[s["col"] as! Int, s["row"] as! Int]
            #expect(Int(v) == s["value"] as! Int)
            #expect(abs(meta.decode(v) - (s["height"] as! Double)) < 1e-12)
        }
    }
}
