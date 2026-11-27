// M8: the native navigation engine (NammaNavigation) reproduces the shared fixtures EXACTLY (cell path, binary64
// cost, path length, reachability), the clearance/safety values, the step-rule table, and the WEB-9/WEB-10 route
// rules — the same results the viewer (Vitest) and the pipeline (pytest) produce.
import Foundation
import Testing
import NammaCore
@testable import NammaNavigation

struct LoadedNavFixture {
    let fx: [String: Any]
    let graph: NavGraph

    init(_ name: String) throws {
        fx = try Repo.json("shared/fixtures/navigation/\(name).json") as! [String: Any]
        let g = fx["grid"] as! [String: Any]
        let width = g["width"] as! Int, height = g["height"] as! Int
        let cs = (g["cellSize"] as! NSNumber).doubleValue
        let ox = (g["originX"] as! NSNumber).doubleValue, oz = (g["originZ"] as! NSNumber).doubleValue
        let rows = fx["rows"] as! [String]
        let walk: [UInt8] = rows.flatMap { $0.map { $0 == "." ? UInt8(1) : 0 } }
        let p = fx["params"] as! [String: Any]
        let params = NavConfig(agentRadius: (p["agentRadius"] as! NSNumber).doubleValue, clearance: (p["clearance"] as! NSNumber).doubleValue,
                               maxRise: (p["maxRise"] as! NSNumber).doubleValue, riseWindow: (p["riseWindow"] as! NSNumber).doubleValue,
                               clearanceWeight: (p["clearanceWeight"] as! NSNumber).doubleValue, heightWeight: (p["heightWeight"] as! NSNumber).doubleValue)
        var heights = HeightField(values: nil)
        if let h = fx["height"] as? [String: Any], let hv = fx["heightValues"] as? [String] {
            heights = HeightField(values: hv.flatMap { $0.split(separator: " ").map { UInt8($0)! } },
                                  origin: (h["origin"] as! NSNumber).doubleValue, step: (h["step"] as! NSNumber).doubleValue)
        }
        var stairs: [UInt8]? = nil
        if let e = fx["edits"] as? [String: Any], let st = e["stairs"] as? [[String: Any]] {
            stairs = rectMask(width: width, height: height, cellSize: cs, originX: ox, originZ: oz,
                              rects: st.map { ($0["rect"] as! [NSNumber]).map(\.doubleValue) })
        }
        graph = NavGraph(width: width, height: height, cellSize: cs, originX: ox, originZ: oz, walkable: walk,
                         heights: heights, stairs: stairs, params: params)
    }
}

private let pathFixtures: [String] = {
    guard let idx = try? Repo.json("shared/fixtures/navigation/index.json") as? [String: Any] else { return [] }
    return idx["paths"] as! [String]
}()

