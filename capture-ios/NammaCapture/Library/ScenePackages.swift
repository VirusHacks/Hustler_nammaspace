import CryptoKit
import Foundation
import NammaCore

// Scene package library (Architecture 6.1 `Library/ScenePackages.swift`; M5-A). Packages are the immutable folders
// `scenes/<venue>/v<N>/` made by pipeline/namma/package.py, each with a build.json listing every file's size and
// SHA-256 and a content hash over them. On the phone they live in Application Support (not the Files-visible
// Documents folder), one folder per version:
//
//   ScenePackages/<venue>/v<N>/     installed, verified packages (offline AR data source)
//   ScenePackages/.staging/<id>/    imports and finished downloads being verified (removed on next launch)
//   ScenePackages/.downloads/<venue>-v<N>-<hash12>/   resumable partial downloads
//   ScenePackages/index-cache.json  the last scene list fetched, for offline listing
//
// A package is installed only after full verification, by one rename from staging; an installed valid package is
// never replaced, so a failed or cancelled download or import can never damage what is already on the phone.

// MARK: - build.json and verification

public struct BuildInfo: Codable, Equatable, Sendable {
    public struct File: Codable, Equatable, Sendable { public let path: String; public let bytes: Int; public let sha256: String }
    public let venue: String
    public let sceneVersion: Int
    public let contentHash: String
    public let files: [File]
    public let totalBytes: Int?

    /// The pipeline's rule: sha256 over "path:sha256;" for every file, sorted by path (build.json excluded).
    public static func contentHash(_ files: [File]) -> String {
        let s = files.sorted { $0.path.utf8.lexicographicallyPrecedes($1.path.utf8) }.map { "\($0.path):\($0.sha256);" }.joined()
        return SHA256.hash(data: Data(s.utf8)).map { String(format: "%02x", $0) }.joined()
    }
}

public enum PackageError: Error, Equatable, Sendable, CustomStringConvertible {
    case notAPackage(String)
    case identity(String)
    case checksum(String)
    case missingFile(String)
    case extraFile(String)
    case budget(String)
    case contract(String)
    case conflict(String)
    case io(String)
    case zip(String)
    case network(String)
    case cancelled

    public var description: String {
        switch self {
        case let .notAPackage(s): return "Not a scene package: \(s)"
        case let .identity(s): return "Wrong package: \(s)"
        case let .checksum(s): return "Checksum mismatch: \(s)"
        case let .missingFile(s): return "Missing file: \(s)"
        case let .extraFile(s): return "Unexpected file: \(s)"
        case let .budget(s): return "Over the size budget: \(s)"
        case let .contract(s): return "Invalid scene data: \(s)"
        case let .conflict(s): return s
        case let .io(s): return "Storage error: \(s)"
        case let .zip(s): return s
        case let .network(s): return s
        case .cancelled: return "Cancelled"
        }
    }
}

/// What verification proves about one package folder.
public struct VerifiedPackage: Equatable, Sendable {
    public let venue: String
    public let version: Int
    public let contentHash: String
    public let totalBytes: Int
    public let hasAR: Bool
    public let poiCount: Int
    public let labels: [String]
}

public enum PackageVerifier {
    public static let maxFileBytes = 100_000_000
    public static let maxMobileSplatBytes = 15_000_000

