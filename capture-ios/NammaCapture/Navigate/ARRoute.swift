// AR route guidance (Architecture 6.1 Navigate/ARRoute.swift; M8). Pure logic and geometry; the app's RealityKit view
// turns the geometry into entities. The same A* as the web (AStar.swift) runs in the scene frame:
//
//   live ARKit camera --(Relocalizer: sceneFromArkit)--> scene position --> route / progress / instructions
//   route polyline (scene) --(floor heights, resampled 0.1 m)--> ribbon + chevrons + destination pin --(arkitFromScene)--> AR
//
// Replanning [A 5.7]: when more than 1.5 m off the route, and every 1 s while guiding (re-planned routes keep the
// same destination; the shown route changes only when the new one differs). Arrival within ARRIVAL_RADIUS of the
// approach point. No guidance without a trusted alignment (Relocalizer.guidanceAllowed) or while tracking is not normal.
import Foundation
import simd

public let AR_OFF_ROUTE_M = 1.5          // [A 5.7] replan when further off the route
public let AR_REPLAN_INTERVAL_S = 1.0    // [A 5.7] and at this cadence
public let ARRIVAL_RADIUS_M = 0.4        // (P) as the web (WEB-2)

public struct Destination: Equatable {
    public let id: String, label: String
    public let approach: XZ
    public init(id: String, label: String, approach: XZ) { self.id = id; self.label = label; self.approach = approach }
}

public struct GuidanceStatus: Equatable {
    public let instruction: String
    public let toNextM: Double
    public let remainingM: Double
    public let etaS: Double
    public let offRouteM: Double
    public let approximate: Bool
}

public enum GuidanceState: Equatable {
    case needsLocalisation(String)
    case paused(String)
    case guiding(GuidanceStatus)
    case arrived(String)
    case failed(String)
}

public final class GuidanceSession {
    public let graph: NavGraph
    public let destination: Destination
    public let rooms: [RoomArea]
    public private(set) var route: Route?
    public private(set) var state: GuidanceState = .needsLocalisation("Localising…")
    public private(set) var routeVersion = 0
    public private(set) var replans = 0
    private var lastPlan = -Double.infinity

    public init(graph: NavGraph, destination: Destination, rooms: [RoomArea] = []) {
        self.graph = graph; self.destination = destination; self.rooms = rooms
    }

    /// One update from the live session. cameraArkit: ARFrame.camera.transform.
    @discardableResult
    public func update(cameraArkit: simd_double4x4, relocalizer: Relocalizer, time: Double) -> GuidanceState {
        guard let a = relocalizer.alignment else {
            if case .unresolved(let why) = relocalizer.state { state = .needsLocalisation(why) }
            return state
        }
        if case .paused(_, let why) = relocalizer.state { state = .paused(why); return state }
        guard relocalizer.guidanceAllowed else {
            state = .needsLocalisation(a.notes.first ?? "Localisation not reliable enough for guidance: look at a marker")
            return state
        }
        let p = transformPoint(a.sceneFromArkit, SIMD3(cameraArkit.columns.3.x, cameraArkit.columns.3.y, cameraArkit.columns.3.z))
        let here = XZ(x: p.x, z: p.z)
        if hypot(here.x - destination.approach.x, here.z - destination.approach.z) <= ARRIVAL_RADIUS_M {
            state = .arrived("You have arrived at \(destination.label)")
            return state
        }
        let off = route.map { progress($0, here).offRoute } ?? .infinity
        // replan at the 1 s cadence (which also covers being more than 1.5 m off the route, WEB-3 rate limit)
        if route == nil || time - lastPlan >= AR_REPLAN_INTERVAL_S {
            lastPlan = time
            switch graph.planRoute(from: here, to: destination.approach, destinationId: destination.id,
                                   destinationLabel: destination.label, rooms: rooms) {
            case .route(let r):
                if route.map({ $0.cells != r.cells }) ?? true { route = r; routeVersion += 1 }
                replans += 1
            case .none(let why):
                // keep a usable route through a momentary failure (e.g. one frame inside a wall cell) unless lost
                if route == nil || off > AR_OFF_ROUTE_M {
                    route = nil
                    state = .failed(message(why))
                    return state
                }
            }
        }
        guard let r = route else { state = .failed("No route"); return state }
        let pr = progress(r, here)
        let approx: Bool = { if case .userAssisted = a.method { return true } else { return a.confidence < .high && a.residualM == nil } }()
        state = .guiding(GuidanceStatus(instruction: pr.next.text, toNextM: pr.toNext, remainingM: pr.remaining,
                                        etaS: pr.eta, offRouteM: pr.offRoute, approximate: approx))
        return state
    }

    private func message(_ s: RouteStatus) -> String {
        switch s {
        case .noStart: return "You are not on a walkable part of the map (no safe floor within 1 m): move into the open and relocalise"
        case .invalidStart: return "No safe way from where you stand: step away from the wall or obstacle"
        case .unreachable: return "\(destination.label) cannot be reached from here on foot"
        case .noGoal: return "\(destination.label) lies outside the map"
        case .unsafeStart, .unsafeGoal: return "No safe route (\(s.rawValue))"
        case .ok: return ""
        }
    }
}

// --- geometry (scene frame -> ARKit frame) ------------------------------------------------------------------------------

