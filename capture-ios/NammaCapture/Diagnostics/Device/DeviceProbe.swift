import ARKit
import Foundation
import NammaDiagnostics
import UIKit

/// Reads what this device and ARKit actually support (never assumed from the model name).
enum DeviceProbe {
    /// Hardware identifier such as "iPhone16,1" (the marketing name is not reliable for LiDAR detection).
    static var hardwareModel: String {
        #if targetEnvironment(simulator)
        return ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"].map { "Simulator(\($0))" } ?? "Simulator"
        #else
        var info = utsname()
        uname(&info)
        return withUnsafeBytes(of: &info.machine) { raw in
            String(decoding: raw.prefix { $0 != 0 }, as: UTF8.self)
        }
        #endif
    }

    static var isSimulator: Bool {
        #if targetEnvironment(simulator)
        return true
        #else
        return false
        #endif
    }

    static func capabilityReport() -> CapabilityReport {
        let world = ARWorldTrackingConfiguration.isSupported
        let formats = world ? ARWorldTrackingConfiguration.supportedVideoFormats.map(videoFormat) : []
        var configurable = false
        if world, #available(iOS 16.0, *) {
            configurable = ARWorldTrackingConfiguration.configurableCaptureDeviceForPrimaryCamera != nil
        }
        return CapabilityReport(
            deviceModel: hardwareModel,
            systemVersion: "\(UIDevice.current.systemName) \(UIDevice.current.systemVersion)",
            worldTracking: world,
            sceneDepth: world && ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth),
            smoothedSceneDepth: world && ARWorldTrackingConfiguration.supportsFrameSemantics(.smoothedSceneDepth),
            sceneReconstructionMesh: world && ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh),
            sceneReconstructionMeshWithClassification: world && ARWorldTrackingConfiguration.supportsSceneReconstruction(.meshWithClassification),
            imageTracking: ARImageTrackingConfiguration.isSupported,
            videoFormats: formats,
            configurableCaptureDevice: configurable,
            freeStorageBytes: freeStorage(),
            isSimulator: isSimulator)
    }

    static func videoFormat(_ f: ARConfiguration.VideoFormat) -> CapabilityReport.VideoFormat {
        var highRes = false
        if #available(iOS 16.0, *) { highRes = ARWorldTrackingConfiguration.recommendedVideoFormatForHighResolutionFrameCapturing == f }
        return CapabilityReport.VideoFormat(
            width: Int(f.imageResolution.width), height: Int(f.imageResolution.height), framesPerSecond: f.framesPerSecond,
            isRecommendedForHighResolution: highRes,
            captureDevicePosition: f.captureDevicePosition == .back ? "back" : f.captureDevicePosition == .front ? "front" : "unspecified",
            captureDeviceType: f.captureDeviceType.rawValue)
    }

    static func freeStorage() -> Int64? {
        let url = URL(fileURLWithPath: NSHomeDirectory())
        return (try? url.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?.volumeAvailableCapacityForImportantUsage
    }

    /// Resident memory footprint (phys_footprint), the figure jetsam uses.
    static func memoryFootprintMB() -> Double {
        var info = task_vm_info_data_t()
        var count = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<integer_t>.size)
        let kr = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count) }
        }
        return kr == KERN_SUCCESS ? Double(info.phys_footprint) / 1_048_576 : -1
    }
}

// PixelBufferCopy moved to NammaCaptureEngine (Capture/FrameSink.swift) in M3-A: one implementation shared by the
// production capture path and these M2 diagnostics.
