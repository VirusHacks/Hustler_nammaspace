import Foundation
import NammaCore
@testable import NammaLibrary
import Testing

// M5-A scene package library: shared fixtures (scene index, deep links, POI merge, a package made by the real
// pipeline packager), ZIP safety, verification, atomic installation, downloads (progress, cancellation, retries,
// resume), destination resolution and the library model. All packages here are labelled test data.

private let indexFixture = (try? Repo.json("shared/fixtures/contracts/scene-index.json")) as? [String: Any] ?? [:]
private let linkFixture = (try? Repo.json("shared/fixtures/contracts/deep-links.json")) as? [String: Any] ?? [:]
private func jsonData(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o) }

@Suite("M5-A scene index (shared fixture with pytest and Vitest)")
struct SceneIndexFixtureTests {
    static let cases = (indexFixture["cases"] as? [[String: Any]]) ?? []

    @Test("fixture is present") func present() { #expect(Self.cases.count >= 17) }

    @Test(arguments: cases.map { $0["name"] as! String })
    func contractCase(_ name: String) {
        let c = Self.cases.first { $0["name"] as? String == name }!
        let got = Set(SceneIndex.decode(jsonData(c["index"]!)).problems.map(\.code)).sorted()
        #expect(got == (c["problems"] as! [String]), "\(name)")
    }

    @Test func productionViews() throws {
        for v in indexFixture["views"] as! [[String: Any]] {
            let idx = try JSONDecoder().decode(SceneIndex.self, from: jsonData(v["index"]!))
            let (view, dropped) = idx.productionView()
            #expect(dropped == v["dropped"] as! [String], "\(v["name"]!)")
            if v["production"] is NSNull { #expect(view == nil) } else {
                #expect(view == (try JSONDecoder().decode(SceneIndex.self, from: jsonData(v["production"]!))), "\(v["name"]!)")
            }
        }
    }

    @Test func resolution() throws {
        let raw = Self.cases.first { $0["name"] as? String == "versioned" }!["index"]!
        let idx = try JSONDecoder().decode(SceneIndex.self, from: jsonData(raw))
        for r in indexFixture["resolve"] as! [[String: Any]] {
            let q = r["query"] as! [String: String], e = r["expect"] as! [String: Any]
            do {
                let got = try idx.resolve(scene: q["scene"], version: q["v"])
                #expect(e["error"] == nil, "\(q)")
                #expect(got.name == e["name"] as? String && got.path == e["path"] as? String && got.versioned == e["versioned"] as? Bool, "\(q)")
                #expect(got.version == e["version"] as? Int && got.active == e["active"] as? Bool && got.contentHash == e["contentHash"] as? String, "\(q)")
            } catch let err as SceneIndex.ResolveError {
                #expect(err.code == e["error"] as? String, "\(q)")
            }
        }
    }

    @Test("the committed viewer index decodes and is valid")
    func committedIndex() throws {
        let (idx, problems) = SceneIndex.decode(try Repo.data("viewer/public/scenes/index.json"))
        let decoded = try #require(idx)
        let defaultScene = try decoded.resolve(scene: nil, version: nil)
        #expect(problems.isEmpty)
        #expect(defaultScene.name == "bedroom" && defaultScene.path == "bedroom/v5/" && defaultScene.versioned)
        #expect(decoded.scene("demo") == nil)
    }
}

@Suite("M5-A deep links (shared fixture with the viewer)")
struct DeepLinkFixtureTests {
    @Test func parseCases() {
        let cases = linkFixture["parse"] as! [[String: Any]]
        #expect(cases.count >= 21)
        for c in cases {
            let url = c["url"] as! String
            do {
                let l = try DeepLink.parse(url)
                let e = c["expect"] as? [String: Any]
                #expect(c["error"] == nil, "\(url) parsed but should fail with \(c["error"] ?? "")")
                #expect(l.scene == e?["scene"] as? String && l.poi == e?["poi"] as? String, "\(url)")
                #expect(l.version == e?["version"] as? Int && l.contentHash == e?["contentHash"] as? String, "\(url)")
            } catch let err as DeepLink.ParseError {
                #expect(err.code == c["error"] as? String, "\(url): \(err.code)")
            } catch { Issue.record("\(url): \(error)") }
        }
    }

