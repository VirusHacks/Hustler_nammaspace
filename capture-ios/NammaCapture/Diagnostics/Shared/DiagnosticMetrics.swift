import NammaCore
import Foundation
import simd

// M2 diagnostic utilities (platform-independent, unit-tested on the host). These measure; they are NOT the
// production capture pipeline (FrameSink, keyframe selection and segmentation are M3).

/// Order statistics used throughout the diagnostics.
public enum Stats {
    /// Linear-interpolated percentile (p in 0...100) of unsorted values; nil when empty.
    public static func percentile(_ values: [Double], _ p: Double) -> Double? {
        guard !values.isEmpty else { return nil }
        let s = values.sorted()
        let rank = max(0, min(1, p / 100)) * Double(s.count - 1)
        let lo = Int(rank.rounded(.down)), hi = Int(rank.rounded(.up))
        return s[lo] + (s[hi] - s[lo]) * (rank - Double(lo))
    }

    public static func mean(_ values: [Double]) -> Double? { values.isEmpty ? nil : values.reduce(0, +) / Double(values.count) }

    public struct Summary: Codable, Equatable {
        public let count: Int
        public let mean: Double?, median: Double?, p5: Double?, p95: Double?, min: Double?, max: Double?
    }

    public static func summary(_ v: [Double]) -> Summary {
        Summary(count: v.count, mean: mean(v), median: percentile(v, 50), p5: percentile(v, 5), p95: percentile(v, 95),
                min: v.min(), max: v.max())
    }

    /// Histogram with fixed bin edges [e0, e1), [e1, e2), …, last bin open-ended.
    public static func histogram(_ v: [Double], edges: [Double]) -> [Int] {
        var bins = [Int](repeating: 0, count: edges.count)
        for x in v {
            let i = (edges.lastIndex(where: { x >= $0 }) ?? 0)
            bins[i] += 1
        }
        return bins
    }
}

/// ARKit frame timing (ARFrame.timestamp, seconds; never wall clock).
public struct FrameTimingAnalyzer {
    public private(set) var timestamps: [Double] = []
    public private(set) var nonMonotonic = 0
    public init() {}

    /// Record a frame timestamp. Returns false (and counts it) when it does not strictly increase.
    @discardableResult
    public mutating func add(_ t: Double) -> Bool {
        if let last = timestamps.last, t <= last { nonMonotonic += 1; return false }
        timestamps.append(t)
        return true
    }

    public var intervals: [Double] { zip(timestamps, timestamps.dropFirst()).map { $1 - $0 } }

    /// Gaps: intervals longer than `factor` × the median interval (default 1.5 → a missing frame at 60 fps).
    public func gaps(factor: Double = 1.5) -> [(at: Double, interval: Double)] {
        let iv = intervals
        guard let med = Stats.percentile(iv, 50), med > 0 else { return [] }
        return zip(timestamps.dropFirst(), iv).filter { $0.1 > factor * med }.map { (at: $0.0, interval: $0.1) }
    }

    /// Frames that would have arrived at the median rate but did not (sum over gaps of round(interval/median) − 1).
    public func estimatedMissedFrames(factor: Double = 1.5) -> Int {
        guard let med = Stats.percentile(intervals, 50), med > 0 else { return 0 }
        return gaps(factor: factor).reduce(0) { $0 + max(0, Int(($1.interval / med).rounded()) - 1) }
    }

    public var duration: Double { (timestamps.last ?? 0) - (timestamps.first ?? 0) }

    /// Instantaneous frame rates (1 / interval).
    public var rates: [Double] { intervals.filter { $0 > 0 }.map { 1 / $0 } }

    public struct Report: Codable, Equatable {
        public let frames: Int
        public let duration: Double
        public let averageFPS: Double?
        public let medianFPS: Double?
        public let p5FPS: Double?
        public let intervalMs: Stats.Summary
        public let gaps: Int
        public let estimatedMissedFrames: Int
        public let nonMonotonic: Int
    }

    public func report() -> Report {
        let r = rates
        return Report(frames: timestamps.count, duration: duration,
                      averageFPS: duration > 0 ? Double(timestamps.count - 1) / duration : nil,
                      medianFPS: Stats.percentile(r, 50), p5FPS: Stats.percentile(r, 5),
                      intervalMs: Stats.summary(intervals.map { $0 * 1000 }), gaps: gaps().count,
                      estimatedMissedFrames: estimatedMissedFrames(), nonMonotonic: nonMonotonic)
    }
}

