import NammaCore
import Foundation

// Records written by the M2 diagnostic app. A diagnostic export is NOT a capture bundle: it is labelled
// `namma-diagnostic-export` and is never validated or passed off as `namma-capture-bundle` (CAP-7).

/// Device thermal state (ProcessInfo.ThermalState), as a stable string for logs.
public enum ThermalLevel: String, Codable, CaseIterable {
    case nominal, fair, serious, critical, unknown

    /// Map ProcessInfo.ThermalState.rawValue (0…3).
    public init(rawValue raw: Int) {
        switch raw {
        case 0: self = .nominal
        case 1: self = .fair
        case 2: self = .serious
        case 3: self = .critical
        default: self = .unknown
        }
    }

    /// The capture QA gate (Architecture §8): rest the phone at "serious" or worse.
    public var requiresRest: Bool { self == .serious || self == .critical }
}

/// What the device and ARKit report they can do (filled on the device; Codable for export).
public struct CapabilityReport: Codable, Equatable {
    public var deviceModel: String          // hardware identifier, e.g. "iPhone16,1"
    public var systemVersion: String
    public var worldTracking: Bool
    public var sceneDepth: Bool
    public var smoothedSceneDepth: Bool
    public var sceneReconstructionMesh: Bool
    public var sceneReconstructionMeshWithClassification: Bool
    public var imageTracking: Bool
    public var videoFormats: [VideoFormat]
    public var configurableCaptureDevice: Bool
    public var freeStorageBytes: Int64?
    public var isSimulator: Bool

    /// LiDAR-dependent capture needs scene depth AND mesh reconstruction (ARKit only offers them with LiDAR).
    public var hasLiDARCapture: Bool { sceneDepth && sceneReconstructionMesh }

    public struct VideoFormat: Codable, Equatable {
        public var width: Int
        public var height: Int
        public var framesPerSecond: Int
        public var isRecommendedForHighResolution: Bool
        public var captureDevicePosition: String
        public var captureDeviceType: String
        public init(width: Int, height: Int, framesPerSecond: Int, isRecommendedForHighResolution: Bool = false,
                    captureDevicePosition: String = "back", captureDeviceType: String = "") {
            self.width = width; self.height = height; self.framesPerSecond = framesPerSecond
            self.isRecommendedForHighResolution = isRecommendedForHighResolution
            self.captureDevicePosition = captureDevicePosition; self.captureDeviceType = captureDeviceType
        }
    }

    public init(deviceModel: String, systemVersion: String, worldTracking: Bool, sceneDepth: Bool, smoothedSceneDepth: Bool,
                sceneReconstructionMesh: Bool, sceneReconstructionMeshWithClassification: Bool, imageTracking: Bool,
                videoFormats: [VideoFormat], configurableCaptureDevice: Bool, freeStorageBytes: Int64?, isSimulator: Bool) {
        self.deviceModel = deviceModel; self.systemVersion = systemVersion; self.worldTracking = worldTracking
        self.sceneDepth = sceneDepth; self.smoothedSceneDepth = smoothedSceneDepth
        self.sceneReconstructionMesh = sceneReconstructionMesh
        self.sceneReconstructionMeshWithClassification = sceneReconstructionMeshWithClassification
        self.imageTracking = imageTracking; self.videoFormats = videoFormats
        self.configurableCaptureDevice = configurableCaptureDevice; self.freeStorageBytes = freeStorageBytes
        self.isSimulator = isSimulator
    }
}

/// The approved capture resolution (Architecture §3: 1920 × 1440) and the rule for picking an ARKit video format.
public enum FormatSelection {
    public static let approvedWidth = 1920, approvedHeight = 1440

    /// Index of the back-camera format with exactly 1920 × 1440, preferring the highest frame rate; nil when absent
    /// (the caller must then report the available formats rather than silently using another resolution).
    public static func approvedFormatIndex(_ formats: [CapabilityReport.VideoFormat]) -> Int? {
        formats.indices.filter { formats[$0].width == approvedWidth && formats[$0].height == approvedHeight && formats[$0].captureDevicePosition == "back" }
            .max(by: { formats[$0].framesPerSecond < formats[$1].framesPerSecond })
    }
}