    @Test("every link the viewer builds parses back to its destination")
    func buildCasesRoundTrip() throws {
        for c in (linkFixture["build"] as! [[String: Any]]) where c["url"] != nil {
            let i = c["input"] as! [String: Any]
            let l = try DeepLink.parse(c["url"] as! String)
            #expect(l == DeepLink(scene: i["scene"] as! String, poi: i["poi"] as! String, version: i["version"] as? Int, contentHash: i["contentHash"] as? String))
            #expect(l.url.absoluteString == c["url"] as! String)
        }
    }
}

@Suite("M5-A POI merge (shared poi-merge fixture)")
struct POIMergeFixtureTests {
    @Test func scenarios() throws {
        let f = try Repo.json("shared/fixtures/contracts/poi-merge.json") as! [String: Any]
        let scenarios = f["scenarios"] as! [[String: Any]]
        #expect(scenarios.count == 12)
        for s in scenarios {
            let exp = s["expected"] as! [String: Any]
            let gen = s["generated"].map { jsonData($0) }, man = s["manual"].map { jsonData($0) }
            if exp["valid"] as! Bool {
                let merged = try POIMerge.merge(generated: gen, manual: man)
                let want = try Contracts.decode(POIList.self, from: jsonData(exp["merged"]!), contract: "pois")
                #expect(merged == want, "\(s["name"]!)")
            } else {
                #expect(throws: (any Error).self, "\(s["name"]!)") { try POIMerge.merge(generated: gen, manual: man) }
            }
        }
    }
}

@Suite("M5-A ZIP safety")
struct ZipSafetyTests {
    func archive(_ b: ZipBuilder, limits: ZipArchive.Limits = .init()) throws -> ZipArchive {
        let u = tempDir("zip").appendingPathComponent("a.zip")
        try b.build().write(to: u)
        return try ZipArchive(url: u, limits: limits)
    }
    func refused(_ b: ZipBuilder, limits: ZipArchive.Limits = .init(), _ check: (ZipArchive.ZipError) -> Bool) {
        do { _ = try archive(b, limits: limits); Issue.record("accepted an unsafe archive") } catch let e as ZipArchive.ZipError { #expect(check(e), "\(e)") } catch { Issue.record("\(error)") }
    }
    func one(_ name: String, _ tweak: (inout ZipBuilder.Item) -> Void = { _ in }) -> ZipBuilder {
        var it = ZipBuilder.Item(name: name, data: Data("x".utf8)); tweak(&it)
        var b = ZipBuilder(); b.add(it); return b
    }

    @Test("stored and deflated entries extract byte-exact, with sub-folders")
    func extracts() throws {
        var b = ZipBuilder()
        let big = Data((0..<200_000).map { UInt8($0 % 251) })
        b.add("a.txt", Data("hello".utf8), deflate: false)
        b.add("dir/b.bin", big)
        let dst = tempDir("x").appendingPathComponent("out")
        var last: (UInt64, UInt64) = (0, 0)
        try archive(b).extract(to: dst) { last = ($0, $1) }
        #expect(try Data(contentsOf: dst.appendingPathComponent("a.txt")) == Data("hello".utf8))
        #expect(try Data(contentsOf: dst.appendingPathComponent("dir/b.bin")) == big)
        #expect(last.0 == last.1 && last.1 == UInt64(5 + big.count))
    }

    @Test("path traversal, absolute paths and odd names are refused", arguments: ["../evil", "a/../../evil", "/etc/passwd", "a\\b", "./a", "a//b", "C:x", "a/./b", "tab\there"])
    func traversal(_ name: String) { refused(one(name)) { if case .unsafePath = $0 { return true }; return false } }

    @Test func symlinksAndSpecialFiles() {
        refused(one("link") { $0.unixMode = 0o120777 }) { if case .symlink = $0 { return true }; return false }
        refused(one("fifo") { $0.unixMode = 0o010644 }) { if case .symlink = $0 { return true }; return false }
    }

    @Test func duplicatesAlsoCaseInsensitive() {
        var b = ZipBuilder(); b.add("scene.json", Data()); b.add("Scene.json", Data())
        refused(b) { if case .duplicate = $0 { return true }; return false }
        var c = ZipBuilder(); c.add("a", Data()); c.add("a/b", Data())
        refused(c) { if case .duplicate = $0 { return true }; return false }
    }

    @Test func unsupportedFeatures() {
        refused(one("e") { $0.flags = 1 }) { if case .unsupported = $0 { return true }; return false }
        refused(one("m") { $0.method = 12 }) { if case .unsupported = $0 { return true }; return false }
        var z = one("z"); z.zip64Marker = true
        refused(z) { if case .unsupported = $0 { return true }; return false }
    }

    @Test func limits() {
        var l = ZipArchive.Limits(); l.maxEntries = 2
        var b = ZipBuilder(); for i in 0..<3 { b.add("f\(i)", Data()) }
        refused(b, limits: l) { if case .tooLarge = $0 { return true }; return false }
        var l2 = ZipArchive.Limits(); l2.maxEntryBytes = 10
        refused(one("big") { $0.data = Data(count: 11) }, limits: l2) { if case .tooLarge = $0 { return true }; return false }
        var l3 = ZipArchive.Limits(); l3.maxTotalBytes = 15
        var t = ZipBuilder(); t.add("a", Data(count: 8)); t.add("b", Data(count: 8))
        refused(t, limits: l3) { if case .tooLarge = $0 { return true }; return false }
    }

    @Test("a zip bomb (inflates past its declared size), a bad CRC or a mismatched local name stops extraction and leaves nothing")
    func extractionGuards() throws {
        for (label, b) in [("bomb", one("bomb") { $0.data = Data(count: 1_000_000); $0.declaredSizeOverride = 1000 }),
                           ("crc", one("crc") { $0.crcOverride = 1 }), ("name", one("name") { $0.localNameOverride = "other" })] {
            let dst = tempDir(label).appendingPathComponent("out")
            #expect(throws: ZipArchive.ZipError.self, "\(label)") { try archive(b).extract(to: dst) }
            #expect(!FileManager.default.fileExists(atPath: dst.path), "\(label): partial output removed")
        }
    }

    @Test func notAZip() throws {
        let u = tempDir("nz").appendingPathComponent("x.zip")
        try Data("plain text, not an archive".utf8).write(to: u)
        #expect(throws: ZipArchive.ZipError.notAZip) { try ZipArchive(url: u) }
    }

    @Test("the real packager's zip (shared/fixtures/packages) imports, verifies and merges POIs")
    func pipelineZip() throws {
        let store = try ScenePackageStore(root: tempDir("store"))
        let zip = Repo.fixtures.appendingPathComponent("packages/scene-tiny-room-v1.zip")
        let (v, already) = try store.importZip(zip)
        #expect(!already && v.venue == "tiny-room" && v.version == 1 && v.labels.contains("synthetic"))
        #expect(v.contentHash == "97764c52266a23778860b8fbc2cb70aa7ccdab52da1d1cb69ef271987da45b0c")
        #expect(store.pois("tiny-room", 1)?.map(\.id) == ["front-desk", "exit-door"])   // old-sign deleted, exit-door added
        let committed = try PackageVerifier.verify(Repo.fixtures.appendingPathComponent("packages/tiny-room/v1"), venue: "tiny-room", version: 1)
        #expect(committed.contentHash == v.contentHash)
    }
}

@Suite("M5-A package store: verification and atomic installation")
struct PackageStoreTests {
    @Test func installListVerifyDelete() throws {
        let store = try ScenePackageStore(root: tempDir("s"))
        let pkg = tempDir("p").appendingPathComponent("v1")
        let build = try writePackage(pkg, venue: "campus", version: 1)
        let (v, already) = try store.install(from: pkg)
        #expect(!already && v.contentHash == build.contentHash && v.poiCount == 2 && !v.hasAR)
        #expect(!FileManager.default.fileExists(atPath: pkg.path))       // moved, not copied
        #expect(store.installed().map(\.id) == ["campus/v1"] && store.installed()[0].health == .ok)
        #expect(try store.verify("campus", 1).contentHash == build.contentHash)
        try store.delete("campus", 1)
        #expect(store.installed().isEmpty)
    }

