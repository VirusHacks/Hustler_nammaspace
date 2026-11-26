import ARKit
import Foundation
import NammaCore
import NammaDiagnostics
import simd
import UIKit
import Vision

/// The printed reference marker (ARKit image tracking) and the independent corner check with Vision.
enum MarkerProbe {
    static let markerId = "namma-marker-A"
    static let defaultWidthMetres = 0.150
    static let measuredWidthKey = "markerMeasuredWidthMetres"

    /// The width the operator measured on the print (never the nominal value silently; defaults to 0.150 until set).
    static var measuredWidth: Double {
        get { let v = UserDefaults.standard.double(forKey: measuredWidthKey); return v > 0 ? v : defaultWidthMetres }
        set { UserDefaults.standard.set(newValue, forKey: measuredWidthKey) }
    }
    static var isMeasured: Bool { UserDefaults.standard.double(forKey: measuredWidthKey) > 0 }

    /// ARReferenceImage built at run time from the bundled PNG with the MEASURED physical width.
    static func referenceImages() -> Set<ARReferenceImage> {
        guard let url = Bundle.main.url(forResource: markerId, withExtension: "png"),
              let img = UIImage(contentsOfFile: url.path)?.cgImage else { return [] }
        let ref = ARReferenceImage(img, orientation: .up, physicalWidth: CGFloat(measuredWidth))
        ref.name = markerId
        return [ref]
    }

    /// Corner world positions in the contract order TL, TR, BR, BL (CAP-P1, PROVISIONAL) using NammaCore.
    static func contractCorners(_ anchor: ARImageAnchor) -> [SIMD3<Double>] {
        let size = anchor.referenceImage.physicalSize
        let scale = Double(anchor.estimatedScaleFactor)
        let obs = MarkerObservation(markerId: markerId, frameId: "kf_0000", t: 0, size: [Double(size.width) * scale, Double(size.height) * scale],
                                    worldFromMarker: columnMajor(anchor.transform))
        return obs.cornersWorld
    }

    static func columnMajor(_ m: simd_float4x4) -> [Double] {
        [m.columns.0, m.columns.1, m.columns.2, m.columns.3].flatMap { [Double($0.x), Double($0.y), Double($0.z), Double($0.w)] }
    }

    /// The same corners through ARKit's own projection (landscape-right = the sensor's native image orientation).
    static func arkitProjected(_ corners: [SIMD3<Double>], camera: ARCamera) -> [[Double]] {
        corners.map { c in
            let p = camera.projectPoint(SIMD3<Float>(Float(c.x), Float(c.y), Float(c.z)), orientation: .landscapeRight, viewportSize: camera.imageResolution)
            return [Double(p.x), Double(p.y)]
        }
    }

    /// Detect the printed square (outer black border) with Vision in a copied RGB buffer; returns its 4 corners in
    /// image pixels (top-left origin), or nil. Vision returns normalized coordinates with a bottom-left origin.
    static func detectSquare(in buffer: CVPixelBuffer, near predicted: [[Double]]) -> [[Double]]? {
        let w = Double(CVPixelBufferGetWidth(buffer)), h = Double(CVPixelBufferGetHeight(buffer))
        let req = VNDetectRectanglesRequest()
        req.maximumObservations = 8
        req.minimumConfidence = 0.6
        req.minimumAspectRatio = 0.3
        req.quadratureTolerance = 30
        req.minimumSize = 0.02
        try? VNImageRequestHandler(cvPixelBuffer: buffer, orientation: .up).perform([req])
        guard let rects = req.results, !rects.isEmpty else { return nil }
        let toPx = { (p: CGPoint) -> [Double] in [Double(p.x) * w, (1 - Double(p.y)) * h] }
        // Pick the rectangle whose centre is closest to the predicted marker centre, then match corners.
        let pc = predicted.reduce([0.0, 0.0]) { [$0[0] + $1[0] / 4, $0[1] + $1[1] / 4] }
        let best = rects.min { a, b in
            let ca = toPx(CGPoint(x: a.boundingBox.midX, y: a.boundingBox.midY)), cb = toPx(CGPoint(x: b.boundingBox.midX, y: b.boundingBox.midY))
            return hypot(ca[0] - pc[0], ca[1] - pc[1]) < hypot(cb[0] - pc[0], cb[1] - pc[1])
        }!
        let detected = [best.topLeft, best.topRight, best.bottomRight, best.bottomLeft].map(toPx)
        return matchCorners(detected: detected, to: predicted)
    }

    /// Reorder detected corners to align with the predicted order (minimum total distance over the 4 rotations and
    /// both windings), so errors measure position, not labelling. The chosen mapping is reported separately.
    static func matchCorners(detected: [[Double]], to predicted: [[Double]]) -> [[Double]] {
        var best = detected, bestCost = Double.infinity
        for flip in [false, true] {
            let base = flip ? Array(detected.reversed()) : detected
            for r in 0..<4 {
                let cand = (0..<4).map { base[($0 + r) % 4] }
                let cost = zip(cand, predicted).reduce(0) { $0 + hypot($1.0[0] - $1.1[0], $1.0[1] - $1.1[1]) }
                if cost < bestCost { bestCost = cost; best = cand }
            }
        }
        return best
    }
}

