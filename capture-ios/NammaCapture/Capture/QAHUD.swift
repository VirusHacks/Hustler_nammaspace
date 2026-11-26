import Foundation
import NammaCore
import NammaDiagnostics
import simd

// Live capture QA (Architecture §6.1 QAHUD, §8 field operations; M3-A.9). This file holds the measurement and
// gate logic; the SwiftUI view that shows it is UI/Components/QAHUDView.swift.
//
// Only two thresholds here are Architecture requirements: thermal "serious" ⇒ rest (§8) and zones ≤ 5 min (§8 SOP).
// Every other threshold is PROVISIONAL (marked (P)): exposed as a measured value with the provisional limit, to be
// confirmed by M2-B. Gates never turn a failed measurement into a pass: an operator override is recorded beside
// the failed result (capture_log.csv `qa_override`), and the original measurement is kept.

public struct QAThresholds: Equatable {
    public var maxSpeed = 1.0                   // (P) m/s camera speed (1 s window) before "move more slowly"
    public var speedWindow = 1.0                // (P) seconds
    public var depthWindow = 2.0                // (P) seconds of frames for live depth availability
    public var minDepthAvailability = 0.9       // (P) share of frames with sceneDepth (live and gate)
    public var minHighConfidence = 0.5         // (P) share of high-confidence depth pixels in keyframes
    public var markerExpectedWithin = 30.0      // (P) seconds of capture before "marker not observed"
    public var minTrackingNormal = 0.9          // (P) gate: share of frames with normal tracking
    public var maxMissedFrameFraction = 0.02    // (P) gate: estimated missed frames / received frames
    public var minFreeBytesToStart: Int64 = 2_000_000_000   // (P)
    public var lowStorageBytes: Int64 = 1_000_000_000       // (P) live warning
    public var maxZoneSeconds = 300.0           // (A) §8 SOP: each zone ≤ 5 min
    public init() {}

    public var logDescription: String {
        "maxSpeed=\(maxSpeed)m/s(P) depthAvailability>=\(minDepthAvailability)(P) highConfidence>=\(minHighConfidence)(P) " +
        "markerWithin=\(markerExpectedWithin)s(P) trackingNormal>=\(minTrackingNormal)(P) missedFrames<=\(maxMissedFrameFraction)(P) " +
        "freeToStart=\(minFreeBytesToStart)B(P) lowStorage=\(lowStorageBytes)B(P) zone<=\(maxZoneSeconds)s(A) thermal>=serious:rest(A)"
    }
}

/// A live warning, shown only while its measured condition holds.
public enum QAWarning: String, CaseIterable, Identifiable {
    case trackingLimited, moveSlower, depthUnavailable, lowDepthConfidence, markerNotObserved, interrupted, storageLow, thermalRest, zoneTooLong, droppedWork, frameGaps
    public var id: String { rawValue }
    public var text: String {
        switch self {
        case .trackingLimited: return "Tracking limited"
        case .moveSlower: return "Move more slowly"
        case .depthUnavailable: return "Insufficient depth observations"
        case .lowDepthConfidence: return "Low depth confidence"
        case .markerNotObserved: return "Marker not observed"
        case .interrupted: return "Capture interrupted"
        case .storageLow: return "Storage low"
        case .thermalRest: return "Thermal rest required"
        case .zoneTooLong: return "Zone longer than 5 min"
        case .droppedWork: return "Keyframes dropped"
        case .frameGaps: return "Frame gaps"
        }
    }
    public var critical: Bool { self == .thermalRest || self == .storageLow || self == .interrupted }
}

/// Live QA measurements (updated on the capture queue; copied to the UI).
public struct QAMetrics: Equatable {
    public var elapsed = 0.0                  // capturing time (pauses excluded)
    public var frames = 0
    public var trackingNormalFrames = 0
    public var tracking: TrackingState = .notAvailable
    public var trackingReason: String?
    public var speed: Double?                 // m/s over the speed window
    public var depthAvailabilityRecent: Double?
    public var depthFramesTotal = 0
    public var highConfidenceLastKeyframe: Double?
    public var highConfidenceMeanKeyframes: Double?
    public var keyframes = 0
    public var keyframesWithDepth = 0
    public var gaps = 0
    public var estimatedMissedFrames = 0
    public var droppedKeyframes = 0
    public var thermal: ThermalLevel = .nominal
    public var maxThermal: ThermalLevel = .nominal
    public var freeBytes: Int64?
    public var interruptions = 0
    public var markerVisible = false
    public var markerKeyframeObservations = 0
    public var markersRevisited = 0
    public init() {}
    public var trackingNormalFraction: Double { frames > 0 ? Double(trackingNormalFrames) / Double(frames) : 0 }
    public var depthAvailabilityTotal: Double { frames > 0 ? Double(depthFramesTotal) / Double(frames) : 0 }
}

