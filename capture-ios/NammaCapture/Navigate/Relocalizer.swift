// Relocalisation for AR navigation (Architecture 5.8 / 6.1 Navigate/Relocalizer.swift; M8). Pure maths and state:
// the ARKit session feeds it marker observations, tracking state and world-map events through plain values, so the
// logic is testable without a device. It answers one question: which rigid transform maps the live ARKit world into
// the scene frame (sceneFromArkit), and how much can it be trusted?
//
// Order of preference:
//   1. markers   every recent observation of a package marker (ar/markers.json: its pose in the scene frame) gives
//                6 point pairs (corners per CAP-P1/P2 [P], centre, a point 10 cm along the normal); all recent pairs
//                are fitted together with a gravity-preserving rigid transform (yaw + translation: ARKit and the scene
//                are both Y-up metric frames). A marker whose observation disagrees with the others is dropped as a
//                conflict (moved print, wrong marker). 2+ consistent markers: high confidence; 1: medium.
//   2. world map ARKit relocalised against a zone's ARWorldMap: sceneFromArkit = the zone's worldFromArkit from the
//                package. When the package's pose set is not the registered ARKit one (a refined set), the map's frame
//                is not assumed to match: the alignment is provisional until a marker confirms it.
//   3. user      the operator taps where they stand and which way they face: low confidence, labelled approximate.
// Guidance is allowed only for an alignment whose confidence is at least `minimumForGuidance` and while tracking is
// normal. Tracking loss pauses guidance; a session interruption or a relocalisation by ARKit discards the alignment
// (the ARKit world may have moved) until a new observation re-establishes it. Every threshold is provisional (P).
import Foundation
import simd

public struct MarkerRecord: Equatable {
    public let id: String
    public let size: [Double]                 // measured print size (w, h) in metres
    public let sceneFromMarker: simd_double4x4
    public init(id: String, size: [Double], sceneFromMarker: simd_double4x4) {
        self.id = id; self.size = size; self.sceneFromMarker = sceneFromMarker
    }
}

public struct ZoneAlignment: Equatable {
    public let zone: String
    public let worldMap: String
    public let sceneFromArkit: simd_double4x4  // scene.json ar.zones[].worldFromArkit
    public init(zone: String, worldMap: String, sceneFromArkit: simd_double4x4) {
        self.zone = zone; self.worldMap = worldMap; self.sceneFromArkit = sceneFromArkit
    }
}

public struct LiveMarkerObservation: Equatable {
    public let id: String
    public let arkitFromMarker: simd_double4x4
    public let time: Double
    public init(id: String, arkitFromMarker: simd_double4x4, time: Double) {
        self.id = id; self.arkitFromMarker = arkitFromMarker; self.time = time
    }
}

public enum Confidence: Int, Comparable, Codable {
    case low = 1, medium = 2, high = 3
    public static func < (a: Confidence, b: Confidence) -> Bool { a.rawValue < b.rawValue }
}

public enum AlignmentMethod: Equatable {
    case markers([String])
    case worldMap(zone: String, confirmedByMarker: Bool)
    case userAssisted
}

public struct Alignment: Equatable {
    public let sceneFromArkit: simd_double4x4
    public let method: AlignmentMethod
    public let confidence: Confidence
    public let residualM: Double?
    public let time: Double
    public let notes: [String]
}

public enum TrackingQuality: Equatable { case normal, limited(String), notAvailable }

public enum LocalisationState: Equatable {
    case unresolved(String)           // no alignment: guidance not allowed
    case localised(Alignment)
    case paused(Alignment, String)    // alignment kept but tracking is not normal: guidance paused
}

public struct RelocalizerConfig: Equatable {
    public var maxResidualM = 0.05        // (P) a fit worse than this is not trusted
    public var conflictM = 0.25           // (P) a marker this far from the others' consensus is a conflict
    public var observationMaxAgeS = 20.0  // (P) observations older than this are not used
    public var normalOffsetM = 0.10       // as the pipeline's registration (zones.py)
    public var minimumForGuidance: Confidence = .medium
    public var allowUserAssistedGuidance = true  // the architecture's explicit tap fallback, shown as approximate
    public init() {}
}

/// 6 points of a marker pose (TL, TR, BR, BL [P CAP-P1/P2], centre, centre + offset along +y).
public func markerPoints(_ T: simd_double4x4, size: [Double], normalOffset: Double) -> [SIMD3<Double>] {
    let w = size.first ?? 0.15, h = size.count > 1 ? size[1] : w
    let local: [SIMD3<Double>] = [[-w / 2, 0, -h / 2], [w / 2, 0, -h / 2], [w / 2, 0, h / 2], [-w / 2, 0, h / 2], [0, 0, 0], [0, normalOffset, 0]]
    return local.map { p in let q = T * SIMD4(p, 1); return SIMD3(q.x, q.y, q.z) }
}

