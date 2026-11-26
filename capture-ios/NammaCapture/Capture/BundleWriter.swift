import CryptoKit
import Foundation
import ImageIO
import NammaCore

// Zone capture bundle writer (Architecture §6.1 BundleWriter, §7 stage 1; contract D-CAP, shared/schemas).
//
// During capture every file goes into a STAGING folder `<captures>/<venue>/<zone>-<stamp>.partial/`. Only after
// all asynchronous work has finished (keyframe queue, video, mesh, world map), the JSONL/CSV files are closed,
// manifest.json is written with SHA-256 of every file AND the bundle passes `BundleValidator` (the Swift form of
// `namma bundle-check`, CAP-6) is the folder renamed to `<zone>-<stamp>` (atomic rename on one volume). A folder
// whose name ends in `.partial` is never a valid bundle, so partial writes cannot be mistaken for one, and a failed
// finalisation keeps all recoverable data in place.

/// File operations of a staging folder, injectable so storage failures can be tested.
public protocol StagingIO: AnyObject {
    func createDirectory(_ url: URL) throws
    func write(_ data: Data, to url: URL) throws
    func append(_ data: Data, to url: URL) throws
    func close(_ url: URL) throws
    func move(_ from: URL, to: URL) throws
}

/// Plain FileManager / FileHandle implementation. Appends go through kept-open handles.
public final class FileStagingIO: StagingIO {
    private var handles: [URL: FileHandle] = [:]
    private let lock = NSLock()
    public init() {}
    public func createDirectory(_ url: URL) throws { try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true) }
    public func write(_ data: Data, to url: URL) throws { try data.write(to: url, options: .atomic) }
    public func append(_ data: Data, to url: URL) throws {
        lock.lock(); defer { lock.unlock() }
        if handles[url] == nil {
            if !FileManager.default.fileExists(atPath: url.path) { FileManager.default.createFile(atPath: url.path, contents: nil) }
            let h = try FileHandle(forWritingTo: url)
            try h.seekToEnd()
            handles[url] = h
        }
        try handles[url]!.write(contentsOf: data)
    }
    public func close(_ url: URL) throws {
        lock.lock(); defer { lock.unlock() }
        if let h = handles.removeValue(forKey: url) { try h.synchronize(); try h.close() }
    }
    public func move(_ from: URL, to: URL) throws { try FileManager.default.moveItem(at: from, to: to) }
}

/// One row of capture_log.csv (CAP-5: `t,event,frameId,tracking,detail`).
public struct CaptureLogEntry: Equatable {
    public let t: Double
    public let event: String
    public let frameId: String?
    public let tracking: TrackingState?
    public let detail: String
    public init(t: Double, event: String, frameId: String? = nil, tracking: TrackingState? = nil, detail: String = "") {
        self.t = t; self.event = event; self.frameId = frameId; self.tracking = tracking; self.detail = detail
    }

    public static let header = "t,event,frameId,tracking,detail"
    /// RFC 4180 field quoting: fields containing a comma, quote or newline are quoted with doubled quotes.
    static func field(_ s: String) -> String {
        s.contains(where: { $0 == "," || $0 == "\"" || $0 == "\n" || $0 == "\r" }) ? "\"" + s.replacingOccurrences(of: "\"", with: "\"\"") + "\"" : s
    }
    public var csvLine: String {
        [String(format: "%.6f", t), Self.field(event), Self.field(frameId ?? ""), tracking?.rawValue ?? "", Self.field(detail)].joined(separator: ",")
    }
}