@Suite("M8 native A*: exact shared-fixture parity")
struct NativeAStarParity {
    @Test func everyFixtureIsCovered() { #expect(pathFixtures.count == 19) }

    @Test(arguments: pathFixtures)
    func reproducesTheExpectedPathCostAndLength(_ name: String) throws {
        let f = try LoadedNavFixture(name)
        let g = f.graph
        let s = f.fx["start"] as! [String: Int], goal = f.fx["goal"] as! [String: Int]
        let res = g.findPath(start: s["row"]! * g.width + s["col"]!, goal: goal["row"]! * g.width + goal["col"]!)
        let exp = f.fx["expected"] as! [String: Any]
        if exp["reachable"] as! Bool {
            #expect(res.status == .ok, "\(name): \(res.status)")
            let want = (exp["path"] as! [[Int]]).map { $0[1] * g.width + $0[0] }
            #expect(res.path == want, "\(name): path differs")
            #expect(res.cost == (exp["cost"] as! NSNumber).doubleValue, "\(name): cost \(String(describing: res.cost)) vs \(exp["cost"]!)")
            if let p = res.path {
                var len = 0.0
                for (a, b) in zip(p, p.dropFirst()) { len += (a % g.width != b % g.width && a / g.width != b / g.width) ? g.diag : g.orth }
                #expect(abs(len - (exp["length"] as! NSNumber).doubleValue) < 1e-9, "\(name): length")
            }
        } else {
            #expect(res.status != .ok, "\(name) must be unreachable")
        }
    }

    @Test func clearanceAndSafetyValuesMatchTheFixture() throws {
        let f = try LoadedNavFixture("clearance-values")
        for c in f.fx["cases"] as! [[String: Any]] {
            let i = (c["row"] as! Int) * f.graph.width + (c["col"] as! Int)
            #expect(abs(f.graph.clearance[i] - (c["clearance"] as! NSNumber).doubleValue) < 1e-12, "clearance at \(c)")
            #expect((f.graph.safeMask[i] == 1) == (c["safe"] as! Bool), "safe at \(c)")
            #expect((f.graph.walkable[i] == 1 && f.graph.clearance[i] >= f.graph.params.clearance - NAV_EPS) == (c["approachOk"] as! Bool))
        }
    }

    @Test func stepRuleTableMatches() throws {
        let fx = try Repo.json("shared/fixtures/height/step-rule.json") as! [String: Any]
        let p = fx["params"] as! [String: Any]
        let cs = (p["cellSize"] as! NSNumber).doubleValue
        for e in fx["edges"] as! [[String: Any]] {
            let ok = stepAllowed(dvAbs: abs(e["dv"] as! Int), step: (p["step"] as! NSNumber).doubleValue,
                                 length: (e["diagonal"] as! Bool) ? cs * 2.0.squareRoot() : cs,
                                 bothStairs: (e["fromStairs"] as! Bool) && (e["toStairs"] as! Bool),
                                 maxRise: (p["maxRise"] as! NSNumber).doubleValue, riseWindow: (p["riseWindow"] as! NSNumber).doubleValue)
            #expect(ok == (e["allowed"] as! Bool), "\(e["case"]!)")
        }
    }
}

@Suite("M8 native routes: WEB-9 start, WEB-10 footprint, smoothing, instructions, progress")
struct NativeRoutes {
    func open(_ w: Int = 60, _ h: Int = 40, blocked: (Int, Int) -> Bool = { _, _ in false }) -> NavGraph {
        var walk = [UInt8](repeating: 1, count: w * h)
        for r in 0..<h { for c in 0..<w where blocked(c, r) { walk[r * w + c] = 0 } }
        return NavGraph(width: w, height: h, cellSize: 0.05, originX: 0, originZ: 0, walkable: walk)
    }

    @Test func plansAroundAPillarWithInstructionsAndEta() {
        let g = open(blocked: { c, r in (25...34).contains(c) && (12...27).contains(r) })
        guard case .route(let route) = g.planRoute(from: XZ(x: 0.5, z: 1.0), to: XZ(x: 2.6, z: 1.0), destinationId: "d", destinationLabel: "Desk") else {
            Issue.record("no route"); return
        }
        #expect(route.distance > 2.1 && abs(route.eta - route.distance / 1.2) < 1e-12)
        #expect(route.instructions.first?.kind == .start && route.instructions.last?.kind == .arrive)
        #expect(g.polylineSafe(route.kept))
        for i in route.cells { #expect(g.footprintClear(x: g.cellCentre(i).x, z: g.cellCentre(i).z)) }
        let pr = progress(route, XZ(x: 0.5, z: 1.0))
        #expect(pr.offRoute < 1e-9 && abs(pr.remaining - route.distance) < 1e-9)
    }

    @Test func startSnapNeverCrossesAWall() {
        // a wall at column 20; the player stands just behind it, the nearest safe cell is on the other side
        let g = open(blocked: { c, _ in c == 20 })
        if case .ok(let conn, _) = g.snapStart(XZ(x: 0.98, z: 1.0)) {
            #expect(conn.to.x < 1.0, "connector crossed the wall to \(conn.to.x)")
        }
        #expect(g.snapStart(XZ(x: 10, z: 10)) == .noStart)
    }

    @Test func unreachableAndOffGridDestinationsAreReported() {
        let g = open(blocked: { c, _ in c == 30 })
        #expect(g.planRoute(from: XZ(x: 0.5, z: 1), to: XZ(x: 2.5, z: 1), destinationId: nil, destinationLabel: "x") == .none(.unreachable))
        #expect(g.planRoute(from: XZ(x: 0.5, z: 1), to: XZ(x: 50, z: 1), destinationId: nil, destinationLabel: "x") == .none(.noGoal))
    }

    @Test func turnTextAndFormatting() {
        #expect(turnText(90) == "Turn right" && turnText(-40) == "Bear left" && turnText(170) == "Turn sharply right")
        #expect(formatDistance(3.26) == "3.3 m" && formatDistance(12.4) == "12 m" && formatEta(0.2) == "1 s" && formatEta(130) == "2 min")
    }
}
