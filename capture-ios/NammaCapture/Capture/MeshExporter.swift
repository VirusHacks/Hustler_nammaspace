import Foundation
import NammaCore
import simd

/// ARKit scene-reconstruction mesh → `mesh.ply` (Architecture §5.1 / §6.1 MeshExporter, M3-A.5).
///
/// The mesh is supporting geometric evidence ("hints only"), never the reconstruction. Anchors are kept by their
/// stable identifier: an add or update replaces that anchor's copy, a removal deletes it. At the end of the capture
/// the session's FINAL anchor set (its last update) replaces the store, and every anchor's anchor-local vertices
/// are transformed to ARKit world with THAT anchor's final transform. Geometry is always copied out of ARKit
/// buffers (with their offset and stride); no ARKit buffer is retained. Memory is bounded by `maxVertices`.
public final class MeshExporter: @unchecked Sendable {
    public struct Stats: Equatable {
        public var adds = 0, updates = 0, removals = 0
        public var anchors = 0
        public var storedVertices = 0
        public var rejectedOverBudget = 0
        public var invalidFacesSkipped = 0
    }

    public struct Result: Equatable {
        public let vertices: Int
        public let faces: Int
        public let anchors: Int
        public let invalidFacesSkipped: Int
        public let usedFinalSnapshot: Bool
    }

    public let maxVertices: Int       // (P) memory bound for the stored mesh copies
    private var store: [UUID: MeshAnchorSnapshot] = [:]
    private var order: [UUID] = []    // first-seen order, so exports are deterministic
    private var stats = Stats()
    private let lock = NSLock()

    public init(maxVertices: Int = 3_000_000) { self.maxVertices = maxVertices }

    public var snapshot: Stats { lock.lock(); defer { lock.unlock() }; return stats }

    public func update(_ anchors: [MeshAnchorSnapshot]) {
        lock.lock(); defer { lock.unlock() }
        for a in anchors {
            let previous = store[a.id]?.vertices.count ?? 0
            if stats.storedVertices - previous + a.vertices.count > maxVertices { stats.rejectedOverBudget += 1; continue }
            if store[a.id] == nil { order.append(a.id); stats.adds += 1 } else { stats.updates += 1 }
            store[a.id] = a
            stats.storedVertices += a.vertices.count - previous
        }
        stats.anchors = store.count
    }

    public func remove(_ ids: [UUID]) {
        lock.lock(); defer { lock.unlock() }
        for id in ids {
            if let a = store.removeValue(forKey: id) { stats.storedVertices -= a.vertices.count; stats.removals += 1 }
            order.removeAll { $0 == id }
        }
        stats.anchors = store.count
    }

    /// Replace the store with the session's final anchor set (the authoritative last update).
    public func applyFinal(_ anchors: [MeshAnchorSnapshot]) {
        lock.lock()
        let finalIds = Set(anchors.map(\.id))
        let gone = order.filter { !finalIds.contains($0) }
        lock.unlock()
        remove(gone)
        update(anchors)
    }

    /// World-space triangle mesh of the stored anchors, faces validated (indices inside the anchor's vertices).
    public func worldMesh() -> (vertices: [SIMD3<Float>], faces: [UInt32], invalidFaces: Int) {
        lock.lock(); defer { lock.unlock() }
        var verts: [SIMD3<Float>] = []
        var faces: [UInt32] = []
        var invalid = 0
        for id in order {
            guard let a = store[id] else { continue }
            let m = simd_float4x4(Matrix.fromColumnMajor(a.transform))
            let base = UInt32(verts.count)
            verts.reserveCapacity(verts.count + a.vertices.count)
            for v in a.vertices {
                let w = m * SIMD4<Float>(v, 1)
                verts.append(SIMD3(w.x, w.y, w.z))
            }
            let n = UInt32(a.vertices.count)
            var k = 0
            while k + 2 < a.triangles.count {
                let i0 = a.triangles[k], i1 = a.triangles[k + 1], i2 = a.triangles[k + 2]
                if i0 < n, i1 < n, i2 < n { faces += [base + i0, base + i1, base + i2] } else { invalid += 1 }
                k += 3
            }
            if a.triangles.count % 3 != 0 { invalid += 1 }
        }
        return (verts, faces, invalid)
    }

