import CoreImage
import CoreVideo
import Foundation
import NammaCore
import NammaDiagnostics

// Production keyframe extraction and persistence (Architecture §6.1 FrameSink, M3-A.4/A.5).
//
// Ownership: a frame source is valid only during the synchronous delivery call. FrameSink reads its metadata,
// computes sharpness on the luma plane in place, and deep-copies the image and depth ONLY for the frame it keeps
// as the current candidate. Encoding and file writes run on a serial work queue with a bounded number of jobs in
// flight; when the queue is full the keyframe is dropped and counted (never an unbounded backlog), and the motion
// reference is not advanced, so the next frame triggers selection again.

/// Keyframe selection parameters. Values tagged (A) are Architecture v1.1 requirements; (P) are provisional
/// implementation baselines pending physical validation (M2-B), recorded in the bundle's capture_log at start.
public struct KeyframePolicy: Equatable {
    public var minTranslation = 0.10           // (A) metres since the last keyframe
    public var minRotationDegrees = 5.0        // (A) degrees since the last keyframe
    public var candidateWindowFrames = 6       // (P) frames compared by sharpness after a trigger (0.1 s at 60 fps)
    public var sharpnessStride = 4             // (P) Laplacian sampled every 4th luma pixel
    public var queueCapacity = 6               // (P) keyframe jobs in flight (M2 diagnostic baseline, not optimised)
    public var jpegQuality = 0.92              // (P) keyframe JPEG quality
    public var markerWindowMinInterval = 0.5   // (P) a newly tracked marker opens a window at most every 0.5 s
    public init() {}

    public var logDescription: String {
        "minTranslation=\(minTranslation)m(A) minRotation=\(minRotationDegrees)deg(A) window=\(candidateWindowFrames)frames(P) " +
        "sharpnessStride=\(sharpnessStride)(P) queueCapacity=\(queueCapacity)(P) jpegQuality=\(jpegQuality)(P) markerWindowMinInterval=\(markerWindowMinInterval)s(P)"
    }
}

/// Pure keyframe selection state machine (no pixels, no I/O).
///
/// - The first frame with normal tracking in each segment is a keyframe immediately (no window).
/// - Afterwards a frame whose pose is ≥ 10 cm or ≥ 5° from the last keyframe opens a candidate window of
///   `candidateWindowFrames` frames; within it the frame with the highest Laplacian variance is kept, and the
///   window's best is emitted when the window is full. There is NO absolute blur threshold: the sharpest frame of
///   each window is always kept, so blur never silently discards a stretch of capture.
/// - Frames without normal tracking never become keyframes; an open window is closed early (its best is emitted).
public struct KeyframeSelector {
    public enum Reason: String { case firstOfSegment, motion, marker, forced }
    public struct Decision: Equatable {
        public var hold = false   // copy THIS frame as the new held candidate
        public var emit = false   // emit the held candidate (after applying `hold`)
        public var reason: Reason?
        public init(hold: Bool = false, emit: Bool = false, reason: Reason? = nil) { self.hold = hold; self.emit = emit; self.reason = reason }
    }

    public let policy: KeyframePolicy
    public private(set) var reference: [Double]?
    public private(set) var segment = 0
    public private(set) var segmentHasKeyframe = false
    private var window: (seen: Int, best: Double, reason: Reason)?

    public init(policy: KeyframePolicy) { self.policy = policy }

    public var windowOpen: Bool { window != nil }
    public var windowReason: Reason? { window?.reason }

    /// Translation (m) and rotation (deg) between two column-major camera transforms.
    public static func motion(_ a: [Double], _ b: [Double]) -> (metres: Double, degrees: Double) {
        let r = MarkerDrift.between(Matrix.fromColumnMajor(a), Matrix.fromColumnMajor(b)) // rigid-transform difference
        return (r.translationMetres, r.rotationDegrees)
    }

