import Foundation
import simd

/// Capture zone bundle manifest.json (shared/schemas/bundle-manifest.schema.json). Approved: docs/decisions/M0-CONTRACTS.md (D-CAP).
public struct BundleManifest: ContractModel, Encodable, Equatable {
    public struct Device: Codable, Equatable {
        public let model: String?, os: String?, app: String?
        public init(model: String?, os: String?, app: String?) { self.model = model; self.os = os; self.app = app }
    }
    public struct ImageInfo: Codable, Equatable {
        public let width: Int, height: Int, orientation: String
        public init(width: Int, height: Int, orientation: String = "landscape-native") { self.width = width; self.height = height; self.orientation = orientation }
    }
    public struct DepthInfo: Codable, Equatable {
        public let width: Int, height: Int, format: String, confidenceFormat: String
        public init(width: Int, height: Int, format: String = BundleManifest.depthFormat, confidenceFormat: String = BundleManifest.confidenceFormat) {
            self.width = width; self.height = height; self.format = format; self.confidenceFormat = confidenceFormat
        }
    }
    public struct Counts: Codable, Equatable {
        public let keyframes: Int, markerObservations: Int, pois: Int, segments: Int?
        public init(keyframes: Int, markerObservations: Int, pois: Int, segments: Int?) {
            self.keyframes = keyframes; self.markerObservations = markerObservations; self.pois = pois; self.segments = segments
        }
    }
    public struct File: Codable, Equatable {
        public let path: String, bytes: Int, sha256: String
        public init(path: String, bytes: Int, sha256: String) { self.path = path; self.bytes = bytes; self.sha256 = sha256 }
    }
    public struct Omitted: Codable, Equatable {
        public let path: String, reason: String
        public init(path: String, reason: String) { self.path = path; self.reason = reason }
    }

    public static let formatName = "namma-capture-bundle"
    public static let depthFormat = "f32le-metres"      // raw little-endian Float32 z-depth, row-major
    public static let confidenceFormat = "u8-arkit"     // raw UInt8 ARConfidenceLevel, row-major

    public let format: String
    public let version: Int
    public let synthetic: Bool
    public let venue: String?
    public let zone: String
    public let createdAt: String
    public let device: Device?
    public let image: ImageInfo
    public let depth: DepthInfo
    public let counts: Counts
    public let files: [File]
    public let omitted: [Omitted]?

    public init(synthetic: Bool, venue: String?, zone: String, createdAt: String, device: Device?, image: ImageInfo, depth: DepthInfo,
                counts: Counts, files: [File], omitted: [Omitted]?) {
        format = Self.formatName; version = 1
        self.synthetic = synthetic; self.venue = venue; self.zone = zone; self.createdAt = createdAt; self.device = device
        self.image = image; self.depth = depth; self.counts = counts; self.files = files; self.omitted = omitted
    }

    public func problems() -> [ContractProblem] {
        var out: [ContractProblem] = []
        if format != Self.formatName { out.append(ContractProblem("format", "expected \(Self.formatName)")) }
        if version != 1 { out.append(ContractProblem("version", "expected 1")) }
        if !Check.matches(Check.zone, zone) { out.append(ContractProblem("zone", "expected zone-<n>")) }
        if ISO8601DateFormatter().date(from: createdAt) == nil { out.append(ContractProblem("createdAt", "expected ISO 8601 date-time")) }
        if image.orientation != "landscape-native" { out.append(ContractProblem("image.orientation", "expected landscape-native")) }
        if depth.format != Self.depthFormat { out.append(ContractProblem("depth.format", "expected \(Self.depthFormat)")) }
        if depth.confidenceFormat != Self.confidenceFormat { out.append(ContractProblem("depth.confidenceFormat", "expected \(Self.confidenceFormat)")) }
        let paths = files.map(\.path)
        if Set(paths).count != paths.count { out.append(ContractProblem("files", "duplicate file path")) }
        for (i, f) in files.enumerated() {
            if f.path.hasPrefix("/") || f.path.split(separator: "/").contains("..") || f.path == "manifest.json" {
                out.append(ContractProblem("files[\(i)].path", "must be a relative path inside the bundle, not manifest.json"))
            }
            if f.bytes < 0 { out.append(ContractProblem("files[\(i)].bytes", "must be >= 0")) }
            if !Check.matches(Check.sha256, f.sha256) { out.append(ContractProblem("files[\(i)].sha256", "expected 64 lowercase hex characters")) }
        }
        return out
    }
}

public enum TrackingState: String, Codable { case normal, limited, notAvailable }

/// One line of frames.jsonl. `transform` = ARKit camera.transform (camera -> ARKit world; camera +X right, +Y up,
/// looks down -Z), column-major. `intrinsics` = [fx, fy, cx, cy] for this frame, pixel-corner origin.
public struct FrameRecord: ContractModel, Encodable, Equatable {
    public let id: String
    public let t: Double
    public let image: String
    public let depth: String?
    public let confidence: String?
    public let width: Int
    public let height: Int
    public let intrinsics: [Double]
    public let transform: [Double]
    public let tracking: TrackingState
    public let trackingReason: String?
    public let segment: Int

    public static let trackingReasons: Set<String> = ["initializing", "excessiveMotion", "insufficientFeatures", "relocalizing"]

    public init(id: String, t: Double, image: String, depth: String?, confidence: String?, width: Int, height: Int,
                intrinsics: [Double], transform: [Double], tracking: TrackingState, trackingReason: String?, segment: Int) {
        self.id = id; self.t = t; self.image = image; self.depth = depth; self.confidence = confidence; self.width = width
        self.height = height; self.intrinsics = intrinsics; self.transform = transform; self.tracking = tracking
        self.trackingReason = trackingReason; self.segment = segment
    }