/// The staging folder of one capture. Thread-safe: records may be appended from the work queue and log lines from
/// the capture queue. The first I/O error is kept (`firstError`) and makes finalisation fail.
public final class BundleStaging: @unchecked Sendable {
    public let identity: CaptureIdentity
    public let stamp: String
    public let createdAt: String
    public let stagingURL: URL
    public let finalURL: URL
    private let io: StagingIO
    private let lock = NSLock()
    private let encoder: JSONEncoder = { let e = JSONEncoder(); e.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]; return e }()
    private var closed = false
    public private(set) var firstError: CaptureFailure?
    public private(set) var frameCount = 0
    public private(set) var markerCount = 0
    public private(set) var poiCount = 0
    public private(set) var segments = Set<Int>()
    public private(set) var imageSize: (width: Int, height: Int)?
    public private(set) var depthSize: (width: Int, height: Int)?

    public static let suffix = ".partial"

    /// Create `<root>/<venue>/<zone>-<stamp>.partial/` with keyframes/ and depth/, and the CSV header.
    public init(root: URL, identity: CaptureIdentity, date: Date = Date(), io: StagingIO = FileStagingIO()) throws {
        self.identity = identity
        self.io = io
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime]
        createdAt = iso.string(from: date)
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX"); f.timeZone = TimeZone(identifier: "UTC"); f.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        stamp = f.string(from: date)
        let base = root.appendingPathComponent(identity.venue, isDirectory: true)
        finalURL = base.appendingPathComponent("\(identity.zone)-\(stamp)", isDirectory: true)
        stagingURL = base.appendingPathComponent("\(identity.zone)-\(stamp)\(Self.suffix)", isDirectory: true)
        do {
            try io.createDirectory(stagingURL.appendingPathComponent("keyframes", isDirectory: true))
            try io.createDirectory(stagingURL.appendingPathComponent("depth", isDirectory: true))
            for name in ["frames.jsonl", "markers.jsonl", "pois.jsonl"] { try io.write(Data(), to: stagingURL.appendingPathComponent(name)) }
            try io.write(Data((CaptureLogEntry.header + "\n").utf8), to: stagingURL.appendingPathComponent("capture_log.csv"))
        } catch {
            throw CaptureFailure.storageWrite(error.localizedDescription)
        }
    }

    public func url(_ rel: String) -> URL { stagingURL.appendingPathComponent(rel) }

    private func record(_ f: () throws -> Void) {
        lock.lock(); defer { lock.unlock() }
        guard !closed else { return }
        do { try f() } catch {
            // Keep a CaptureFailure as it is: re-wrapping it as storageWrite(localizedDescription) lost the real reason
            // (first device capture: "CaptureFailure error 8"). The first problem is also written to the capture log.
            let failure = error as? CaptureFailure ?? .storageWrite(error.localizedDescription)
            if firstError == nil {
                firstError = failure
                let line = CaptureLogEntry(t: 0, event: "write_error", frameId: nil, tracking: nil, detail: failure.message)
                try? io.append(Data((line.csvLine + "\n").utf8), to: url("capture_log.csv"))
            }
        }
    }

    public func writeFile(_ rel: String, _ data: Data) { record { try io.write(data, to: url(rel)) } }

    private func appendJSON<T: Encodable>(_ rel: String, _ v: T) throws {
        var d = try encoder.encode(v)
        d.append(0x0A)
        try io.append(d, to: url(rel))
    }

    /// One keyframe record (frames.jsonl). Validated against the shared frame contract before it is written.
    /// A record that fails its contract is NOT written and does not end the capture: it is skipped, counted in
    /// `rejected`, and logged as `record_rejected` with the reason (first device capture lost a whole zone to one
    /// rejected record). Storage failures still end it (firstError).
    public private(set) var rejected: [String] = []

    private func reject(_ what: String, _ problems: [ContractProblem], t: Double, frameId: String?) {
        let detail = "\(what): " + problems.map { "\($0)" }.joined(separator: "; ")
        rejected.append(detail)
        guard !closed else { return }
        try? io.append(Data((CaptureLogEntry(t: t, event: "record_rejected", frameId: frameId, detail: detail).csvLine + "\n").utf8),
                       to: url("capture_log.csv"))
    }

    /// Returns false when the record was rejected (then nothing was written for it).
    @discardableResult
    public func appendFrame(_ r: FrameRecord, depthSize: (Int, Int)?) -> Bool {
        let p = r.problems()
        guard p.isEmpty else { lock.lock(); reject("frame \(r.id)", p, t: r.t, frameId: r.id); lock.unlock(); return false }
        record {
            try appendJSON("frames.jsonl", r)
            frameCount += 1; segments.insert(r.segment)
            if imageSize == nil { imageSize = (r.width, r.height) }
            if self.depthSize == nil, let d = depthSize { self.depthSize = (d.0, d.1) }
        }
        return true
    }

    @discardableResult
    public func appendMarker(_ m: MarkerObservation) -> Bool {
        let p = m.problems()
        guard p.isEmpty else { lock.lock(); reject("marker \(m.markerId)", p, t: m.t, frameId: m.frameId); lock.unlock(); return false }
        record { try appendJSON("markers.jsonl", m); markerCount += 1 }
        return true
    }

    @discardableResult
    public func appendPOI(_ poi: CapturePOI) -> Bool {
        let p = poi.problems()
        guard p.isEmpty else { lock.lock(); reject("POI \(poi.id)", p, t: poi.t ?? 0, frameId: poi.keyframeId); lock.unlock(); return false }
        record { try appendJSON("pois.jsonl", poi); poiCount += 1 }
        return true
    }

    public func log(_ e: CaptureLogEntry) { record { try io.append(Data((e.csvLine + "\n").utf8), to: url("capture_log.csv")) } }

    /// Close every open file. Later writes are ignored.
    public func close() {
        lock.lock(); defer { lock.unlock() }
        guard !closed else { return }
        for name in ["frames.jsonl", "markers.jsonl", "pois.jsonl", "capture_log.csv"] {
            do { try io.close(url(name)) } catch { if firstError == nil { firstError = .storageWrite(error.localizedDescription) } }
        }
        closed = true
    }

    /// Promote the staging folder to the final bundle name (atomic rename). Only BundleFinaliser calls this.
    func promote() throws { try io.move(stagingURL, to: finalURL) }
    func writeManifest(_ data: Data) throws { try io.write(data, to: url("manifest.json")) }
}