/// Gravity-preserving least-squares fit Q ~ R_y(theta) P + t (closed form; the pipeline's zones.fit_yaw).
public func fitYaw(_ P: [SIMD3<Double>], _ Q: [SIMD3<Double>]) -> simd_double4x4 {
    let n = Double(P.count)
    let pc = P.reduce(SIMD3<Double>(repeating: 0), +) / n, qc = Q.reduce(SIMD3<Double>(repeating: 0), +) / n
    var a = 0.0, b = 0.0
    for (p0, q0) in zip(P, Q) {
        let p = p0 - pc, q = q0 - qc
        a += q.x * p.x + q.z * p.z
        b += q.x * p.z - q.z * p.x
    }
    let th = atan2(b, a), c = cos(th), s = sin(th)
    let R = simd_double3x3(rows: [SIMD3(c, 0, s), SIMD3(0, 1, 0), SIMD3(-s, 0, c)])
    let t = qc - R * pc
    return simd_double4x4(columns: (SIMD4(R.columns.0, 0), SIMD4(R.columns.1, 0), SIMD4(R.columns.2, 0), SIMD4(t, 1)))
}

public func transformPoint(_ T: simd_double4x4, _ p: SIMD3<Double>) -> SIMD3<Double> {
    let q = T * SIMD4(p, 1); return SIMD3(q.x, q.y, q.z)
}

/// three.js / scene.json column-major 16 numbers -> simd matrix.
public func matrixFromColumnMajor(_ v: [Double]) -> simd_double4x4? {
    guard v.count == 16 else { return nil }
    return simd_double4x4(columns: (SIMD4(v[0], v[1], v[2], v[3]), SIMD4(v[4], v[5], v[6], v[7]),
                                    SIMD4(v[8], v[9], v[10], v[11]), SIMD4(v[12], v[13], v[14], v[15])))
}

public final class Relocalizer {
    public let markers: [String: MarkerRecord]
    public let zones: [ZoneAlignment]
    public let poseSetIsRegisteredARKit: Bool
    public let config: RelocalizerConfig
    public private(set) var state: LocalisationState = .unresolved("Point the camera at a marker, or tap where you are")
    public private(set) var conflicts: [String: String] = [:]
    private var observations: [String: [LiveMarkerObservation]] = [:]
    private var tracking: TrackingQuality = .normal

