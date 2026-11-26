#if os(iOS) && canImport(ARKit)
import ARKit
import AVFoundation
import Foundation
import NammaCore
import NammaDiagnostics
import UIKit

/// The production ARKit sensor (Architecture §6.1 CaptureSession, M3-A). The single owner of one ARSession:
///
/// - `ARWorldTrackingConfiguration` with the approved back-camera 1920 × 1440 format; if that format is not offered
///   the capture does not start (the incompatibility and every offered format are reported; nothing is substituted).
/// - Primary depth = `sceneDepth` (never `smoothedSceneDepth`); mesh scene reconstruction where supported.
/// - Image marker detection from the operator-MEASURED widths (automatic scale estimation off: measured size rules).
/// - Exposure / focus / white balance through `configurableCaptureDeviceForPrimaryCamera`, read back after locking.
/// - No AVCaptureSession, no RoomPlan, no audio.
///
/// Frames are delivered synchronously on the engine queue as `ARFrameSource`, valid only during that call.
public final class ARKitCaptureSession: NSObject, CaptureSensor, ARSessionDelegate {
    public let session = ARSession()
    public weak var delegate: CaptureSensorDelegate?
    private var queue: DispatchQueue?
    private var meshLastCopied: [UUID: TimeInterval] = [:]
    private var markerIds: Set<String> = []
    public let meshUpdateInterval: TimeInterval = 1.0   // (P) per-anchor copy throttle for mesh updates

    public override init() {
        super.init()
        session.delegate = self
    }

    // MARK: capabilities

    public var capabilities: SensorCapabilities { Self.probe() }