    /// Float noise allowed in the bottom row (device ARKit output); anything larger is not a rigid pose.
    public static let affineTolerance = 1e-4

    public func problems() -> [ContractProblem] {
        var out: [ContractProblem] = []
        if !Check.matches(Check.keyframeId, id) { out.append(ContractProblem("id", "expected kf_NNNN")) }
        if intrinsics.count != 4 || intrinsics.contains(where: { !($0 > 0) }) {
            out.append(ContractProblem("intrinsics", "expected 4 positive numbers"))
        }
        if transform.count != 16 {
            out.append(ContractProblem("transform", "expected 16 numbers"))
        } else if abs(transform[3]) > Self.affineTolerance || abs(transform[7]) > Self.affineTolerance
                    || abs(transform[11]) > Self.affineTolerance || abs(transform[15] - 1) > Self.affineTolerance {
            out.append(ContractProblem("transform", "not an affine column-major matrix"))
        }
        if let r = trackingReason, !Self.trackingReasons.contains(r) { out.append(ContractProblem("trackingReason", "unknown reason")) }
        if segment < 0 { out.append(ContractProblem("segment", "must be >= 0")) }
        return out
    }

    /// camera -> world as a simd matrix (columns taken in order from the column-major array).
    public var worldFromCamera: simd_double4x4 { Matrix.fromColumnMajor(transform) }
}

/// One line of markers.jsonl: a printed marker seen by ARKit (ARImageAnchor). The print lies in the marker's x-z
/// plane, +y is its normal, +x image right, +z image down. PROVISIONAL: verify against real ARKit output in M2 (D-CAP-P).
public struct MarkerObservation: ContractModel, Encodable, Equatable {
    public let markerId: String
    public let frameId: String
    public let t: Double
    public let size: [Double]
    public let worldFromMarker: [Double]

    public init(markerId: String, frameId: String, t: Double, size: [Double], worldFromMarker: [Double]) {
        self.markerId = markerId; self.frameId = frameId; self.t = t; self.size = size; self.worldFromMarker = worldFromMarker
    }

    public func problems() -> [ContractProblem] {
        var out: [ContractProblem] = []
        if markerId.isEmpty { out.append(ContractProblem("markerId", "must not be empty")) }
        if size.count != 2 || size.contains(where: { !($0 > 0) }) { out.append(ContractProblem("size", "expected [width, height] > 0")) }
        Check.count(worldFromMarker, 16, "worldFromMarker", into: &out)
        return out
    }

    /// Corner world positions in the order TL, TR, BR, BL.
    public var cornersWorld: [SIMD3<Double>] {
        let m = Matrix.fromColumnMajor(worldFromMarker)
        let w = size[0] / 2, h = size[1] / 2
        return [(-w, -h), (w, -h), (w, h), (-w, h)].map { x, z in
            let p = m * SIMD4(x, 0, z, 1)
            return SIMD3(p.x, p.y, p.z)
        }
    }
}

/// One line of pois.jsonl: a POI dropped during capture, anchored to a keyframe (Architecture 5.6).
public struct CapturePOI: ContractModel, Encodable, Equatable {
    public let id: String
    public let label: String
    public let keyframeId: String
    public let offsetCam: [Double]  // ARKit camera coordinates of that keyframe, metres
    public let t: Double?
    public let category: String?

    public init(id: String, label: String, keyframeId: String, offsetCam: [Double], t: Double?, category: String?) {
        self.id = id; self.label = label; self.keyframeId = keyframeId; self.offsetCam = offsetCam; self.t = t; self.category = category
    }

    public func problems() -> [ContractProblem] {
        var out: [ContractProblem] = []
        if !Check.isSlug(id) { out.append(ContractProblem("id", "expected a lowercase slug")) }
        if label.isEmpty { out.append(ContractProblem("label", "must not be empty")) }
        Check.count(offsetCam, 3, "offsetCam", into: &out)
        return out
    }

    /// World position through the keyframe's camera -> world transform; follows any later pose correction.
    public func world(in frame: FrameRecord) -> SIMD3<Double> {
        let p = frame.worldFromCamera * SIMD4(offsetCam[0], offsetCam[1], offsetCam[2], 1)
        return SIMD3(p.x, p.y, p.z)
    }
}

public enum Matrix {
    /// 16 column-major numbers -> simd_double4x4.
    public static func fromColumnMajor(_ v: [Double]) -> simd_double4x4 {
        precondition(v.count == 16, "expected 16 numbers")
        return simd_double4x4(columns: (SIMD4(v[0], v[1], v[2], v[3]), SIMD4(v[4], v[5], v[6], v[7]),
                                        SIMD4(v[8], v[9], v[10], v[11]), SIMD4(v[12], v[13], v[14], v[15])))
    }
}

/// Identifier rules of the shared contracts, for code outside NammaCore (same expressions the validators use).
public enum Identifiers {
    public static func isSlug(_ s: String) -> Bool { Check.isSlug(s) }
    public static func isZone(_ s: String) -> Bool { Check.matches(Check.zone, s) }
    public static func isKeyframeId(_ s: String) -> Bool { Check.matches(Check.keyframeId, s) }
    /// kf_NNNN (at least four digits, as in the shared fixtures).
    public static func keyframeId(_ n: Int) -> String { "kf_" + String(format: "%04d", n) }
}

/// JSON Lines reader for frames.jsonl / markers.jsonl / pois.jsonl.
public enum JSONLines {
    public static func decode<T: ContractModel>(_ type: T.Type, from data: Data, contract: String) throws -> [T] {
        let text = String(decoding: data, as: UTF8.self)
        return try text.split(separator: "\n", omittingEmptySubsequences: true).map {
            try Contracts.decode(T.self, from: Data($0.utf8), contract: contract)
        }
    }
}