/// Collects QA measurements from frames and keyframes. Bounded memory: only the last few seconds are kept.
public struct QAMonitor {
    public let thresholds: QAThresholds
    public private(set) var metrics = QAMetrics()
    private var recent: [(t: Double, p: SIMD3<Double>, depth: Bool)] = []
    private var lastT: Double?
    private var medianInterval: Double?
    private var intervals: [Double] = []
    private var confidenceSum = 0.0
    private var confidenceN = 0
    private var interruptedNow = false

    public init(thresholds: QAThresholds = QAThresholds()) { self.thresholds = thresholds }

    /// Every frame while capturing (not paused). `dt` = time added to the capture clock.
    public mutating func frame(_ m: FrameMeta) {
        metrics.frames += 1
        metrics.tracking = m.tracking
        metrics.trackingReason = m.trackingReason
        if m.tracking == .normal { metrics.trackingNormalFrames += 1 }
        if m.depthAvailable { metrics.depthFramesTotal += 1 }
        if let last = lastT {
            let dt = m.t - last
            if dt > 0 && dt < 1.0 {          // longer = pause/interruption, not a frame gap
                metrics.elapsed += dt
                intervals.append(dt)
                if intervals.count > 240 { intervals.removeFirst(intervals.count - 240) }
                if let med = Stats.percentile(intervals, 50), med > 0, dt > 1.5 * med {
                    metrics.gaps += 1
                    metrics.estimatedMissedFrames += max(0, Int((dt / med).rounded()) - 1)
                }
            }
        }
        lastT = m.t
        recent.append((m.t, m.position, m.depthAvailable))
        let keep = max(thresholds.speedWindow, thresholds.depthWindow)
        while let f = recent.first, m.t - f.t > keep { recent.removeFirst() }
        let sw = recent.filter { m.t - $0.t <= thresholds.speedWindow }
        if let a = sw.first, let b = sw.last, b.t - a.t > 0.2 {
            var path = 0.0
            for (x, y) in zip(sw, sw.dropFirst()) { path += simd_distance(x.p, y.p) }
            metrics.speed = path / (b.t - a.t)
        }
        let dw = recent.filter { m.t - $0.t <= thresholds.depthWindow }
        metrics.depthAvailabilityRecent = dw.isEmpty ? nil : Double(dw.filter(\.depth).count) / Double(dw.count)
        interruptedNow = false
    }

    /// The frame clock restarts after a pause or interruption (the gap is not a frame gap).
    public mutating func resetClock() { lastT = nil; recent = [] }

    /// A persisted keyframe (with its depth, if any).
    public mutating func keyframe(_ k: WrittenKeyframe) {
        metrics.keyframes += 1
        guard let d = k.depth, let c = d.confidence, !c.isEmpty else { return }
        metrics.keyframesWithDepth += 1
        let high = c.reduce(0) { $0 + ($1 == 2 ? 1 : 0) }
        let f = Double(high) / Double(c.count)
        metrics.highConfidenceLastKeyframe = f
        confidenceSum += f; confidenceN += 1
        metrics.highConfidenceMeanKeyframes = confidenceSum / Double(confidenceN)
    }

    public mutating func device(thermal: ThermalLevel, freeBytes: Int64?) {
        metrics.thermal = thermal
        if Self.severity(thermal) > Self.severity(metrics.maxThermal) { metrics.maxThermal = thermal }
        metrics.freeBytes = freeBytes
    }

    /// Ordering of thermal states (unknown counts as nominal: it is never reported as a measured problem).
    public static func severity(_ t: ThermalLevel) -> Int {
        switch t { case .nominal, .unknown: return 0; case .fair: return 1; case .serious: return 2; case .critical: return 3 }
    }

    public mutating func interrupted() { metrics.interruptions += 1; interruptedNow = true; resetClock() }
    public mutating func droppedKeyframes(_ n: Int) { metrics.droppedKeyframes = n }
    public mutating func markers(_ t: MarkerTracker) {
        metrics.markerVisible = t.anyVisible
        metrics.markerKeyframeObservations = t.totalKeyframeObservations
        metrics.markersRevisited = t.revisitedIds.count
    }

    /// Warnings supported by the current measurements.
    public func warnings(markersEnabled: Bool) -> [QAWarning] {
        var w: [QAWarning] = []
        let m = metrics, th = thresholds
        if m.tracking == .limited || m.tracking == .notAvailable, m.frames > 0 { w.append(.trackingLimited) }
        if let s = m.speed, s > th.maxSpeed { w.append(.moveSlower) }
        if let d = m.depthAvailabilityRecent, d < th.minDepthAvailability { w.append(.depthUnavailable) }
        if let c = m.highConfidenceLastKeyframe, c < th.minHighConfidence { w.append(.lowDepthConfidence) }
        if markersEnabled, m.elapsed >= th.markerExpectedWithin, m.markerKeyframeObservations == 0 { w.append(.markerNotObserved) }
        if interruptedNow { w.append(.interrupted) }
        if let f = m.freeBytes, f < th.lowStorageBytes { w.append(.storageLow) }
        if m.thermal.requiresRest { w.append(.thermalRest) }
        if m.elapsed > th.maxZoneSeconds { w.append(.zoneTooLong) }
        if m.droppedKeyframes > 0 { w.append(.droppedWork) }
        if m.frames > 0, Double(m.estimatedMissedFrames) / Double(m.frames) > th.maxMissedFrameFraction { w.append(.frameGaps) }
        return w
    }

