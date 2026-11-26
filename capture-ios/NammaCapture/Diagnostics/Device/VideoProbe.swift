import AVFoundation
import CoreVideo
import Foundation
import NammaCaptureEngine

/// M2.6 raw-video feasibility probe (NOT the production VideoRecorder, which is M3). HEVC via AVAssetWriter, fed
/// with copies of ARKit's captured image into the writer's own pixel-buffer pool, so no ARFrame or ARKit buffer is
/// retained. Presentation timestamps come from ARFrame.timestamp (relative to the first frame). No second camera
/// session and no audio. Thread-safety: all methods are called on one serial queue owned by the caller.
final class VideoProbe {
    struct Stats: Codable, Equatable {
        var codec: String
        var width: Int
        var height: Int
        var appended = 0
        var droppedNotReady = 0
        var droppedNoBuffer = 0
        var nonMonotonicPTS = 0
        var copyLatencyMs: [Double] = []
        var firstPTS: Double?
        var lastPTS: Double?
        var fileBytes: Int64?
        var status = "idle"
        var error: String?
    }

    let url: URL
    private var writer: AVAssetWriter?
    private var input: AVAssetWriterInput?
    private var adaptor: AVAssetWriterInputPixelBufferAdaptor?
    private var t0: Double?
    private(set) var stats: Stats

    init(url: URL) {
        self.url = url
        stats = Stats(codec: "hevc", width: 0, height: 0)
    }

    var hevcAvailable: Bool { AVAssetExportSession.allExportPresets().contains(AVAssetExportPresetHEVCHighestQuality) }

    /// Append one frame (copied immediately). Starts the writer on the first frame with that frame's size.
    func append(_ image: CVPixelBuffer, timestamp: Double) {
        if writer == nil { start(width: CVPixelBufferGetWidth(image), height: CVPixelBufferGetHeight(image), format: CVPixelBufferGetPixelFormatType(image), at: timestamp) }
        guard let input, let adaptor, let t0, writer?.status == .writing else { return }
        guard input.isReadyForMoreMediaData else { stats.droppedNotReady += 1; return }
        guard let pool = adaptor.pixelBufferPool else { stats.droppedNoBuffer += 1; return }
        var out: CVPixelBuffer?
        guard CVPixelBufferPoolCreatePixelBuffer(nil, pool, &out) == kCVReturnSuccess, let dst = out else { stats.droppedNoBuffer += 1; return }
        let c0 = CACurrentMediaTime()
        PixelBufferCopy.copy(image, into: dst)
        stats.copyLatencyMs.append((CACurrentMediaTime() - c0) * 1000)
        let pts = timestamp - t0
        if let last = stats.lastPTS, pts <= last { stats.nonMonotonicPTS += 1; return }
        if adaptor.append(dst, withPresentationTime: CMTime(seconds: pts, preferredTimescale: 600_000)) {
            stats.appended += 1
            stats.lastPTS = pts
            if stats.firstPTS == nil { stats.firstPTS = pts }
        } else {
            stats.error = writer?.error?.localizedDescription
        }
    }

    private func start(width: Int, height: Int, format: OSType, at t: Double) {
        do {
            try? FileManager.default.removeItem(at: url)
            let w = try AVAssetWriter(outputURL: url, fileType: .mov)
            let settings: [String: Any] = [AVVideoCodecKey: AVVideoCodecType.hevc, AVVideoWidthKey: width, AVVideoHeightKey: height]
            let i = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
            i.expectsMediaDataInRealTime = true
            let a = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: i, sourcePixelBufferAttributes: [
                kCVPixelBufferPixelFormatTypeKey as String: format, kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height])
            guard w.canAdd(i) else { stats.status = "failed"; stats.error = "cannot add HEVC input"; return }
            w.add(i)
            guard w.startWriting() else { stats.status = "failed"; stats.error = w.error?.localizedDescription; return }
            w.startSession(atSourceTime: .zero)
            writer = w; input = i; adaptor = a; t0 = t
            stats.width = width; stats.height = height; stats.status = "writing"
        } catch {
            stats.status = "failed"
            stats.error = error.localizedDescription
        }
    }

    func finish(completion: @escaping (Stats) -> Void) {
        guard let writer, let input else { completion(stats); return }
        input.markAsFinished()
        writer.finishWriting { [self] in
            stats.status = writer.status == .completed ? "completed" : "failed"
            if let e = writer.error { stats.error = e.localizedDescription }
            stats.fileBytes = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.int64Value
            completion(stats)
        }
    }
}