/// A finished, validated bundle.
public struct CompletedBundle: Equatable {
    public let url: URL
    public let manifest: BundleManifest
    public let totalBytes: Int64
    public var bundleId: String { "\(manifest.venue ?? "venue")/\(url.lastPathComponent)" }
    public init(url: URL, manifest: BundleManifest, totalBytes: Int64) { self.url = url; self.manifest = manifest; self.totalBytes = totalBytes }
}

/// Everything the finaliser needs besides the staged files.
public struct FinaliseInputs {
    public var synthetic: Bool
    public var device: BundleManifest.Device?
    public var omitted: [BundleManifest.Omitted]
    public init(synthetic: Bool, device: BundleManifest.Device?, omitted: [BundleManifest.Omitted]) {
        self.synthetic = synthetic; self.device = device; self.omitted = omitted
    }
}

public enum BundleFinaliser {
    public static func sha256(_ url: URL) throws -> (bytes: Int, hex: String) {
        let h = try FileHandle(forReadingFrom: url)
        defer { try? h.close() }
        var hasher = SHA256()
        var n = 0
        while let chunk = try h.read(upToCount: 1 << 20), !chunk.isEmpty { hasher.update(data: chunk); n += chunk.count }
        return (n, hasher.finalize().map { String(format: "%02x", $0) }.joined())
    }

    /// Relative paths of every regular file below `dir`, sorted (manifest.json and .DS_Store excluded).
    static func listFiles(in dir: URL) throws -> [String] {
        let base = dir.standardizedFileURL.path + "/"
        guard let walker = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: [.isRegularFileKey]) else { return [] }
        var out: [String] = []
        for case let f as URL in walker where (try? f.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true {
            let rel = String(f.standardizedFileURL.path.dropFirst(base.count))
            if rel != "manifest.json" && f.lastPathComponent != ".DS_Store" { out.append(rel) }
        }
        return out.sorted()
    }

