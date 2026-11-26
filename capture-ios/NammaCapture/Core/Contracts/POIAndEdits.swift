import Foundation

/// pois.json in a scene package (shared/schemas/pois.schema.json). IDs are unique, stable slugs.
public struct POIList: ContractModel, Equatable {
    public let version: Int
    public let pois: [POI]

    public func problems() -> [ContractProblem] {
        var out: [ContractProblem] = []
        if version != 1 { out.append(ContractProblem("version", "expected 1")) }
        var seen = Set<String>()
        for (i, p) in pois.enumerated() {
            out += p.problems(prefix: "pois[\(i)]")
            if !seen.insert(p.id).inserted { out.append(ContractProblem("pois[\(i)].id", "duplicate POI id \(p.id)")) }
        }
        return out
    }
}

public struct POI: Codable, Equatable {
    public struct Approach: Codable, Equatable { public let x: Double, z: Double }
    public struct ViewPose: Codable, Equatable {
        public let position: [Double]
        public let quaternion: [Double]  // three.js order x, y, z, w
    }
    public static let sources: Set<String> = ["capture", "manual", "suggested"]

    public let id: String
    public let label: String
    public let aliases: [String]?
    public let category: String?
    public let room: String?
    public let position: [Double]  // scene world x, y, z (metres)
    public let approach: Approach?
    public let view: ViewPose?
    public let source: String?
    public let keyframeId: String?
    public let zone: String?
    /// Room/zone outline [[x, z], ...] (D-ROOM). Only on records whose category is room or zone.
    public let polygon: [[Double]]?

    public static let roomCategories: Set<String> = ["room", "zone"]

    func problems(prefix: String) -> [ContractProblem] {
        var out: [ContractProblem] = []
        if !Check.isSlug(id) { out.append(ContractProblem("\(prefix).id", "expected a lowercase slug")) }
        if label.isEmpty { out.append(ContractProblem("\(prefix).label", "must not be empty")) }
        Check.count(position, 3, "\(prefix).position", into: &out)
        if let view, view.position.count != 3 || view.quaternion.count != 4 {
            out.append(ContractProblem("\(prefix).view", "position needs 3 and quaternion 4 numbers"))
        }
        if let source, !Self.sources.contains(source) { out.append(ContractProblem("\(prefix).source", "unknown source")) }
        if let polygon {
            if let why = Polygon.problem(polygon) {
                out.append(ContractProblem("\(prefix).polygon", why))
            } else if !Self.roomCategories.contains(category ?? "") {
                out.append(ContractProblem("\(prefix).polygon", "only room or zone records may have a polygon"))
            }
        }
        return out
    }
}

/// D-ROOM ROOM-2 polygon checks, identical to the Python and JavaScript validators.
public enum Polygon {
    public static func problem(_ poly: [[Double]]) -> String? {
        guard poly.allSatisfy({ $0.count == 2 }) else { return "expected [[x, z], ...]" }
        let n = poly.count
        if n < 3 { return "polygon needs at least 3 vertices" }
        if Set(poly.map { "\($0[0]),\($0[1])" }).count != n { return "polygon vertices must be distinct" }
        for i in 0..<n {
            for j in (i + 1)..<n where !(j == i + 1 || (i == 0 && j == n - 1)) {
                if cross(poly[i], poly[(i + 1) % n], poly[j], poly[(j + 1) % n]) { return "polygon must not self-intersect" }
            }
        }
        return nil
    }

    static func orient(_ p: [Double], _ q: [Double], _ r: [Double]) -> Int {
        let v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return v > 0 ? 1 : (v < 0 ? -1 : 0)
    }

    static func on(_ p: [Double], _ q: [Double], _ r: [Double]) -> Bool {
        min(p[0], r[0]) <= q[0] && q[0] <= max(p[0], r[0]) && min(p[1], r[1]) <= q[1] && q[1] <= max(p[1], r[1])
    }

    static func cross(_ a: [Double], _ b: [Double], _ c: [Double], _ d: [Double]) -> Bool {
        let o1 = orient(a, b, c), o2 = orient(a, b, d), o3 = orient(c, d, a), o4 = orient(c, d, b)
        if o1 != o2 && o3 != o4 { return true }
        return (o1 == 0 && on(a, c, b)) || (o2 == 0 && on(a, d, b)) || (o3 == 0 && on(c, a, d)) || (o4 == 0 && on(c, b, d))
    }
}

/// edits.json (shared/schemas/edits.schema.json): blockers are rects or lines; clears and stairs are rects.
/// Shapes are the existing capture.json blocker format, in scene world metres (x, z).
public struct Edits: ContractModel, Equatable {
    public struct Shape: Codable, Equatable {
        public let id: String?
        public let note: String?
        public let rect: [Double]?      // [x0, z0, x1, z1], x0 <= x1, z0 <= z1
        public let line: [[Double]]?    // [[x, z], [x, z]]
        public let width: Double?       // line width, metres (default 0.1)
    }
    public let version: Int
    public let blockers: [Shape]?
    public let clears: [Shape]?
    public let stairs: [Shape]?

    public func problems() -> [ContractProblem] {
        var out: [ContractProblem] = []
        if version != 1 { out.append(ContractProblem("version", "expected 1")) }
        func check(_ items: [Shape]?, _ key: String, linesOK: Bool) {
            for (i, s) in (items ?? []).enumerated() {
                let at = "\(key)[\(i)]"
                if let r = s.rect {
                    if r.count != 4 { out.append(ContractProblem("\(at).rect", "expected 4 numbers")) }
                    else if r[0] > r[2] || r[1] > r[3] { out.append(ContractProblem("\(at).rect", "expected x0 <= x1 and z0 <= z1")) }
                } else if linesOK, let l = s.line {
                    if l.count != 2 || l.contains(where: { $0.count != 2 }) { out.append(ContractProblem("\(at).line", "expected two [x, z] points")) }
                    Check.positive(s.width, "\(at).width", into: &out)
                } else {
                    out.append(ContractProblem("\(at).rect", linesOK ? "expected rect or line" : "expected rect"))
                }
            }
        }
        check(blockers, "blockers", linesOK: true)
        check(clears, "clears", linesOK: false)
        check(stairs, "stairs", linesOK: false)
        return out
    }
}
