import Foundation
import simd

/// Camera conventions of Architecture v1.1 §5.1, as used on the device. This is the Swift form of the same contract
/// the pipeline implements in `pipeline/namma/arkit_io.py`; both are checked against the shared known-answer fixture
/// `shared/fixtures/reprojection/expected.json`.
///
/// - ARKit camera: +X right, +Y up, looks down −Z. `transform` = camera → ARKit world, column-major.
/// - OpenCV/COLMAP camera: +X right, +Y down, looks down +Z. `R_cv = R_arkit · diag(1, −1, −1)`.
/// - Intrinsics `[fx, fy, cx, cy]` per frame, pixel-corner origin: pixel (i, j) covers [i, i+1) × [j, j+1).
///   PROVISIONAL until verified on a device (D-CAP-P, CAP-P3).
/// - Depth intrinsics = image intrinsics × (depth size / image size).
public enum CameraModel {
    /// ARKit camera axes → OpenCV camera axes (and back: the matrix is its own inverse).
    public static let arkitToCV = simd_double3x3(diagonal: SIMD3(1, -1, -1))

    /// World → OpenCV camera rotation and translation for a camera → world ARKit transform.
    public static func worldToCV(_ transform: simd_double4x4) -> (rotation: simd_double3x3, translation: SIMD3<Double>) {
        let r = simd_double3x3(SIMD3(transform.columns.0.x, transform.columns.0.y, transform.columns.0.z),
                               SIMD3(transform.columns.1.x, transform.columns.1.y, transform.columns.1.z),
                               SIMD3(transform.columns.2.x, transform.columns.2.y, transform.columns.2.z))
        let rCV = r * arkitToCV          // camera (OpenCV axes) → world
        let rCW = rCV.transpose          // world → camera
        let c = SIMD3(transform.columns.3.x, transform.columns.3.y, transform.columns.3.z)
        return (rCW, -(rCW * c))
    }

    /// Pixel position (pixel-corner origin) and depth along the optical axis of a world point.
    /// Returns nil when the point is behind the camera.
    public static func project(_ world: SIMD3<Double>, transform: simd_double4x4, intrinsics k: [Double]) -> (u: Double, v: Double, depth: Double)? {
        precondition(k.count == 4, "intrinsics are [fx, fy, cx, cy]")
        let (r, t) = worldToCV(transform)
        let p = r * world + t
        guard p.z > 0 else { return nil }
        return (k[0] * p.x / p.z + k[2], k[1] * p.y / p.z + k[3], p.z)
    }

    /// Image intrinsics scaled to another resolution (e.g. the 256 × 192 depth map).
    public static func scaledIntrinsics(_ k: [Double], from image: (width: Int, height: Int), to target: (width: Int, height: Int)) -> [Double] {
        let sx = Double(target.width) / Double(image.width), sy = Double(target.height) / Double(image.height)
        return [k[0] * sx, k[1] * sy, k[2] * sx, k[3] * sy]
    }

    /// ARKit-camera coordinates of depth pixel (i, j) with z-depth `z` metres (pixel centre at i + 0.5, j + 0.5).
    public static func unprojectDepthPixel(i: Int, j: Int, z: Double, depthIntrinsics k: [Double]) -> SIMD3<Double> {
        let xCV = (Double(i) + 0.5 - k[2]) / k[0] * z
        let yCV = (Double(j) + 0.5 - k[3]) / k[1] * z
        return arkitToCV * SIMD3(xCV, yCV, z)
    }

    /// ARKit-camera coordinates of the point at image position (u, v) (pixel-corner origin) with z-depth `z` metres,
    /// using that image's own intrinsics. The same convention as `project` (CAP-P3 provisional).
    public static func unproject(u: Double, v: Double, z: Double, intrinsics k: [Double]) -> SIMD3<Double> {
        arkitToCV * SIMD3((u - k[2]) / k[0] * z, (v - k[3]) / k[1] * z, z)
    }

    /// Camera → world for a point in ARKit camera coordinates.
    public static func cameraToWorld(_ p: SIMD3<Double>, transform: simd_double4x4) -> SIMD3<Double> {
        let w = transform * SIMD4(p, 1)
        return SIMD3(w.x, w.y, w.z)
    }
}

/// Little-endian binary encodings of the capture contract (D-CAP CAP-2): depth Float32 metres, confidence UInt8 0/1/2.
public enum DepthEncoding {
    public static func encodeDepth(_ values: [Float]) -> Data {
        var out = Data(capacity: values.count * 4)
        for v in values {
            var le = v.bitPattern.littleEndian
            withUnsafeBytes(of: &le) { out.append(contentsOf: $0) }
        }
        return out
    }

    public static func decodeDepth(_ data: Data) -> [Float]? {
        guard data.count % 4 == 0 else { return nil }
        return stride(from: 0, to: data.count, by: 4).map { o in
            let bits = UInt32(data[data.startIndex + o]) | UInt32(data[data.startIndex + o + 1]) << 8
                | UInt32(data[data.startIndex + o + 2]) << 16 | UInt32(data[data.startIndex + o + 3]) << 24
            return Float(bitPattern: bits)
        }
    }

    /// Nil when the confidence buffer is valid (only 0, 1 or 2), else the first invalid value's index.
    public static func firstInvalidConfidence(_ data: Data) -> Int? {
        data.firstIndex(where: { $0 > 2 }).map { $0 - data.startIndex }
    }

    /// Expected raw file lengths for a depth map of `width` × `height` (CAP-3).
    public static func expectedBytes(width: Int, height: Int) -> (depth: Int, confidence: Int) {
        (width * height * 4, width * height)
    }
}