    public mutating func offer(_ meta: FrameMeta, segment seg: Int, markerTrigger: Bool = false, sharpness: () -> Double?) -> Decision {
        var d = Decision()
        if seg != segment {
            segment = seg
            segmentHasKeyframe = false
            if window != nil { d.emit = true; d.reason = window!.reason; window = nil } // caller should have flushed
        }
        guard meta.tracking == .normal else {
            if let w = window { d.emit = true; d.reason = w.reason; window = nil }
            return d
        }
        if !segmentHasKeyframe {
            if window != nil { window = nil }
            return Decision(hold: true, emit: true, reason: .firstOfSegment)
        }
        if var w = window {
            let s = sharpness() ?? -Double.infinity
            w.seen += 1
            if s > w.best { w.best = s; d.hold = true }
            if w.seen >= policy.candidateWindowFrames { d.emit = true; d.reason = w.reason; window = nil } else { window = w }
            return d
        }
        var reason: Reason?
        if let ref = reference {
            let m = Self.motion(ref, meta.transform)
            if m.metres >= policy.minTranslation || m.degrees >= policy.minRotationDegrees { reason = .motion }
        } else {
            reason = .motion
        }
        if reason == nil, markerTrigger { reason = .marker }
        guard let r = reason else { return d }
        let s = sharpness() ?? -Double.infinity
        d.hold = true
        if policy.candidateWindowFrames <= 1 { d.emit = true; d.reason = r } else { window = (1, s, r) }
        return d
    }

    /// Close an open window (pause, segment change, forced keyframe, finish). True when its best must be emitted.
    public mutating func flush() -> Reason? {
        defer { window = nil }
        return window?.reason
    }

    /// A keyframe was accepted for persistence: it becomes the motion reference.
    public mutating func didEmit(transform: [Double]) {
        reference = transform
        segmentHasKeyframe = true
    }
}

/// Variance of the 4-neighbour Laplacian of an 8-bit luma plane (higher = sharper).
public enum Sharpness {
    public static func laplacianVariance(base: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int, stride s: Int) -> Double? {
        let s = max(1, s)
        guard width > 2 * s, height > 2 * s else { return nil }
        var sum = 0.0, sum2 = 0.0, n = 0.0
        var y = s
        while y < height - s {
            let row = base + y * bytesPerRow, up = base + (y - s) * bytesPerRow, dn = base + (y + s) * bytesPerRow
            var x = s
            while x < width - s {
                let c = Double(row.load(fromByteOffset: x, as: UInt8.self))
                let l = 4 * c - Double(row.load(fromByteOffset: x - s, as: UInt8.self)) - Double(row.load(fromByteOffset: x + s, as: UInt8.self))
                    - Double(up.load(fromByteOffset: x, as: UInt8.self)) - Double(dn.load(fromByteOffset: x, as: UInt8.self))
                sum += l; sum2 += l * l; n += 1
                x += s
            }
            y += s
        }
        guard n > 1 else { return nil }
        let mean = sum / n
        return max(0, sum2 / n - mean * mean)
    }

    /// Sharpness of plane 0 (luma for the YCbCr formats ARKit delivers) of a pixel buffer.
    public static func of(_ buffer: CVPixelBuffer, stride: Int) -> Double? {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        let planar = CVPixelBufferGetPlaneCount(buffer) > 0
        guard let base = planar ? CVPixelBufferGetBaseAddressOfPlane(buffer, 0) : CVPixelBufferGetBaseAddress(buffer) else { return nil }
        let w = planar ? CVPixelBufferGetWidthOfPlane(buffer, 0) : CVPixelBufferGetWidth(buffer)
        let h = planar ? CVPixelBufferGetHeightOfPlane(buffer, 0) : CVPixelBufferGetHeight(buffer)
        let bpr = planar ? CVPixelBufferGetBytesPerRowOfPlane(buffer, 0) : CVPixelBufferGetBytesPerRow(buffer)
        return laplacianVariance(base: base, width: w, height: h, bytesPerRow: bpr, stride: stride)
    }
}

