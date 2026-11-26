import CryptoKit
import Foundation
import NammaCaptureEngine
import Testing

/// M4-A reference marker set: the native registry must list exactly the generated designs
/// (capture-ios/markers/registry.json), each bundled PNG must be the generated one, marker A must be the unchanged M2
/// design, and every enabled marker needs a measured width before capture. These are file and registry checks only;
/// they say nothing about how reliably ARKit tracks the prints (that needs M2-B on a device).
@Suite("M4-A reference marker set")
struct MarkerSetTests {
    struct Entry { let id: String; let imageName: String; let sha: String }

    func registryFile() throws -> (nominal: Double, entries: [Entry]) {
        let obj = try #require(try Repo.json("capture-ios/markers/registry.json") as? [String: Any])
        let list = try #require(obj["markers"] as? [[String: Any]])
        let entries = list.map { Entry(id: $0["id"] as! String, imageName: $0["imageName"] as! String, sha: $0["pngSha256"] as! String) }
        return (try #require(obj["nominalWidthMetres"] as? Double), entries)
    }

    @Test func nativeRegistryMatchesTheGeneratedSet() throws {
        let file = try registryFile()
        #expect(file.entries.count == 12)
        let native = MarkerRegistry.bundled.markers
        #expect(native.map(\.id) == file.entries.map(\.id))
        #expect(native.map(\.imageName) == file.entries.map(\.imageName))
        #expect(Set(native.map(\.id)).count == 12)                       // unique ids
        #expect(native.allSatisfy { $0.nominalWidthMetres == file.nominal && $0.aspect == 1 })
    }

    @Test func bundledImagesAreTheGeneratedImages() throws {
        for e in try registryFile().entries {
            let data = try Repo.data("capture-ios/NammaCapture/Resources/\(e.imageName).png")
            let sha = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
            #expect(sha == e.sha, "\(e.imageName).png differs from registry.json")
            #expect(FileManager.default.fileExists(atPath: Repo.root.appendingPathComponent("capture-ios/markers/\(e.id)-150mm.pdf").path))
        }
    }

    @Test func markerAIsTheUnchangedM2Design() throws {
        let a = try #require(MarkerRegistry.bundled.markers.first)
        #expect(a.id == "namma-marker-A" && a.imageName == "namma-marker-A" && a.enabled)
        let sha = SHA256.hash(data: try Repo.data("capture-ios/NammaCapture/Resources/namma-marker-A.png")).map { String(format: "%02x", $0) }.joined()
        #expect(sha == "70b7cc7e73bb5765a83f9817c915d0808f8b9207a6680fa22bf5f7ed36ceb7bc")
    }

    @Test func onlyMarkerAIsEnabledByDefaultAndEveryEnabledMarkerNeedsAMeasuredWidth() {
        var r = MarkerRegistry.bundled
        #expect(r.enabled.map(\.id) == ["namma-marker-A"])
        #expect(r.unmeasured == ["namma-marker-A"])
        r.setMeasuredWidth("namma-marker-A", metres: 0.1503)
        #expect(r.unmeasured.isEmpty)
        r.setEnabled("namma-marker-C", true)                        // enabling a print without measuring it blocks start
        #expect(r.unmeasured == ["namma-marker-C"])
        r.setMeasuredWidth("namma-marker-C", metres: 0.150)          // design size typed without measuring is accepted
        #expect(r.unmeasured.isEmpty)                                // (plausibility only; the SOP requires a ruler)
        r.setMeasuredWidth("namma-marker-C", metres: 15.0)           // millimetres typed as metres
        #expect(r.unmeasured == ["namma-marker-C"])                  // implausible: start stays blocked
        r.setEnabled("namma-marker-C", false)
        let sizes = r.enabled.compactMap(\.measuredSize)
        #expect(sizes == [[0.1503, 0.1503]])                         // disabled markers never reach ARKit
    }

    @Test func trackerFollowsEveryEnabledMarkerAndIgnoresDisabledOnes() {
        var r = MarkerRegistry.bundled
        r.setEnabled("namma-marker-B", true)
        let t0 = MarkerTracker(registry: r)
        #expect(t0.known == ["namma-marker-A", "namma-marker-B"])
        var t = t0
        let wfm = [1.0, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 1, -2, 1]
        t.update([MarkerSighting(markerId: "namma-marker-B", worldFromMarker: wfm, size: [0.15, 0.15], isTracked: true),
                  MarkerSighting(markerId: "namma-marker-D", worldFromMarker: wfm, size: [0.15, 0.15], isTracked: true)], t: 1)
        #expect(t.newlyTracked == ["namma-marker-B"])               // D is bundled but not enabled: ignored
    }
}
