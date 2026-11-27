// Deterministic 2.5D grid A* for AR navigation (Architecture 5.7, RULES.md R0-R11, D-NAV / D-HEIGHT; M8).
// An exact port of viewer/src/nav/{clearance,astar,smooth}.js: the same clearance transform, safe set, WEB-10
// footprint, edge rule, cost, octile heuristic, (f, h, index) open-set order, strict g updates, never-reopened closed
// cells, neighbour order and line-of-sight smoothing, all in IEEE-754 binary64 with the same expression order. The
// shared fixtures (shared/fixtures/navigation) pin the result: web and AR produce the same cell path and cost.
import Foundation

public struct NavConfig: Equatable {
    public var agentRadius = 0.25, clearance = 0.30, maxRise = 0.18, riseWindow = 0.30
    public var clearanceWeight = 0.5, heightWeight = 2.0
    public init() {}
    public init(agentRadius: Double, clearance: Double, maxRise: Double, riseWindow: Double,
                clearanceWeight: Double = 0.5, heightWeight: Double = 2.0) {
        self.agentRadius = agentRadius; self.clearance = clearance; self.maxRise = maxRise
        self.riseWindow = riseWindow; self.clearanceWeight = clearanceWeight; self.heightWeight = heightWeight
    }
}

public struct XZ: Equatable, Codable {
    public var x: Double, z: Double
    public init(x: Double, z: Double) { self.x = x; self.z = z }
}

/// R4 neighbour order (dcol, drow).
public let NEIGHBOURS: [(Int, Int)] = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]
/// The 8 footprint points of the agent circle (collision.js RING; cos/sin of k*pi/4).
public let RING: [(Double, Double)] = (0..<8).map { (cos(Double($0) * Double.pi / 4), sin(Double($0) * Double.pi / 4)) }

/// Exact squared distance (in cells) to the nearest non-walkable cell centre; the ring outside the grid is blocked
/// (R1). Felzenszwalb-Huttenlocher, identical arithmetic to viewer/src/nav/clearance.js.
public func squaredDistanceField(width: Int, height: Int, walkable: [UInt8]) -> [Double] {
    let W = width + 2, H = height + 2
    let BIG = 1e15
    var g = [Double](repeating: 0, count: W * H)
    for r in 0..<H {
        for c in 0..<W {
            let inside = r > 0 && c > 0 && r <= height && c <= width
            g[r * W + c] = inside && walkable[(r - 1) * width + (c - 1)] == 1 ? BIG : 0
        }
    }
    let n = max(W, H)
    var f = [Double](repeating: 0, count: n), out = [Double](repeating: 0, count: n)
    var z = [Double](repeating: 0, count: n + 1), v = [Int](repeating: 0, count: n)
    func dt1d(_ count: Int) {
        var k = 0
        v[0] = 0; z[0] = -Double.infinity; z[1] = Double.infinity
        if count > 1 {
            for q in 1..<count {
                let qd = Double(q)
                var s = (f[q] + qd * qd - (f[v[k]] + Double(v[k]) * Double(v[k]))) / (2 * qd - 2 * Double(v[k]))
                while s <= z[k] {
                    k -= 1
                    s = (f[q] + qd * qd - (f[v[k]] + Double(v[k]) * Double(v[k]))) / (2 * qd - 2 * Double(v[k]))
                }
                k += 1; v[k] = q; z[k] = s; z[k + 1] = Double.infinity
            }
        }
        k = 0
        for q in 0..<count {
            while z[k + 1] < Double(q) { k += 1 }
            let d = Double(q - v[k])
            out[q] = d * d + f[v[k]]
        }
    }
    for c in 0..<W {
        for r in 0..<H { f[r] = g[r * W + c] }
        dt1d(H)
        for r in 0..<H { g[r * W + c] = out[r] }
    }
    for r in 0..<H {
        for c in 0..<W { f[c] = g[r * W + c] }
        dt1d(W)
        for c in 0..<W { g[r * W + c] = out[c] }
    }
    var d2 = [Double](repeating: 0, count: width * height)
    for r in 0..<height { for c in 0..<width { d2[r * width + c] = g[(r + 1) * W + (c + 1)] } }
    return d2
}

public enum PathStatus: String, Equatable { case ok, unsafeStart = "unsafe-start", unsafeGoal = "unsafe-goal", unreachable }

public struct PathResult: Equatable {
    public let status: PathStatus
    public let path: [Int]?
    public let cost: Double?
    public let expanded: Int
}