/// Copies of sensor-owned pixel buffers into memory the app owns (shared by production capture and M2 diagnostics).
public enum PixelBufferCopy {
    /// Deep copy of a (planar or packed) CVPixelBuffer, IOSurface-backed.
    public static func copy(_ src: CVPixelBuffer) -> CVPixelBuffer? {
        var dst: CVPixelBuffer?
        let attrs = [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary
        guard CVPixelBufferCreate(nil, CVPixelBufferGetWidth(src), CVPixelBufferGetHeight(src), CVPixelBufferGetPixelFormatType(src), attrs, &dst) == kCVReturnSuccess,
              let out = dst else { return nil }
        copy(src, into: out)
        return out
    }

    /// Copy plane by plane, row by row (strides can differ), into a buffer of the same format and size.
    public static func copy(_ src: CVPixelBuffer, into dst: CVPixelBuffer) {
        CVPixelBufferLockBaseAddress(src, .readOnly)
        CVPixelBufferLockBaseAddress(dst, [])
        defer { CVPixelBufferUnlockBaseAddress(dst, []); CVPixelBufferUnlockBaseAddress(src, .readOnly) }
        let planes = CVPixelBufferGetPlaneCount(src)
        if planes == 0 {
            copyRows(CVPixelBufferGetBaseAddress(src), CVPixelBufferGetBytesPerRow(src), CVPixelBufferGetBaseAddress(dst), CVPixelBufferGetBytesPerRow(dst), CVPixelBufferGetHeight(src))
        } else {
            for p in 0..<planes {
                copyRows(CVPixelBufferGetBaseAddressOfPlane(src, p), CVPixelBufferGetBytesPerRowOfPlane(src, p),
                         CVPixelBufferGetBaseAddressOfPlane(dst, p), CVPixelBufferGetBytesPerRowOfPlane(dst, p), CVPixelBufferGetHeightOfPlane(src, p))
            }
        }
    }

    private static func copyRows(_ s: UnsafeMutableRawPointer?, _ sStride: Int, _ d: UnsafeMutableRawPointer?, _ dStride: Int, _ rows: Int) {
        guard let s, let d else { return }
        let n = min(sStride, dStride)
        for r in 0..<rows { memcpy(d + r * dStride, s + r * sStride, n) }
    }

    /// Tightly packed rows (drops each row's padding): `height` rows of `width × bytesPerPixel` bytes.
    public static func packRows(base: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int, bytesPerPixel: Int) -> Data {
        var out = Data(capacity: width * height * bytesPerPixel)
        for r in 0..<height { out.append(Data(bytes: base + r * bytesPerRow, count: width * bytesPerPixel)) } // arm64 is little-endian
        return out
    }

    /// Packed little-endian bytes of a single-plane buffer (depth Float32 or confidence UInt8).
    public static func packedBytes(_ buf: CVPixelBuffer, bytesPerPixel: Int) -> Data {
        CVPixelBufferLockBaseAddress(buf, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buf, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(buf) else { return Data() }
        return packRows(base: base, width: CVPixelBufferGetWidth(buf), height: CVPixelBufferGetHeight(buf),
                        bytesPerRow: CVPixelBufferGetBytesPerRow(buf), bytesPerPixel: bytesPerPixel)
    }
}

/// Keyframe image encoding (the approved representation: JPEG in keyframes/, native landscape orientation).
public protocol KeyframeEncoder: AnyObject {
    func jpeg(_ image: CVPixelBuffer, quality: Double) throws -> Data
}

public final class CoreImageJPEGEncoder: KeyframeEncoder {
    private let context = CIContext(options: [.cacheIntermediates: false])
    public init() {}
    public struct Failure: Error {}
    public func jpeg(_ image: CVPixelBuffer, quality: Double) throws -> Data {
        let ci = CIImage(cvPixelBuffer: image)
        guard let space = CGColorSpace(name: CGColorSpace.sRGB),
              let d = context.jpegRepresentation(of: ci, colorSpace: space, options: [CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String): quality])
        else { throw Failure() }
        return d
    }
}

/// A keyframe as persisted (handed to the coordinator for QA and coverage after its files are written).
public struct WrittenKeyframe {
    public let id: String
    public let segment: Int
    public let meta: FrameMeta
    public let depth: OwnedDepth?
    public let reason: KeyframeSelector.Reason
}

public final class FrameSink: @unchecked Sendable {
    public struct Stats: Equatable {
        public var framesSeen = 0
        public var keyframesAccepted = 0
        public var keyframesWritten = 0
        public var droppedQueueFull = 0
        public var droppedCopyFailed = 0
        public var depthMissing = 0
        public var depthInvalid = 0
        public var encodeFailures = 0
        public var keyframesRejected = 0   // failed the frame contract: skipped and logged (record_rejected)
        public var queueDepth = 0
        public var maxQueueDepth = 0
        public var lastLatencyMs: Double?
    }