    /// Full verification: build.json identity, every file's size and SHA-256, no unlisted files, the content hash,
    /// budgets, scene.json and POI contracts. `expected` fields that are nil are not checked.
    public static func verify(_ dir: URL, venue: String? = nil, version: Int? = nil, contentHash: String? = nil) throws -> VerifiedPackage {
        let build = try readBuild(dir)
        guard SceneIndex.isVenueID(build.venue), build.sceneVersion >= 1, Identifiers.isSHA256(build.contentHash) else {
            throw PackageError.notAPackage("build.json identity fields are invalid")
        }
        if let venue, build.venue != venue { throw PackageError.identity("this is \(build.venue), expected \(venue)") }
        if let version, build.sceneVersion != version { throw PackageError.identity("this is v\(build.sceneVersion), expected v\(version)") }
        if let contentHash, build.contentHash != contentHash {
            throw PackageError.identity("content \(build.contentHash.prefix(12)) differs from the expected \(contentHash.prefix(12))")
        }
        guard BuildInfo.contentHash(build.files) == build.contentHash else { throw PackageError.checksum("build.json content hash does not match its file list") }
        var listed = Set<String>()
        for f in build.files {
            try ZipArchive.checkPath(f.path, limits: .init())
            listed.insert(f.path)
            let url = dir.appendingPathComponent(f.path)
            guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path), (attrs[.type] as? FileAttributeType) == .typeRegular else {
                throw PackageError.missingFile(f.path)
            }
            let size = (attrs[.size] as? NSNumber)?.intValue ?? -1
            if size != f.bytes { throw PackageError.checksum("\(f.path) has \(size) bytes, build.json says \(f.bytes)") }
            if size >= maxFileBytes { throw PackageError.budget("\(f.path) is \(size) bytes (every file must be < 100 MB)") }
            if try sha256(of: url) != f.sha256 { throw PackageError.checksum(f.path) }
        }
        for rel in try regularFiles(in: dir) where rel != "build.json" && !listed.contains(rel) { throw PackageError.extraFile(rel) }
        let sceneData = try Data(contentsOf: dir.appendingPathComponent("scene.json"))
        let scene: SceneConfig
        do { scene = try Contracts.decode(SceneConfig.self, from: sceneData, contract: "scene") } catch { throw PackageError.contract("scene.json: \(error)") }
        if let mobile = scene.splat.mobileUrl, let f = build.files.first(where: { $0.path == mobile }), f.bytes > maxMobileSplatBytes {
            throw PackageError.budget("the mobile splat is \(f.bytes) bytes (at most 15 MB)")
        }
        guard listed.contains("scene.json"), listed.contains(scene.splat.url) else { throw PackageError.missingFile("scene.json or the splat is not listed") }
        let pois = try mergedPOIs(dir, scene: scene)
        let labels = (try? labelsOf(dir)) ?? ["synthetic", "gate-unknown", "coverage-unknown"]
        return VerifiedPackage(venue: build.venue, version: build.sceneVersion, contentHash: build.contentHash,
                               totalBytes: build.files.reduce(0) { $0 + $1.bytes }, hasAR: scene.ar != nil, poiCount: pois.count, labels: labels)
    }

    public static func readBuild(_ dir: URL) throws -> BuildInfo {
        guard let data = try? Data(contentsOf: dir.appendingPathComponent("build.json")) else { throw PackageError.notAPackage("no build.json") }
        do { return try JSONDecoder().decode(BuildInfo.self, from: data) } catch { throw PackageError.notAPackage("build.json is unreadable") }
    }

    /// The package's destinations: pois.json merged with pois.manual.json (POI-3), as the viewer shows them.
    public static func mergedPOIs(_ dir: URL, scene: SceneConfig? = nil) throws -> [POI] {
        let s: SceneConfig
        if let scene { s = scene } else {
            do { s = try Contracts.decode(SceneConfig.self, from: Data(contentsOf: dir.appendingPathComponent("scene.json")), contract: "scene") } catch {
                throw PackageError.contract("scene.json: \(error)")
            }
        }
        guard let ref = s.pois else { return [] }
        guard let gen = try? Data(contentsOf: dir.appendingPathComponent(ref.url)) else { throw PackageError.missingFile(ref.url) }
        let manual = try? Data(contentsOf: dir.appendingPathComponent("pois.manual.json"))
        do { return try POIMerge.merge(generated: gen, manual: manual).pois } catch { throw PackageError.contract("POIs: \(error)") }
    }

    /// Release labels from build.json provenance (same rule as the pipeline's release tool).
    public static func labelsOf(_ dir: URL) throws -> [String] {
        let obj = try JSONSerialization.jsonObject(with: Data(contentsOf: dir.appendingPathComponent("build.json"))) as? [String: Any] ?? [:]
        let prov = obj["provenance"] as? [String: Any] ?? [:]
        var out: [String] = []
        let synthetic = (prov["input"] as? [String: Any])?["synthetic"] as? NSNumber
        if synthetic == nil || synthetic!.boolValue || CFGetTypeID(synthetic!) != CFBooleanGetTypeID() { out.append("synthetic") }
        if let gate = prov["qualityGate"] as? [String: Any] {
            if gate["status"] as? String != "passed" { out.append("gate-failed") }
            if let o = gate["override"], !(o is NSNull) { out.append("gate-overridden") }
        } else { out.append("gate-unknown") }
        if let cov = prov["coverage"] as? [String: Any] {
            if (cov["complete"] as? Bool) != true { out.append("partial") }
        } else { out.append("coverage-unknown") }
        // M6 drift gate: same rule as the pipeline's release tool (release.py DRIFT_FAILED / DRIFT_INCOMPLETE)
        switch (prov["driftGate"] as? [String: Any])?["status"] as? String {
        case "fired-fallback", "fired-rejected": out.append("drift-gate-failed")
        case "incomplete", "timeout", "not-fired-ba-unmeasured": out.append("drift-gate-incomplete")
        default: break
        }
        return out
    }

    public static func sha256(of url: URL) throws -> String {
        let fh = try FileHandle(forReadingFrom: url)
        defer { try? fh.close() }
        var h = SHA256()
        while let chunk = try fh.read(upToCount: 1 << 20), !chunk.isEmpty { h.update(data: chunk) }
        return h.finalize().map { String(format: "%02x", $0) }.joined()
    }

    static func regularFiles(in dir: URL) throws -> [String] {
        let base = dir.standardizedFileURL.path
        guard let en = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey]) else { return [] }
        var out: [String] = []
        for case let u as URL in en {
            let v = try u.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
            let rel = String(u.standardizedFileURL.path.dropFirst(base.count + 1))
            if v.isSymbolicLink == true { throw PackageError.extraFile("\(rel) is a link") }
            if v.isRegularFile == true, u.lastPathComponent != ".DS_Store" { out.append(rel) }
        }
        return out
    }
}