/// One sampled ARFrame, with everything read from that same frame (no cross-frame pairing).
public struct DiagnosticFrame: Codable, Equatable {
    public var seq: Int
    public var t: Double                  // ARFrame.timestamp (s)
    public var transform: [Double]        // camera → ARKit world, column-major (16)
    public var intrinsics: [Double]       // [fx, fy, cx, cy] of this frame
    public var imageWidth: Int
    public var imageHeight: Int
    public var depthWidth: Int?
    public var depthHeight: Int?
    public var confidenceWidth: Int?
    public var confidenceHeight: Int?
    public var depthAvailable: Bool
    public var confidenceAvailable: Bool
    public var tracking: TrackingState
    public var trackingReason: String?
    public var exposureDuration: Double?
    public var exposureOffset: Double?

    public init(seq: Int, t: Double, transform: [Double], intrinsics: [Double], imageWidth: Int, imageHeight: Int,
         depthWidth: Int?, depthHeight: Int?, confidenceWidth: Int?, confidenceHeight: Int?, depthAvailable: Bool,
         confidenceAvailable: Bool, tracking: TrackingState, trackingReason: String? = nil,
         exposureDuration: Double? = nil, exposureOffset: Double? = nil) {
        self.seq = seq; self.t = t; self.transform = transform; self.intrinsics = intrinsics
        self.imageWidth = imageWidth; self.imageHeight = imageHeight; self.depthWidth = depthWidth; self.depthHeight = depthHeight
        self.confidenceWidth = confidenceWidth; self.confidenceHeight = confidenceHeight
        self.depthAvailable = depthAvailable; self.confidenceAvailable = confidenceAvailable
        self.tracking = tracking; self.trackingReason = trackingReason
        self.exposureDuration = exposureDuration; self.exposureOffset = exposureOffset
    }

    /// Problems with this record against the shared contracts (empty = consistent).
    public func problems() -> [String] {
        var out: [String] = []
        if transform.count != 16 { out.append("transform must have 16 numbers") }
        else if transform[3] != 0 || transform[7] != 0 || transform[11] != 0 || transform[15] != 1 { out.append("transform is not affine column-major") }
        if intrinsics.count != 4 || intrinsics.contains(where: { !($0 > 0) }) { out.append("intrinsics must be 4 positive numbers") }
        if depthAvailable != (depthWidth != nil) { out.append("depth flag and depth size disagree") }
        if let dw = depthWidth, let dh = depthHeight, confidenceAvailable, (dw, dh) != (confidenceWidth ?? -1, confidenceHeight ?? -1) {
            out.append("depth and confidence sizes differ")
        }
        return out
    }
}

/// One marker (ARImageAnchor) observation, plus the projected and Vision-detected corners when available.
public struct DiagnosticMarker: Codable, Equatable {
    public var markerId: String
    public var frameSeq: Int
    public var t: Double
    public var declaredSize: [Double]          // metres [width, height] given to ARKit (from the measured print)
    public var estimatedScaleFactor: Double?   // ARImageAnchor.estimatedScaleFactor
    public var worldFromMarker: [Double]       // column-major
    public var isTracked: Bool
    public var predictedCornersPx: [[Double]]? // TL, TR, BR, BL through CameraModel (CAP-P1/P3)
    public var arkitProjectedCornersPx: [[Double]]? // the same corners through ARCamera.projectPoint
    public var detectedCornersPx: [[Double]]?  // Vision rectangle corners matched to TL, TR, BR, BL