/// Detects the conditions that require a new capture segment (Architecture 5.1): limited → normal tracking
/// recovery, or a pose jump over 10 cm between consecutive frames. Diagnostic detection only (segmentation is M3).
public struct DiscontinuityDetector {
    public enum Event: Equatable, Codable {
        case trackingRecovered(at: Double)
        case poseJump(at: Double, metres: Double)
    }
    public static let poseJumpThreshold = 0.10
    public private(set) var events: [Event] = []
    private var lastTracking: TrackingState?
    private var lastPosition: SIMD3<Double>?
    public init() {}

    /// Feed one frame (tracking state and camera centre in ARKit world).
    public mutating func add(t: Double, tracking: TrackingState, position: SIMD3<Double>) {
        if lastTracking == .limited || lastTracking == .notAvailable, tracking == .normal {
            events.append(.trackingRecovered(at: t))
        }
        if let p = lastPosition, tracking == .normal, lastTracking == .normal {
            let d = simd_distance(p, position)
            if d > Self.poseJumpThreshold { events.append(.poseJump(at: t, metres: d)) }
        }
        lastTracking = tracking
        lastPosition = position
    }
}

/// Drift between two observations of the same physical marker (e.g. at the start and at the end of a loop).
public enum MarkerDrift {
    public struct Result: Codable, Equatable {
        public let translationMetres: Double
        public let rotationDegrees: Double
    }

    /// Translation of the marker centre and the angle of the relative rotation R_a^T · R_b.
    public static func between(_ a: simd_double4x4, _ b: simd_double4x4) -> Result {
        let ta = SIMD3(a.columns.3.x, a.columns.3.y, a.columns.3.z), tb = SIMD3(b.columns.3.x, b.columns.3.y, b.columns.3.z)
        let ra = rotation(a), rb = rotation(b)
        let rel = ra.transpose * rb
        let c = max(-1, min(1, (rel[0][0] + rel[1][1] + rel[2][2] - 1) / 2))
        return Result(translationMetres: simd_distance(ta, tb), rotationDegrees: acos(c) * 180 / .pi)
    }

    /// Spread of repeated observations: distance of each marker centre from their mean (observation noise).
    public static func centreSpread(_ transforms: [simd_double4x4]) -> Stats.Summary {
        let centres = transforms.map { SIMD3($0.columns.3.x, $0.columns.3.y, $0.columns.3.z) }
        guard !centres.isEmpty else { return Stats.summary([]) }
        let m = centres.reduce(SIMD3<Double>(), +) / Double(centres.count)
        return Stats.summary(centres.map { simd_distance($0, m) })
    }

    static func rotation(_ m: simd_double4x4) -> simd_double3x3 {
        simd_double3x3(SIMD3(m.columns.0.x, m.columns.0.y, m.columns.0.z), SIMD3(m.columns.1.x, m.columns.1.y, m.columns.1.z),
                       SIMD3(m.columns.2.x, m.columns.2.y, m.columns.2.z))
    }
}

/// Reprojection error statistics (pixels). Real-device numbers are reported, never held to the synthetic 1 px gate.
public enum ReprojectionStats {
    public static let histogramEdgesPx: [Double] = [0, 0.5, 1, 2, 3, 5, 10, 20]

    public struct Report: Codable, Equatable {
        public let observations: Int
        public let errorsPx: Stats.Summary
        public let histogramEdgesPx: [Double]
        public let histogram: [Int]
        /// Mean signed offset (u, v): a systematic shift (e.g. a half-pixel origin error) shows up here.
        public let meanOffsetPx: [Double]
    }

    /// observed and predicted are (u, v) pairs in pixels.
    public static func report(observed: [(Double, Double)], predicted: [(Double, Double)]) -> Report {
        let pairs = zip(observed, predicted)
        let errs = pairs.map { hypot($0.0 - $1.0, $0.1 - $1.1) }
        let du = Stats.mean(pairs.map { $1.0 - $0.0 }) ?? 0, dv = Stats.mean(pairs.map { $1.1 - $0.1 }) ?? 0
        return Report(observations: errs.count, errorsPx: Stats.summary(errs), histogramEdgesPx: histogramEdgesPx,
                      histogram: Stats.histogram(errs, edges: histogramEdgesPx), meanOffsetPx: [du, dv])
    }
}