    @Test("corrupt, incomplete, extra or wrong-identity packages are refused and nothing is installed")
    func refusals() throws {
        let store = try ScenePackageStore(root: tempDir("s"))
        func fresh(_ name: String) throws -> URL { let d = tempDir(name).appendingPathComponent("v1"); try writePackage(d, venue: "campus", version: 1); return d }
        let corrupt = try fresh("c"); try Data("changed".utf8).write(to: corrupt.appendingPathComponent("splat.spz"))
        #expect(throws: PackageError.self) { try store.install(from: corrupt) }
        let missing = try fresh("m"); try FileManager.default.removeItem(at: missing.appendingPathComponent("pois.json"))
        #expect(throws: PackageError.missingFile("pois.json")) { try store.install(from: missing) }
        let extra = try fresh("e"); try Data().write(to: extra.appendingPathComponent("payload.sh"))
        #expect(throws: PackageError.extraFile("payload.sh")) { try store.install(from: extra) }
        let wrong = try fresh("w")
        #expect(throws: PackageError.self) { try store.install(from: wrong, expectedVenue: "campus", expectedVersion: 2) }
        let link = try fresh("l"); try FileManager.default.createSymbolicLink(at: link.appendingPathComponent("escape"), withDestinationURL: URL(fileURLWithPath: "/etc"))
        #expect(throws: PackageError.self) { try store.install(from: link) }
        #expect(store.installed().isEmpty)
    }

