import Foundation

/// scenes/index.json (M5-A static distribution; shared/schemas/scene-index.schema.json). The same contract cases
/// run in pytest, Vitest and here (shared/fixtures/contracts/scene-index.json). Legacy entries (no `versions`) are
/// web-only scenes; versioned entries point at immutable packages `<name>/v<N>/` and an `active` pointer.
public struct SceneIndex: Codable, Equatable, Sendable {
    public struct Version: Codable, Equatable, Sendable {
        public var version: Int
        public var path: String
        public var contentHash: String
        public var totalBytes: Int?
        public var channel: String
        public var labels: [String]
        public var lineage: String?
        public var publishedAt: String?
        public var partialAck: String?
        public var ar: Bool?
    }

    public struct Scene: Codable, Equatable, Sendable {
        public var name: String
        public var title: String?
        public var synthetic: Bool?
        public var active: Int?
        public var versions: [Version]?

        public var isVersioned: Bool { versions != nil }
        public var displayTitle: String { title ?? name }
        public func version(_ n: Int) -> Version? { versions?.first { $0.version == n } }
    }

    public var `default`: String
    public var scenes: [Scene]
    /// "development" in a labelled development build's deployed index.
    public var channel: String?

    public func scene(_ name: String) -> Scene? { scenes.first { $0.name == name } }

    // MARK: identifiers (shared with the viewer and the pipeline)

    public static let labels: Set<String> = ["synthetic", "gate-failed", "gate-overridden", "gate-unknown", "partial", "coverage-unknown",
                                             "drift-gate-failed", "drift-gate-incomplete"]
    static let devOnly: Set<String> = ["synthetic", "gate-failed", "gate-overridden", "gate-unknown", "drift-gate-failed"]
    static let ack: Set<String> = ["partial", "coverage-unknown", "drift-gate-incomplete"]

    /// Scene names: lowercase slug, underscore allowed for legacy names (e.g. legacy_room), at most 64 characters.
    public static func isSceneName(_ s: String) -> Bool { s.count <= 64 && Identifiers.matches(Identifiers.sceneName, s) }
    /// Capture venue slug: versioned scenes and deep links.
    public static func isVenueID(_ s: String) -> Bool { s.count <= 64 && Identifiers.matches(Identifiers.slug, s) }

    // MARK: validation

    public struct Problem: Equatable, Sendable { public let code: String; public let message: String }

    /// Decode raw JSON and validate. Structural failures (anything Codable or the schema rejects) have code "schema".
    public static func decode(_ data: Data) -> (index: SceneIndex?, problems: [Problem]) {
        guard let raw = try? JSONSerialization.jsonObject(with: data) else { return (nil, [Problem(code: "schema", message: "not JSON")]) }
        let structural = schemaProblems(raw)
        if !structural.isEmpty { return (nil, structural) }
        do {
            let idx = try JSONDecoder().decode(SceneIndex.self, from: data)
            return (idx, idx.semanticProblems())
        } catch {
            return (nil, [Problem(code: "schema", message: "\(error)")])
        }
    }