    public static func probe() -> SensorCapabilities {
        let world = ARWorldTrackingConfiguration.isSupported
        let formats = world ? ARWorldTrackingConfiguration.supportedVideoFormats : []
        var configurable = false
        if world, #available(iOS 16.0, *) { configurable = ARWorldTrackingConfiguration.configurableCaptureDeviceForPrimaryCamera != nil }
        #if targetEnvironment(simulator)
        let simulator = true
        let model = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"].map { "Simulator(\($0))" } ?? "Simulator"
        #else
        let simulator = false
        var info = utsname(); uname(&info)
        let model = withUnsafeBytes(of: &info.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
        #endif
        return SensorCapabilities(
            worldTracking: world,
            sceneDepth: world && ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth),
            sceneReconstruction: world && ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh),
            imageTracking: world,
            approvedFormatAvailable: approvedFormat(formats) != nil,
            availableFormats: formats.map { "\(Int($0.imageResolution.width))x\(Int($0.imageResolution.height))@\($0.framesPerSecond)\($0.captureDevicePosition == .back ? "" : "(front)")" },
            configurableCamera: configurable, isSimulator: simulator, deviceModel: model,
            systemVersion: "\(UIDevice.current.systemName) \(UIDevice.current.systemVersion)")
    }

    /// The approved format (FormatSelection: back camera, exactly 1920 × 1440, highest frame rate).
    static func approvedFormat(_ formats: [ARConfiguration.VideoFormat]) -> ARConfiguration.VideoFormat? {
        let reports = formats.map {
            CapabilityReport.VideoFormat(width: Int($0.imageResolution.width), height: Int($0.imageResolution.height), framesPerSecond: $0.framesPerSecond,
                                         isRecommendedForHighResolution: false,
                                         captureDevicePosition: $0.captureDevicePosition == .back ? "back" : "other", captureDeviceType: $0.captureDeviceType.rawValue)
        }
        return FormatSelection.approvedFormatIndex(reports).map { formats[$0] }
    }

    // MARK: permission

    public func permissionStatus() -> PermissionStatus {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: return .granted
        case .notDetermined: return .notDetermined
        default: return .denied
        }
    }

    public func requestPermission(_ done: @escaping (PermissionStatus) -> Void) {
        AVCaptureDevice.requestAccess(for: .video) { done($0 ? .granted : .denied) }
    }

    // MARK: run

    public func start(markers: [MarkerDefinition], queue: DispatchQueue) throws {
        let caps = capabilities
        guard caps.isSupported else { throw CaptureFailure.unsupportedDevice(caps.unsupportedReasons) }
        guard let format = Self.approvedFormat(ARWorldTrackingConfiguration.supportedVideoFormats) else {
            throw CaptureFailure.unsupportedDevice(["The approved 1920 × 1440 format is not available: \(caps.availableFormats.joined(separator: ", "))"])
        }
        let cfg = ARWorldTrackingConfiguration()
        cfg.videoFormat = format
        cfg.frameSemantics.insert(.sceneDepth)                  // primary depth; smoothedSceneDepth is never enabled
        if caps.sceneReconstruction { cfg.sceneReconstruction = .mesh }
        cfg.environmentTexturing = .none
        cfg.worldAlignment = .gravity
        var refs = Set<ARReferenceImage>()
        for m in markers {
            guard let w = m.measuredWidthMetres, let url = Bundle.main.url(forResource: m.imageName, withExtension: "png"),
                  let img = UIImage(contentsOfFile: url.path)?.cgImage else { continue }
            let r = ARReferenceImage(img, orientation: .up, physicalWidth: CGFloat(w))
            r.name = m.id
            refs.insert(r)
        }
        markerIds = Set(markers.map(\.id))
        cfg.detectionImages = refs
        cfg.maximumNumberOfTrackedImages = max(1, min(refs.count, 4))
        cfg.automaticImageScaleEstimationEnabled = false        // the measured width is authoritative
        self.queue = queue
        session.delegateQueue = queue
        meshLastCopied = [:]
        session.run(cfg, options: [.resetTracking, .removeExistingAnchors])
    }

    public func stop() { session.pause() }

    // MARK: camera control

    public func lockCamera(settle: Double, completion: @escaping (CameraLockReport) -> Void) {
        guard #available(iOS 16.0, *), let device = ARWorldTrackingConfiguration.configurableCaptureDeviceForPrimaryCamera else {
            completion(CameraLockReport(available: false, exposureMode: "n/a", focusMode: "n/a", whiteBalanceMode: "n/a", iso: nil, exposureSeconds: nil, lensPosition: nil,
                                        errors: ["configurableCaptureDeviceForPrimaryCamera is nil"]))
            return
        }
        var errors: [String] = []
        do {   // back to automatic so the new segment settles on its own scene
            try device.lockForConfiguration()
            if device.isExposureModeSupported(.continuousAutoExposure) { device.exposureMode = .continuousAutoExposure }
            if device.isFocusModeSupported(.continuousAutoFocus) { device.focusMode = .continuousAutoFocus }
            if device.isWhiteBalanceModeSupported(.continuousAutoWhiteBalance) { device.whiteBalanceMode = .continuousAutoWhiteBalance }
            device.unlockForConfiguration()
        } catch { errors.append("unlock: \(error.localizedDescription)") }
        let q = queue ?? DispatchQueue.global()
        q.asyncAfter(deadline: .now() + settle) {
            do {
                try device.lockForConfiguration()
                if device.isExposureModeSupported(.locked) { device.exposureMode = .locked } else { errors.append("exposure lock unsupported") }
                if device.isFocusModeSupported(.locked) { device.focusMode = .locked } else { errors.append("focus lock unsupported") }
                if device.isWhiteBalanceModeSupported(.locked) { device.whiteBalanceMode = .locked } else { errors.append("white-balance lock unsupported") }
                device.unlockForConfiguration()
            } catch { errors.append("lock: \(error.localizedDescription)") }
            q.asyncAfter(deadline: .now() + 0.5) {   // read back what the device actually did
                completion(CameraLockReport(available: true, exposureMode: Self.name(device.exposureMode), focusMode: Self.name(device.focusMode),
                                            whiteBalanceMode: Self.name(device.whiteBalanceMode), iso: Double(device.iso),
                                            exposureSeconds: device.exposureDuration.seconds, lensPosition: Double(device.lensPosition), errors: errors))
            }
        }
    }

    static func name(_ m: AVCaptureDevice.ExposureMode) -> String {
        switch m { case .locked: return "locked"; case .autoExpose: return "autoExpose"; case .continuousAutoExposure: return "continuousAuto"; case .custom: return "custom"; @unknown default: return "unknown" }
    }
    static func name(_ m: AVCaptureDevice.FocusMode) -> String {
        switch m { case .locked: return "locked"; case .autoFocus: return "autoFocus"; case .continuousAutoFocus: return "continuousAuto"; @unknown default: return "unknown" }
    }
    static func name(_ m: AVCaptureDevice.WhiteBalanceMode) -> String {
        switch m { case .locked: return "locked"; case .autoWhiteBalance: return "auto"; case .continuousAutoWhiteBalance: return "continuousAuto"; @unknown default: return "unknown" }
    }

    // MARK: final state

    public func finalSnapshot(completion: @escaping (SensorFinalSnapshot) -> Void) {
        let anchors = session.currentFrame.map { $0.anchors.compactMap { $0 as? ARMeshAnchor }.map(Self.snapshot) }
        session.getCurrentWorldMap { map, error in
            let result: Result<Data, CaptureFailure>
            if let map {
                do { result = .success(try NSKeyedArchiver.archivedData(withRootObject: map, requiringSecureCoding: true)) }
                catch { result = .failure(.worldMapUnavailable(error.localizedDescription)) }
            } else {
                result = .failure(.worldMapUnavailable(error?.localizedDescription ?? "ARKit returned no world map"))
            }
            completion(SensorFinalSnapshot(meshAnchors: anchors, worldMap: result))
        }
    }

    /// Copy an ARMeshAnchor's geometry out of its Metal buffers (offset + stride honoured).
    static func snapshot(_ a: ARMeshAnchor) -> MeshAnchorSnapshot {
        let g = a.geometry
        let v = g.vertices
        let vertices = v.format == .float3
            ? MeshExporter.copyVertices(from: UnsafeRawPointer(v.buffer.contents()), offset: v.offset, stride: v.stride, count: v.count) : []
        let f = g.faces
        let triangles = f.primitiveType == .triangle
            ? MeshExporter.copyIndices(from: UnsafeRawPointer(f.buffer.contents()), faceCount: f.count, bytesPerIndex: f.bytesPerIndex, indicesPerFace: f.indexCountPerPrimitive) : []
        return MeshAnchorSnapshot(id: a.identifier, transform: columnMajor(a.transform), vertices: vertices, triangles: triangles)
    }

    /// ARKit camera and anchor transforms are rigid, but on device their bottom row carries float noise (first real
    /// capture: 107 of 264 keyframes rejected as "not an affine column-major matrix"). Written as exactly 0, 0, 0, 1.
    static func columnMajor(_ m: simd_float4x4) -> [Double] {
        var v = [m.columns.0, m.columns.1, m.columns.2, m.columns.3].flatMap { [Double($0.x), Double($0.y), Double($0.z), Double($0.w)] }
        v[3] = 0; v[7] = 0; v[11] = 0; v[15] = 1
        return v
    }

    // MARK: ARSessionDelegate (engine queue)

    public func session(_ session: ARSession, didUpdate frame: ARFrame) {
        delegate?.sensor(didOutput: ARFrameSource(frame, markerIds: markerIds))
    }

    public func session(_ session: ARSession, didAdd anchors: [ARAnchor]) { mesh(anchors, throttle: false) }
    public func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) { mesh(anchors, throttle: true) }
    public func session(_ session: ARSession, didRemove anchors: [ARAnchor]) {
        let ids = anchors.compactMap { $0 as? ARMeshAnchor }.map(\.identifier)
        ids.forEach { meshLastCopied.removeValue(forKey: $0) }
        if !ids.isEmpty { delegate?.sensor(didUpdateMesh: [], removed: ids) }
    }

    private func mesh(_ anchors: [ARAnchor], throttle: Bool) {
        let now = ProcessInfo.processInfo.systemUptime
        let due = anchors.compactMap { $0 as? ARMeshAnchor }.filter { !throttle || now - (meshLastCopied[$0.identifier] ?? 0) >= meshUpdateInterval }
        guard !due.isEmpty else { return }
        due.forEach { meshLastCopied[$0.identifier] = now }
        delegate?.sensor(didUpdateMesh: due.map(Self.snapshot), removed: [])
    }

    public func session(_ session: ARSession, didFailWithError error: Error) { delegate?.sensor(didFail: .sessionFailed(error.localizedDescription)) }
    public func sessionWasInterrupted(_ session: ARSession) { delegate?.sensorWasInterrupted() }
    public func sessionInterruptionEnded(_ session: ARSession) { delegate?.sensorInterruptionEnded() }
    public func sessionShouldAttemptRelocalization(_ session: ARSession) -> Bool { true }
}

