import CryptoKit
import Foundation
@testable import NammaLibrary

/// Test helpers for the M5-A library: a tiny ZIP writer (also for deliberately malicious archives), package folders
/// with a correct build.json, and an in-memory HTTP server behind URLProtocol. All data here is labelled test data.

func sha256Hex(_ d: Data) -> String { SHA256.hash(data: d).map { String(format: "%02x", $0) }.joined() }

func tempDir(_ name: String = "t") -> URL {
    let u = FileManager.default.temporaryDirectory.appendingPathComponent("namma-m5-\(name)-\(UUID().uuidString)", isDirectory: true)
    try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
    return u
}

/// A package folder (scene.json, splat, mobile splat, pois.json, optional extras) with a matching build.json.
@discardableResult
func writePackage(_ dir: URL, venue: String, version: Int, label: String = "Desk", extra: [String: Data] = [:],
                  provenance: [String: Any] = ["input": ["synthetic": true]], sceneExtra: [String: Any] = [:]) throws -> BuildInfo {
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    var scene: [String: Any] = ["version": 1, "splat": ["url": "splat.spz", "mobileUrl": "splat-mobile.spz",
                                                         "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]],
                                "spawn": ["x": 0, "z": 0, "yaw": 0], "pois": ["url": "pois.json"]]
    for (k, v) in sceneExtra { scene[k] = v }
    var files: [String: Data] = [
        "scene.json": try JSONSerialization.data(withJSONObject: scene, options: [.sortedKeys]),
        "splat.spz": Data("TEST splat \(venue) v\(version)".utf8),
        "splat-mobile.spz": Data("TEST mobile \(venue) v\(version)".utf8),
        "pois.json": try JSONSerialization.data(withJSONObject: ["version": 1, "pois": [["id": "desk", "label": label, "position": [1, 1, 1]],
                                                                                         ["id": "door", "label": "Door", "position": [2, 1, 0]]]], options: [.sortedKeys]),
    ]
    for (k, v) in extra { files[k] = v }
    var entries: [BuildInfo.File] = []
    for (path, data) in files {
        let url = dir.appendingPathComponent(path)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try data.write(to: url)
        entries.append(.init(path: path, bytes: data.count, sha256: sha256Hex(data)))
    }
    entries.sort { $0.path < $1.path }
    let hash = BuildInfo.contentHash(entries)
    let build: [String: Any] = ["version": 1, "venue": venue, "sceneVersion": version, "contentHash": hash,
                                "files": entries.map { ["path": $0.path, "bytes": $0.bytes, "sha256": $0.sha256] },
                                "totalBytes": entries.reduce(0) { $0 + $1.bytes }, "provenance": provenance]
    try JSONSerialization.data(withJSONObject: build, options: [.sortedKeys]).write(to: dir.appendingPathComponent("build.json"))
    return BuildInfo(venue: venue, sceneVersion: version, contentHash: hash, files: entries, totalBytes: nil)
}

/// Minimal ZIP writer. `Item` options let tests produce archives a safe reader must refuse.
struct ZipBuilder {
    struct Item {
        var name: String
        var data: Data
        var deflate = true
        var unixMode: UInt32 = 0o100644
        var crcOverride: UInt32?
        var declaredSizeOverride: UInt32?
        var localNameOverride: String?
        var flags: UInt16 = 0
        var method: UInt16?
    }
    var items: [Item] = []
    var zip64Marker = false

    mutating func add(_ name: String, _ data: Data, deflate: Bool = true) { items.append(Item(name: name, data: data, deflate: deflate)) }
    mutating func add(_ item: Item) { items.append(item) }

    func build() -> Data {
        var out = Data(), cd = Data()
        func le16(_ v: UInt16, _ d: inout Data) { d.append(UInt8(v & 0xFF)); d.append(UInt8(v >> 8)) }
        func le32(_ v: UInt32, _ d: inout Data) { le16(UInt16(v & 0xFFFF), &d); le16(UInt16(v >> 16), &d) }
        for it in items {
            var crc = CRC32()
            crc.update(it.data)
            let payload = it.deflate ? (try! (it.data as NSData).compressed(using: .zlib) as Data) : it.data
            let method = it.method ?? (it.deflate ? 8 : 0)
            let crcValue = it.crcOverride ?? crc.value
            let size = it.declaredSizeOverride ?? UInt32(it.data.count)
            let offset = UInt32(out.count)
            let nameData = Data(it.name.utf8), localName = Data((it.localNameOverride ?? it.name).utf8)
            le32(0x0403_4B50, &out); le16(20, &out); le16(it.flags, &out); le16(method, &out); le16(0, &out); le16(0x21, &out)
            le32(crcValue, &out); le32(UInt32(payload.count), &out); le32(size, &out)
            le16(UInt16(localName.count), &out); le16(0, &out); out.append(localName); out.append(payload)
            le32(0x0201_4B50, &cd); le16(UInt16(3 << 8 | 20), &cd); le16(20, &cd); le16(it.flags, &cd); le16(method, &cd)
            le16(0, &cd); le16(0x21, &cd); le32(crcValue, &cd); le32(UInt32(payload.count), &cd); le32(size, &cd)
            le16(UInt16(nameData.count), &cd); le16(0, &cd); le16(0, &cd); le16(0, &cd); le16(0, &cd)
            le32(it.unixMode << 16, &cd); le32(offset, &cd); cd.append(nameData)
        }
        let cdOffset = UInt32(out.count)
        out.append(cd)
        le32(0x0605_4B50, &out); le16(0, &out); le16(0, &out)
        le16(zip64Marker ? 0xFFFF : UInt16(items.count), &out); le16(zip64Marker ? 0xFFFF : UInt16(items.count), &out)
        le32(UInt32(cd.count), &out); le32(cdOffset, &out); le16(0, &out)
        return out
    }

    /// Zip a folder (package export as AirDrop would carry it), optionally under one top folder.
    static func zipFolder(_ dir: URL, prefix: String = "") throws -> Data {
        var b = ZipBuilder()
        let base = dir.standardizedFileURL.path
        let en = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: [.isRegularFileKey])!
        var files: [(String, Data)] = []
        for case let u as URL in en where (try? u.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true {
            files.append((prefix + String(u.standardizedFileURL.path.dropFirst(base.count + 1)), try Data(contentsOf: u)))
        }
        for (n, d) in files.sorted(by: { $0.0 < $1.0 }) { b.add(n, d) }
        return b.build()
    }
}

/// In-memory static host for URLSession tests: path -> (status, body). Counts requests per path.
final class StubServer: URLProtocol {
    nonisolated(unsafe) static var routes: [String: (Int, Data)] = [:]
    nonisolated(unsafe) static var hits: [String: Int] = [:]
    /// Paths that fail with a transient 503 this many times before succeeding.
    nonisolated(unsafe) static var flaky: [String: Int] = [:]
    nonisolated(unsafe) static var onRequest: ((String) -> Void)?
    /// Paths answered only after this many seconds (so a test can cancel mid-transfer).
    nonisolated(unsafe) static var delayed: [String: Double] = [:]
    private var stopped = false
    static let lock = NSLock()

    static func reset() { lock.lock(); routes = [:]; hits = [:]; flaky = [:]; onRequest = nil; lock.unlock() }
    static func serve(_ path: String, _ data: Data, status: Int = 200) { lock.lock(); routes[path] = (status, data); lock.unlock() }
    static func count(_ path: String) -> Int { lock.lock(); defer { lock.unlock() }; return hits[path] ?? 0 }
    static func setFlaky(_ path: String, _ n: Int) { lock.lock(); flaky[path] = n; lock.unlock() }
    static func setRoute(_ path: String, status: Int, _ data: Data = Data()) { lock.lock(); routes[path] = (status, data); lock.unlock() }
    static func setDelayed(_ path: String, _ seconds: Double?) { lock.lock(); delayed[path] = seconds; lock.unlock() }
    static func setOnRequest(_ f: ((String) -> Void)?) { lock.lock(); onRequest = f; lock.unlock() }

    /// Serve a package folder at /scenes/<venue>/v<N>/...
    static func servePackage(_ dir: URL, venue: String, version: Int, prefix: String = "") throws {
        let base = dir.standardizedFileURL.path
        let en = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: [.isRegularFileKey])!
        for case let u as URL in en where (try? u.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true {
            serve("\(prefix)/scenes/\(venue)/v\(version)/" + String(u.standardizedFileURL.path.dropFirst(base.count + 1)), try Data(contentsOf: u))
        }
    }

    static var configuration: URLSessionConfiguration {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [StubServer.self]
        return c
    }

    override class func canInit(with request: URLRequest) -> Bool { request.url?.host == "stub.test" }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let path = request.url!.path
        Self.lock.lock()
        Self.hits[path, default: 0] += 1
        var route = Self.routes[path]
        if let n = Self.flaky[path], n > 0 { Self.flaky[path] = n - 1; route = (503, Data()) }
        let hook = Self.onRequest
        let delay = Self.delayed[path] ?? 0
        Self.lock.unlock()
        hook?(path)
        let (status, body) = route ?? (404, Data("not found".utf8))
        let respond = { [self] in
            guard !self.stopped else { return }
            let resp = HTTPURLResponse(url: self.request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Length": "\(body.count)"])!
            self.client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
            self.client?.urlProtocol(self, didLoad: body)
            self.client?.urlProtocolDidFinishLoading(self)
        }
        if delay > 0 { DispatchQueue.global().asyncAfter(deadline: .now() + delay, execute: respond) } else { respond() }
    }
    override func stopLoading() { stopped = true }
}

func indexJSON(venue: String, versions: [(Int, String, Int)], active: Int, channel: String = "development") -> Data {
    let v = versions.map { ["version": $0.0, "path": "\(venue)/v\($0.0)/", "contentHash": $0.1, "totalBytes": $0.2, "channel": channel,
                            "labels": channel == "development" ? ["synthetic"] : []] as [String: Any] }
    let idx: [String: Any] = ["default": "demo", "scenes": [["name": "demo", "synthetic": true], ["name": venue, "active": active, "versions": v]]]
    return try! JSONSerialization.data(withJSONObject: idx)
}