public struct RouteMesh: Equatable {
    public var positions: [SIMD3<Float>] = []
    public var indices: [UInt32] = []
}

public struct Chevron: Equatable {
    public let position: SIMD3<Float>
    public let yaw: Float          // rotation about +Y in the ARKit frame
}

public struct RouteGeometry: Equatable {
    public let ribbon: RouteMesh
    public let chevrons: [Chevron]
    public let destination: SIMD3<Float>
}

/// Resample the route every `step` metres and lift each sample onto its floor (ramps, stairs: never through them).
public func floorFollowPoints(_ pts: [XZ], floorAt: (Double, Double) -> Double, step: Double = 0.1) -> [SIMD3<Double>] {
    var out: [SIMD3<Double>] = []
    for (k, b) in pts.enumerated() {
        if k > 0 {
            let a = pts[k - 1], len = hypot(b.x - a.x, b.z - a.z), n = max(1, Int((len / step).rounded(.up)))
            for i in 1..<n {
                let x = a.x + (b.x - a.x) * Double(i) / Double(n), z = a.z + (b.z - a.z) * Double(i) / Double(n)
                out.append(SIMD3(x, floorAt(x, z), z))
            }
        }
        out.append(SIMD3(b.x, floorAt(b.x, b.z), b.z))
    }
    return out
}

/// Ribbon (0.22 m wide, 2.5 cm above the floor), chevrons every 0.8 m and the destination pin, in ARKit coordinates.
public func routeGeometry(_ route: Route, graph: NavGraph, arkitFromScene: simd_double4x4, width: Double = 0.22,
                          lift: Double = 0.025) -> RouteGeometry {
    let pts = floorFollowPoints(route.points, floorAt: { graph.floorAt(x: $0, z: $1) })
    func ar(_ p: SIMD3<Double>) -> SIMD3<Float> { SIMD3<Float>(transformPoint(arkitFromScene, p)) }
    var mesh = RouteMesh()
    let h = width / 2
    for (i, b) in pts.enumerated() {
        let a = pts[max(0, i - 1)], c = pts[min(pts.count - 1, i + 1)]
        var d = SIMD2(c.x - a.x, c.z - a.z)
        if simd_length(d) < 1e-9 { d = SIMD2(1, 0) }
        d = simd_normalize(d)
        let n = SIMD2(-d.y, d.x)
        mesh.positions.append(ar(SIMD3(b.x + n.x * h, b.y + lift, b.z + n.y * h)))
        mesh.positions.append(ar(SIMD3(b.x - n.x * h, b.y + lift, b.z - n.y * h)))
        if i > 0 {
            let k = UInt32(2 * (i - 1))
            mesh.indices += [k, k + 1, k + 2, k + 1, k + 3, k + 2]
        }
    }
    var chev: [Chevron] = []
    let yawOffset = atan2(arkitFromScene.columns.0.z, arkitFromScene.columns.0.x)   // scene -> ARKit heading change
    for k in 1..<max(route.points.count, 1) where k < route.points.count {
        let a = route.points[k - 1], b = route.points[k], len = hypot(b.x - a.x, b.z - a.z)
        guard len > 1e-6 else { continue }
        var s = 0.4
        while s < len - 0.2 {
            let x = a.x + (b.x - a.x) * s / len, z = a.z + (b.z - a.z) * s / len
            let yawScene = atan2(-(b.x - a.x), -(b.z - a.z))
            chev.append(Chevron(position: ar(SIMD3(x, graph.floorAt(x: x, z: z) + lift + 0.002, z)),
                                yaw: Float(yawScene - yawOffset)))
            s += 0.8
        }
    }
    let e = route.points.last ?? route.end
    return RouteGeometry(ribbon: mesh, chevrons: chev, destination: ar(SIMD3(e.x, graph.floorAt(x: e.x, z: e.z), e.z)))
}

/// Eases alignment updates so the drawn route does not jump: small corrections (< snapM) are blended over time,
/// large ones (a new marker, a relocalisation) are applied at once.
public struct TransformSmoother {
    public private(set) var current: simd_double4x4?
    public var snapM = 0.20, rate = 6.0
    public init() {}
    public mutating func update(target: simd_double4x4, dt: Double) -> simd_double4x4 {
        guard let c = current else { current = target; return target }
        let dp = simd_length(SIMD3(target.columns.3.x - c.columns.3.x, target.columns.3.y - c.columns.3.y, target.columns.3.z - c.columns.3.z))
        if dp > snapM { current = target; return target }
        let a = min(1, dt * rate)
        let yc = atan2(c.columns.0.z, c.columns.0.x), yt = atan2(target.columns.0.z, target.columns.0.x)
        var dy = yt - yc
        while dy > Double.pi { dy -= 2 * Double.pi }
        while dy < -Double.pi { dy += 2 * Double.pi }
        let y = yc + dy * a, cs = cos(y), sn = sin(y)
        let t = SIMD3(c.columns.3.x, c.columns.3.y, c.columns.3.z) * (1 - a) + SIMD3(target.columns.3.x, target.columns.3.y, target.columns.3.z) * a
        let m = simd_double4x4(columns: (SIMD4(cs, 0, sn, 0), SIMD4(0, 1, 0, 0), SIMD4(-sn, 0, cs, 0), SIMD4(t, 1)))
        current = m
        return m
    }
}