    @Test("an installed valid package is never replaced: identical = no-op, different = conflict; only a damaged one is replaced")
    func immutability() throws {
        let store = try ScenePackageStore(root: tempDir("s"))
        let a = tempDir("a").appendingPathComponent("v1"); let b1 = try writePackage(a, venue: "campus", version: 1)
        try store.install(from: a)
        let same = tempDir("b").appendingPathComponent("v1"); try writePackage(same, venue: "campus", version: 1)
        #expect(try store.install(from: same).alreadyInstalled)
        let other = tempDir("o").appendingPathComponent("v1"); try writePackage(other, venue: "campus", version: 1, label: "Other")
        #expect(throws: PackageError.self) { try store.install(from: other) }
        #expect(try store.verify("campus", 1).contentHash == b1.contentHash)       // untouched
        try Data("bitrot".utf8).write(to: store.folder("campus", 1).appendingPathComponent("splat.spz"))
        #expect(store.installed()[0].health != .ok)
        let repair = tempDir("r").appendingPathComponent("v1"); try writePackage(repair, venue: "campus", version: 1)
        #expect(try !store.install(from: repair).alreadyInstalled)
        #expect(try store.verify("campus", 1).contentHash == b1.contentHash)
    }

    @Test("budgets: a mobile splat over 15 MB is refused")
    func budget() throws {
        let d = tempDir("bd").appendingPathComponent("v1")
        try writePackage(d, venue: "campus", version: 1, extra: ["splat-mobile.spz": Data(count: 15_000_001)])
        #expect(throws: PackageError.self) { try PackageVerifier.verify(d) }
    }

    @Test("zip import: a wrapped folder is accepted; a tampered archive installs nothing")
    func zipImport() throws {
        let store = try ScenePackageStore(root: tempDir("s"))
        let pkg = tempDir("z").appendingPathComponent("v3"); try writePackage(pkg, venue: "lab", version: 3)
        let wrapped = tempDir("w").appendingPathComponent("p.zip")
        try ZipBuilder.zipFolder(pkg, prefix: "lab-v3/").write(to: wrapped)
        #expect(try store.importZip(wrapped).0.version == 3)
        try Data("x".utf8).write(to: pkg.appendingPathComponent("splat.spz"))
        try store.delete("lab", 3)
        let bad = tempDir("bz").appendingPathComponent("p.zip")
        try ZipBuilder.zipFolder(pkg).write(to: bad)
        #expect(throws: PackageError.self) { try store.importZip(bad) }
        #expect(store.installed().isEmpty)
        #expect((try FileManager.default.contentsOfDirectory(atPath: store.root.appendingPathComponent(".staging").path)).isEmpty)
    }

    @Test("recovery discards interrupted installs and stale partial downloads; recent partials are kept for resuming")
    func recovery() throws {
        let root = tempDir("r")
        let store = try ScenePackageStore(root: root)
        try FileManager.default.createDirectory(at: root.appendingPathComponent(".staging/download-x"), withIntermediateDirectories: true)
        let old = store.partialFolder("a", 1, String(repeating: "a", count: 64)), recent = store.partialFolder("b", 1, String(repeating: "b", count: 64))
        for d in [old, recent] { try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true) }
        try FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSinceNow: -8 * 86400)], ofItemAtPath: old.path)
        let notes = store.recover()
        #expect(notes.count == 2)
        #expect(store.partialDownloads() == [recent.lastPathComponent])
    }
}

