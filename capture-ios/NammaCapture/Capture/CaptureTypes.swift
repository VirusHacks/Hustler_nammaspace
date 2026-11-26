import CoreVideo
import Foundation
import NammaCore
import NammaDiagnostics
import simd

// Value types and sensor interfaces of the production capture engine (M3-A). Everything physical (ARKit frames,
// depth, markers, mesh, camera control, storage, thermal state) reaches the engine through these types, so the
// whole processing path runs in tests with injected inputs. On a device the only implementation is the ARKit
// `CaptureSession` (Capture/CaptureSession.swift); synthetic inputs exist only in the test target.

/// Venue and zone of one capture. `venue` is a lowercase slug; `zone` follows the bundle contract (`zone-<n>`).
public struct CaptureIdentity: Codable, Equatable {
    public let venue: String
    public let zone: String
    public init(venue: String, zone: String) { self.venue = venue; self.zone = zone }

    public enum Problem: Error, Equatable { case venueNotSlug, zoneInvalid }
    public var problems: [Problem] {
        var out: [Problem] = []
        if !Identifiers.isSlug(venue) { out.append(.venueNotSlug) }
        if !Identifiers.isZone(zone) { out.append(.zoneInvalid) }
        return out
    }
}

/// A printed marker seen in one frame (ARImageAnchor). `worldFromMarker` column-major; `size` = measured [w, h] m.
public struct MarkerSighting: Equatable {
    public let markerId: String
    public let worldFromMarker: [Double]
    public let size: [Double]
    public let isTracked: Bool
    public init(markerId: String, worldFromMarker: [Double], size: [Double], isTracked: Bool) {
        self.markerId = markerId; self.worldFromMarker = worldFromMarker; self.size = size; self.isTracked = isTracked
    }
}

/// Everything about one ARFrame that is cheap to read and safe to keep (no pixel data, no ARKit references).
public struct FrameMeta: Equatable {
    public let t: Double                  // ARFrame.timestamp (s, session clock; never wall clock)
    public let transform: [Double]        // camera → ARKit world, column-major (16)
    public let intrinsics: [Double]       // [fx, fy, cx, cy] of this frame, pixel-corner origin (CAP-P3 provisional)
    public let imageWidth: Int
    public let imageHeight: Int
    public let tracking: TrackingState
    public let trackingReason: String?
    public let depthAvailable: Bool
    public let markers: [MarkerSighting]

    public init(t: Double, transform: [Double], intrinsics: [Double], imageWidth: Int, imageHeight: Int, tracking: TrackingState,
                trackingReason: String?, depthAvailable: Bool, markers: [MarkerSighting]) {
        self.t = t; self.transform = transform; self.intrinsics = intrinsics; self.imageWidth = imageWidth; self.imageHeight = imageHeight
        self.tracking = tracking; self.trackingReason = trackingReason; self.depthAvailable = depthAvailable; self.markers = markers
    }

    public var position: SIMD3<Double> { SIMD3(transform[12], transform[13], transform[14]) }
    public var worldFromCamera: simd_double4x4 { Matrix.fromColumnMajor(transform) }
}

/// Depth and confidence copied out of one frame: tightly packed, row-major, little-endian (D-CAP CAP-2/3).
public struct OwnedDepth: Equatable {
    public let width: Int
    public let height: Int
    public let depth: Data         // Float32 LE metres, width × height × 4
    public let confidence: Data?   // UInt8 0/1/2, width × height (nil when ARKit gave no confidence map)

    public init(width: Int, height: Int, depth: Data, confidence: Data?) {
        self.width = width; self.height = height; self.depth = depth; self.confidence = confidence
    }

    public enum Problem: Error, Equatable { case depthLength(Int), confidenceLength(Int), confidenceValue(index: Int) }
    /// CAP-3: byte lengths must equal width × height × element size; confidence values only 0, 1, 2.
    public var problems: [Problem] {
        var out: [Problem] = []
        let expected = DepthEncoding.expectedBytes(width: width, height: height)
        if depth.count != expected.depth { out.append(.depthLength(depth.count)) }
        if let c = confidence {
            if c.count != expected.confidence { out.append(.confidenceLength(c.count)) }
            if let i = DepthEncoding.firstInvalidConfidence(c) { out.append(.confidenceValue(index: i)) }
        }
        return out
    }

    /// Depth value (metres) of pixel (i, j); NaN when out of range.
    public func depthAt(_ i: Int, _ j: Int) -> Float {
        guard i >= 0, j >= 0, i < width, j < height else { return .nan }
        let o = depth.startIndex + (j * width + i) * 4
        let bits = UInt32(depth[o]) | UInt32(depth[o + 1]) << 8 | UInt32(depth[o + 2]) << 16 | UInt32(depth[o + 3]) << 24
        return Float(bitPattern: bits)
    }