    private struct Held { var meta: FrameMeta; var image: CVPixelBuffer; var depth: OwnedDepth?; var segment: Int }

    public let policy: KeyframePolicy
    private let staging: BundleStaging
    private let encoder: KeyframeEncoder
    private let work: DispatchQueue
    private let lock = NSLock()
    private var selector: KeyframeSelector
    private var held: Held?
    private var nextIndex = 0
    private var stats = Stats()
    private var depthSize: (Int, Int)?
    private var lastMarkerWindow = -Double.infinity
    private let onWritten: (WrittenKeyframe) -> Void

    public init(policy: KeyframePolicy = KeyframePolicy(), staging: BundleStaging, encoder: KeyframeEncoder = CoreImageJPEGEncoder(),
                workQueue: DispatchQueue = DispatchQueue(label: "namma.capture.keyframes", qos: .utility),
                onWritten: @escaping (WrittenKeyframe) -> Void = { _ in }) {
        self.policy = policy; self.staging = staging; self.encoder = encoder; work = workQueue; self.onWritten = onWritten
        selector = KeyframeSelector(policy: policy)
    }

    public var snapshot: Stats { lock.lock(); defer { lock.unlock() }; return stats }
    public var keyframeCount: Int { lock.lock(); defer { lock.unlock() }; return stats.keyframesAccepted }

    /// Called on the capture queue for every frame while capturing. `newMarker`: a marker became tracked.
    public func consume(_ src: CaptureFrameSource, segment: Int, newMarker: Bool) {
        lock.lock(); stats.framesSeen += 1; lock.unlock()
        if segment != selector.segment, selector.windowOpen { flushWindow() }
        let meta = src.meta
        let markerTrigger = newMarker && meta.t - lastMarkerWindow >= policy.markerWindowMinInterval
        let d = selector.offer(meta, segment: segment, markerTrigger: markerTrigger) { src.sharpness(stride: policy.sharpnessStride) }
        if markerTrigger, selector.windowReason == .marker || d.reason == .marker { lastMarkerWindow = meta.t }
        if d.hold {
            if let image = src.copyImage() { held = Held(meta: meta, image: image, depth: src.copyDepth(), segment: segment) }
            else { lock.lock(); stats.droppedCopyFailed += 1; lock.unlock() }
        }
        if d.emit, let h = held { held = nil; _ = emit(h, reason: d.reason ?? .motion) }
    }

    /// Close the candidate window and emit its best frame (pause, segment change, before a forced keyframe, finish).
    public func flushWindow() {
        if let reason = selector.flush(), let h = held { held = nil; _ = emit(h, reason: reason) }
        held = nil
    }

    /// Keyframe from exactly this frame (Drop POI). Returns its id, or nil when the queue is full / copy failed.
    public func forceKeyframe(_ src: CaptureFrameSource, segment: Int) -> String? {
        flushWindow()
        guard let image = src.copyImage() else { lock.lock(); stats.droppedCopyFailed += 1; lock.unlock(); return nil }
        return emit(Held(meta: src.meta, image: image, depth: src.copyDepth(), segment: segment), reason: .forced)
    }