    /// Close, checksum, write manifest.json, validate, then atomically promote. Throws (and keeps the `.partial`
    /// folder with everything in it) on any problem.
    public static func finalise(_ s: BundleStaging, _ inputs: FinaliseInputs) throws -> CompletedBundle {
        s.close()
        if let e = s.firstError { throw e }
        guard s.frameCount > 0, let img = s.imageSize else { throw CaptureFailure.noKeyframes }
        guard let dep = s.depthSize else { throw CaptureFailure.finalisation("no keyframe carried depth") }
        var files: [BundleManifest.File] = []
        var total: Int64 = 0
        for rel in try listFiles(in: s.stagingURL) {
            let (n, hex) = try sha256(s.url(rel))
            files.append(.init(path: rel, bytes: n, sha256: hex)); total += Int64(n)
        }
        let listed = Set(files.map(\.path))
        let omitted = inputs.omitted.filter { !listed.contains($0.path) }
        let manifest = BundleManifest(
            synthetic: inputs.synthetic, venue: s.identity.venue, zone: s.identity.zone, createdAt: s.createdAt, device: inputs.device,
            image: .init(width: img.width, height: img.height), depth: .init(width: dep.width, height: dep.height),
            counts: .init(keyframes: s.frameCount, markerObservations: s.markerCount, pois: s.poiCount, segments: s.segments.count),
            files: files, omitted: omitted.isEmpty ? nil : omitted)
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        let data = try enc.encode(manifest)
        do { try s.writeManifest(data) } catch { throw CaptureFailure.storageWrite(error.localizedDescription) }
        let problems = BundleValidator.validate(s.stagingURL)
        guard problems.isEmpty else { throw CaptureFailure.validation(problems.map(\.description)) }
        do { try s.promote() } catch { throw CaptureFailure.finalisation("rename failed: \(error.localizedDescription)") }
        return CompletedBundle(url: s.finalURL, manifest: manifest, totalBytes: total + Int64(data.count))
    }
}

/// Swift form of `namma bundle-check` (pipeline/namma/bundle.py, CAP-6), so the app validates a bundle before it
/// calls it complete. It checks the same things in the same way: manifest contract, listed vs present files,
/// sizes, SHA-256, required files, omitted vs listed, per-line contracts, counts, unique ids, increasing
/// timestamps, non-decreasing segments, image/depth sizes, confidence values and cross-references.
public enum BundleValidator {
    public static let requiredFiles = ["frames.jsonl", "markers.jsonl", "pois.jsonl", "capture_log.csv"]