    public func confidenceAt(_ i: Int, _ j: Int) -> UInt8? {
        guard let c = confidence, i >= 0, j >= 0, i < width, j < height else { return nil }
        return c[c.startIndex + j * width + i]
    }
}

/// One frame as delivered by a sensor. **Valid only during the synchronous delivery call**: the engine reads the
/// metadata, copies what it keeps (image, depth) into owned storage, and never stores the source itself, so the
/// ARFrame behind it is released as soon as the callback returns.
public protocol CaptureFrameSource {
    var meta: FrameMeta { get }
    /// Variance of the Laplacian of the luma plane, sampled every `stride` pixels (higher = sharper).
    func sharpness(stride: Int) -> Double?
    /// Deep copy of the captured image (native landscape, as delivered by the sensor).
    func copyImage() -> CVPixelBuffer?
    /// Packed copy of this frame's depth and confidence, or nil when the frame has no depth.
    func copyDepth() -> OwnedDepth?
    /// The sensor's own image buffer, for the video recorder to copy synchronously. Never retained.
    var videoSource: CVPixelBuffer? { get }
}

/// One mesh anchor with its geometry copied out of ARKit buffers (anchor-local vertices + its transform).
public struct MeshAnchorSnapshot: Equatable {
    public let id: UUID
    public let transform: [Double]          // anchor → world, column-major
    public let vertices: [SIMD3<Float>]     // anchor-local
    public let triangles: [UInt32]          // 3 indices per face
    public init(id: UUID, transform: [Double], vertices: [SIMD3<Float>], triangles: [UInt32]) {
        self.id = id; self.transform = transform; self.vertices = vertices; self.triangles = triangles
    }
}

/// What the device supports, measured at run time (never inferred from the model name).
public struct SensorCapabilities: Equatable {
    public var worldTracking: Bool
    public var sceneDepth: Bool
    public var sceneReconstruction: Bool
    public var imageTracking: Bool
    public var approvedFormatAvailable: Bool       // back camera 1920 × 1440 (FormatSelection)
    public var availableFormats: [String]          // "WxH@fps" of every format, for the incompatibility report
    public var configurableCamera: Bool
    public var isSimulator: Bool
    public var deviceModel: String
    public var systemVersion: String

    public init(worldTracking: Bool, sceneDepth: Bool, sceneReconstruction: Bool, imageTracking: Bool, approvedFormatAvailable: Bool,
                availableFormats: [String], configurableCamera: Bool, isSimulator: Bool, deviceModel: String, systemVersion: String) {
        self.worldTracking = worldTracking; self.sceneDepth = sceneDepth; self.sceneReconstruction = sceneReconstruction
        self.imageTracking = imageTracking; self.approvedFormatAvailable = approvedFormatAvailable; self.availableFormats = availableFormats
        self.configurableCamera = configurableCamera; self.isSimulator = isSimulator; self.deviceModel = deviceModel; self.systemVersion = systemVersion
    }

    /// Tier 1 (LiDAR) production capture needs world tracking + sceneDepth + the approved format. Mesh is optional
    /// supporting evidence; Tier 2 (non-LiDAR) is outside the current production acceptance scope.
    public var unsupportedReasons: [String] {
        var out: [String] = []
        if isSimulator { out.append("The iOS Simulator has no camera, LiDAR or ARKit tracking.") }
        if !worldTracking { out.append("ARKit world tracking is not available.") }
        if worldTracking && !sceneDepth { out.append("LiDAR scene depth is not available (Tier 2 capture is not in scope).") }
        if worldTracking && !approvedFormatAvailable {
            out.append("The approved 1920 × 1440 camera format is not available. Formats: \(availableFormats.joined(separator: ", ")).")
        }
        return out
    }
    public var isSupported: Bool { unsupportedReasons.isEmpty }
}

public enum PermissionStatus: Equatable { case notDetermined, granted, denied }

/// Camera exposure / focus / white-balance lock outcome, as READ BACK from the device (never assumed).
public struct CameraLockReport: Equatable {
    public var available: Bool
    public var exposureMode: String
    public var focusMode: String
    public var whiteBalanceMode: String
    public var iso: Double?
    public var exposureSeconds: Double?
    public var lensPosition: Double?
    public var errors: [String]
    public init(available: Bool, exposureMode: String, focusMode: String, whiteBalanceMode: String, iso: Double?, exposureSeconds: Double?,
                lensPosition: Double?, errors: [String]) {
        self.available = available; self.exposureMode = exposureMode; self.focusMode = focusMode; self.whiteBalanceMode = whiteBalanceMode
        self.iso = iso; self.exposureSeconds = exposureSeconds; self.lensPosition = lensPosition; self.errors = errors
    }
    public var locked: Bool { exposureMode == "locked" && focusMode == "locked" }
    public var summary: String {
        var s = "exposure=\(exposureMode) focus=\(focusMode) wb=\(whiteBalanceMode)"
        if let iso { s += String(format: " iso=%.0f", iso) }
        if let e = exposureSeconds { s += String(format: " exp=%.5fs", e) }
        if let l = lensPosition { s += String(format: " lens=%.3f", l) }
        if !errors.isEmpty { s += " errors=" + errors.joined(separator: "|") }
        return s
    }
}