    private func emit(_ h: Held, reason: KeyframeSelector.Reason) -> String? {
        lock.lock()
        guard stats.queueDepth < policy.queueCapacity else {
            stats.droppedQueueFull += 1
            lock.unlock()
            staging.log(CaptureLogEntry(t: h.meta.t, event: "keyframe_dropped", tracking: h.meta.tracking,
                                        detail: "work queue full (capacity \(policy.queueCapacity))"))
            return nil
        }
        let id = Identifiers.keyframeId(nextIndex)
        nextIndex += 1
        stats.keyframesAccepted += 1
        stats.queueDepth += 1
        stats.maxQueueDepth = max(stats.maxQueueDepth, stats.queueDepth)
        lock.unlock()
        selector.didEmit(transform: h.meta.transform)
        let queuedAt = Date()
        work.async { [self] in
            write(h, id: id, reason: reason)
            lock.lock()
            stats.queueDepth -= 1
            stats.lastLatencyMs = Date().timeIntervalSince(queuedAt) * 1000
            lock.unlock()
        }
        return id
    }

    private func write(_ h: Held, id: String, reason: KeyframeSelector.Reason) {
        let m = h.meta
        let imageRel = "keyframes/\(id).jpg"
        do {
            staging.writeFile(imageRel, try encoder.jpeg(h.image, quality: policy.jpegQuality))
        } catch {
            lock.lock(); stats.encodeFailures += 1; lock.unlock()
            staging.log(CaptureLogEntry(t: m.t, event: "keyframe_failed", frameId: id, tracking: m.tracking, detail: "JPEG encoding failed"))
            return // no record without its image: the id is skipped, never reused
        }
        var depthRel: String?, confRel: String?
        var kept: OwnedDepth?
        if let d = h.depth {
            var problems = d.problems.map { "\($0)" }
            if d.confidence == nil { problems.append("no confidence map") }
            lock.lock()
            if depthSize == nil, problems.isEmpty { depthSize = (d.width, d.height) }
            if let s = depthSize, s != (d.width, d.height) { problems.append("depth \(d.width)x\(d.height) differs from \(s.0)x\(s.1)") }
            if !problems.isEmpty { stats.depthInvalid += 1 }
            lock.unlock()
            if problems.isEmpty, let conf = d.confidence {
                depthRel = "depth/\(id).f32"; confRel = "depth/\(id).conf"
                staging.writeFile(depthRel!, d.depth)
                staging.writeFile(confRel!, conf)
                kept = d
            } else {
                staging.log(CaptureLogEntry(t: m.t, event: "depth_invalid", frameId: id, tracking: m.tracking, detail: problems.joined(separator: "; ")))
            }
        } else {
            lock.lock(); stats.depthMissing += 1; lock.unlock()
            staging.log(CaptureLogEntry(t: m.t, event: "depth_missing", frameId: id, tracking: m.tracking, detail: "frame had no sceneDepth"))
        }
        let rec = FrameRecord(id: id, t: m.t, image: imageRel, depth: depthRel, confidence: confRel, width: m.imageWidth, height: m.imageHeight,
                              intrinsics: m.intrinsics, transform: m.transform, tracking: m.tracking, trackingReason: m.trackingReason, segment: h.segment)
        guard staging.appendFrame(rec, depthSize: kept.map { ($0.width, $0.height) }) else {
            // rejected by the frame contract (logged by staging): drop its files; the id is skipped, never reused
            for rel in [imageRel, depthRel, confRel].compactMap({ $0 }) { try? FileManager.default.removeItem(at: staging.url(rel)) }
            lock.lock(); stats.keyframesRejected += 1; lock.unlock()
            return
        }
        staging.log(CaptureLogEntry(t: m.t, event: "keyframe", frameId: id, tracking: m.tracking, detail: "reason=\(reason.rawValue) segment=\(h.segment)"))
        for s in m.markers where s.isTracked {
            staging.appendMarker(MarkerObservation(markerId: s.markerId, frameId: id, t: m.t, size: s.size, worldFromMarker: s.worldFromMarker))
            staging.log(CaptureLogEntry(t: m.t, event: "marker", frameId: id, tracking: m.tracking, detail: s.markerId))
        }
        lock.lock(); stats.keyframesWritten += 1; lock.unlock()
        onWritten(WrittenKeyframe(id: id, segment: h.segment, meta: m, depth: kept, reason: reason))
    }

    /// Block until every queued keyframe job has been written (finalisation, tests).
    public func drain() { work.sync {} }
}