    /// The JSON Schema's rules without a schema library (same coverage as the viewer's scene-index.js).
    static func schemaProblems(_ raw: Any) -> [Problem] {
        var out: [Problem] = []
        func bad(_ path: String, _ msg: String) { out.append(Problem(code: "schema", message: "\(path): \(msg)")) }
        func isInt(_ v: Any?) -> Bool {
            guard let n = v as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return false }
            return n.doubleValue.rounded() == n.doubleValue
        }
        func isBool(_ v: Any?) -> Bool { (v as? NSNumber).map { CFGetTypeID($0) == CFBooleanGetTypeID() } ?? false }
        guard let obj = raw as? [String: Any] else { return [Problem(code: "schema", message: "<root>: expected an object")] }
        if !(obj["default"] is String) { bad("default", "expected a string") }
        guard let scenes = obj["scenes"] as? [Any], !scenes.isEmpty else { bad("scenes", "expected a non-empty list"); return out }
        for (i, item) in scenes.enumerated() {
            let p = "scenes/\(i)"
            guard let s = item as? [String: Any] else { bad(p, "expected an object"); continue }
            if !((s["name"] as? String).map(isSceneName) ?? false) { bad("\(p)/name", "expected a scene slug") }
            if let t = s["title"], !(t is String) { bad("\(p)/title", "expected a string") }
            if let v = s["synthetic"], !isBool(v) { bad("\(p)/synthetic", "expected a boolean") }
            if (s["active"] == nil) != (s["versions"] == nil) { bad(p, "active and versions go together") }
            if let a = s["active"], !(isInt(a) && (a as! NSNumber).intValue >= 1) { bad("\(p)/active", "expected an integer >= 1") }
            if let h = s["history"] {
                if let list = h as? [Any] {
                    for (j, e) in list.enumerated() {
                        let ev = e as? [String: Any]
                        if !(["publish", "rollback", "activate"].contains(ev?["action"] as? String ?? "") && ev?["at"] is String) {
                            bad("\(p)/history/\(j)", "expected {action, at}")
                        }
                    }
                } else { bad("\(p)/history", "expected a list") }
            }
            guard let vs = s["versions"] else { continue }
            guard let list = vs as? [Any], !list.isEmpty else { bad("\(p)/versions", "expected a non-empty list"); continue }
            for (j, item) in list.enumerated() {
                let q = "\(p)/versions/\(j)"
                guard let v = item as? [String: Any] else { bad(q, "expected an object"); continue }
                if !(isInt(v["version"]) && (v["version"] as! NSNumber).intValue >= 1) { bad("\(q)/version", "expected an integer >= 1") }
                if !(v["path"] is String) { bad("\(q)/path", "expected a string") }
                if !((v["contentHash"] as? String).map { Identifiers.matches(Identifiers.sha256, $0) } ?? false) { bad("\(q)/contentHash", "expected 64 hex characters") }
                if let t = v["totalBytes"], !(isInt(t) && (t as! NSNumber).intValue >= 0) { bad("\(q)/totalBytes", "expected an integer >= 0") }
                if !["production", "development"].contains(v["channel"] as? String ?? "") { bad("\(q)/channel", "expected production or development") }
                if let labels = v["labels"] as? [Any], labels.allSatisfy({ ($0 as? String).map(Self.labels.contains) ?? false }),
                   Set(labels.compactMap { $0 as? String }).count == labels.count {
                } else { bad("\(q)/labels", "expected unique known labels") }
                for k in ["lineage", "publishedAt"] where v[k] != nil && !(v[k] is String) { bad("\(q)/\(k)", "expected a string") }
                if let a = v["partialAck"], !((a as? String).map { !$0.isEmpty } ?? false) { bad("\(q)/partialAck", "expected a reason") }
                if let c = v["coverage"], !(c is [String: Any]) { bad("\(q)/coverage", "expected an object") }
                if let a = v["ar"], !isBool(a) { bad("\(q)/ar", "expected a boolean") }
            }
        }
        return out
    }

    func semanticProblems() -> [Problem] {
        var out: [Problem] = []
        let names = scenes.map(\.name)
        for n in Set(names.filter { n in names.filter { $0 == n }.count > 1 }).sorted() {
            out.append(Problem(code: "duplicate-name", message: "scene \(n) is listed more than once"))
        }
        if !names.contains(self.default) { out.append(Problem(code: "default", message: "default \(self.default) is not listed")) }
        for s in scenes {
            guard let versions = s.versions else { continue }
            if !Self.isVenueID(s.name) { out.append(Problem(code: "venue-id", message: "\(s.name): versioned names are venue slugs")) }
            let nums = versions.map(\.version)
            if zip(nums, nums.dropFirst()).contains(where: { $1 <= $0 }) { out.append(Problem(code: "version-order", message: "\(s.name): versions must increase")) }
            if !nums.contains(s.active ?? -1) { out.append(Problem(code: "active", message: "\(s.name): active is not listed")) }
            for v in versions {
                if v.path != "\(s.name)/v\(v.version)/" { out.append(Problem(code: "path", message: "\(s.name) v\(v.version): path must be \(s.name)/v\(v.version)/")) }
                if v.channel == "production" {
                    if !Set(v.labels).isDisjoint(with: Self.devOnly) { out.append(Problem(code: "production-label", message: "\(s.name) v\(v.version): development-only label in production")) }
                    if !Set(v.labels).isDisjoint(with: Self.ack) && (v.partialAck ?? "").isEmpty { out.append(Problem(code: "partial-ack", message: "\(s.name) v\(v.version): partial without partialAck")) }
                }
            }
        }
        return out
    }

    // MARK: production view and resolution

    /// What a production build deploys (development versions removed; venues whose active version is development
    /// removed). nil when the default would disappear.
    public func productionView() -> (view: SceneIndex?, dropped: [String]) {
        var dropped: [String] = []
        var out = self
        out.scenes = scenes.compactMap { s in
            guard let versions = s.versions else { return s }
            guard versions.first(where: { $0.version == s.active })?.channel == "production" else { dropped.append(s.name); return nil }
            dropped += versions.filter { $0.channel != "production" }.map { "\(s.name)/v\($0.version)" }
            var c = s
            c.versions = versions.filter { $0.channel == "production" }
            return c
        }
        return (out.scenes.contains { $0.name == out.default } ? out : nil, dropped)
    }

    public struct Resolved: Equatable, Sendable {
        public let name: String
        public let path: String
        public let versioned: Bool
        public let version: Int?
        public let active: Bool?
        public let contentHash: String?
        public let channel: String?
    }

    public enum ResolveError: Error, Equatable, Sendable {
        case invalidScene, unknownScene, notVersioned, invalidVersion, unknownVersion
        public var code: String {
            switch self {
            case .invalidScene: return "invalid-scene"
            case .unknownScene: return "unknown-scene"
            case .notVersioned: return "not-versioned"
            case .invalidVersion: return "invalid-version"
            case .unknownVersion: return "unknown-version"
            }
        }
    }

    /// `scene` and `version` are text exactly as received (URL query, deep link).
    public func resolve(scene: String? = nil, version: String? = nil) throws -> Resolved {
        let name = scene ?? self.default
        guard Self.isSceneName(name) else { throw ResolveError.invalidScene }
        guard let entry = self.scene(name) else { throw ResolveError.unknownScene }
        guard let versions = entry.versions else {
            if version != nil { throw ResolveError.notVersioned }
            return Resolved(name: name, path: "\(name)/", versioned: false, version: nil, active: nil, contentHash: nil, channel: nil)
        }
        if let version, !Identifiers.isVersionText(version) { throw ResolveError.invalidVersion }
        let n = version.flatMap(Int.init) ?? (entry.active ?? 0)
        guard let v = versions.first(where: { $0.version == n }) else { throw ResolveError.unknownVersion }
        return Resolved(name: name, path: v.path, versioned: true, version: n, active: n == entry.active,
                        contentHash: v.contentHash, channel: v.channel)
    }
}

/// Identifier patterns shared by the index, packages and deep links.
public enum Identifiers {
    static let slug = try! NSRegularExpression(pattern: "^[a-z0-9]+(-[a-z0-9]+)*$")
    static let sceneName = try! NSRegularExpression(pattern: "^[a-z0-9]+([-_][a-z0-9]+)*$")
    static let sha256 = try! NSRegularExpression(pattern: "^[0-9a-f]{64}$")
    static let versionText = try! NSRegularExpression(pattern: "^[1-9][0-9]{0,5}$")

    static func matches(_ re: NSRegularExpression, _ s: String) -> Bool {
        re.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) != nil
    }
    public static func isPOIID(_ s: String) -> Bool { s.count <= 64 && matches(slug, s) }
    public static func isSHA256(_ s: String) -> Bool { matches(sha256, s) }
    public static func isVersionText(_ s: String) -> Bool { matches(versionText, s) }
}