    /// End-of-zone gates (Architecture: "Ending a zone that fails needs an explicit override").
    public func gates(markersEnabled: Bool) -> [QAGate] {
        let m = metrics, th = thresholds
        var g: [QAGate] = []
        g.append(QAGate(id: .keyframes, title: "Keyframes captured", measured: "\(m.keyframes)", limit: "≥ 1", passed: m.keyframes > 0, overridable: false, provisional: false))
        g.append(QAGate(id: .tracking, title: "Tracking normal", measured: pct(m.trackingNormalFraction), limit: "≥ " + pct(th.minTrackingNormal),
                        passed: m.trackingNormalFraction >= th.minTrackingNormal, overridable: true, provisional: true))
        g.append(QAGate(id: .depth, title: "Frames with depth", measured: pct(m.depthAvailabilityTotal), limit: "≥ " + pct(th.minDepthAvailability),
                        passed: m.depthAvailabilityTotal >= th.minDepthAvailability, overridable: true, provisional: true))
        let conf = m.highConfidenceMeanKeyframes ?? 0
        g.append(QAGate(id: .depthConfidence, title: "High-confidence depth (keyframes)", measured: m.highConfidenceMeanKeyframes.map(pct) ?? "n/a",
                        limit: "≥ " + pct(th.minHighConfidence), passed: conf >= th.minHighConfidence, overridable: true, provisional: true))
        let missed = m.frames > 0 ? Double(m.estimatedMissedFrames) / Double(m.frames) : 0
        g.append(QAGate(id: .frameGaps, title: "Missed frames", measured: pct(missed), limit: "≤ " + pct(th.maxMissedFrameFraction),
                        passed: missed <= th.maxMissedFrameFraction, overridable: true, provisional: true))
        g.append(QAGate(id: .droppedWork, title: "Keyframes dropped (queue full)", measured: "\(m.droppedKeyframes)", limit: "0",
                        passed: m.droppedKeyframes == 0, overridable: true, provisional: true))
        if markersEnabled {
            g.append(QAGate(id: .marker, title: "Marker observed", measured: "\(m.markerKeyframeObservations) observation(s)", limit: "≥ 1",
                            passed: m.markerKeyframeObservations > 0, overridable: true, provisional: true))
        }
        g.append(QAGate(id: .thermal, title: "Thermal state", measured: m.maxThermal.rawValue, limit: "below serious",
                        passed: !m.maxThermal.requiresRest, overridable: true, provisional: false))
        g.append(QAGate(id: .duration, title: "Zone duration", measured: String(format: "%.0f s", m.elapsed), limit: String(format: "≤ %.0f s", th.maxZoneSeconds),
                        passed: m.elapsed <= th.maxZoneSeconds, overridable: true, provisional: false))
        return g
    }

    private func pct(_ v: Double) -> String { String(format: "%.0f%%", v * 100) }
}

public struct QAGate: Equatable, Identifiable {
    public enum ID: String { case keyframes, tracking, depth, depthConfidence, frameGaps, droppedWork, marker, thermal, duration }
    public let id: ID
    public let title: String
    public let measured: String
    public let limit: String
    public let passed: Bool
    public let overridable: Bool
    public let provisional: Bool
    public init(id: ID, title: String, measured: String, limit: String, passed: Bool, overridable: Bool, provisional: Bool) {
        self.id = id; self.title = title; self.measured = measured; self.limit = limit; self.passed = passed
        self.overridable = overridable; self.provisional = provisional
    }
}

/// An explicit operator override of one failed gate. It never changes the gate result.
public struct QAOverride: Equatable {
    public let gate: QAGate.ID
    public let reason: String
    public let t: Double
    public let measured: String
    public let limit: String
    public var logDetail: String { "gate=\(gate.rawValue); measured=\(measured); limit=\(limit); reason=\(reason)" }
}

/// Which failed gates still block finishing: non-overridable failures, and overridable failures without an override.
public enum QAGateCheck {
    public static func blocking(_ gates: [QAGate], overrides: [QAOverride]) -> [QAGate] {
        let ov = Set(overrides.map(\.gate))
        return gates.filter { !$0.passed && (!$0.overridable || !ov.contains($0.id)) }
    }
}
