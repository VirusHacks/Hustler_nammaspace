import Foundation
import NammaCore

/// Web -> AR handoff deep links (Architecture 5.8): `nammacapture://navigate?scene=<venue>&poi=<id>`, with the
/// optional pinning extension `&v=<N>&hash=<build.json contentHash>` that the viewer always adds, so the app resolves
/// exactly the scene version the page showed. Cases shared with the viewer: shared/fixtures/contracts/deep-links.json.
/// M5-A resolves the scene package and the destination only; relocalisation, A* and AR guidance are M8.
public struct DeepLink: Equatable, Codable, Sendable {
    public static let scheme = "nammacapture"

    public let scene: String
    public let poi: String
    public let version: Int?
    public let contentHash: String?

    public init(scene: String, poi: String, version: Int? = nil, contentHash: String? = nil) {
        self.scene = scene
        self.poi = poi
        self.version = version
        self.contentHash = contentHash
    }

    public enum ParseError: Error, Equatable, Sendable {
        case malformed, wrongScheme, unknownAction, duplicateParameter(String), missingScene, invalidScene
        case missingPOI, invalidPOI, invalidVersion, invalidHash, hashWithoutVersion

        public var code: String {
            switch self {
            case .malformed: return "malformed"
            case .wrongScheme: return "wrong-scheme"
            case .unknownAction: return "unknown-action"
            case .duplicateParameter: return "duplicate-parameter"
            case .missingScene: return "missing-scene"
            case .invalidScene: return "invalid-scene"
            case .missingPOI: return "missing-poi"
            case .invalidPOI: return "invalid-poi"
            case .invalidVersion: return "invalid-version"
            case .invalidHash: return "invalid-hash"
            case .hashWithoutVersion: return "hash-without-version"
            }
        }

        public var message: String {
            switch self {
            case .malformed: return "The link is not a valid address."
            case .wrongScheme: return "This is not a Namma Capture link."
            case .unknownAction: return "Namma Capture only understands navigate links."
            case let .duplicateParameter(k): return "The link names \(k) twice."
            case .missingScene: return "The link does not say which scene."
            case .invalidScene: return "The scene name in the link is not valid."
            case .missingPOI: return "The link does not say which destination."
            case .invalidPOI: return "The destination id in the link is not valid."
            case .invalidVersion: return "The scene version in the link is not valid."
            case .invalidHash: return "The scene checksum in the link is not valid."
            case .hashWithoutVersion: return "The link has a checksum but no version."
            }
        }
    }

    /// Parse and validate. Unknown parameters and fragments are ignored; the identifiers must pass the same rules
    /// as the viewer's builder (venue slug, POI slug, version 1…999999, 64-hex hash that needs a version).
    public static func parse(_ url: URL) throws -> DeepLink {
        guard let c = URLComponents(url: url, resolvingAgainstBaseURL: false) else { throw ParseError.malformed }
        guard c.scheme?.lowercased() == scheme else { throw ParseError.wrongScheme }
        guard c.host == "navigate", c.user == nil, c.password == nil, c.port == nil, c.path == "" || c.path == "/" else {
            throw ParseError.unknownAction
        }
        let items = c.queryItems ?? []
        for k in ["scene", "poi", "v", "hash"] where items.filter({ $0.name == k }).count > 1 { throw ParseError.duplicateParameter(k) }
        func value(_ k: String) -> String? { items.first { $0.name == k }?.value }
        guard let scene = value("scene"), !scene.isEmpty else { throw ParseError.missingScene }
        guard SceneIndex.isVenueID(scene) else { throw ParseError.invalidScene }
        guard let poi = value("poi"), !poi.isEmpty else { throw ParseError.missingPOI }
        guard Identifiers.isPOIID(poi) else { throw ParseError.invalidPOI }
        let v = value("v")
        if let v, !Identifiers.isVersionText(v) { throw ParseError.invalidVersion }
        let hash = value("hash")
        if let hash, !Identifiers.isSHA256(hash) { throw ParseError.invalidHash }
        if hash != nil && v == nil { throw ParseError.hashWithoutVersion }
        return DeepLink(scene: scene, poi: poi, version: v.flatMap(Int.init), contentHash: hash)
    }

    public static func parse(_ text: String) throws -> DeepLink {
        guard let url = URL(string: text) else { throw ParseError.malformed }
        return try parse(url)
    }

    /// The canonical link (as the viewer builds it).
    public var url: URL {
        var s = "\(Self.scheme)://navigate?scene=\(scene)&poi=\(poi)"
        if let version { s += "&v=\(version)" }
        if let contentHash { s += "&hash=\(contentHash)" }
        return URL(string: s)!
    }
}

/// What the app can do with a destination right now. Every non-ready outcome is explicit: the app never resolves a
/// destination against a different version than the link names, and never claims to guide (AR navigation is M8).
public enum DestinationResolution: Equatable {
    public enum Confirmation: Equatable, Sendable {
        /// The link named this version (and hash) and the installed package matches it.
        case exact
        /// The link named no version; the scene list (fetched now) says this one is active.
        case activeVersion
        /// The operator explicitly chose this installed version for a link that named none.
        case chosenByOperator
    }

