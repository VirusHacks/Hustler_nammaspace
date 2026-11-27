// Route model for AR navigation (Architecture 5.7; M8 port of viewer/src/nav/route.js): validated start connector
// (WEB-9), A* cell path, R11 smoothing, distance, ETA at 1.2 m/s, turn-by-turn instructions (turns over 30 degrees,
// room/zone crossings from D-ROOM polygons) and progress along the route. Pure Swift.
import Foundation

public let WALK_SPEED = 1.2        // m/s
public let TURN_THRESHOLD = 30.0   // degrees
public let START_SNAP = 1.0        // m

public struct RoomArea: Equatable {
    public let id: String, label: String, polygon: [[Double]]
    public init(id: String, label: String, polygon: [[Double]]) { self.id = id; self.label = label; self.polygon = polygon }
}

public struct Instruction: Equatable {
    public enum Kind: String { case start, turn, enter, arrive }
    public let kind: Kind
    public let at: Double
    public let waypoint: Int
    public let text: String
    public let angle: Double?
}

public struct StartConnector: Equatable {
    public let from: XZ, to: XZ, cell: Int, length: Double
}

public struct Route: Equatable {
    public let start: XZ, end: XZ
    public let destinationId: String?, destinationLabel: String
    public let cells: [Int], kept: [Int], points: [XZ], cumulative: [Double]
    public let distance: Double, eta: Double, cost: Double
    public let instructions: [Instruction]
    public let connector: StartConnector
}

public enum RouteStatus: String, Equatable {
    case ok, unsafeStart = "unsafe-start", unsafeGoal = "unsafe-goal", unreachable, noStart = "no-start",
         invalidStart = "invalid-start", noGoal = "no-goal"
}

public enum RoutePlan: Equatable {
    case route(Route)
    case none(RouteStatus)
    public var route: Route? { if case .route(let r) = self { return r } else { return nil } }
}

func dist(_ a: XZ, _ b: XZ) -> Double { hypot(b.x - a.x, b.z - a.z) }

/// Heading change a -> b -> c in degrees, positive = turn right.
public func turnAngle(_ a: XZ, _ b: XZ, _ c: XZ) -> Double {
    let ux = b.x - a.x, uz = b.z - a.z, vx = c.x - b.x, vz = c.z - b.z
    let cross = ux * vz - uz * vx, dot = ux * vx + uz * vz
    return atan2(cross, dot) * 180 / Double.pi
}

public func turnText(_ angle: Double) -> String {
    let side = angle > 0 ? "right" : "left"
    let a = abs(angle)
    if a > 135 { return "Turn sharply \(side)" }
    if a > 60 { return "Turn \(side)" }
    return "Bear \(side)"
}

public func formatDistance(_ m: Double) -> String {
    m < 10 ? String(format: "%.1f m", (m * 10).rounded() / 10) : "\(Int(m.rounded())) m"
}

public func formatEta(_ s: Double) -> String { s < 60 ? "\(max(1, Int(s.rounded()))) s" : "\(Int((s / 60).rounded())) min" }

/// Ray casting point-in-polygon (viewer pois.js pointInPolygon).
public func pointInPolygon(_ x: Double, _ z: Double, _ poly: [[Double]]) -> Bool {
    var inside = false
    var j = poly.count - 1
    for i in 0..<poly.count {
        let xi = poly[i][0], zi = poly[i][1], xj = poly[j][0], zj = poly[j][1]
        if (zi > z) != (zj > z) && x < (xj - xi) * (z - zi) / (zj - zi) + xi { inside.toggle() }
        j = i
    }
    return inside
}

