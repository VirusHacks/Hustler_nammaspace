import CoreVideo
import Foundation
import NammaCaptureEngine
import NammaCore
import NammaDiagnostics
import simd

// SYNTHETIC test inputs for the production capture engine. They exist only in this test target and are injected
// through the same protocols the ARKit sensor implements; they never run in the app and prove nothing about real
// sensor behaviour (M3-A §22/§23).

enum Synth {
    static let width = 1920, height = 1440, depthW = 256, depthH = 192
    static let intrinsics = [1450.0, 1450.0, 960.0, 720.0]

    /// Camera → world, column-major: yaw (radians, about +Y) then translation.
    static func pose(x: Double, y: Double = 1.4, z: Double, yaw: Double = 0) -> [Double] {
        let c = cos(yaw), s = sin(yaw)
        return [c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, x, y, z, 1]
    }

    static func meta(t: Double, pose: [Double], tracking: TrackingState = .normal, reason: String? = nil, depth: Bool = true,
                     markers: [MarkerSighting] = []) -> FrameMeta {
        FrameMeta(t: t, transform: pose, intrinsics: intrinsics, imageWidth: width, imageHeight: height, tracking: tracking,
                  trackingReason: reason, depthAvailable: depth, markers: markers)
    }

    /// A 420f (YCbCr bi-planar full range) buffer with a luma pattern; `sharp` = high-contrast checkerboard,
    /// otherwise a smooth gradient (low Laplacian variance). Created once per variant and size.
    static func image(sharp: Bool, width: Int = width, height: Int = height) -> CVPixelBuffer {
        let key = "\(sharp)-\(width)x\(height)"
        lock.lock(); defer { lock.unlock() }
        if let b = cache[key] { return b }
        var pb: CVPixelBuffer?
        let attrs = [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary
        CVPixelBufferCreate(nil, width, height, kCVPixelFormatType_420YpCbCr8BiPlanarFullRange, attrs, &pb)
        let b = pb!
        CVPixelBufferLockBaseAddress(b, [])
        let y = CVPixelBufferGetBaseAddressOfPlane(b, 0)!.assumingMemoryBound(to: UInt8.self)
        let ybpr = CVPixelBufferGetBytesPerRowOfPlane(b, 0)
        for r in 0..<height {
            for c in 0..<width {
                y[r * ybpr + c] = sharp ? (((r / 8) + (c / 8)) % 2 == 0 ? 30 : 220) : UInt8((c * 200) / width + 20)
            }
        }
        let uv = CVPixelBufferGetBaseAddressOfPlane(b, 1)!.assumingMemoryBound(to: UInt8.self)
        let uvbpr = CVPixelBufferGetBytesPerRowOfPlane(b, 1)
        for r in 0..<(height / 2) { for c in 0..<width { uv[r * uvbpr + c] = 128 } }
        CVPixelBufferUnlockBaseAddress(b, [])
        cache[key] = b
        return b
    }
    private static var cache: [String: CVPixelBuffer] = [:]
    private static let lock = NSLock()

    /// Depth of a flat wall `distance` m in front (z-depth constant), confidence 2 except a band of 1s.
    static func depth(distance: Float = 2.0, lowConfidenceRows: Int = 0) -> OwnedDepth {
        let values = [Float](repeating: distance, count: depthW * depthH)
        var conf = [UInt8](repeating: 2, count: depthW * depthH)
        for r in 0..<lowConfidenceRows { for c in 0..<depthW { conf[r * depthW + c] = 1 } }
        return OwnedDepth(width: depthW, height: depthH, depth: DepthEncoding.encodeDepth(values), confidence: Data(conf))
    }

    static func tempDir(_ name: String) -> URL {
        let u = FileManager.default.temporaryDirectory.appendingPathComponent("namma-m3a-\(name)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }
}

/// A synthetic frame. Like an ARFrame source it is only read during the delivery call.
struct SyntheticFrame: CaptureFrameSource {
    let meta: FrameMeta
    var sharp = true
    var depth: OwnedDepth? = Synth.depth()
    var copies: Counter? = nil

    final class Counter { var images = 0; var depths = 0 }

    func sharpness(stride: Int) -> Double? { Sharpness.of(Synth.image(sharp: sharp), stride: stride) }
    func copyImage() -> CVPixelBuffer? { copies?.images += 1; return PixelBufferCopy.copy(Synth.image(sharp: sharp)) }
    func copyDepth() -> OwnedDepth? { copies?.depths += 1; return meta.depthAvailable ? depth : nil }
    var videoSource: CVPixelBuffer? { Synth.image(sharp: sharp) }
}

/// SYNTHETIC sensor: a CaptureSensor whose frames are pushed by the test. Records every call.
final class SyntheticSensor: CaptureSensor {
    var capabilities: SensorCapabilities
    weak var delegate: CaptureSensorDelegate?
    var permission: PermissionStatus = .granted
    var permissionAnswer: PermissionStatus = .granted
    var startError: Error?
    var finalMesh: [MeshAnchorSnapshot]? = nil
    var worldMap: Result<Data, CaptureFailure> = .failure(.worldMapUnavailable("SYNTHETIC test sensor: no ARWorldMap exists"))
    private(set) var startCount = 0
    private(set) var stopCount = 0
    private(set) var lockRequests = 0
    private(set) var startedMarkers: [MarkerDefinition] = []
    private(set) var queue: DispatchQueue?

    init(supported: Bool = true) {
        capabilities = SensorCapabilities(worldTracking: supported, sceneDepth: supported, sceneReconstruction: supported, imageTracking: supported,
                                          approvedFormatAvailable: supported, availableFormats: supported ? ["1920x1440@60"] : [],
                                          configurableCamera: true, isSimulator: false, deviceModel: "SYNTHETIC", systemVersion: "test")
    }

    func permissionStatus() -> PermissionStatus { permission }
    func requestPermission(_ done: @escaping (PermissionStatus) -> Void) { permission = permissionAnswer; done(permissionAnswer) }
    func start(markers: [MarkerDefinition], queue: DispatchQueue) throws {
        if let e = startError { throw e }
        startCount += 1; startedMarkers = markers; self.queue = queue
    }
    func lockCamera(settle: Double, completion: @escaping (CameraLockReport) -> Void) {
        lockRequests += 1
        completion(CameraLockReport(available: true, exposureMode: "locked", focusMode: "locked", whiteBalanceMode: "locked", iso: 100,
                                    exposureSeconds: 0.01, lensPosition: 0.5, errors: ["SYNTHETIC test sensor"]))
    }
    func finalSnapshot(completion: @escaping (SensorFinalSnapshot) -> Void) {
        let snap = SensorFinalSnapshot(meshAnchors: finalMesh, worldMap: worldMap)
        DispatchQueue.global().async { completion(snap) }
    }
    func stop() { stopCount += 1 }

    /// Deliver frames on the engine queue, as ARKit does.
    func deliver(_ frames: [CaptureFrameSource]) {
        guard let q = queue else { return }
        for f in frames { q.sync { delegate?.sensor(didOutput: f) } }
    }
    func deliverMesh(_ anchors: [MeshAnchorSnapshot], removed: [UUID] = []) {
        queue?.sync { delegate?.sensor(didUpdateMesh: anchors, removed: removed) }
    }
    func interrupt() { queue?.sync { delegate?.sensorWasInterrupted() } }
    func endInterruption() { queue?.sync { delegate?.sensorInterruptionEnded() } }
}

/// Small box mesh anchor (anchor-local unit cube scaled) for mesh tests.
func boxAnchor(id: UUID = UUID(), at x: Double, scale: Float = 0.5) -> MeshAnchorSnapshot {
    let v: [SIMD3<Float>] = [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1], [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]].map { SIMD3<Float>($0[0], $0[1], $0[2]) * scale }
    let t: [UInt32] = [0, 1, 2, 0, 2, 3, 4, 6, 5, 4, 7, 6, 0, 4, 5, 0, 5, 1, 3, 2, 6, 3, 6, 7, 0, 3, 7, 0, 7, 4, 1, 5, 6, 1, 6, 2]
    return MeshAnchorSnapshot(id: id, transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, 0, -2, 1], vertices: v, triangles: t)
}

/// Poll until `cond` holds (engine work is asynchronous: video/world map/finalisation callbacks).
func waitUntil(_ seconds: Double = 30, _ cond: () -> Bool) -> Bool {
    let end = Date().addingTimeInterval(seconds)
    while Date() < end { if cond() { return true }; usleep(10_000) }
    return cond()
}

func measuredRegistry(_ widthMetres: Double = 0.1503) -> MarkerRegistry {
    var r = MarkerRegistry.bundled
    r.setMeasuredWidth("namma-marker-A", metres: widthMetres)
    return r
}

func normalConditions(thermal: ThermalLevel = .nominal, free: Int64 = 50_000_000_000) -> DeviceConditions {
    DeviceConditions(thermal: { thermal }, freeBytes: { free })
}