@Suite("M5-A downloads (in-memory static host)")
struct DownloadTests {
    func setUp(_ venue: String, version: Int = 1) throws -> (ScenePackageStore, SceneDownloader, SceneSource, BuildInfo) {
        let pkg = tempDir("srv").appendingPathComponent("v\(version)")
        let build = try writePackage(pkg, venue: venue, version: version)
        try StubServer.servePackage(pkg, venue: venue, version: version)
        let store = try ScenePackageStore(root: tempDir("dl"))
        let dl = SceneDownloader(store: store, configuration: StubServer.configuration, sleep: { _ in })
        return (store, dl, SceneSource(viewerURL: "https://stub.test/")!, build)
    }

    @Test func downloadsVerifiesInstallsWithProgress() async throws {
        let (store, dl, src, build) = try setUp("dl-ok")
        let seen = Locked<[DownloadProgress]>([])
        let v = try await dl.download(src, venue: "dl-ok", version: 1, contentHash: build.contentHash) { p in seen.mutate { $0.append(p) } }
        #expect(v.contentHash == build.contentHash && store.installed().map(\.id) == ["dl-ok/v1"])
        let total = Int64(build.files.reduce(0) { $0 + $1.bytes })
        #expect(seen.value.last?.bytes == total && seen.value.allSatisfy { $0.total == total && $0.bytes <= total })
        #expect(store.partialDownloads().isEmpty)
    }

    @Test("transient errors are retried; a 404 is not; a failure installs nothing")
    func retries() async throws {
        let (store, dl, src, build) = try setUp("dl-retry")
        StubServer.setFlaky("/scenes/dl-retry/v1/splat.spz", 2)
        _ = try await dl.download(src, venue: "dl-retry", version: 1, contentHash: build.contentHash) { _ in }
        #expect(StubServer.count("/scenes/dl-retry/v1/splat.spz") == 3)
        let (store2, dl2, src2, build2) = try setUp("dl-404")
        StubServer.setRoute("/scenes/dl-404/v1/pois.json", status: 404)
        await #expect(throws: PackageError.self) { try await dl2.download(src2, venue: "dl-404", version: 1, contentHash: build2.contentHash) { _ in } }
        #expect(StubServer.count("/scenes/dl-404/v1/pois.json") == 1 && store2.installed().isEmpty)
        _ = store
    }

    @Test("a server file that does not match build.json is refused after retries")
    func checksumFromServer() async throws {
        let (store, dl, src, build) = try setUp("dl-sum")
        StubServer.serve("/scenes/dl-sum/v1/splat.spz", Data("tampered".utf8))
        await #expect(throws: PackageError.self) { try await dl.download(src, venue: "dl-sum", version: 1, contentHash: build.contentHash) { _ in } }
        #expect(StubServer.count("/scenes/dl-sum/v1/splat.spz") == 3 && store.installed().isEmpty)
    }

    @Test("the server's build.json must match the scene list")
    func identity() async throws {
        let (store, dl, src, _) = try setUp("dl-id")
        await #expect(throws: PackageError.self) { try await dl.download(src, venue: "dl-id", version: 1, contentHash: String(repeating: "f", count: 64)) { _ in } }
        #expect(store.installed().isEmpty)
    }

