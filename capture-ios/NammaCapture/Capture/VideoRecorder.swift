import AVFoundation
import CoreVideo
import Foundation

/// Production raw-video recorder (Architecture §6.1 VideoRecorder, M3-A.6), grown from the M2 VideoProbe.
///
/// - HEVC in a QuickTime `video.mov` through AVAssetWriter; no audio; no second camera session.
/// - Source: the ARKit captured image of the running session, copied synchronously into the writer's own pixel
///   buffer pool (owned buffers; the ARFrame is never retained).
/// - Timing contract: **video PTS = ARFrame.timestamp − t0**, where t0 is the timestamp of the first recorded
///   frame (written to capture_log.csv as `video_start`). Pauses and interruptions are NOT removed: no frames are
///   appended while paused, so the video timeline keeps the real gap and every video time maps back to the ARKit
///   session clock by adding t0.
/// - Native landscape orientation, as captured (the same orientation as the keyframes; no rotation metadata).
/// - Backpressure: when the writer input is not ready the frame is dropped and counted (the writer's own queue is
///   the only buffer); non-monotonic timestamps are refused and counted.
public final class VideoRecorder: @unchecked Sendable {
    public struct Stats: Equatable {
        public var appended = 0
        public var droppedNotReady = 0
        public var droppedNoBuffer = 0
        public var droppedNonMonotonic = 0
        public var t0: Double?
        public var lastPTS: Double?
        public var width = 0
        public var height = 0
        public var maxCopyMs: Double = 0
        public var state = "idle"
        public var error: String?
        public var fileBytes: Int64?
    }

    public let url: URL
    private var writer: AVAssetWriter?
    private var input: AVAssetWriterInput?
    private var adaptor: AVAssetWriterInputPixelBufferAdaptor?
    private let lock = NSLock()
    private var stats = Stats()
    private var finished = false
    private var lastOffered: Double?   // last source timestamp offered (monotonicity is checked on the source)

    public init(url: URL) { self.url = url }

    public var snapshot: Stats { lock.lock(); defer { lock.unlock() }; return stats }

    /// PTS (seconds) of a frame at ARKit time `t` for a recording that started at `t0`.
    public static func presentationTime(t: Double, t0: Double) -> Double { t - t0 }

    /// Append one frame (copied before returning). Starts the writer on the first frame. Call from one queue.
    @discardableResult
    public func append(_ image: CVPixelBuffer, timestamp t: Double) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard !finished else { return false }
        if writer == nil { start(image, at: t) }
        guard let input, let adaptor, let t0 = stats.t0, writer?.status == .writing else { return false }
        let pts = Self.presentationTime(t: t, t0: t0)
        if let last = lastOffered, pts <= last { stats.droppedNonMonotonic += 1; return false }
        lastOffered = pts
        guard input.isReadyForMoreMediaData else { stats.droppedNotReady += 1; return false }
        guard let pool = adaptor.pixelBufferPool else { stats.droppedNoBuffer += 1; return false }
        var out: CVPixelBuffer?
        guard CVPixelBufferPoolCreatePixelBuffer(nil, pool, &out) == kCVReturnSuccess, let dst = out else { stats.droppedNoBuffer += 1; return false }
        let c0 = CFAbsoluteTimeGetCurrent()
        PixelBufferCopy.copy(image, into: dst)
        stats.maxCopyMs = max(stats.maxCopyMs, (CFAbsoluteTimeGetCurrent() - c0) * 1000)
        if adaptor.append(dst, withPresentationTime: CMTime(seconds: pts, preferredTimescale: 600_000)) {
            stats.appended += 1
            stats.lastPTS = pts
            return true
        }
        stats.state = "failed"
        stats.error = writer?.error?.localizedDescription ?? "append failed"
        return false
    }

    private func start(_ image: CVPixelBuffer, at t: Double) {
        let w = CVPixelBufferGetWidth(image), h = CVPixelBufferGetHeight(image), format = CVPixelBufferGetPixelFormatType(image)
        do {
            try? FileManager.default.removeItem(at: url)
            let wr = try AVAssetWriter(outputURL: url, fileType: .mov)
            let settings: [String: Any] = [AVVideoCodecKey: AVVideoCodecType.hevc, AVVideoWidthKey: w, AVVideoHeightKey: h]
            let i = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
            i.expectsMediaDataInRealTime = true
            let a = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: i, sourcePixelBufferAttributes: [
                kCVPixelBufferPixelFormatTypeKey as String: format, kCVPixelBufferWidthKey as String: w, kCVPixelBufferHeightKey as String: h])
            guard wr.canAdd(i) else { stats.state = "failed"; stats.error = "cannot add an HEVC input"; finished = true; return }
            wr.add(i)
            guard wr.startWriting() else { stats.state = "failed"; stats.error = wr.error?.localizedDescription ?? "startWriting failed"; finished = true; return }
            wr.startSession(atSourceTime: .zero)
            writer = wr; input = i; adaptor = a
            stats.t0 = t; stats.width = w; stats.height = h; stats.state = "writing"
        } catch {
            stats.state = "failed"; stats.error = error.localizedDescription; finished = true
        }
    }

    /// Finish asynchronously. The result says whether `video.mov` is a complete file; on failure or when no frame
    /// was recorded the partial file is removed (a broken video is never left in a bundle).
    public func finish(completion: @escaping (Stats) -> Void) {
        lock.lock()
        finished = true
        guard let writer, let input, writer.status == .writing, stats.appended > 0 else {
            if stats.state != "failed" { stats.state = stats.appended == 0 ? "empty" : "failed" }
            let s = stats
            lock.unlock()
            try? FileManager.default.removeItem(at: url)
            completion(s)
            return
        }
        lock.unlock()
        input.markAsFinished()
        writer.finishWriting { [self] in
            lock.lock()
            if writer.status == .completed {
                stats.state = "completed"
                stats.fileBytes = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.int64Value
            } else {
                stats.state = "failed"
                stats.error = writer.error?.localizedDescription ?? "finishWriting did not complete"
            }
            let s = stats
            lock.unlock()
            if s.state != "completed" { try? FileManager.default.removeItem(at: url) }
            completion(s)
        }
    }
}
