// Height utilities for 2.5D navigation (RULES.md R8-R10, D-HEIGHT; M8 port of viewer/src/nav/height.js).
// Pure Swift, platform-neutral. Every comparison and expression mirrors the viewer in IEEE-754 binary64 and in the
// same order, so web and AR routes agree exactly on the shared fixtures.
import Foundation

/// NAV-14: only for the safe, approach and step comparisons.
public let NAV_EPS = 1e-9

public struct HeightField {
    public let origin: Double
    public let step: Double
    public let values: [UInt8]?   // raw height.png samples (row-major); nil = flat scene

    public init(values: [UInt8]?, origin: Double = 0, step: Double = 0.02) {
        self.values = values
        self.origin = origin
        self.step = step
    }

    public var flat: Bool { values == nil }
    /// Floor height (m) of cell i; only meaningful where the grid is walkable (H-2).
    public func height(_ i: Int) -> Double { origin + Double(values?[i] ?? 0) * step }
    /// abs(dv) between two cells, in height.png steps.
    public func dv(_ a: Int, _ b: Int) -> Int {
        guard let v = values else { return 0 }
        return abs(Int(v[b]) - Int(v[a]))
    }
}

/// Stair-area mask (R9): a cell is inside a rect when its centre lies within half a cell of the rect.
public func rectMask(width: Int, height: Int, cellSize: Double, originX: Double, originZ: Double,
                     rects: [[Double]]) -> [UInt8] {
    var out = [UInt8](repeating: 0, count: width * height)
    let half = cellSize / 2
    for rect in rects where rect.count == 4 {
        let x0 = rect[0], z0 = rect[1], x1 = rect[2], z1 = rect[3]
        for r in 0..<height {
            let z = originZ + (Double(r) + 0.5) * cellSize
            if z < z0 - half || z > z1 + half { continue }
            for c in 0..<width {
                let x = originX + (Double(c) + 0.5) * cellSize
                if x >= x0 - half && x <= x1 + half { out[r * width + c] = 1 }
            }
        }
    }
    return out
}

/// Step rule R8 for one edge (H-3 / H-4 / H-6): ordinary edges allow maxRise * length / riseWindow; only when both
/// endpoints are stair-area cells is the per-step limit maxRise. A forbidden step blocks the edge, never the cell.
public func stepAllowed(dvAbs: Int, step: Double, length: Double, bothStairs: Bool, maxRise: Double,
                        riseWindow: Double) -> Bool {
    let dh = Double(dvAbs) * step
    if bothStairs { return dh <= maxRise + NAV_EPS }
    return dh <= (maxRise * length) / riseWindow + NAV_EPS
}
