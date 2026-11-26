import Foundation
import NammaCore
import NammaDiagnostics

/// Drop POI (Architecture §5.6 / §6.1 DropPOI, M3-A.8): the operator aims the centre reticle at a sign or object;
/// the LiDAR depth at the image centre gives a point in THAT frame's ARKit camera coordinates (`offsetCam`), the
/// frame is persisted as a keyframe at once (so the POI has its own source keyframe and follows any later pose
/// correction), and the operator then labels it. Contract: `{ id (stable slug), label, keyframeId, offsetCam }`.
public enum DropPOI {
    /// Centre-ray depth acceptance (all provisional pending M2-B, except the confidence scale which is ARKit's).
    public struct Policy: Equatable {
        public var patch = 4                    // (P) depth pixels per side of the centre patch (4 × 4 around the centre)
        public var minHighConfidenceFraction = 0.75 // (P) share of the patch with ARConfidenceLevel.high (2)
        public var minDepth = 0.2               // (P) metres
        public var maxDepth = 5.0               // (P) metres (beyond this LiDAR depth is not trusted for a POI)
        public init() {}
    }

    public enum Failure: Error, Equatable {
        case notCapturing
        case trackingNotNormal(String)
        case noDepth
        case noConfidence
        case lowConfidence(fraction: Double)
        case outOfRange(metres: Double)
        case keyframeUnavailable
        case emptyLabel

        public var message: String {
            switch self {
            case .notCapturing: return "Drop POI works only while capturing."
            case let .trackingNotNormal(r): return "Tracking is \(r). Hold still until tracking is normal, then try again."
            case .noDepth: return "No LiDAR depth for this frame. Point at a surface closer than 5 m and try again."
            case .noConfidence: return "This frame has no depth confidence, so the hit cannot be trusted."
            case let .lowConfidence(f): return String(format: "Depth at the centre is unreliable (%.0f%% high confidence). Move closer or aim at a matte surface.", f * 100)
            case let .outOfRange(m): return String(format: "The surface is %.1f m away; POIs need a surface between 0.2 and 5 m.", m)
            case .keyframeUnavailable: return "The capture is busy writing keyframes. Try again in a moment."
            case .emptyLabel: return "Enter a name for the POI."
            }
        }
    }

    /// A resolved centre-ray hit.
    public struct Hit: Equatable {
        public let offsetCam: [Double]     // ARKit camera coordinates of the hit (metres)
        public let depth: Double           // z-depth (metres), median of the high-confidence centre patch
        public let highConfidenceFraction: Double
        public init(offsetCam: [Double], depth: Double, highConfidenceFraction: Double) {
            self.offsetCam = offsetCam; self.depth = depth; self.highConfidenceFraction = highConfidenceFraction
        }
    }

    /// Depth hit on the ray through the image centre. The depth patch is the `patch` × `patch` block of depth pixels
    /// around the depth map's centre (which is the image centre under the depth-K scaling of CameraModel); the
    /// 3D point is unprojected through the frame's own image intrinsics (CameraModel.unproject, CAP-P3).
    public static func centreHit(depth d: OwnedDepth, meta: FrameMeta, policy: Policy = Policy()) -> Result<Hit, Failure> {
        guard d.confidence != nil else { return .failure(.noConfidence) }
        let half = max(1, policy.patch / 2)
        let ci = d.width / 2, cj = d.height / 2
        var good: [Double] = []
        var total = 0
        for j in (cj - half)..<(cj + half) {
            for i in (ci - half)..<(ci + half) {
                total += 1
                let z = Double(d.depthAt(i, j))
                if d.confidenceAt(i, j) == 2, z.isFinite, z > 0 { good.append(z) }
            }
        }
        let fraction = total > 0 ? Double(good.count) / Double(total) : 0
        guard fraction >= policy.minHighConfidenceFraction else { return .failure(.lowConfidence(fraction: fraction)) }
        let z = Stats.median(good)
        guard z >= policy.minDepth, z <= policy.maxDepth else { return .failure(.outOfRange(metres: z)) }
        let p = CameraModel.unproject(u: Double(meta.imageWidth) / 2, v: Double(meta.imageHeight) / 2, z: z, intrinsics: meta.intrinsics)
        return .success(Hit(offsetCam: [p.x, p.y, p.z], depth: z, highConfidenceFraction: fraction))
    }

    /// Stable slug for a label: lowercase ASCII letters and digits joined by single dashes, ≤ 64 characters,
    /// made unique against `taken` by appending -2, -3, … (ids never change after they are written).
    public static func slug(for label: String, taken: Set<String>) -> String {
        let folded = label.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: Locale(identifier: "en_US_POSIX")).lowercased()
        var parts: [String] = []
        var cur = ""
        for ch in folded.unicodeScalars {
            if ("a"..."z").contains(ch) || ("0"..."9").contains(ch) { cur.unicodeScalars.append(ch) }
            else if !cur.isEmpty { parts.append(cur); cur = "" }
        }
        if !cur.isEmpty { parts.append(cur) }
        var base = parts.joined(separator: "-")
        if base.isEmpty { base = "poi" }
        if base.count > 56 { base = String(base.prefix(56)).trimmingCharacters(in: CharacterSet(charactersIn: "-")) }
        var id = base, n = 2
        while taken.contains(id) { id = "\(base)-\(n)"; n += 1 }
        return id
    }
}

/// A POI waiting for its label. The source keyframe is already persisted (or queued), so the frame association
/// cannot be lost while the operator types.
public struct PendingPOI: Equatable, Identifiable {
    public let id: UUID
    public let keyframeId: String
    public let t: Double
    public let hit: DropPOI.Hit
    public init(id: UUID = UUID(), keyframeId: String, t: Double, hit: DropPOI.Hit) { self.id = id; self.keyframeId = keyframeId; self.t = t; self.hit = hit }
}

extension Stats {
    static func median(_ v: [Double]) -> Double { percentile(v, 50) ?? .nan }
}
