import Foundation
import NammaCore
import NammaDiagnostics

/// Capture segmentation (Architecture §5.1, M3-A.7). A new segment starts when tracking returns from limited (or
/// not available) to normal, or when the camera position jumps more than 0.10 m between consecutive frames.
/// Detection is the shared `DiscontinuityDetector` (NammaDiagnostics) with its approved 0.10 m threshold, so
/// production and the M2 diagnostics apply exactly the same rule.
///
/// Raw poses and timestamps are never modified, and the ARKit world origin is never reset: all segments of a zone
/// stay in the same ARKit world frame; the segment index only tells the pipeline where continuity is not assured.
public struct CaptureSegmenter {
    public struct Change: Equatable {
        public let segment: Int
        public let t: Double
        public let reason: String     // "trackingRecovered" or "poseJump"
        public let detail: String
    }

    public private(set) var segment = 0
    private var detector = DiscontinuityDetector()
    private var seen = 0
    private var everNormal = false

    public init() {}

    /// Feed every frame (also while paused, so discontinuities during a pause are not missed). The very first
    /// transition to normal tracking (ARKit initialising at session start) is not a "return" to normal and does not
    /// split: segment 0 is the first tracked segment.
    public mutating func update(_ m: FrameMeta) -> Change? {
        detector.add(t: m.t, tracking: m.tracking, position: m.position)
        defer { if m.tracking == .normal { everNormal = true } }
        guard detector.events.count > seen else { return nil }
        guard everNormal else { seen = detector.events.count; return nil }
        let new = detector.events[seen...]
        seen = detector.events.count
        segment += 1
        // One new segment per frame even if both conditions fire together.
        let parts = new.map { e -> (String, String) in
            switch e {
            case let .trackingRecovered(t): return ("trackingRecovered", String(format: "tracking limited→normal at t=%.6f", t))
            case let .poseJump(t, d): return ("poseJump", String(format: "pose jump %.3f m at t=%.6f (threshold %.2f m)", d, t, DiscontinuityDetector.poseJumpThreshold))
            }
        }
        return Change(segment: segment, t: m.t, reason: parts.map(\.0).joined(separator: "+"), detail: parts.map(\.1).joined(separator: "; "))
    }
}