/// POI-3 merge precedence (generated pois.json + pois.manual.json), identical to the viewer and the pipeline
/// (shared/fixtures/contracts/poi-merge.json).
public enum POIMerge {
    public struct MergeError: Error, CustomStringConvertible { public let description: String }

    public static func merge(generated: Data?, manual: Data?) throws -> POIList {
        func list(_ d: Data?, _ what: String) throws -> [[String: Any]] {
            guard let d else { return [] }
            guard let o = try JSONSerialization.jsonObject(with: d) as? [String: Any], o["version"] as? Int == 1,
                  let pois = o["pois"] as? [[String: Any]] else { throw MergeError(description: "\(what): expected {version: 1, pois: [...]}") }
            var seen = Set<String>()
            for (i, p) in pois.enumerated() {
                guard let id = p["id"] as? String, Identifiers.isPOIID(id) else { throw MergeError(description: "\(what): pois[\(i)].id") }
                if !seen.insert(id).inserted { throw MergeError(description: "\(what): duplicate POI id \(id)") }
                if what == "manual", p["deleted"] as? Bool != true, let label = p["label"], (label as? String)?.isEmpty != false {
                    throw MergeError(description: "manual: pois[\(i)].label")
                }
            }
            return pois
        }
        let gen = try list(generated, "generated")
        if generated != nil {
            _ = try Contracts.decode(POIList.self, from: generated!, contract: "pois")
        }
        let man = try list(manual, "manual")
        var order = gen.map { $0["id"] as! String }
        var byID = Dictionary(uniqueKeysWithValues: gen.map { ($0["id"] as! String, $0) })
        var added: [String] = []
        for (i, m) in man.enumerated() {
            let id = m["id"] as! String
            if m["deleted"] as? Bool == true {
                byID[id] = nil
                order.removeAll { $0 == id }
                added.removeAll { $0 == id }
                continue
            }
            var fields = m
            fields["deleted"] = nil
            if var known = byID[id] {
                for (k, v) in fields where k != "id" { known[k] = v }
                byID[id] = known
            } else {
                guard fields["label"] != nil, fields["position"] != nil else {
                    throw MergeError(description: "manual: pois[\(i)] adds \(id) without label and position")
                }
                byID[id] = fields
                added.append(id)
            }
        }
        let merged = (order + added).compactMap { byID[$0] }
        let data = try JSONSerialization.data(withJSONObject: ["version": 1, "pois": merged])
        return try Contracts.decode(POIList.self, from: data, contract: "pois")
    }
}