    @Test("cancellation keeps finished files; resuming downloads only the rest")
    func cancelAndResume() async throws {
        let (store, dl, src, build) = try setUp("dl-cancel")
        let held = "/scenes/dl-cancel/v1/splat.spz"     // last file in path order: everything before it completes first
        let requested = AsyncStream<Void>.makeStream()
        StubServer.setDelayed(held, 3)
        StubServer.setOnRequest { path in if path == held { requested.continuation.yield() } }
        let task = Task { try await dl.download(src, venue: "dl-cancel", version: 1, contentHash: build.contentHash) { _ in } }
        for await _ in requested.stream { break }
        task.cancel()
        await #expect(throws: PackageError.cancelled) { _ = try await task.value }
        StubServer.setOnRequest(nil)
        StubServer.setDelayed(held, nil)
        #expect(store.installed().isEmpty && store.partialDownloads().count == 1)
        let before = StubServer.count("/scenes/dl-cancel/v1/pois.json")
        _ = try await dl.download(src, venue: "dl-cancel", version: 1, contentHash: build.contentHash) { _ in }
        #expect(store.installed().map(\.id) == ["dl-cancel/v1"])
        #expect(StubServer.count("/scenes/dl-cancel/v1/pois.json") == before)   // kept from the cancelled run
        #expect(StubServer.count(held) == 2)
    }

