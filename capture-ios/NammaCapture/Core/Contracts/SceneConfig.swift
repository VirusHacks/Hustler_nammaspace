import Foundation

/// scene.json, version 1 (shared/schemas/scene.schema.json). Keys added in Architecture v1.1 are optional, and
/// unknown keys are ignored, so old scenes decode unchanged. Scene world: Y-up, metres, floor y = 0 at the spawn.
/// Matrices are 16 numbers, column-major (simd / three.js order).
public struct SceneConfig: ContractModel, Equatable {
    public struct Splat: Codable, Equatable {
        public let url: String
        public let mobileUrl: String?
        public let matrix: [Double]
    }
    public struct Spawn: Codable, Equatable {
        public let x: Double, z: Double, yaw: Double
    }
    public struct View: Codable, Equatable {
        public let image: String
        public let position: [Double]
        public let quaternion: [Double]
        public let fovY: Double
        public let aspect: Double
    }
    public struct AR: Codable, Equatable {
        public struct Zone: Codable, Equatable {
            public let worldMap: String
            public let worldFromArkit: [Double]
        }
        public let zones: [Zone]?
        public let markers: String?
    }
    public struct Quality: Codable, Equatable {
        public let psnr: Double?, ssim: Double?, lpips: Double?, tapeErrPct: Double?, seamResidualM: Double?
    }

    public let version: Int
    public let units: String?
    public let name: String?
    public let eyeHeight: Double?
    public let splat: Splat
    public let spawn: Spawn
    public let grid: GridMeta?
    public let views: [View]?
    public let tour: URLRef?
    public let layout: URLRef?
    public let plan: URLRef?
    public let height: HeightMeta?
    public let pois: URLRef?
    public let edits: URLRef?
    public let nav: NavParams?
    public let ar: AR?
    public let quality: Quality?

    /// Scenes from before the pipeline wrote eyeHeight get the old fixed value (as in the viewer).
    public static let defaultEyeHeight = 1.6
    public var resolvedEyeHeight: Double { eyeHeight ?? Self.defaultEyeHeight }
    public var resolvedNav: NavParams.Resolved { (nav ?? NavParams()).resolved }

    public func problems() -> [ContractProblem] {
        var out: [ContractProblem] = []
        if version != 1 { out.append(ContractProblem("version", "expected 1")) }
        Check.count(splat.matrix, 16, "splat.matrix", into: &out)
        if let grid { out += grid.problems(prefix: "grid") }
        for (i, v) in (views ?? []).enumerated() where v.position.count != 3 || v.quaternion.count != 4 {
            out.append(ContractProblem("views[\(i)]", "position needs 3 and quaternion 4 numbers"))
        }
        if let height {
            out += height.problems(prefix: "height")
            if grid == nil { out.append(ContractProblem("grid", "height requires grid")) }
        }
        if let nav { out += nav.problems(prefix: "nav") }
        for (i, z) in (ar?.zones ?? []).enumerated() {
            Check.count(z.worldFromArkit, 16, "ar.zones[\(i)].worldFromArkit", into: &out)
        }
        return out
    }
}

/// Navigation grid metadata (scene.json "grid"). grid.png: 8-bit grayscale, value > 127 = walkable, else blocked
/// (unknown space is blocked). Pixel (col, row) centre: x = originX + (col + 0.5) * cellSize, z likewise.
public struct GridMeta: Codable, Equatable {
    public let url: String
    public let cellSize: Double
    public let originX: Double
    public let originZ: Double
    public let width: Int
    public let height: Int

    public static let walkableThreshold: UInt8 = 127

    private enum CodingKeys: String, CodingKey { case url, cellSize, originX, originZ, width, height }

    public init(url: String, cellSize: Double, originX: Double, originZ: Double, width: Int, height: Int) {
        (self.url, self.cellSize, self.originX, self.originZ, self.width, self.height) = (url, cellSize, originX, originZ, width, height)
    }