/// The navigation graph for one effective grid (build once per installed scene).
public final class NavGraph {
    public let width: Int, height: Int
    public let cellSize: Double, originX: Double, originZ: Double
    public let params: NavConfig
    public let walkable: [UInt8]
    public let clearance: [Double]
    public let safeMask: [UInt8]
    public let footprint: [UInt8]
    public let heights: HeightField
    public let stairs: [UInt8]
    public let orth: Double, diag: Double

    public init(width: Int, height: Int, cellSize: Double, originX: Double, originZ: Double, walkable: [UInt8],
                heights: HeightField = HeightField(values: nil), stairs: [UInt8]? = nil, params: NavConfig = NavConfig()) {
        precondition(walkable.count == width * height, "walkable size does not match the grid")
        self.width = width; self.height = height; self.cellSize = cellSize; self.originX = originX; self.originZ = originZ
        self.params = params; self.walkable = walkable; self.heights = heights
        self.stairs = stairs ?? [UInt8](repeating: 0, count: width * height)
        let d2 = squaredDistanceField(width: width, height: height, walkable: walkable)
        var cl = [Double](repeating: 0, count: d2.count), safe = [UInt8](repeating: 0, count: d2.count)
        for i in 0..<d2.count {
            cl[i] = walkable[i] == 1 ? cellSize * d2[i].squareRoot() : 0
            safe[i] = walkable[i] == 1 && cl[i] > params.agentRadius + NAV_EPS ? 1 : 0
        }
        clearance = cl; safeMask = safe
        orth = cellSize; diag = cellSize * 2.0.squareRoot()
        var fp = [UInt8](repeating: 0, count: d2.count)
        for i in 0..<d2.count where safe[i] == 1 {
            let c = i % width, r = (i - c) / width
            fp[i] = Self.footprintClear(width: width, height: height, cellSize: cellSize, originX: originX,
                                        originZ: originZ, walkable: walkable, radius: params.agentRadius,
                                        x: originX + (Double(c) + 0.5) * cellSize, z: originZ + (Double(r) + 0.5) * cellSize) ? 1 : 0
        }
        footprint = fp
    }

    /// WEB-10 (M7): the one footprint rule every consumer shares: the centre and the 8 RING points at the agent
    /// radius lie in walkable cells (viewer astar.js footprintClear; the AR walker's collision model too).
    public func footprintClear(x: Double, z: Double) -> Bool {
        Self.footprintClear(width: width, height: height, cellSize: cellSize, originX: originX, originZ: originZ,
                            walkable: walkable, radius: params.agentRadius, x: x, z: z)
    }

    static func footprintClear(width: Int, height: Int, cellSize: Double, originX: Double, originZ: Double,
                               walkable: [UInt8], radius: Double, x: Double, z: Double) -> Bool {
        func inside(_ px: Double, _ pz: Double) -> Bool {
            let c = Int(((px - originX) / cellSize).rounded(.down)), r = Int(((pz - originZ) / cellSize).rounded(.down))
            return c >= 0 && r >= 0 && c < width && r < height && walkable[r * width + c] == 1
        }
        if !inside(x, z) { return false }
        for (cx, cz) in RING where !inside(x + cx * radius, z + cz * radius) { return false }
        return true
    }

    public func isSafe(_ c: Int, _ r: Int) -> Bool {
        c >= 0 && r >= 0 && c < width && r < height && safeMask[r * width + c] == 1
    }

    /// R2 (both safe) + R4 (no corner cutting) + WEB-10 footprint (centres and half-cell substep) + R8 (step rule).
    public func edgeAllowed(_ a: Int, _ b: Int) -> Bool {
        let w = width
        let ac = a % w, ar = (a - ac) / w, bc = b % w, br = (b - bc) / w
        let dc = bc - ac, dr = br - ar
        if max(abs(dc), abs(dr)) != 1 { return false }
        if !isSafe(bc, br) || !isSafe(ac, ar) { return false }
        let diagonal = dc != 0 && dr != 0
        if diagonal && !(isSafe(ac + dc, ar) && isSafe(ac, ar + dr)) { return false }
        if footprint[a] != 1 || footprint[b] != 1 { return false }
        let cs = cellSize
        if !footprintClear(x: originX + (Double(ac) + 0.5 + Double(dc) / 2) * cs, z: originZ + (Double(ar) + 0.5 + Double(dr) / 2) * cs) {
            return false
        }
        return stepAllowed(dvAbs: heights.dv(a, b), step: heights.step, length: diagonal ? diag : orth,
                           bothStairs: stairs[a] == 1 && stairs[b] == 1, maxRise: params.maxRise, riseWindow: params.riseWindow)
    }