    @Test("the scene list is fetched fresh, validated and cached; an invalid list is refused")
    func indexFetch() async throws {
        let (store, dl, _, build) = try setUp("dl-index")
        let src = SceneSource(viewerURL: "https://stub.test/site-a/")!
        StubServer.serve("/site-a/scenes/index.json", indexJSON(venue: "dl-index", versions: [(1, build.contentHash, 10)], active: 1))
        let idx = try await dl.fetchIndex(src)
        #expect(idx.scene("dl-index")?.active == 1 && store.cachedIndex()?.index == idx)
        StubServer.serve("/site-b/scenes/index.json", Data(#"{"default": "x", "scenes": []}"#.utf8))
        await #expect(throws: PackageError.self) { try await dl.fetchIndex(SceneSource(viewerURL: "https://stub.test/site-b")!) }
    }

    @Test func viewerURLs() {
        #expect(SceneSource(viewerURL: "") == nil && SceneSource(viewerURL: "ftp://x/") == nil && SceneSource(viewerURL: "https://x/?a=1") == nil)
        let s = SceneSource(viewerURL: "http://192.168.1.5:4173/namma")!
        #expect(s.indexURL.absoluteString == "http://192.168.1.5:4173/namma/scenes/index.json")
        #expect(s.viewerURL(scene: "campus", version: 2).absoluteString == "http://192.168.1.5:4173/namma/?scene=campus&v=2")
        #expect(s.fileURL("campus", 2, "views/a b.jpg").absoluteString == "http://192.168.1.5:4173/namma/scenes/campus/v2/views/a%20b.jpg")
    }
}

final class Locked<T>: @unchecked Sendable {
    private var v: T
    private let l = NSLock()
    init(_ v: T) { self.v = v }
    var value: T { l.lock(); defer { l.unlock() }; return v }
    func mutate(_ f: (inout T) -> Void) { l.lock(); f(&v); l.unlock() }
}

@Suite("M5-A destination resolution (never against a different version)")
struct ResolutionTests {
    static let h1 = String(repeating: "1", count: 64), h2 = String(repeating: "2", count: 64)
    static let pois = [try! JSONDecoder().decode(POI.self, from: Data(#"{"id":"desk","label":"Desk","position":[1,1,1]}"#.utf8))]
    static let index = try! JSONDecoder().decode(SceneIndex.self, from: indexJSON(venue: "campus", versions: [(1, h1, 100), (2, h2, 200)], active: 2))

    func ctx(installed: [Int: String] = [:], fresh: Bool = true, cached: Bool = true) -> ResolutionContext {
        ResolutionContext(installed: installed.isEmpty ? [:] : ["campus": installed], freshIndex: fresh ? Self.index : nil,
                          cachedIndex: cached ? Self.index : nil, canDownload: true, pois: { _, _ in Self.pois })
    }
    func link(_ v: Int? = nil, _ h: String? = nil, poi: String = "desk") -> DeepLink { DeepLink(scene: "campus", poi: poi, version: v, contentHash: h) }

    @Test func exactInstalledVersionIsReadyOffline() {
        let r = DestinationResolver.resolve(link(1, Self.h1), in: ctx(installed: [1: Self.h1], fresh: false, cached: false))
        #expect(r == .ready(venue: "campus", version: 1, contentHash: Self.h1, poi: Self.pois[0], confirmation: .exact))
    }
    @Test func missingPackageOffersDownloadWithItsSize() {
        #expect(DestinationResolver.resolve(link(2, Self.h2), in: ctx()) == .needsPackage(venue: "campus", version: 2, contentHash: Self.h2, totalBytes: 200, downloadable: true, reason: "campus v2 is not on this iPhone yet."))
    }
    @Test func installedDifferentContentIsAMismatchNotASilentSubstitute() {
        let r = DestinationResolver.resolve(link(2, Self.h2), in: ctx(installed: [2: Self.h1]))
        #expect(r == .contentMismatch(venue: "campus", version: 2, expected: Self.h2, found: Self.h1))
        #expect(DestinationResolver.resolve(link(2, Self.h1), in: ctx()) == .contentMismatch(venue: "campus", version: 2, expected: Self.h1, found: Self.h2))
    }
    @Test func anotherInstalledVersionIsNeverUsed() {
        if case .needsPackage(_, 2, _, _, _, _) = DestinationResolver.resolve(link(2, Self.h2), in: ctx(installed: [1: Self.h1])) {} else { Issue.record("used v1 for a v2 link") }
    }
    @Test func unpublishedVersionAndUnknownScene() {
        #expect(DestinationResolver.resolve(link(7), in: ctx()) == .versionUnavailable(venue: "campus", version: 7, published: [1, 2]))
        let other = DeepLink(scene: "elsewhere", poi: "desk")
        #expect(DestinationResolver.resolve(other, in: ctx()) == .unknownScene(venue: "elsewhere"))
    }
    @Test func unknownPOI() {
        #expect(DestinationResolver.resolve(link(1, Self.h1, poi: "atm"), in: ctx(installed: [1: Self.h1])) == .unknownPOI(venue: "campus", version: 1, poi: "atm", available: ["desk"]))
    }
    @Test("a link without a version: the fresh list's active version, or an explicit choice offline")
    func noVersion() {
        #expect(DestinationResolver.resolve(link(), in: ctx(installed: [2: Self.h2])) == .ready(venue: "campus", version: 2, contentHash: Self.h2, poi: Self.pois[0], confirmation: .activeVersion))
        let offline = ctx(installed: [1: Self.h1], fresh: false)
        #expect(DestinationResolver.resolve(link(), in: offline) == .needsVersionChoice(venue: "campus", installed: [1]))
        #expect(DestinationResolver.resolve(link(), in: offline, chosenVersion: 1) == .ready(venue: "campus", version: 1, contentHash: Self.h1, poi: Self.pois[0], confirmation: .chosenByOperator))
        if case .needsPackage(_, nil, _, _, false, _) = DestinationResolver.resolve(link(), in: ctx(fresh: false, cached: false)) {} else { Issue.record("expected an import/connect prompt") }
    }
    @Test("offline with only a cached list: download is offered for listed versions, never 'unavailable'")
    func offlineCached() {
        if case let .needsPackage(_, 2, h, _, true, reason) = DestinationResolver.resolve(link(2, Self.h2), in: ctx(fresh: false)) {
            #expect(h == Self.h2 && reason.contains("earlier visit"))
        } else { Issue.record("expected needsPackage") }
        if case .needsPackage(_, 7, _, _, false, _) = DestinationResolver.resolve(link(7), in: ctx(fresh: false, cached: false)) {} else { Issue.record("expected an offline prompt") }
    }
    @Test func legacySceneHasNoPackage() {
        let r = DestinationResolver.resolve(DeepLink(scene: "demo", poi: "desk"), in: ctx())
        #expect(r == .notVersioned(venue: "demo"))
    }
}

@Suite("M5-A library model (deep link -> install -> destination preserved)", .serialized)
@MainActor
struct LibraryModelTests {
    @Test("cold launch: the pending destination survives a restart; a malformed link replaces nothing")
    func persistence() throws {
        let defaults = UserDefaults(suiteName: "m5-\(UUID().uuidString)")!
        let root = tempDir("lib")
        let a = SceneLibrary(store: try ScenePackageStore(root: root), defaults: defaults, configuration: StubServer.configuration)
        a.handle(URL(string: "nammacapture://navigate?scene=campus&poi=desk&v=2")!)
        #expect(a.pendingDestination == DeepLink(scene: "campus", poi: "desk", version: 2))
        a.handle(URL(string: "nammacapture://navigate?scene=../x&poi=desk")!)
        #expect(a.linkError != nil && a.pendingDestination?.scene == "campus")
        let b = SceneLibrary(store: try ScenePackageStore(root: root), defaults: defaults, configuration: StubServer.configuration)
        #expect(b.pendingDestination == DeepLink(scene: "campus", poi: "desk", version: 2))
        if case .needsPackage(_, 2, _, _, false, _) = b.resolution {} else { Issue.record("\(String(describing: b.resolution))") }
        b.clearDestination()
        #expect(SceneLibrary(store: try ScenePackageStore(root: root), defaults: defaults).pendingDestination == nil)
    }

    @Test("warm launch: link -> missing package -> download -> destination ready, offline afterwards")
    func linkDownloadReady() async throws {
        let pkg = tempDir("srv").appendingPathComponent("v2")
        let build = try writePackage(pkg, venue: "lib-flow", version: 2)
        try StubServer.servePackage(pkg, venue: "lib-flow", version: 2, prefix: "/flow")
        StubServer.serve("/flow/scenes/index.json", indexJSON(venue: "lib-flow", versions: [(2, build.contentHash, 64)], active: 2))
        let defaults = UserDefaults(suiteName: "m5-\(UUID().uuidString)")!
        defaults.set("https://stub.test/flow/", forKey: SceneLibrary.viewerKey)
        let root = tempDir("lib")
        let lib = SceneLibrary(store: try ScenePackageStore(root: root), defaults: defaults, configuration: StubServer.configuration, sleep: { _ in })
        await lib.refreshIndex()
        #expect(lib.hasFreshIndex)
        lib.handle(DeepLink(scene: "lib-flow", poi: "door", version: 2, contentHash: build.contentHash).url)
        if case .needsPackage(_, 2, _, _, true, _) = lib.resolution {} else { Issue.record("\(String(describing: lib.resolution))") }
        lib.download("lib-flow", 2)
        for _ in 0..<200 where lib.transfers[SceneLibrary.key("lib-flow", 2)] != nil { try await Task.sleep(nanoseconds: 20_000_000) }
        #expect(lib.installed.map(\.id) == ["lib-flow/v2"])
        if case let .ready(_, 2, _, poi, .exact) = lib.resolution { #expect(poi.label == "Door") } else { Issue.record("\(String(describing: lib.resolution))") }
        // offline relaunch: the installed package still resolves the same destination
        defaults.set("https://stub.test/offline/", forKey: SceneLibrary.viewerKey)
        let again = SceneLibrary(store: try ScenePackageStore(root: root), defaults: defaults, configuration: StubServer.configuration, sleep: { _ in })
        await again.refreshIndex()
        #expect(!again.hasFreshIndex)
        if case .ready(_, 2, _, _, .exact) = again.resolution {} else { Issue.record("\(String(describing: again.resolution))") }
    }

    @Test("a failed download leaves the existing installation alone and reports why")
    func failedDownloadKeepsInstalled() async throws {
        let pkg = tempDir("srv").appendingPathComponent("v1")
        let build = try writePackage(pkg, venue: "lib-keep", version: 1)
        let root = tempDir("lib")
        let store = try ScenePackageStore(root: root)
        let local = tempDir("loc").appendingPathComponent("v1")
        try writePackage(local, venue: "lib-keep", version: 1)
        try store.install(from: local)
        // the server lists a v2 whose files are missing
        StubServer.serve("/keep/scenes/index.json", indexJSON(venue: "lib-keep", versions: [(1, build.contentHash, 64), (2, String(repeating: "9", count: 64), 64)], active: 2))
        let defaults = UserDefaults(suiteName: "m5-\(UUID().uuidString)")!
        defaults.set("https://stub.test/keep/", forKey: SceneLibrary.viewerKey)
        let lib = SceneLibrary(store: store, defaults: defaults, configuration: StubServer.configuration, sleep: { _ in })
        await lib.refreshIndex()
        lib.download("lib-keep", 2)
        for _ in 0..<200 { if case .failed = lib.transfers[SceneLibrary.key("lib-keep", 2)] { break }; try await Task.sleep(nanoseconds: 20_000_000) }
        if case .failed = lib.transfers[SceneLibrary.key("lib-keep", 2)] {} else { Issue.record("expected failure") }
        #expect(lib.installed.map(\.id) == ["lib-keep/v1"] && lib.installed[0].health == .ok)
    }
}