    public init(markers: [MarkerRecord], zones: [ZoneAlignment] = [], poseSetIsRegisteredARKit: Bool,
                config: RelocalizerConfig = RelocalizerConfig()) {
        self.markers = Dictionary(markers.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        self.zones = zones
        self.poseSetIsRegisteredARKit = poseSetIsRegisteredARKit
        self.config = config
    }

    public var alignment: Alignment? {
        switch state {
        case .localised(let a), .paused(let a, _): return a
        case .unresolved: return nil
        }
    }

    /// May the app show route guidance now?
    public var guidanceAllowed: Bool {
        guard case .localised(let a) = state else { return false }
        if case .userAssisted = a.method { return config.allowUserAssistedGuidance }
        if case .worldMap(_, let confirmed) = a.method, !poseSetIsRegisteredARKit && !confirmed { return false }
        return a.confidence >= config.minimumForGuidance
    }

    /// A marker observation from ARKit (ARImageAnchor of a registered reference image). Unknown ids are ignored.
    public func observe(_ o: LiveMarkerObservation) {
        guard markers[o.id] != nil else { return }
        observations[o.id, default: []].append(o)
        resolveFromMarkers(now: o.time)
    }

    public func trackingChanged(_ q: TrackingQuality) {
        tracking = q
        switch (state, q) {
        case (.localised(let a), .limited(let why)): state = .paused(a, "Tracking limited (\(why)): guidance paused")
        case (.localised(let a), .notAvailable): state = .paused(a, "Tracking lost: guidance paused")
        case (.paused(let a, _), .normal): state = .localised(a)
        default: break
        }
    }

    /// The ARKit session was interrupted or relocalised: its world may have moved, so nothing earlier is trusted.
    public func sessionReset(reason: String) {
        observations.removeAll()
        conflicts.removeAll()
        state = .unresolved("\(reason): relocalise (marker, world map or tap)")
    }

    /// ARKit relocalised against a zone's world map (ARWorldMap): adopt that zone's package transform.
    public func worldMapRelocalised(zone: String, time: Double) {
        guard let z = zones.first(where: { $0.zone == zone }) else { return }
        if let a = alignment, case .markers = a.method { return }  // markers outrank the world map
        let notes = poseSetIsRegisteredARKit ? [] :
            ["The package's poses were refined after capture: the world map's frame is not assumed to match; look at a marker to confirm"]
        state = .localised(Alignment(sceneFromArkit: z.sceneFromArkit, method: .worldMap(zone: zone, confirmedByMarker: false),
                                     confidence: poseSetIsRegisteredARKit ? .medium : .low, residualM: nil, time: time, notes: notes))
        resolveFromMarkers(now: time)
    }

    /// "Tap where you are": the operator's scene position (on the floor) and facing direction, matched to the live
    /// ARKit camera. Low confidence; guidance is shown as approximate.
    public func userAssisted(scenePosition: XZ, sceneFloorY: Double, sceneYaw: Double, arkitCamera: simd_double4x4,
                             eyeHeight: Double, time: Double) {
        let cam = SIMD3(arkitCamera.columns.3.x, arkitCamera.columns.3.y, arkitCamera.columns.3.z)
        let fwd = -SIMD3(arkitCamera.columns.2.x, arkitCamera.columns.2.y, arkitCamera.columns.2.z)
        let camYaw = atan2(-fwd.x, -fwd.z)                     // the viewer's yaw convention (forward = -z at 0)
        let th = sceneYaw - camYaw                             // rotation about +Y taking ARKit headings to scene
        let c = cos(th), s = sin(th)
        let R = simd_double3x3(rows: [SIMD3(c, 0, s), SIMD3(0, 1, 0), SIMD3(-s, 0, c)])
        let target = SIMD3(scenePosition.x, sceneFloorY + eyeHeight, scenePosition.z)
        let t = target - R * cam
        let T = simd_double4x4(columns: (SIMD4(R.columns.0, 0), SIMD4(R.columns.1, 0), SIMD4(R.columns.2, 0), SIMD4(t, 1)))
        state = .localised(Alignment(sceneFromArkit: T, method: .userAssisted, confidence: .low, residualM: nil, time: time,
                                     notes: ["Approximate: aligned from your tap. Look at a marker for an accurate position."]))
    }

    private func resolveFromMarkers(now: Double) {
        var recent: [(MarkerRecord, LiveMarkerObservation)] = []
        for (id, list) in observations {
            guard let rec = markers[id] else { continue }
            for o in list where now - o.time <= config.observationMaxAgeS { recent.append((rec, o)) }
        }
        guard !recent.isEmpty else { return }
        var used = recent
        var dropped: [String: String] = [:]
        var T = simd_double4x4(1)
        var perMarker: [String: Double] = [:]
        for _ in 0..<4 {
            var P: [SIMD3<Double>] = [], Q: [SIMD3<Double>] = []
            for (rec, o) in used {
                P += markerPoints(o.arkitFromMarker, size: rec.size, normalOffset: config.normalOffsetM)
                Q += markerPoints(rec.sceneFromMarker, size: rec.size, normalOffset: config.normalOffsetM)
            }
            T = fitYaw(P, Q)
            perMarker = [:]
            for (rec, o) in used {
                let a = markerPoints(o.arkitFromMarker, size: rec.size, normalOffset: config.normalOffsetM).map { transformPoint(T, $0) }
                let b = markerPoints(rec.sceneFromMarker, size: rec.size, normalOffset: config.normalOffsetM)
                var r = 0.0
                for k in 0..<4 { r += simd_length(a[k] - b[k]) }
                r /= 4
                perMarker[rec.id] = max(perMarker[rec.id] ?? 0, r)
            }
            let distinct = Set(used.map { $0.0.id })
            guard distinct.count > 1, let worst = perMarker.max(by: { $0.value < $1.value }), worst.value > config.conflictM else { break }
            dropped[worst.key] = String(format: "%@ disagrees with the other markers by %.2f m (moved print or wrong marker): ignored", worst.key, worst.value)
            used.removeAll { $0.0.id == worst.key }
        }
        conflicts.merge(dropped) { a, _ in a }
        let residual = perMarker.values.max() ?? .infinity
        let ids = Array(Set(used.map { $0.0.id })).sorted()
        if residual > config.maxResidualM {
            // the marker evidence is inconsistent (one marker's observations disagree): a marker-based alignment built
            // from it is no longer trusted; a world-map or tap alignment stays, with a note
            let msg = String(format: "Marker fit residual %.2f m is too large: hold the phone still and look at the marker again", residual)
            if let a = alignment, case .markers = a.method { state = .unresolved(msg) }
            else if alignment == nil { state = .unresolved(msg) }
            return
        }
        var notes = dropped.values.sorted()
        var method = AlignmentMethod.markers(ids)
        if let a = alignment, case .worldMap(let zone, _) = a.method {
            let wa: SIMD3<Double> = SIMD3(a.sceneFromArkit.columns.3.x, a.sceneFromArkit.columns.3.y, a.sceneFromArkit.columns.3.z)
            let wm: SIMD3<Double> = SIMD3(T.columns.3.x, T.columns.3.y, T.columns.3.z)
            let d = simd_length(wa - wm)
            notes.append(String(format: "World map of %@ differed from the markers by %.2f m: markers used", zone, d))
            method = .markers(ids)
        }
        let conf: Confidence = ids.count >= 2 ? .high : .medium
        let base = Alignment(sceneFromArkit: T, method: method, confidence: conf, residualM: residual, time: now, notes: notes)
        switch tracking {
        case .normal: state = .localised(base)
        case .limited(let why): state = .paused(base, "Tracking limited (\(why)): guidance paused")
        case .notAvailable: state = .paused(base, "Tracking lost: guidance paused")
        }
    }
}