    /// R5: L * (1 + clearanceWeight / min(clearance(a), clearance(b))) + heightWeight * (abs(dv) * step).
    public func edgeCost(_ a: Int, _ b: Int) -> Double {
        let w = width
        let diagonal = a % w != b % w && a / w != b / w
        let length = diagonal ? diag : orth
        let ce = min(clearance[a], clearance[b])
        return length * (1.0 + params.clearanceWeight / ce) + params.heightWeight * (Double(heights.dv(a, b)) * heights.step)
    }

    /// R6 octile heuristic.
    public func heuristic(_ a: Int, _ goal: Int) -> Double {
        let w = width
        let dx = abs(a % w - goal % w), dy = abs(a / w - goal / w)
        return Double(max(dx, dy) - min(dx, dy)) * orth + Double(min(dx, dy)) * diag
    }

    public func cellCentre(_ i: Int) -> XZ {
        let c = i % width, r = (i - c) / width
        return XZ(x: originX + (Double(c) + 0.5) * cellSize, z: originZ + (Double(r) + 0.5) * cellSize)
    }

    public func cellAt(x: Double, z: Double) -> Int {
        let c = Int(((x - originX) / cellSize).rounded(.down)), r = Int(((z - originZ) / cellSize).rounded(.down))
        return c >= 0 && r >= 0 && c < width && r < height ? r * width + c : -1
    }

    /// Floor height under (x, z) (0 outside the grid / flat scenes).
    public func floorAt(x: Double, z: Double) -> Double {
        let i = cellAt(x: x, z: z)
        return i >= 0 ? heights.height(i) : 0
    }

    /// Deterministic A* (R7): open set by (f, h, index); g and parent replaced only by a strictly lower g; closed
    /// cells never reopened; unsafe start or goal -> no path.
    public func findPath(start: Int, goal: Int) -> PathResult {
        if safeMask[start] != 1 { return PathResult(status: .unsafeStart, path: nil, cost: nil, expanded: 0) }
        if safeMask[goal] != 1 { return PathResult(status: .unsafeGoal, path: nil, cost: nil, expanded: 0) }
        let n = width * height
        var gScore = [Double](repeating: Double.infinity, count: n)
        var parent = [Int](repeating: -1, count: n)
        var closed = [Bool](repeating: false, count: n)
        var open = OpenSet()
        gScore[start] = 0.0
        let h0 = heuristic(start, goal)
        open.push(f: 0.0 + h0, h: h0, i: start)
        var expanded = 0
        while open.count > 0 {
            let cur = open.pop()
            if closed[cur] { continue }
            if cur == goal {
                var path: [Int] = []
                var k = cur
                while k != -1 { path.append(k); k = parent[k] }
                return PathResult(status: .ok, path: path.reversed(), cost: gScore[cur], expanded: expanded)
            }
            closed[cur] = true
            expanded += 1
            let c = cur % width, r = (cur - c) / width
            for (dc, dr) in NEIGHBOURS {
                let nc = c + dc, nr = r + dr
                if nc < 0 || nr < 0 || nc >= width || nr >= height { continue }
                let nb = nr * width + nc
                if !edgeAllowed(cur, nb) || closed[nb] { continue }
                let ng = gScore[cur] + edgeCost(cur, nb)
                if ng < gScore[nb] {
                    gScore[nb] = ng
                    parent[nb] = cur
                    let hn = heuristic(nb, goal)
                    open.push(f: ng + hn, h: hn, i: nb)
                }
            }
        }
        return PathResult(status: .unreachable, path: nil, cost: nil, expanded: expanded)
    }

    /// Every cell reachable from `start` through legal edges.
    public func reachableFrom(_ start: Int) -> [Bool] {
        var seen = [Bool](repeating: false, count: width * height)
        if safeMask[start] != 1 { return seen }
        var stack = [start]
        seen[start] = true
        while let cur = stack.popLast() {
            let c = cur % width, r = (cur - c) / width
            for (dc, dr) in NEIGHBOURS {
                let nc = c + dc, nr = r + dr
                if nc < 0 || nr < 0 || nc >= width || nr >= height { continue }
                let nb = nr * width + nc
                if !seen[nb] && edgeAllowed(cur, nb) { seen[nb] = true; stack.append(nb) }
            }
        }
        return seen
    }