// MARK: - the on-device store

public struct InstalledPackage: Equatable, Identifiable, Sendable {
    public enum Health: Equatable, Sendable { case ok, damaged(String) }
    public var id: String { "\(venue)/v\(version)" }
    public let venue: String
    public let version: Int
    public let contentHash: String
    public let bytes: Int
    public let installedAt: Date?
    public let health: Health
    public let hasAR: Bool
    public let labels: [String]
}

public final class ScenePackageStore: @unchecked Sendable {
    public let root: URL
    let fm = FileManager.default
    private let lock = NSLock()

    public init(root: URL) throws {
        self.root = root
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
        for d in [staging, downloads] { try fm.createDirectory(at: d, withIntermediateDirectories: true) }
        var r = root
        var v = URLResourceValues()
        v.isExcludedFromBackup = true      // re-downloadable; keep it out of iCloud backups
        try? r.setResourceValues(v)
    }

    public static func defaultRoot() -> URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("ScenePackages", isDirectory: true)
    }

    var staging: URL { root.appendingPathComponent(".staging", isDirectory: true) }
    var downloads: URL { root.appendingPathComponent(".downloads", isDirectory: true) }
    var indexCache: URL { root.appendingPathComponent("index-cache.json") }
    public func folder(_ venue: String, _ version: Int) -> URL { root.appendingPathComponent(venue, isDirectory: true).appendingPathComponent("v\(version)", isDirectory: true) }

    /// Recovery after a crash or kill: interrupted installs are discarded; partial downloads older than a week too.
    @discardableResult
    public func recover(now: Date = Date()) -> [String] {
        var notes: [String] = []
        for u in (try? fm.contentsOfDirectory(at: staging, includingPropertiesForKeys: nil)) ?? [] {
            try? fm.removeItem(at: u)
            notes.append("discarded interrupted install \(u.lastPathComponent)")
        }
        for u in (try? fm.contentsOfDirectory(at: downloads, includingPropertiesForKeys: [.contentModificationDateKey])) ?? [] {
            let m = (try? u.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? now
            if now.timeIntervalSince(m) > 7 * 24 * 3600 {
                try? fm.removeItem(at: u)
                notes.append("discarded stale partial download \(u.lastPathComponent)")
            }
        }
        return notes
    }

    /// Installed versions, quickly checked (build.json readable, every listed file present with its size). A full
    /// checksum pass happens at install and with `verify`.
    public func installed() -> [InstalledPackage] {
        var out: [InstalledPackage] = []
        for venueURL in (try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? [] where !venueURL.lastPathComponent.hasPrefix(".") {
            let venue = venueURL.lastPathComponent
            guard SceneIndex.isVenueID(venue) else { continue }
            for vURL in (try? fm.contentsOfDirectory(at: venueURL, includingPropertiesForKeys: nil)) ?? [] {
                let name = vURL.lastPathComponent
                guard name.hasPrefix("v"), let n = Int(name.dropFirst()), Identifiers.isVersionText(String(n)), "v\(n)" == name else { continue }
                out.append(quickCheck(venue: venue, version: n, dir: vURL))
            }
        }
        return out.sorted { ($0.venue, $0.version) < ($1.venue, $1.version) }
    }

    func quickCheck(venue: String, version: Int, dir: URL) -> InstalledPackage {
        let date = (try? fm.attributesOfItem(atPath: dir.path)[.creationDate]) as? Date
        guard let build = try? PackageVerifier.readBuild(dir) else {
            return InstalledPackage(venue: venue, version: version, contentHash: "", bytes: 0, installedAt: date, health: .damaged("build.json missing"), hasAR: false, labels: [])
        }
        var health = InstalledPackage.Health.ok
        if build.venue != venue || build.sceneVersion != version { health = .damaged("folder holds \(build.venue) v\(build.sceneVersion)") }
        for f in build.files where health == .ok {
            let size = (try? fm.attributesOfItem(atPath: dir.appendingPathComponent(f.path).path)[.size] as? NSNumber)?.intValue
            if size != f.bytes { health = .damaged(size == nil ? "\(f.path) is missing" : "\(f.path) has the wrong size") }
        }
        let hasAR = ((try? JSONSerialization.jsonObject(with: Data(contentsOf: dir.appendingPathComponent("scene.json")))) as? [String: Any])?["ar"] != nil
        return InstalledPackage(venue: venue, version: version, contentHash: build.contentHash, bytes: build.files.reduce(0) { $0 + $1.bytes },
                                installedAt: date, health: health, hasAR: hasAR, labels: (try? PackageVerifier.labelsOf(dir)) ?? [])
    }

    public func verify(_ venue: String, _ version: Int) throws -> VerifiedPackage {
        try PackageVerifier.verify(folder(venue, version), venue: venue, version: version)
    }

    public func pois(_ venue: String, _ version: Int) -> [POI]? { try? PackageVerifier.mergedPOIs(folder(venue, version)) }

    /// Verify a complete package folder and move it into place with one rename. If the version is already
    /// installed and valid: identical content = nothing to do; different content = refused (versions are
    /// immutable). Only a damaged installation is replaced (it is moved aside first, then removed).
    @discardableResult
    public func install(from candidate: URL, expectedVenue: String? = nil, expectedVersion: Int? = nil, expectedHash: String? = nil) throws -> (VerifiedPackage, alreadyInstalled: Bool) {
        let v = try PackageVerifier.verify(candidate, venue: expectedVenue, version: expectedVersion, contentHash: expectedHash)
        lock.lock(); defer { lock.unlock() }
        let dst = folder(v.venue, v.version)
        if fm.fileExists(atPath: dst.path) {
            if let existing = try? PackageVerifier.verify(dst, venue: v.venue, version: v.version) {
                try? fm.removeItem(at: candidate)
                if existing.contentHash == v.contentHash { return (existing, true) }
                throw PackageError.conflict("\(v.venue) v\(v.version) is already installed with different content (\(existing.contentHash.prefix(12))); versions never change, so this package is not the published v\(v.version)")
            }
            let aside = staging.appendingPathComponent("damaged-\(UUID().uuidString)")
            do { try fm.moveItem(at: dst, to: aside) } catch { throw PackageError.io("cannot move the damaged v\(v.version) aside: \(error.localizedDescription)") }
            try? fm.removeItem(at: aside)
        }
        do {
            try fm.createDirectory(at: dst.deletingLastPathComponent(), withIntermediateDirectories: true)
            try fm.moveItem(at: candidate, to: dst)   // same volume: rename(2), atomic
        } catch { throw PackageError.io("install failed: \(error.localizedDescription)") }
        return (v, false)
    }

    /// Import a package .zip (Files / AirDrop). The archive is checked, extracted into a fresh staging folder,
    /// unwrapped if it holds a single top folder, verified and installed; on any failure nothing is installed.
    @discardableResult
    public func importZip(_ zip: URL, progress: ((UInt64, UInt64) -> Void)? = nil) throws -> (VerifiedPackage, alreadyInstalled: Bool) {
        let archive: ZipArchive
        do { archive = try ZipArchive(url: zip) } catch let e as ZipArchive.ZipError { throw PackageError.zip(e.description) }
        let work = staging.appendingPathComponent("import-\(UUID().uuidString)")
        defer { try? fm.removeItem(at: work) }
        do { try archive.extract(to: work, progress: progress) } catch let e as ZipArchive.ZipError { throw PackageError.zip(e.description) }
        var pkg = work
        if !fm.fileExists(atPath: work.appendingPathComponent("build.json").path) {
            let top = (try? fm.contentsOfDirectory(at: work, includingPropertiesForKeys: nil))?.filter { $0.lastPathComponent != "__MACOSX" } ?? []
            guard top.count == 1, fm.fileExists(atPath: top[0].appendingPathComponent("build.json").path) else {
                throw PackageError.notAPackage("the archive has no build.json")
            }
            pkg = top[0]
            let macos = work.appendingPathComponent("__MACOSX")
            try? fm.removeItem(at: macos)
        }
        return try install(from: pkg)
    }

    public func delete(_ venue: String, _ version: Int) throws {
        lock.lock(); defer { lock.unlock() }
        let dir = folder(venue, version)
        let aside = staging.appendingPathComponent("delete-\(UUID().uuidString)")
        do {
            try fm.moveItem(at: dir, to: aside)   // gone from the listing at once, even if removal is slow
            try fm.removeItem(at: aside)
        } catch { throw PackageError.io(error.localizedDescription) }
        let venueDir = root.appendingPathComponent(venue)
        if ((try? fm.contentsOfDirectory(atPath: venueDir.path)) ?? ["x"]).isEmpty { try? fm.removeItem(at: venueDir) }
    }

    public func usedBytes() -> Int64 { installed().reduce(0) { $0 + Int64($1.bytes) } }

    public func freeBytes() -> Int64? {
        (try? root.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?.volumeAvailableCapacityForImportantUsage
    }

    // index cache (offline listing)
    public struct CachedIndex: Codable, Equatable, Sendable { public let index: SceneIndex; public let source: String; public let fetchedAt: Date }
    public func saveIndex(_ index: SceneIndex, source: URL, at: Date = Date()) {
        let enc = JSONEncoder()
        enc.dateEncodingStrategy = .iso8601
        if let d = try? enc.encode(CachedIndex(index: index, source: source.absoluteString, fetchedAt: at)) { try? d.write(to: indexCache, options: .atomic) }
    }
    public func cachedIndex() -> CachedIndex? {
        let dec = JSONDecoder()
        dec.dateDecodingStrategy = .iso8601
        return (try? Data(contentsOf: indexCache)).flatMap { try? dec.decode(CachedIndex.self, from: $0) }
    }

    public func partialFolder(_ venue: String, _ version: Int, _ hash: String) -> URL {
        downloads.appendingPathComponent("\(venue)-v\(version)-\(hash.prefix(12))", isDirectory: true)
    }
    public func partialDownloads() -> [String] { ((try? fm.contentsOfDirectory(atPath: downloads.path)) ?? []).sorted() }
    public func discardPartial(_ venue: String, _ version: Int, _ hash: String) { try? fm.removeItem(at: partialFolder(venue, version, hash)) }
}

// MARK: - downloads

/// The hosted viewer: `<base>/scenes/index.json` and `<base>/scenes/<venue>/v<N>/<file>` (the same static files the
/// browser reads). `base` is the viewer URL, e.g. https://example.vercel.app/ or http://<mac>:4173/ on the hotspot.
public struct SceneSource: Equatable, Sendable {
    public let base: URL
    public init?(viewerURL: String) {
        var s = viewerURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty else { return nil }
        if !s.hasSuffix("/") { s += "/" }
        guard let u = URL(string: s), let scheme = u.scheme?.lowercased(), scheme == "https" || scheme == "http", u.host != nil, u.query == nil else { return nil }
        base = u
    }
    public var indexURL: URL { base.appendingPathComponent("scenes/index.json") }
    public func fileURL(_ venue: String, _ version: Int, _ path: String) -> URL {
        var u = base.appendingPathComponent("scenes").appendingPathComponent(venue).appendingPathComponent("v\(version)")
        for c in path.split(separator: "/") { u.appendPathComponent(String(c)) }
        return u
    }
    /// The viewer page for a scene version (Explore in Safari).
    public func viewerURL(scene: String? = nil, version: Int? = nil) -> URL {
        guard let scene else { return base }
        var c = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        c.queryItems = [URLQueryItem(name: "scene", value: scene)] + (version.map { [URLQueryItem(name: "v", value: String($0))] } ?? [])
        return c.url!
    }
}

public struct DownloadProgress: Equatable, Sendable {
    public var bytes: Int64
    public var total: Int64
    public var file: String
    public var attempt: Int
    public var fraction: Double { total > 0 ? min(1, Double(bytes) / Double(total)) : 0 }
}

public final class SceneDownloader: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    public struct RetryPolicy: Sendable {
        public var attempts = 3
        public var delays: [Double] = [0.5, 1.5, 4]
        public init() {}
    }

    let store: ScenePackageStore
    let configuration: URLSessionConfiguration
    let retry: RetryPolicy
    let sleep: @Sendable (Double) async throws -> Void
    /// DEBUG builds only: an artificial pause per file (launch argument -NammaDownloadDelay) for Simulator screenshots of the downloading state.
    let perFileDelay: Double
    private var session: URLSession!
    private let lock = NSLock()
    private var waiting: [Int: (continuation: CheckedContinuation<URL, Error>, onBytes: (Int64) -> Void, keep: URL)] = [:]

    public init(store: ScenePackageStore, configuration: URLSessionConfiguration = .default, retry: RetryPolicy = RetryPolicy(),
                perFileDelay: Double = 0, sleep: @escaping @Sendable (Double) async throws -> Void = { try await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.store = store
        let c = configuration
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        c.waitsForConnectivity = false
        c.timeoutIntervalForRequest = 30
        self.configuration = c
        self.retry = retry
        self.sleep = sleep
        self.perFileDelay = perFileDelay
        super.init()
        session = URLSession(configuration: c, delegate: self, delegateQueue: nil)
    }

    deinit { session.invalidateAndCancel() }

    /// The scene list, fresh from the server (never from an HTTP cache).
    public func fetchIndex(_ source: SceneSource) async throws -> SceneIndex {
        var req = URLRequest(url: source.indexURL)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let (data, resp): (Data, URLResponse)
        do { (data, resp) = try await session.data(for: req) } catch { throw PackageError.network("The scene list could not be loaded: \(error.localizedDescription)") }
        guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
            throw PackageError.network("The scene list could not be loaded (HTTP \((resp as? HTTPURLResponse)?.statusCode ?? 0)).")
        }
        let (idx, problems) = SceneIndex.decode(data)
        guard let idx, problems.isEmpty else { throw PackageError.contract("scenes/index.json: \(problems.map(\.message).joined(separator: "; "))") }
        store.saveIndex(idx, source: source.indexURL)
        return idx
    }

    /// Download one published version into its resumable partial folder, verify everything, install atomically.
    /// Files already in the partial folder with the right checksum are kept (resume). Cancellation (Task
    /// cancellation) stops the transfer and keeps the partial folder; nothing installed is touched.
    public func download(_ source: SceneSource, venue: String, version: Int, contentHash: String,
                         progress: @escaping @Sendable (DownloadProgress) -> Void) async throws -> VerifiedPackage {
        let partial = store.partialFolder(venue, version, contentHash)
        try FileManager.default.createDirectory(at: partial, withIntermediateDirectories: true)
        let buildURL = source.fileURL(venue, version, "build.json")
        let buildData = try await fetchWithRetry(buildURL, file: "build.json") { _ in }
        let build: BuildInfo
        do { build = try JSONDecoder().decode(BuildInfo.self, from: Data(contentsOf: buildData)) } catch { throw PackageError.notAPackage("build.json from the server is unreadable") }
        guard build.venue == venue, build.sceneVersion == version, build.contentHash == contentHash, BuildInfo.contentHash(build.files) == contentHash else {
            throw PackageError.identity("the server's \(venue) v\(version) does not match the scene list (content \(build.contentHash.prefix(12)) vs \(contentHash.prefix(12)))")
        }
        let total = Int64(build.files.reduce(0) { $0 + $1.bytes })
        var done: Int64 = 0
        for f in build.files {
            try ZipArchive.checkPath(f.path, limits: .init())
            if f.bytes >= PackageVerifier.maxFileBytes { throw PackageError.budget("\(f.path) is \(f.bytes) bytes") }
            let dst = partial.appendingPathComponent(f.path)
            if let s = try? PackageVerifier.sha256(of: dst), s == f.sha256 {   // resume: already complete
                done += Int64(f.bytes)
                progress(DownloadProgress(bytes: done, total: total, file: f.path, attempt: 0))
                continue
            }
            try Task.checkCancellation()
            if perFileDelay > 0 { try await sleep(perFileDelay) }
            var lastError: Error = PackageError.network("not attempted")
            var ok = false
            for attempt in 1...retry.attempts {
                do {
                    let base = done
                    let tmp = try await fetchWithRetry(source.fileURL(venue, version, f.path), file: f.path, attempts: 1) { b in
                        progress(DownloadProgress(bytes: base + b, total: total, file: f.path, attempt: attempt))
                    }
                    guard try PackageVerifier.sha256(of: tmp) == f.sha256 else {
                        try? FileManager.default.removeItem(at: tmp)
                        throw PackageError.checksum("\(f.path) from the server")
                    }
                    try FileManager.default.createDirectory(at: dst.deletingLastPathComponent(), withIntermediateDirectories: true)
                    try? FileManager.default.removeItem(at: dst)
                    try FileManager.default.moveItem(at: tmp, to: dst)
                    ok = true
                    break
                } catch is CancellationError {
                    throw PackageError.cancelled
                } catch let e as PackageError where e == .cancelled {
                    throw e
                } catch {
                    lastError = error
                    if case PackageError.network(let m) = error, m.contains("HTTP 404") { break }   // missing on the server: no retry
                    if attempt < retry.attempts { try await sleep(retry.delays[min(attempt - 1, retry.delays.count - 1)]) }
                }
            }
            if !ok { throw lastError }
            done += Int64(f.bytes)
            progress(DownloadProgress(bytes: done, total: total, file: f.path, attempt: 0))
        }
        try FileManager.default.copyItem(at: buildData, to: partial.appendingPathComponent("build.json"))
        try? FileManager.default.removeItem(at: buildData)
        // Verify the whole folder, then move it to staging and install (one rename into place).
        let stage = store.staging.appendingPathComponent("download-\(UUID().uuidString)")
        try FileManager.default.moveItem(at: partial, to: stage)
        do {
            return try store.install(from: stage, expectedVenue: venue, expectedVersion: version, expectedHash: contentHash).0
        } catch {
            try? FileManager.default.removeItem(at: stage)
            throw error
        }
    }

    /// GET one URL to a temporary file, with retries for transient failures (not for 404).
    func fetchWithRetry(_ url: URL, file: String, attempts: Int? = nil, onBytes: @escaping (Int64) -> Void) async throws -> URL {
        let n = attempts ?? retry.attempts
        var last: Error = PackageError.network("not attempted")
        for attempt in 1...n {
            try Task.checkCancellation()
            do { return try await fetch(url, onBytes: onBytes) } catch is CancellationError { throw PackageError.cancelled } catch {
                last = error
                if case PackageError.network(let m) = error, m.contains("HTTP 404") { throw error }
                if attempt < n { try await sleep(retry.delays[min(attempt - 1, retry.delays.count - 1)]) }
            }
        }
        throw last
    }

    func fetch(_ url: URL, onBytes: @escaping (Int64) -> Void) async throws -> URL {
        let keep = FileManager.default.temporaryDirectory.appendingPathComponent("namma-dl-\(UUID().uuidString)")
        var req = URLRequest(url: url)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let task = session.downloadTask(with: req)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (c: CheckedContinuation<URL, Error>) in
                lock.lock()
                waiting[task.taskIdentifier] = (c, onBytes, keep)
                lock.unlock()
                task.resume()
            }
        } onCancel: {
            task.cancel()
        }
    }

    private func take(_ id: Int) -> (continuation: CheckedContinuation<URL, Error>, onBytes: (Int64) -> Void, keep: URL)? {
        lock.lock(); defer { lock.unlock() }
        return waiting.removeValue(forKey: id)
    }

    public func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                           totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        lock.lock()
        let cb = waiting[downloadTask.taskIdentifier]?.onBytes
        lock.unlock()
        cb?(totalBytesWritten)
    }

    public func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        let status = (downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0
        guard let w = take(downloadTask.taskIdentifier) else { return }
        guard status == 200 else {
            w.continuation.resume(throwing: PackageError.network("HTTP \(status) for \(downloadTask.originalRequest?.url?.lastPathComponent ?? "file")"))
            return
        }
        do {
            try FileManager.default.moveItem(at: location, to: w.keep)   // `location` is deleted when this returns
            w.continuation.resume(returning: w.keep)
        } catch {
            w.continuation.resume(throwing: PackageError.io(error.localizedDescription))
        }
    }

    public func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error, let w = take(task.taskIdentifier) else { return }
        if (error as NSError).code == NSURLErrorCancelled { w.continuation.resume(throwing: CancellationError()); return }
        w.continuation.resume(throwing: PackageError.network(error.localizedDescription))
    }
}