    public static func validate(_ dir: URL, verifyChecksums: Bool = true) -> [ContractProblem] {
        guard let mdata = try? Data(contentsOf: dir.appendingPathComponent("manifest.json")) else { return [ContractProblem("manifest.json", "not found")] }
        let manifest: BundleManifest
        do { manifest = try Contracts.decode(BundleManifest.self, from: mdata, contract: "bundle-manifest") } catch let e as ContractError {
            return e.problems.map { ContractProblem("manifest:\($0.path)", $0.message) }
        } catch { return [ContractProblem("manifest.json", "\(error)")] }
        var out: [ContractProblem] = []
        let listed = Dictionary(manifest.files.map { ($0.path, $0) }, uniquingKeysWith: { a, _ in a })
        let onDisk = Set((try? BundleFinaliser.listFiles(in: dir)) ?? [])
        for rel in Set(listed.keys).subtracting(onDisk).sorted() { out.append(ContractProblem(rel, "listed in manifest.json but missing")) }
        for rel in onDisk.subtracting(listed.keys).sorted() { out.append(ContractProblem(rel, "present but not listed in manifest.json")) }
        for rel in Set(listed.keys).intersection(onDisk).sorted() {
            let entry = listed[rel]!
            let size = ((try? FileManager.default.attributesOfItem(atPath: dir.appendingPathComponent(rel).path)[.size]) as? NSNumber)?.intValue ?? -1
            if size != entry.bytes { out.append(ContractProblem(rel, "size \(size) != manifest \(entry.bytes)")) }
            else if verifyChecksums, (try? BundleFinaliser.sha256(dir.appendingPathComponent(rel)).hex) != entry.sha256 {
                out.append(ContractProblem(rel, "sha256 does not match manifest.json"))
            }
        }
        for rel in requiredFiles where listed[rel] == nil { out.append(ContractProblem(rel, "required bundle file missing from manifest.json")) }
        for o in manifest.omitted ?? [] where listed[o.path] != nil { out.append(ContractProblem(o.path, "both listed and marked omitted")) }

        func lines<T: ContractModel>(_ name: String, _ type: T.Type, _ contract: String) -> [T] {
            guard let d = try? Data(contentsOf: dir.appendingPathComponent(name)) else { return [] }
            var recs: [T] = []
            for (n, line) in String(decoding: d, as: UTF8.self).split(separator: "\n", omittingEmptySubsequences: false).enumerated()
            where !line.trimmingCharacters(in: .whitespaces).isEmpty {
                do { recs.append(try Contracts.decode(T.self, from: Data(line.utf8), contract: contract)) } catch let e as ContractError {
                    out += e.problems.map { ContractProblem("\(name):\(n + 1):\($0.path)", $0.message) }
                } catch { out.append(ContractProblem("\(name):\(n + 1)", "not valid JSON")) }
            }
            return recs
        }
        let frames = lines("frames.jsonl", FrameRecord.self, "frame")
        let markers = lines("markers.jsonl", MarkerObservation.self, "marker-observation")
        let pois = lines("pois.jsonl", CapturePOI.self, "capture-poi")
        let c = manifest.counts
        if c.keyframes != frames.count { out.append(ContractProblem("manifest:counts.keyframes", "\(c.keyframes) != \(frames.count) records")) }
        if c.markerObservations != markers.count { out.append(ContractProblem("manifest:counts.markerObservations", "\(c.markerObservations) != \(markers.count) records")) }
        if c.pois != pois.count { out.append(ContractProblem("manifest:counts.pois", "\(c.pois) != \(pois.count) records")) }
        if let s = c.segments, !frames.isEmpty, s != Set(frames.map(\.segment)).count {
            out.append(ContractProblem("manifest:counts.segments", "does not match frames.jsonl"))
        }
        let ids = frames.map(\.id)
        if Set(ids).count != ids.count { out.append(ContractProblem("frames.jsonl", "duplicate keyframe id")) }
        for (a, b) in zip(frames, frames.dropFirst()) {
            if !(b.t > a.t) { out.append(ContractProblem("frames.jsonl:\(b.id).t", "timestamps must strictly increase")) }
            if b.segment < a.segment { out.append(ContractProblem("frames.jsonl:\(b.id).segment", "segments must not decrease")) }
        }
        let n = manifest.depth.width * manifest.depth.height
        for f in frames {
            if (f.width, f.height) != (manifest.image.width, manifest.image.height) {
                out.append(ContractProblem("frames.jsonl:\(f.id)", "frame size differs from manifest image size"))
            }
            for (key, ref) in [("image", f.image as String?), ("depth", f.depth), ("confidence", f.confidence)] {
                if let ref, listed[ref] == nil { out.append(ContractProblem("frames.jsonl:\(f.id).\(key)", "\(ref) not in the bundle")) }
            }
            if listed[f.image] != nil, let size = imageSize(dir.appendingPathComponent(f.image)), size != (f.width, f.height) {
                out.append(ContractProblem("frames.jsonl:\(f.id).image", "image is \(size), record says \((f.width, f.height))"))
            }
            for (key, ref, bytes) in [("depth", f.depth, 4 * n), ("confidence", f.confidence, n)] {
                guard let ref, let d = try? Data(contentsOf: dir.appendingPathComponent(ref)) else { continue }
                if d.count != bytes { out.append(ContractProblem("frames.jsonl:\(f.id).\(key)", "expected \(bytes) bytes for \(manifest.depth.width)x\(manifest.depth.height)")) }
                else if key == "confidence", DepthEncoding.firstInvalidConfidence(d) != nil {
                    out.append(ContractProblem("frames.jsonl:\(f.id).confidence", "confidence values must be 0, 1 or 2"))
                }
            }
        }
        let known = Set(ids)
        for (i, m) in markers.enumerated() where !known.contains(m.frameId) {
            out.append(ContractProblem("markers.jsonl:\(i + 1).frameId", "unknown keyframe \(m.frameId)"))
        }
        var seen = Set<String>()
        for (i, p) in pois.enumerated() {
            if !known.contains(p.keyframeId) { out.append(ContractProblem("pois.jsonl:\(i + 1).keyframeId", "unknown keyframe \(p.keyframeId)")) }
            if !seen.insert(p.id).inserted { out.append(ContractProblem("pois.jsonl:\(i + 1).id", "duplicate POI id '\(p.id)'")) }
        }
        if let log = try? String(contentsOf: dir.appendingPathComponent("capture_log.csv"), encoding: .utf8) {
            let header = log.split(separator: "\n", maxSplits: 1, omittingEmptySubsequences: false).first.map(String.init) ?? ""
            if header.split(separator: ",").map({ $0.trimmingCharacters(in: .whitespaces) }) != CaptureLogEntry.header.split(separator: ",").map(String.init) {
                out.append(ContractProblem("capture_log.csv", "header must be \(CaptureLogEntry.header)"))
            }
        }
        return out
    }