/// One ARFrame as a capture frame source. Valid only during the delegate call; FrameSink copies what it keeps.
struct ARFrameSource: CaptureFrameSource {
    private let frame: ARFrame
    let meta: FrameMeta

    init(_ frame: ARFrame, markerIds: Set<String>) {
        self.frame = frame
        let cam = frame.camera
        let k = cam.intrinsics
        let (tracking, reason) = Self.tracking(cam.trackingState)
        let sightings: [MarkerSighting] = frame.anchors.compactMap { $0 as? ARImageAnchor }.compactMap { a in
            guard let id = a.referenceImage.name, markerIds.contains(id) else { return nil }
            let s = a.referenceImage.physicalSize
            return MarkerSighting(markerId: id, worldFromMarker: ARKitCaptureSession.columnMajor(a.transform),
                                  size: [Double(s.width), Double(s.height)], isTracked: a.isTracked)
        }
        meta = FrameMeta(t: frame.timestamp, transform: ARKitCaptureSession.columnMajor(cam.transform),
                         intrinsics: [Double(k[0][0]), Double(k[1][1]), Double(k[2][0]), Double(k[2][1])],
                         imageWidth: CVPixelBufferGetWidth(frame.capturedImage), imageHeight: CVPixelBufferGetHeight(frame.capturedImage),
                         tracking: tracking, trackingReason: reason, depthAvailable: frame.sceneDepth != nil, markers: sightings)
    }