public func buildInstructions(_ points: [XZ], _ cumulative: [Double], destLabel: String, rooms: [RoomArea] = []) -> [Instruction] {
    var out = [Instruction(kind: .start, at: 0, waypoint: 0, text: "Head towards \(destLabel)", angle: nil)]
    var middle: [Instruction] = []
    if points.count > 2 {
        for k in 1..<(points.count - 1) {
            let angle = turnAngle(points[k - 1], points[k], points[k + 1])
            if abs(angle) > TURN_THRESHOLD {
                middle.append(Instruction(kind: .turn, at: cumulative[k], waypoint: k, text: turnText(angle), angle: angle))
            }
        }
    }
    if !rooms.isEmpty && points.count > 1 {
        func roomOf(_ p: XZ) -> String? { rooms.first { pointInPolygon(p.x, p.z, $0.polygon) }?.id }
        let STEP = 0.1
        var current = roomOf(points[0])
        for k in 1..<points.count {
            let a = points[k - 1], b = points[k], len = dist(a, b)
            var s = STEP
            while s <= len + 1e-9 {
                let t = min(1, s / len)
                let here = roomOf(XZ(x: a.x + (b.x - a.x) * t, z: a.z + (b.z - a.z) * t))
                if here != current {
                    if let h = here, let room = rooms.first(where: { $0.id == h }) {
                        middle.append(Instruction(kind: .enter, at: cumulative[k - 1] + t * len, waypoint: k - 1,
                                                  text: "Enter \(room.label)", angle: nil))
                    }
                    current = here
                }
                s += STEP
            }
        }
    }
    middle.sort { $0.at < $1.at }
    out.append(contentsOf: middle)
    out.append(Instruction(kind: .arrive, at: cumulative[points.count - 1], waypoint: points.count - 1,
                           text: "Arrive at \(destLabel)", angle: nil))
    return out
}

extension NavGraph {
    /// Cells whose closed square touches the segment (exact, conservative traversal; viewer segmentCells).
    public func segmentCells(_ x0: Double, _ z0: Double, _ x1: Double, _ z1: Double, _ visit: (Int, Int) -> Bool) -> Bool {
        let cs = cellSize
        let u0 = (x0 - originX) / cs, v0 = (z0 - originZ) / cs, u1 = (x1 - originX) / cs, v1 = (z1 - originZ) / cs
        let umin = min(u0, u1), umax = max(u0, u1)
        var c = Int(umin.rounded(.up)) - 1
        while c <= Int(umax.rounded(.down)) {
            let a = max(Double(c), umin), b = min(Double(c + 1), umax)
            if a <= b {
                var va: Double, vb: Double
                if u1 == u0 { va = v0; vb = v1 } else {
                    va = v0 + ((a - u0) / (u1 - u0)) * (v1 - v0)
                    vb = v0 + ((b - u0) / (u1 - u0)) * (v1 - v0)
                }
                let vmin = min(va, vb), vmax = max(va, vb)
                var r = Int(vmin.rounded(.up)) - 1
                while r <= Int(vmax.rounded(.down)) {
                    if !visit(c, r) { return false }
                    r += 1
                }
            }
            c += 1
        }
        return true
    }

    /// WEB-9 connector: the 9 footprint points swept straight from `from` to `to` touch only walkable in-grid cells.
    public func connectorClear(_ from: XZ, _ to: XZ) -> Bool {
        let r = params.agentRadius
        let ok: (Int, Int) -> Bool = { c, row in c >= 0 && row >= 0 && c < self.width && row < self.height && self.walkable[row * self.width + c] == 1 }
        for (ox, oz) in [(0.0, 0.0)] + RING.map({ ($0.0 * r, $0.1 * r) }) {
            if !segmentCells(from.x + ox, from.z + oz, to.x + ox, to.z + oz, ok) { return false }
        }
        return true
    }

    public enum Snap: Equatable { case ok(StartConnector, tried: Int), noStart, invalidStart(tried: Int) }