/// What a sensor hands over when a capture finishes: the final mesh anchors and the serialised world map.
public struct SensorFinalSnapshot {
    public var meshAnchors: [MeshAnchorSnapshot]?   // nil when the final mesh state could not be read
    public var worldMap: Result<Data, CaptureFailure>
    public init(meshAnchors: [MeshAnchorSnapshot]?, worldMap: Result<Data, CaptureFailure>) { self.meshAnchors = meshAnchors; self.worldMap = worldMap }
}

/// The camera/depth sensor seen by the coordinator. Exactly one implementation runs on a device (ARKit).
public protocol CaptureSensor: AnyObject {
    var capabilities: SensorCapabilities { get }
    var delegate: CaptureSensorDelegate? { get set }
    func permissionStatus() -> PermissionStatus
    func requestPermission(_ done: @escaping (PermissionStatus) -> Void)
    /// Start the single ARSession; every callback arrives on `queue`.
    func start(markers: [MarkerDefinition], queue: DispatchQueue) throws
    /// Unlock, let auto exposure settle for `settle` seconds, lock, then read back (Architecture: lock per segment).
    func lockCamera(settle: Double, completion: @escaping (CameraLockReport) -> Void)
    /// Final mesh anchors + ARWorldMap (asynchronous); called once before stop.
    func finalSnapshot(completion: @escaping (SensorFinalSnapshot) -> Void)
    /// Stop the session and release ARKit resources.
    func stop()
}

public protocol CaptureSensorDelegate: AnyObject {
    func sensor(didOutput frame: CaptureFrameSource)
    func sensor(didUpdateMesh anchors: [MeshAnchorSnapshot], removed: [UUID])
    func sensorWasInterrupted()
    func sensorInterruptionEnded()
    func sensor(didFail error: CaptureFailure)
}

/// Every failure the operator can see, with an actionable message.
public enum CaptureFailure: Error, Equatable {
    case unsupportedDevice([String])
    case permissionDenied
    case insufficientStorage(availableBytes: Int64, requiredBytes: Int64)
    case invalidIdentity([CaptureIdentity.Problem])
    case markersNotMeasured([String])
    case sessionFailed(String)
    case recordingFailed(String)
    case storageWrite(String)
    case worldMapUnavailable(String)
    case noKeyframes
    case finalisation(String)
    case validation([String])

    public var message: String {
        switch self {
        case let .unsupportedDevice(r): return r.joined(separator: " ")
        case .permissionDenied: return "Camera access is off. Open Settings › Privacy & Security › Camera and allow Namma Capture."
        case let .insufficientStorage(a, r):
            return "Not enough free storage: \(ByteCountFormatter.string(fromByteCount: a, countStyle: .file)) free, \(ByteCountFormatter.string(fromByteCount: r, countStyle: .file)) needed. Free up space and try again."
        case .invalidIdentity: return "Enter a venue (lowercase letters, digits and dashes) and a zone such as zone-1."
        case let .markersNotMeasured(ids): return "Measure the printed marker(s) and enter the width: \(ids.joined(separator: ", "))."
        case let .sessionFailed(m): return "The AR session stopped: \(m)"
        case let .recordingFailed(m): return "Video recording failed: \(m)"
        case let .storageWrite(m): return "Could not write capture data: \(m)"
        case let .worldMapUnavailable(m): return "The ARKit world map could not be saved: \(m)"
        case .noKeyframes: return "No keyframes were captured (tracking never reached normal), so there is no bundle to write."
        case let .finalisation(m): return "The bundle could not be finalised: \(m). The captured data is kept as an incomplete capture."
        case let .validation(p): return "The bundle failed validation (\(p.count) problem(s)): " + p.prefix(3).joined(separator: "; ")
        }
    }
}

/// Injected device conditions (thermal state, free storage) so QA and storage checks run in tests.
public struct DeviceConditions {
    public var thermal: () -> ThermalLevel
    public var freeBytes: () -> Int64?
    public init(thermal: @escaping () -> ThermalLevel, freeBytes: @escaping () -> Int64?) { self.thermal = thermal; self.freeBytes = freeBytes }

    /// The real device: ProcessInfo thermal state and the volume's capacity for important usage.
    public static func system(storage url: URL) -> DeviceConditions {
        DeviceConditions(thermal: { ThermalLevel(rawValue: ProcessInfo.processInfo.thermalState.rawValue) },
                         freeBytes: { (try? url.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?.volumeAvailableCapacityForImportantUsage })
    }
}