    // Foundation's JSONDecoder reports a non-integer for an Int as "not valid JSON" with no field path; decode the
    // number and check it ourselves so the problem names grid.width / grid.height like the other platforms.
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        func integer(_ k: CodingKeys) throws -> Int {
            let d = try c.decode(Double.self, forKey: k)
            guard d.rounded() == d, abs(d) < 1e9 else {
                throw DecodingError.dataCorruptedError(forKey: k, in: c, debugDescription: "expected an integer")
            }
            return Int(d)
        }
        self.init(url: try c.decode(String.self, forKey: .url), cellSize: try c.decode(Double.self, forKey: .cellSize),
                  originX: try c.decode(Double.self, forKey: .originX), originZ: try c.decode(Double.self, forKey: .originZ),
                  width: try integer(.width), height: try integer(.height))
    }

    public func problems(prefix: String) -> [ContractProblem] {
        var out: [ContractProblem] = []
        Check.positive(cellSize, "\(prefix).cellSize", into: &out)
        if width < 1 { out.append(ContractProblem("\(prefix).width", "must be >= 1")) }
        if height < 1 { out.append(ContractProblem("\(prefix).height", "must be >= 1")) }
        return out
    }

    public func cellCentre(col: Int, row: Int) -> (x: Double, z: Double) {
        (originX + (Double(col) + 0.5) * cellSize, originZ + (Double(row) + 0.5) * cellSize)
    }

    public static func isWalkable(_ value: UInt8) -> Bool { value > walkableThreshold }

    /// Pinned bounding box (docs/decisions/M0-CONTRACTS.md, D-GRID): fields that changed against the previous
    /// build of the same scene lineage, in the order cellSize, originX, originZ, width, height (empty = compatible).
    public func boundsProblems(previous p: GridMeta) -> [ContractProblem] {
        var out: [ContractProblem] = []
        if cellSize != p.cellSize { out.append(ContractProblem("grid.cellSize", "bounding box changed")) }
        if originX != p.originX { out.append(ContractProblem("grid.originX", "bounding box changed")) }
        if originZ != p.originZ { out.append(ContractProblem("grid.originZ", "bounding box changed")) }
        if width != p.width { out.append(ContractProblem("grid.width", "bounding box changed")) }
        if height != p.height { out.append(ContractProblem("grid.height", "bounding box changed")) }
        return out
    }
}

/// Height metadata (scene.json "height"): height.png has the grid's size and origin; h = origin + value * step.
public struct HeightMeta: Codable, Equatable {
    public let url: String
    public let origin: Double
    public let step: Double

    public static let defaultStep = 0.02

    public func problems(prefix: String) -> [ContractProblem] {
        var out: [ContractProblem] = []
        Check.positive(step, "\(prefix).step", into: &out)
        return out
    }

    /// Floor height in metres of an 8-bit height.png value.
    public func decode(_ value: UInt8) -> Double { origin + Double(value) * step }
}

/// scene.json "nav" (all optional; defaults from Architecture v1.1 sections 5.5 and 5.7).
public struct NavParams: Codable, Equatable {
    public var agentRadius: Double?
    public var clearance: Double?
    public var maxRise: Double?
    public var riseWindow: Double?

    public init(agentRadius: Double? = nil, clearance: Double? = nil, maxRise: Double? = nil, riseWindow: Double? = nil) {
        self.agentRadius = agentRadius
        self.clearance = clearance
        self.maxRise = maxRise
        self.riseWindow = riseWindow
    }

    public struct Resolved: Equatable {
        public let agentRadius: Double, clearance: Double, maxRise: Double, riseWindow: Double
    }

    public static let defaults = Resolved(agentRadius: 0.25, clearance: 0.30, maxRise: 0.18, riseWindow: 0.30)

    public var resolved: Resolved {
        Resolved(agentRadius: agentRadius ?? Self.defaults.agentRadius, clearance: clearance ?? Self.defaults.clearance,
                 maxRise: maxRise ?? Self.defaults.maxRise, riseWindow: riseWindow ?? Self.defaults.riseWindow)
    }

    func problems(prefix: String) -> [ContractProblem] {
        var out: [ContractProblem] = []
        Check.positive(agentRadius, "\(prefix).agentRadius", into: &out)
        Check.positive(clearance, "\(prefix).clearance", into: &out)
        Check.positive(maxRise, "\(prefix).maxRise", into: &out)
        Check.positive(riseWindow, "\(prefix).riseWindow", into: &out)
        return out
    }
}