/// Automatic convention evidence from the printed marker (CAP-P1 corner order, CAP-P2 axes).
enum MarkerConventionCheck {
    /// Interior probe points 17 % in from each contract corner, in marker-local coordinates (TL, TR, BR, BL).
    /// The print has a solid red triangle ONLY in its top-left corner, so if the contract's TL is the printed TL,
    /// the TL probe lands on red and the others do not.
    static func probePoints(width w: Double, height h: Double) -> [SIMD3<Double>] {
        let a = 0.5 - 0.17
        return [SIMD3(-a * w, 0, -a * h), SIMD3(a * w, 0, -a * h), SIMD3(a * w, 0, a * h), SIMD3(-a * w, 0, a * h)]
    }

    /// RGB (0…255) of the captured YCbCr 4:2:0 biplanar (full range) image at pixel (u, v).
    static func rgb(_ buf: CVPixelBuffer, u: Double, v: Double) -> [Double]? {
        guard CVPixelBufferGetPlaneCount(buf) == 2 else { return nil }
        let x = Int(u), y = Int(v)
        guard x >= 0, y >= 0, x < CVPixelBufferGetWidth(buf), y < CVPixelBufferGetHeight(buf) else { return nil }
        CVPixelBufferLockBaseAddress(buf, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buf, .readOnly) }
        guard let yp = CVPixelBufferGetBaseAddressOfPlane(buf, 0), let cp = CVPixelBufferGetBaseAddressOfPlane(buf, 1) else { return nil }
        let Y = Double(yp.load(fromByteOffset: y * CVPixelBufferGetBytesPerRowOfPlane(buf, 0) + x, as: UInt8.self))
        let co = (y / 2) * CVPixelBufferGetBytesPerRowOfPlane(buf, 1) + (x / 2) * 2
        let cb = Double(cp.load(fromByteOffset: co, as: UInt8.self)) - 128, cr = Double(cp.load(fromByteOffset: co + 1, as: UInt8.self)) - 128
        return [Y + 1.402 * cr, Y - 0.344136 * cb - 0.714136 * cr, Y + 1.772 * cb].map { max(0, min(255, $0)) }
    }

    /// A probe colour counts as the printed red when red clearly dominates.
    static func isRed(_ c: [Double]) -> Bool { c[0] > 110 && c[0] > 1.6 * c[1] && c[0] > 1.6 * c[2] }

    struct Result: Codable, Equatable {
        var probeColours: [[Double]?]   // TL, TR, BR, BL
        var redAtContractTL: Bool
        var redElsewhere: Int
        var normalFacesCamera: Bool    // CAP-P2: the anchor's +y (out of the print) points towards the camera
        var imageRightMatchesPlusX: Bool // CAP-P2: projected +x axis goes to the right in the image (u increases)
    }

    static func evaluate(anchor: ARImageAnchor, frame: DiagnosticFrame, image: CVPixelBuffer) -> Result {
        let m = simd_double4x4(anchor.transform)
        let size = anchor.referenceImage.physicalSize
        let s = Double(anchor.estimatedScaleFactor)
        let pts = probePoints(width: Double(size.width) * s, height: Double(size.height) * s)
            .map { CameraModel.cameraToWorld($0, transform: m) }
        let t = Matrix.fromColumnMajor(frame.transform)
        let colours: [[Double]?] = pts.map { p in
            CameraModel.project(p, transform: t, intrinsics: frame.intrinsics).flatMap { rgb(image, u: $0.u, v: $0.v) }
        }
        let centre = SIMD3(m.columns.3.x, m.columns.3.y, m.columns.3.z)
        let normal = SIMD3(m.columns.1.x, m.columns.1.y, m.columns.1.z)
        let cam = SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z)
        let xAxis = SIMD3(m.columns.0.x, m.columns.0.y, m.columns.0.z)
        let u0 = CameraModel.project(centre, transform: t, intrinsics: frame.intrinsics)?.u
        let u1 = CameraModel.project(centre + 0.05 * xAxis, transform: t, intrinsics: frame.intrinsics)?.u
        return Result(probeColours: colours, redAtContractTL: colours[0].map(isRed) ?? false,
                      redElsewhere: colours.dropFirst().compactMap { $0 }.filter(isRed).count,
                      normalFacesCamera: simd_dot(normal, cam - centre) > 0,
                      imageRightMatchesPlusX: (u0 != nil && u1 != nil) ? u1! > u0! : false)
    }
}

extension simd_double4x4 {
    init(_ m: simd_float4x4) {
        self.init(SIMD4<Double>(m.columns.0), SIMD4<Double>(m.columns.1), SIMD4<Double>(m.columns.2), SIMD4<Double>(m.columns.3))
    }
}