    /// Binary little-endian PLY with the same elements as the shared fixture's mesh.ply
    /// (`vertex` float x, y, z; `face` list uchar int vertex_indices), in ARKit world coordinates.
    public static func ply(vertices: [SIMD3<Float>], faces: [UInt32], comment: String) -> Data {
        var header = "ply\nformat binary_little_endian 1.0\ncomment \(comment)\n"
        header += "element vertex \(vertices.count)\nproperty float x\nproperty float y\nproperty float z\n"
        header += "element face \(faces.count / 3)\nproperty list uchar int vertex_indices\nend_header\n"
        var out = Data(header.utf8)
        let body: Int = vertices.count * 12 + (faces.count / 3) * 13
        out.reserveCapacity(out.count + body)
        func put<T: FixedWidthInteger>(_ v: T) { var le = v.littleEndian; withUnsafeBytes(of: &le) { out.append(contentsOf: $0) } }
        for v in vertices { put(v.x.bitPattern); put(v.y.bitPattern); put(v.z.bitPattern) }
        var k = 0
        while k + 2 < faces.count {
            out.append(3)
            put(Int32(bitPattern: faces[k])); put(Int32(bitPattern: faces[k + 1])); put(Int32(bitPattern: faces[k + 2]))
            k += 3
        }
        return out
    }

    /// Write mesh.ply from the final state. Returns nil when there is no geometry (then nothing is written).
    public func export(to staging: BundleStaging, usedFinalSnapshot: Bool) -> Result? {
        let (v, f, invalid) = worldMesh()
        guard !v.isEmpty, !f.isEmpty else { return nil }
        staging.writeFile("mesh.ply", Self.ply(vertices: v, faces: f, comment: "ARKit scene reconstruction mesh, ARKit world (hints only), NammaCapture"))
        lock.lock(); stats.invalidFacesSkipped = invalid; let anchors = store.count; lock.unlock()
        return Result(vertices: v.count, faces: f.count / 3, anchors: anchors, invalidFacesSkipped: invalid, usedFinalSnapshot: usedFinalSnapshot)
    }

    // MARK: copying out of (ARKit) geometry buffers

    /// `count` float3 vertices from a raw buffer at `offset` with `stride` bytes between vertices.
    public static func copyVertices(from base: UnsafeRawPointer, offset: Int, stride: Int, count: Int) -> [SIMD3<Float>] {
        var out = [SIMD3<Float>]()
        out.reserveCapacity(count)
        for i in 0..<count {
            let p: UnsafeRawPointer = base + (offset + i * stride)
            let x = p.loadUnaligned(as: Float.self), y = p.loadUnaligned(fromByteOffset: 4, as: Float.self), z = p.loadUnaligned(fromByteOffset: 8, as: Float.self)
            out.append(SIMD3<Float>(x, y, z))
        }
        return out
    }

    /// Triangle indices (`faceCount` × 3) of 16- or 32-bit width from a raw buffer.
    public static func copyIndices(from base: UnsafeRawPointer, faceCount: Int, bytesPerIndex: Int, indicesPerFace: Int = 3) -> [UInt32] {
        guard indicesPerFace == 3, bytesPerIndex == 2 || bytesPerIndex == 4 else { return [] }
        var out = [UInt32]()
        out.reserveCapacity(faceCount * 3)
        for i in 0..<(faceCount * 3) {
            if bytesPerIndex == 4 {
                let p: UnsafeRawPointer = base + i * 4
                out.append(p.loadUnaligned(as: UInt32.self))
            } else {
                let p: UnsafeRawPointer = base + i * 2
                out.append(UInt32(p.loadUnaligned(as: UInt16.self)))
            }
        }
        return out
    }
}

extension simd_float4x4 {
    init(_ m: simd_double4x4) {
        self.init(SIMD4<Float>(m.columns.0), SIMD4<Float>(m.columns.1), SIMD4<Float>(m.columns.2), SIMD4<Float>(m.columns.3))
    }
}