    /// Nearest accepted cell by centre distance, then lowest index (viewer nearestCell), within maxDist metres.
    public func nearestCell(x: Double, z: Double, maxDist: Double = .infinity, accept: (Int) -> Bool) -> Int {
        let cs = cellSize
        let c0 = Int(((x - originX) / cs).rounded(.down)), r0 = Int(((z - originZ) / cs).rounded(.down))
        let ringCap = Double(max(width, height) + abs(c0) + abs(r0))
        let maxRing = Int(min((maxDist / cs).rounded(.up) + 1, ringCap))
        var best = -1, bestD = Double.infinity
        var ring = 0
        while ring <= maxRing {
            if best != -1 && Double(ring - 1) * cs > bestD { break }
            for r in (r0 - ring)...(r0 + ring) {
                if r < 0 || r >= height { continue }
                let edge = r == r0 - ring || r == r0 + ring
                var c = c0 - ring
                while c <= c0 + ring {
                    if c >= 0 && c < width {
                        let i = r * width + c
                        if accept(i) {
                            let p = cellCentre(i)
                            let d = hypot(p.x - x, p.z - z)
                            if d <= maxDist && (d < bestD || (d == bestD && i < best)) { best = i; bestD = d }
                        }
                    }
                    c += edge ? 1 : (2 * ring == 0 ? 1 : 2 * ring)
                }
            }
            ring += 1
        }
        return best
    }

    // --- R11 smoothing (viewer smooth.js) -------------------------------------------------------------------------

    public static func supercover(_ c0: Int, _ r0: Int, _ c1: Int, _ r1: Int) -> [(Int, Int)] {
        var out = [(c0, r0)]
        let dx = c1 - c0, dy = r1 - r0
        let sx = dx.signum(), sy = dy.signum()
        let ax = abs(dx), ay = abs(dy)
        let ddx = 2 * ax, ddy = 2 * ay
        var x = c0, y = r0
        if ddx >= ddy {
            var errPrev = ax, err = ax
            for _ in 0..<ax {
                x += sx
                err += ddy
                if err > ddx {
                    y += sy
                    err -= ddx
                    if err + errPrev < ddx { out.append((x, y - sy)) } else if err + errPrev > ddx { out.append((x - sx, y)) }
                }
                out.append((x, y))
                errPrev = err
            }
        } else {
            var errPrev = ay, err = ay
            for _ in 0..<ay {
                y += sy
                err += ddx
                if err > ddy {
                    x += sx
                    err -= ddy
                    if err + errPrev < ddy { out.append((x - sx, y)) } else if err + errPrev > ddy { out.append((x, y - sy)) }
                }
                out.append((x, y))
                errPrev = err
            }
        }
        return out
    }

    public func lineOfSight(_ a: Int, _ b: Int) -> Bool {
        let w = width
        let cells = Self.supercover(a % w, a / w, b % w, b / w)
        for (c, r) in cells where c < 0 || r < 0 || c >= w || r >= height || safeMask[r * w + c] != 1 { return false }
        for k in 1..<max(cells.count, 1) where k < cells.count {
            let p = cells[k - 1], q = cells[k]
            if !edgeAllowed(p.1 * w + p.0, q.1 * w + q.0) { return false }
        }
        return true
    }

    public func smoothPath(_ path: [Int]) -> [Int] {
        if path.count <= 2 { return path }
        var out = [path[0]]
        var i = 0
        while i < path.count - 1 {
            var j = i + 1
            while j + 1 < path.count && lineOfSight(path[i], path[j + 1]) { j += 1 }
            out.append(path[j])
            i = j
        }
        return out
    }

    public func polylineSafe(_ kept: [Int]) -> Bool {
        for k in 1..<max(kept.count, 1) where k < kept.count && !lineOfSight(kept[k - 1], kept[k]) { return false }
        return true
    }
}

/// Binary min-heap of (f, h, index), lexicographic (R7): the viewer's OpenSet, same sift order.
struct OpenSet {
    private var f: [Double] = [], h: [Double] = [], i: [Int] = []
    var count: Int { i.count }
    private func less(_ a: Int, _ b: Int) -> Bool {
        if f[a] != f[b] { return f[a] < f[b] }
        if h[a] != h[b] { return h[a] < h[b] }
        return i[a] < i[b]
    }
    private mutating func swap(_ a: Int, _ b: Int) { f.swapAt(a, b); h.swapAt(a, b); i.swapAt(a, b) }
    mutating func push(f fv: Double, h hv: Double, i iv: Int) {
        f.append(fv); h.append(hv); i.append(iv)
        var k = i.count - 1
        while k > 0 {
            let parent = (k - 1) >> 1
            if !less(k, parent) { break }
            swap(k, parent)
            k = parent
        }
    }
    mutating func pop() -> Int {
        let top = i[0]
        let last = i.count - 1
        swap(0, last)
        f.removeLast(); h.removeLast(); i.removeLast()
        var k = 0
        while true {
            let l = 2 * k + 1, r = l + 1
            var m = k
            if l < i.count && less(l, m) { m = l }
            if r < i.count && less(r, m) { m = r }
            if m == k { break }
            swap(k, m)
            k = m
        }
        return top
    }
}
