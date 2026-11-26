import Foundation
import NammaCore

/// A printed reference marker known to the app (ARKit image tracking; Architecture §6.1 MarkerTracker).
/// The physical width used by ARKit is ALWAYS the operator-measured width: printers do not scale reliably.
public struct MarkerDefinition: Codable, Equatable, Identifiable {
    public let id: String                   // marker id written to markers.jsonl
    public let imageName: String            // bundled reference image (Resources/<imageName>.png)
    public let nominalWidthMetres: Double   // design size of the print (information only)
    public let aspect: Double               // height / width of the printed square
    public var measuredWidthMetres: Double? // operator measurement; required before capture
    public var enabled: Bool

    public init(id: String, imageName: String, nominalWidthMetres: Double, aspect: Double = 1, measuredWidthMetres: Double? = nil, enabled: Bool = true) {
        self.id = id; self.imageName = imageName; self.nominalWidthMetres = nominalWidthMetres; self.aspect = aspect
        self.measuredWidthMetres = measuredWidthMetres; self.enabled = enabled
    }

    /// [width, height] metres given to ARKit and written as `size` (only when measured).
    public var measuredSize: [Double]? { measuredWidthMetres.map { [$0, $0 * aspect] } }
    /// Plausible print measurement: within 50 % of the design size (catches mm/m and typing slips).
    public static func plausible(_ measured: Double, nominal: Double) -> Bool { measured > nominal * 0.5 && measured < nominal * 1.5 }
}

/// The set of markers the app ships: 12 deterministic asymmetric designs, A-L (capture-ios/markers/generate_marker.py,
/// listed with their PNG checksums in capture-ios/markers/registry.json). Marker A is the M2 reference marker and the
/// only one enabled by default, as before; the operator enables each further marker they printed and must enter its
/// measured width before capture can start. The registry and tracker support any number, keyed by unique id.
public struct MarkerRegistry: Equatable {
    public private(set) var markers: [MarkerDefinition]
    public init(_ markers: [MarkerDefinition]) {
        var seen = Set<String>()
        self.markers = markers.filter { seen.insert($0.id).inserted } // ids are unique
    }

    /// Letters of the bundled designs, in registry order (capture-ios/markers/registry.json).
    public static let bundledLetters = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L"]
    public static let bundled = MarkerRegistry(bundledLetters.map {
        MarkerDefinition(id: "namma-marker-\($0)", imageName: "namma-marker-\($0)", nominalWidthMetres: 0.150, enabled: $0 == "A")
    })

    public var enabled: [MarkerDefinition] { markers.filter(\.enabled) }
    /// Enabled markers without a (plausible) measured width: capture cannot start.
    public var unmeasured: [String] {
        enabled.filter { m in m.measuredWidthMetres.map { !MarkerDefinition.plausible($0, nominal: m.nominalWidthMetres) } ?? true }.map(\.id)
    }

    public mutating func setMeasuredWidth(_ id: String, metres: Double?) {
        if let i = markers.firstIndex(where: { $0.id == id }) { markers[i].measuredWidthMetres = metres }
    }
    public mutating func setEnabled(_ id: String, _ on: Bool) {
        if let i = markers.firstIndex(where: { $0.id == id }) { markers[i].enabled = on }
    }
}

/// Live marker visibility and observation statistics during one capture. Observations are PERSISTED by FrameSink
/// at keyframes (markers.jsonl needs a keyframe id); this tracker reports what the operator needs to see:
/// which markers are visible now, how often each was observed, and repeat-visit ("overlap") evidence.
public struct MarkerTracker {
    public struct MarkerStatus: Equatable {
        public var id: String
        public var visible = false
        public var framesTracked = 0
        public var episodes = 0            // separate sightings (seen, lost, seen again)
        public var keyframeObservations = 0
        public var firstSeen: Double?
        public var lastSeen: Double?
        public init(id: String, visible: Bool = false, framesTracked: Int = 0, episodes: Int = 0, keyframeObservations: Int = 0, firstSeen: Double? = nil, lastSeen: Double? = nil) {
            self.id = id; self.visible = visible; self.framesTracked = framesTracked; self.episodes = episodes
            self.keyframeObservations = keyframeObservations; self.firstSeen = firstSeen; self.lastSeen = lastSeen
        }
    }

    public private(set) var status: [String: MarkerStatus] = [:]
    public private(set) var newlyTracked: [String] = []
    public let known: Set<String>

    public init(registry: MarkerRegistry) {
        known = Set(registry.enabled.map(\.id))
        for m in registry.enabled { status[m.id] = MarkerStatus(id: m.id) }
    }

    /// Feed every frame's sightings. Unknown ids are ignored (only registered markers are tracked).
    public mutating func update(_ sightings: [MarkerSighting], t: Double) {
        newlyTracked = []
        let tracked = Set(sightings.filter { $0.isTracked && known.contains($0.markerId) }.map(\.markerId))
        for id in known {
            var s = status[id] ?? MarkerStatus(id: id)
            let now = tracked.contains(id)
            if now {
                if !s.visible { s.episodes += 1; newlyTracked.append(id) }
                s.framesTracked += 1
                if s.firstSeen == nil { s.firstSeen = t }
                s.lastSeen = t
            }
            s.visible = now
            status[id] = s
        }
    }

    public mutating func recordKeyframeObservations(_ ids: [String]) {
        for id in ids where known.contains(id) { status[id, default: MarkerStatus(id: id)].keyframeObservations += 1 }
    }

    public var anyVisible: Bool { status.values.contains(where: \.visible) }
    public var observedIds: [String] { status.values.filter { $0.keyframeObservations > 0 }.map(\.id).sorted() }
    /// Markers seen in at least two separate episodes: evidence the operator returned to a reference (loop/overlap).
    public var revisitedIds: [String] { status.values.filter { $0.episodes >= 2 }.map(\.id).sorted() }
    public var totalKeyframeObservations: Int { status.values.reduce(0) { $0 + $1.keyframeObservations } }
}