    /// Pixel size of a JPEG/PNG without decoding it (ImageIO properties).
    static func imageSize(_ url: URL) -> (Int, Int)? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
              let p = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
              let w = p[kCGImagePropertyPixelWidth] as? Int, let h = p[kCGImagePropertyPixelHeight] as? Int else { return nil }
        return (w, h)
    }
}

/// Share-sheet export: a .zip of a COMPLETED bundle folder in the temporary directory (NSFileCoordinator
/// `.forUploading`, no extra dependency). Incomplete (`.partial`) folders are refused.
public enum BundleExport {
    public static func zip(_ bundle: URL, name: String) throws -> URL {
        guard !bundle.lastPathComponent.hasSuffix(BundleStaging.suffix),
              FileManager.default.fileExists(atPath: bundle.appendingPathComponent("manifest.json").path) else {
            throw CaptureFailure.finalisation("only completed, validated bundles can be exported")
        }
        var result: URL?, coordError: NSError?, copyError: Error?
        NSFileCoordinator().coordinate(readingItemAt: bundle, options: .forUploading, error: &coordError) { tmp in
            let dst = FileManager.default.temporaryDirectory.appendingPathComponent(name + ".zip")
            do { try? FileManager.default.removeItem(at: dst); try FileManager.default.copyItem(at: tmp, to: dst); result = dst } catch { copyError = error }
        }
        if let e = coordError ?? copyError { throw e }
        guard let r = result else { throw CaptureFailure.finalisation("zip failed") }
        return r
    }

    /// Incomplete captures (`<zone>-<stamp>.partial`) below the captures root, newest first.
    public static func incompleteCaptures(in root: URL) -> [URL] {
        let fm = FileManager.default
        let venues = (try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? []
        return venues.flatMap { (try? fm.contentsOfDirectory(at: $0, includingPropertiesForKeys: nil)) ?? [] }
            .filter { $0.lastPathComponent.hasSuffix(BundleStaging.suffix) }
            .sorted { $0.lastPathComponent > $1.lastPathComponent }
    }
}