    public init(markerId: String, frameSeq: Int, t: Double, declaredSize: [Double], estimatedScaleFactor: Double?, worldFromMarker: [Double],
         isTracked: Bool, predictedCornersPx: [[Double]]?, arkitProjectedCornersPx: [[Double]]?, detectedCornersPx: [[Double]]?) {
        self.markerId = markerId; self.frameSeq = frameSeq; self.t = t; self.declaredSize = declaredSize
        self.estimatedScaleFactor = estimatedScaleFactor; self.worldFromMarker = worldFromMarker; self.isTracked = isTracked
        self.predictedCornersPx = predictedCornersPx; self.arkitProjectedCornersPx = arkitProjectedCornersPx; self.detectedCornersPx = detectedCornersPx
    }
}

/// Periodic resource sample (fixed interval, all periods logged, not only favourable ones).
public struct MetricSample: Codable, Equatable {
    public var t: Double                 // seconds since the experiment started (monotonic clock)
    public var frames: Int
    public var droppedSamples: Int       // diagnostic samples dropped because the bounded queue was full
    public var queueDepth: Int
    public var processingLatencyMs: Double?
    public var memoryFootprintMB: Double
    public var thermal: ThermalLevel
    public var batteryLevel: Double?     // 0…1, nil when unavailable
    public var tracking: TrackingState
    public var meshAnchors: Int
    public var meshUpdatesTotal: Int

    public init(t: Double, frames: Int, droppedSamples: Int, queueDepth: Int, processingLatencyMs: Double?, memoryFootprintMB: Double,
         thermal: ThermalLevel, batteryLevel: Double?, tracking: TrackingState, meshAnchors: Int, meshUpdatesTotal: Int) {
        self.t = t; self.frames = frames; self.droppedSamples = droppedSamples; self.queueDepth = queueDepth
        self.processingLatencyMs = processingLatencyMs; self.memoryFootprintMB = memoryFootprintMB; self.thermal = thermal
        self.batteryLevel = batteryLevel; self.tracking = tracking; self.meshAnchors = meshAnchors; self.meshUpdatesTotal = meshUpdatesTotal
    }
}

/// Manifest of a diagnostic export folder. Deliberately a different format from the capture bundle.
public struct DiagnosticExportManifest: Codable, Equatable {
    public static let formatName = "namma-diagnostic-export"
    public var format: String
    public var version: Int
    public var experiment: String
    public var createdAt: String
    public var isCaptureBundle: Bool      // always false (CAP-7: diagnostics are never presented as a bundle)
    public var synthetic: Bool            // true only for generated test data
    public var device: CapabilityReport?
    public var files: [File]
    public var notes: [String]

    public struct File: Codable, Equatable {
        public var path: String
        public var bytes: Int
        public var sha256: String
        public init(path: String, bytes: Int, sha256: String) { self.path = path; self.bytes = bytes; self.sha256 = sha256 }
    }

    public init(experiment: String, createdAt: String, synthetic: Bool, device: CapabilityReport?, files: [File], notes: [String] = []) {
        self.format = Self.formatName; self.version = 1; self.experiment = experiment; self.createdAt = createdAt
        self.isCaptureBundle = false; self.synthetic = synthetic; self.device = device; self.files = files; self.notes = notes
    }

    /// Problems with the manifest (empty = valid).
    public func problems() -> [String] {
        var out: [String] = []
        if format != Self.formatName { out.append("format must be \(Self.formatName)") }
        if version != 1 { out.append("version must be 1") }
        if isCaptureBundle { out.append("a diagnostic export is never a capture bundle") }
        if experiment.isEmpty { out.append("experiment is required") }
        if ISO8601DateFormatter().date(from: createdAt) == nil { out.append("createdAt must be ISO 8601") }
        let paths = files.map(\.path)
        if Set(paths).count != paths.count { out.append("duplicate file path") }
        for f in files {
            if f.path.hasPrefix("/") || f.path.split(separator: "/").contains("..") || f.path == "manifest.json" { out.append("bad path \(f.path)") }
            if f.sha256.count != 64 || f.sha256.contains(where: { !"0123456789abcdef".contains($0) }) { out.append("bad sha256 for \(f.path)") }
        }
        return out
    }
}