    static func tracking(_ s: ARCamera.TrackingState) -> (TrackingState, String?) {
        switch s {
        case .normal: return (.normal, nil)
        case .notAvailable: return (.notAvailable, nil)
        case let .limited(r):
            switch r {
            case .initializing: return (.limited, "initializing")
            case .excessiveMotion: return (.limited, "excessiveMotion")
            case .insufficientFeatures: return (.limited, "insufficientFeatures")
            case .relocalizing: return (.limited, "relocalizing")
            @unknown default: return (.limited, nil)
            }
        }
    }

    func sharpness(stride: Int) -> Double? { Sharpness.of(frame.capturedImage, stride: stride) }
    func copyImage() -> CVPixelBuffer? { PixelBufferCopy.copy(frame.capturedImage) }
    var videoSource: CVPixelBuffer? { frame.capturedImage }

    func copyDepth() -> OwnedDepth? {
        guard let d = frame.sceneDepth else { return nil }   // sceneDepth only, never smoothedSceneDepth
        let w = CVPixelBufferGetWidth(d.depthMap), h = CVPixelBufferGetHeight(d.depthMap)
        guard CVPixelBufferGetPixelFormatType(d.depthMap) == kCVPixelFormatType_DepthFloat32 else { return nil }
        let depth = PixelBufferCopy.packedBytes(d.depthMap, bytesPerPixel: 4)
        var conf: Data?
        if let c = d.confidenceMap, CVPixelBufferGetWidth(c) == w, CVPixelBufferGetHeight(c) == h,
           CVPixelBufferGetPixelFormatType(c) == kCVPixelFormatType_OneComponent8 {
            conf = PixelBufferCopy.packedBytes(c, bytesPerPixel: 1)
        }
        return OwnedDepth(width: w, height: h, depth: depth, confidence: conf)
    }
}
#endif
