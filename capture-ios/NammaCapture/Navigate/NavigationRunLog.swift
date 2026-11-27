// M9-A: evidence for the M8-B physical acceptance runs (relocalisation < 10 s; destination error < 0.5 m on 3 routes).
// One record per AR navigation run, written by the app to Documents/navigation/ (visible in Files and Finder, like the
// diagnostics). It holds what the app can measure itself: ARKit-clock time from the first camera frame to the first
// alignment that allows guidance (and its method/confidence), tracking losses, interruptions, replans, and the
// arrival event with the camera's scene-frame position. It does NOT measure destination error: that is the operator's
// tape measurement from the physical destination to where the phone said "arrived", entered in the run sheet.
import Foundation
import simd

public struct NavigationRunEvent: Codable, Equatable {
    public let kind: String          // localised | lost | paused | resumed | interrupted | replanned | arrived | failed | ended
    public let t: Double             // seconds since the first camera frame (ARKit clock)
    public var detail: String
    public var method: String?       // markers | worldMap | userAssisted
    public var confidence: Int?      // 1 low, 2 medium, 3 high
    public var residualM: Double?
    public var cameraScene: [Double]?  // x, y, z in the scene frame
}

public final class NavigationRunLog {
    public let venue: String
    public let version: Int?
    public let contentHash: String?
    public let destination: Destination
    public let startedAt: Date
    public private(set) var events: [NavigationRunEvent] = []
    public private(set) var firstFrame: Double?
    public private(set) var timeToGuidanceS: Double?
    public private(set) var arrivedAtS: Double?
    private var lastState = ""
    private var lastRouteVersion = -1

    public init(venue: String, version: Int?, contentHash: String?, destination: Destination, startedAt: Date = Date()) {
        self.venue = venue; self.version = version; self.contentHash = contentHash
        self.destination = destination; self.startedAt = startedAt
    }

    /// Seconds since the first camera frame; 0 before it (only `frame` sets the clock origin).
    private func rel(_ time: Double) -> Double {
        guard let f = firstFrame else { return 0 }
        return ((time - f) * 1000).rounded() / 1000
    }

    private func methodName(_ m: AlignmentMethod) -> String {
        switch m {
        case .markers: return "markers"
        case .worldMap: return "worldMap"
        case .userAssisted: return "userAssisted"
        }
    }

    /// Every camera frame (sets the clock origin on the first one).
    public func frame(time: Double) { if firstFrame == nil { firstFrame = time } }

    /// After each relocaliser change: records transitions, and the first time guidance became allowed.
    public func localisation(_ state: LocalisationState, guidanceAllowed: Bool, time: Double) {
        let t = rel(time)
        switch state {
        case .unresolved(let why):
            if lastState != "unresolved" && !lastState.isEmpty {
                events.append(NavigationRunEvent(kind: why.lowercased().contains("interrupt") ? "interrupted" : "lost", t: t, detail: why))
            }
            lastState = "unresolved"
        case .paused(_, let why):
            if lastState != "paused" { events.append(NavigationRunEvent(kind: "paused", t: t, detail: why)) }
            lastState = "paused"
        case .localised(let a):
            let key = "localised:\(methodName(a.method)):\(a.confidence.rawValue):\(guidanceAllowed)"
            if lastState != key {
                events.append(NavigationRunEvent(kind: lastState == "paused" ? "resumed" : "localised", t: t,
                                                 detail: guidanceAllowed ? "guidance allowed" : "guidance not allowed yet",
                                                 method: methodName(a.method), confidence: a.confidence.rawValue,
                                                 residualM: a.residualM))
            }
            if guidanceAllowed && timeToGuidanceS == nil { timeToGuidanceS = t }
            lastState = key
        }
    }

    /// After each guidance update: replans, arrival (once), failure.
    public func guidance(_ state: GuidanceState, routeVersion: Int, cameraScene: SIMD3<Double>?, time: Double) {
        let t = rel(time)
        let cam = cameraScene.map { [($0.x * 1000).rounded() / 1000, ($0.y * 1000).rounded() / 1000, ($0.z * 1000).rounded() / 1000] }
        if routeVersion != lastRouteVersion {
            if lastRouteVersion >= 0 { events.append(NavigationRunEvent(kind: "replanned", t: t, detail: "route v\(routeVersion)", cameraScene: cam)) }
            lastRouteVersion = routeVersion
        }
        switch state {
        case .arrived(let text) where arrivedAtS == nil:
            arrivedAtS = t
            events.append(NavigationRunEvent(kind: "arrived", t: t, detail: text, cameraScene: cam))
        case .failed(let why):
            if events.last?.kind != "failed" { events.append(NavigationRunEvent(kind: "failed", t: t, detail: why, cameraScene: cam)) }
        default: break
        }
    }

    public func record(endedAt: Date = Date(), reason: String = "closed") -> [String: Any] {
        let enc = JSONEncoder()
        let evs = (try? JSONSerialization.jsonObject(with: enc.encode(events))) ?? []
        let iso = ISO8601DateFormatter()
        var r: [String: Any] = [
            "format": "namma-navigation-run", "version": 1, "venue": venue,
            "destination": ["id": destination.id, "label": destination.label, "approachScene": [destination.approach.x, destination.approach.z]],
            "startedAt": iso.string(from: startedAt), "endedAt": iso.string(from: endedAt), "endReason": reason,
            "events": evs, "replans": events.filter { $0.kind == "replanned" }.count,
            "trackingLosses": events.filter { $0.kind == "lost" || $0.kind == "interrupted" }.count,
            "acceptance": [
                "timeToGuidanceS": timeToGuidanceS as Any, "relocalisationUnder10s": timeToGuidanceS.map { $0 < 10 } as Any,
                "arrivedAtS": arrivedAtS as Any,
                "destinationErrorM": "MEASURE WITH A TAPE: physical destination to the phone at the arrival event",
            ],
        ]
        if let v = version { r["sceneVersion"] = v }
        if let h = contentHash { r["contentHash"] = h }
        return r
    }

    /// Writes Documents/navigation/<UTC stamp>-<destination>.json; returns the file URL.
    @discardableResult
    public func write(to directory: URL, endedAt: Date = Date(), reason: String = "closed") throws -> URL {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX"); f.timeZone = TimeZone(identifier: "UTC"); f.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        let safe = destination.id.map { $0.isLetter || $0.isNumber || $0 == "-" ? $0 : "_" }
        let url = directory.appendingPathComponent("\(f.string(from: startedAt))-\(String(safe)).json")
        let data = try JSONSerialization.data(withJSONObject: record(endedAt: endedAt, reason: reason), options: [.prettyPrinted, .sortedKeys])
        try data.write(to: url, options: .atomic)
        return url
    }
}