    case ready(venue: String, version: Int, contentHash: String, poi: POI, confirmation: Confirmation)
    /// The package is not installed. `downloadable` = the scene list names it and a viewer URL is set.
    case needsPackage(venue: String, version: Int?, contentHash: String?, totalBytes: Int?, downloadable: Bool, reason: String)
    /// A link without a version, with no fresh scene list to say which is current: the operator must choose.
    case needsVersionChoice(venue: String, installed: [Int])
    case versionUnavailable(venue: String, version: Int, published: [Int])
    case unknownScene(venue: String)
    /// The installed (or listed) package has the same version number but different content than the link.
    case contentMismatch(venue: String, version: Int, expected: String, found: String)
    case unknownPOI(venue: String, version: Int, poi: String, available: [String])
    case notVersioned(venue: String)
    case malformed(String)
}

/// The facts a resolution needs, gathered by the library.
public struct ResolutionContext {
    /// Installed and verified packages: venue -> version -> content hash.
    public var installed: [String: [Int: String]]
    /// The scene list fetched just now (nil when offline or not configured).
    public var freshIndex: SceneIndex?
    /// The last scene list seen (possibly old): used only to offer a download, never to decide "active".
    public var cachedIndex: SceneIndex?
    public var canDownload: Bool
    /// POIs of an installed package (merged with pois.manual.json), or nil if unreadable.
    public var pois: @Sendable (String, Int) -> [POI]?

    public init(installed: [String: [Int: String]], freshIndex: SceneIndex?, cachedIndex: SceneIndex?, canDownload: Bool,
                pois: @escaping @Sendable (String, Int) -> [POI]?) {
        self.installed = installed
        self.freshIndex = freshIndex
        self.cachedIndex = cachedIndex
        self.canDownload = canDownload
        self.pois = pois
    }
}

public enum DestinationResolver {
    /// - Parameter chosenVersion: the operator's explicit choice after `.needsVersionChoice`.
    public static func resolve(_ link: DeepLink, in ctx: ResolutionContext, chosenVersion: Int? = nil) -> DestinationResolution {
        let venue = link.scene
        let installed = ctx.installed[venue] ?? [:]
        let listing = ctx.freshIndex ?? ctx.cachedIndex
        let entry = listing?.scene(venue)
        if let entry, !entry.isVersioned { return .notVersioned(venue: venue) }

        var version = link.version
        var confirmation = DestinationResolution.Confirmation.exact
        if version == nil {
            if let chosenVersion, installed[chosenVersion] != nil {
                version = chosenVersion
                confirmation = .chosenByOperator
            } else if let fresh = ctx.freshIndex {
                guard let e = fresh.scene(venue), let active = e.active else {
                    return installed.isEmpty ? .unknownScene(venue: venue) : .needsVersionChoice(venue: venue, installed: installed.keys.sorted())
                }
                version = active
                confirmation = .activeVersion
            } else if !installed.isEmpty {
                return .needsVersionChoice(venue: venue, installed: installed.keys.sorted())
            } else {
                return .needsPackage(venue: venue, version: nil, contentHash: nil, totalBytes: nil, downloadable: false,
                                     reason: "Offline and the link names no version: connect to load the scene list, or import the scene package (.zip).")
            }
        }
        let n = version!
        let listed = entry?.version(n)
        let expectedHash = link.contentHash ?? (confirmation == .activeVersion ? listed?.contentHash : nil)

        if let have = installed[n] {
            if let expectedHash, expectedHash != have {
                return .contentMismatch(venue: venue, version: n, expected: expectedHash, found: have)
            }
            guard let pois = ctx.pois(venue, n) else {
                return .needsPackage(venue: venue, version: n, contentHash: have, totalBytes: listed?.totalBytes, downloadable: false,
                                     reason: "The installed v\(n) could not be read. Delete it and install it again.")
            }
            guard let poi = pois.first(where: { $0.id == link.poi }) else {
                return .unknownPOI(venue: venue, version: n, poi: link.poi, available: pois.map(\.id))
            }
            return .ready(venue: venue, version: n, contentHash: have, poi: poi, confirmation: confirmation)
        }
        // Not installed.
        if let listed {
            if let h = link.contentHash, h != listed.contentHash {
                return .contentMismatch(venue: venue, version: n, expected: h, found: listed.contentHash)
            }
            let online = ctx.freshIndex != nil
            return .needsPackage(venue: venue, version: n, contentHash: listed.contentHash, totalBytes: listed.totalBytes,
                                 downloadable: ctx.canDownload,
                                 reason: online ? "\(venue) v\(n) is not on this iPhone yet." :
                                    "\(venue) v\(n) is not on this iPhone, and the scene list is from an earlier visit. Download when online, or import the .zip.")
        }
        if let fresh = ctx.freshIndex {
            guard let e = fresh.scene(venue) else { return .unknownScene(venue: venue) }
            return .versionUnavailable(venue: venue, version: n, published: (e.versions ?? []).map(\.version))
        }
        return .needsPackage(venue: venue, version: n, contentHash: link.contentHash, totalBytes: nil, downloadable: false,
                             reason: "\(venue) v\(n) is not on this iPhone and the scene list cannot be loaded. Connect to the viewer's network, or import the scene package (.zip).")
    }
}