    /// Route start (WEB-9): safe cells within START_SNAP by distance then index; the first with a clear connector.
    public func snapStart(_ from: XZ) -> Snap {
        let cs = cellSize
        let reach = Int((START_SNAP / cs).rounded(.up)) + 1
        let c0 = Int(((from.x - originX) / cs).rounded(.down)), r0 = Int(((from.z - originZ) / cs).rounded(.down))
        var cand: [(Double, Int)] = []
        let rLo = max(0, r0 - reach), rHi = min(height - 1, r0 + reach), cLo = max(0, c0 - reach), cHi = min(width - 1, c0 + reach)
        if rLo > rHi || cLo > cHi { return .noStart }
        for r in rLo...rHi {
            for c in cLo...cHi {
                let i = r * width + c
                if safeMask[i] != 1 { continue }
                let d = dist(from, cellCentre(i))
                if d <= START_SNAP { cand.append((d, i)) }
            }
        }
        if cand.isEmpty { return .noStart }
        cand.sort { $0.0 != $1.0 ? $0.0 < $1.0 : $0.1 < $1.1 }
        var tried = 0
        for (d, i) in cand {
            tried += 1
            let to = cellCentre(i)
            if connectorClear(from, to) { return .ok(StartConnector(from: from, to: to, cell: i, length: d), tried: tried) }
        }
        return .invalidStart(tried: tried)
    }

    public func planRoute(from: XZ, to: XZ, destinationId: String?, destinationLabel: String, rooms: [RoomArea] = []) -> RoutePlan {
        let connector: StartConnector
        switch snapStart(from) {
        case .ok(let c, _): connector = c
        case .noStart: return .none(.noStart)
        case .invalidStart: return .none(.invalidStart)
        }
        let goal = cellAt(x: to.x, z: to.z)
        if goal < 0 { return .none(.noGoal) }
        let res = findPath(start: connector.cell, goal: goal)
        guard res.status == .ok, let path = res.path, let cost = res.cost else {
            return .none(RouteStatus(rawValue: res.status.rawValue) ?? .unreachable)
        }
        let kept = smoothPath(path)
        precondition(polylineSafe(kept), "smoothing produced an unsafe segment")
        let centres = kept.map { cellCentre($0) }
        let points = dist(from, centres[0]) < 0.01 ? centres : [from] + centres
        var cumulative = [0.0]
        for k in 1..<max(points.count, 1) where k < points.count { cumulative.append(cumulative[k - 1] + dist(points[k - 1], points[k])) }
        let distance = cumulative.last ?? 0
        return .route(Route(start: from, end: points.last ?? from, destinationId: destinationId, destinationLabel: destinationLabel,
                            cells: path, kept: kept, points: points, cumulative: cumulative, distance: distance,
                            eta: distance / WALK_SPEED, cost: cost,
                            instructions: buildInstructions(points, cumulative, destLabel: destinationLabel, rooms: rooms),
                            connector: connector))
    }
}

public struct RouteProgress: Equatable {
    public let offRoute: Double, along: Double, segment: Int, remaining: Double, eta: Double
    public let next: Instruction, toNext: Double
}

/// Closest point on the route polyline, distance off the route, distance and ETA left, next instruction.
public func progress(_ route: Route, _ pos: XZ) -> RouteProgress {
    var bestOff = Double.infinity, bestAlong = 0.0, bestSeg = 0
    let P = route.points
    for k in 1..<max(P.count, 1) where k < P.count {
        let a = P[k - 1], b = P[k]
        let vx = b.x - a.x, vz = b.z - a.z, len2 = vx * vx + vz * vz
        let t = len2 > 0 ? max(0, min(1, ((pos.x - a.x) * vx + (pos.z - a.z) * vz) / len2)) : 0
        let qx = a.x + vx * t, qz = a.z + vz * t
        let d = hypot(pos.x - qx, pos.z - qz)
        if d < bestOff { bestOff = d; bestAlong = route.cumulative[k - 1] + t * len2.squareRoot(); bestSeg = k - 1 }
    }
    let remaining = max(0, route.distance - bestAlong) + bestOff
    let next = route.instructions.first { $0.kind != .start && $0.at > bestAlong + 0.05 } ?? route.instructions[route.instructions.count - 1]
    return RouteProgress(offRoute: bestOff, along: bestAlong, segment: bestSeg, remaining: remaining,
                         eta: remaining / WALK_SPEED, next: next, toNext: max(0, next.at - bestAlong))
}
