import Foundation
import NammaCore
import simd

/// Lightweight live coverage (M3-A.9): a top-down map of where LiDAR depth has OBSERVED surfaces and the path the
/// camera walked, in ARKit world metres (x, z). It is built only from captured keyframe depth and poses.
///
/// What it is NOT: not a reconstruction, not a walkability grid, not a completion percentage. Unobserved cells are
/// simply absent (never shown as walkable); "observed" only means a surface was measured there.
public struct CoverageMap: Equatable {
    public struct Cell: Hashable { public let x: Int; public let z: Int; public init(x: Int, z: Int) { self.x = x; self.z = z } }

    public let cellSize: Double            // (P) 0.25 m display cells
    public let sampleStride: Int           // (P) every 8th depth pixel in x and y
    public let maxDepth: Double            // (P) metres
    public private(set) var observed = Set<Cell>()
    public private(set) var trajectory: [SIMD2<Double>] = []   // camera (x, z), decimated
    public private(set) var heading: Double = 0                // camera yaw (radians, x-z plane)
    public private(set) var pathLength = 0.0
    public let maxCells: Int
    public let maxTrajectory: Int

    public init(cellSize: Double = 0.25, sampleStride: Int = 8, maxDepth: Double = 5.0, maxCells: Int = 200_000, maxTrajectory: Int = 20_000) {
        self.cellSize = cellSize; self.sampleStride = sampleStride; self.maxDepth = maxDepth; self.maxCells = maxCells; self.maxTrajectory = maxTrajectory
    }

    public var observedAreaM2: Double { Double(observed.count) * cellSize * cellSize }

    public func cell(x: Double, z: Double) -> Cell { Cell(x: Int((x / cellSize).rounded(.down)), z: Int((z / cellSize).rounded(.down))) }

    /// Camera position for the trajectory (every frame; points closer than 5 cm are merged).
    public mutating func camera(_ m: FrameMeta) {
        let p = SIMD2(m.transform[12], m.transform[14])
        // camera looks down −Z: forward in world = −(third column)
        heading = atan2(-m.transform[8], -m.transform[10])
        if let last = trajectory.last {
            let d = simd_distance(last, p)
            guard d >= 0.05 else { return }
            pathLength += d
        }
        if trajectory.count < maxTrajectory { trajectory.append(p) }
    }

    /// Mark the cells of high-confidence depth samples of one keyframe (back-projected with the depth intrinsics,
    /// CameraModel; CAP-P3 provisional).
    public mutating func add(depth d: OwnedDepth, meta: FrameMeta) {
        guard d.confidence != nil, observed.count < maxCells else { return }
        let kd = CameraModel.scaledIntrinsics(meta.intrinsics, from: (meta.imageWidth, meta.imageHeight), to: (d.width, d.height))
        let world = meta.worldFromCamera
        var j = sampleStride / 2
        while j < d.height {
            var i = sampleStride / 2
            while i < d.width {
                let z = Double(d.depthAt(i, j))
                if d.confidenceAt(i, j) == 2, z.isFinite, z > 0.1, z <= maxDepth {
                    let w = CameraModel.cameraToWorld(CameraModel.unprojectDepthPixel(i: i, j: j, z: z, depthIntrinsics: kd), transform: world)
                    observed.insert(cell(x: w.x, z: w.z))
                }
                i += sampleStride
            }
            j += sampleStride
        }
    }
}
