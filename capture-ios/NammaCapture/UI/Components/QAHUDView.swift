import NammaCaptureEngine
import NammaDiagnostics
import SwiftUI

/// The live QA HUD over the camera (Capture/QAHUD.swift holds the measurements). Compact by default: tracking,
/// depth, thermal, marker and keyframes as pills plus the active warnings. "Details" expands the raw numbers.
struct QAHUDView: View {
    let view: CaptureViewState
    @Binding var expanded: Bool

    var body: some View {
        let m = view.metrics
        VStack(alignment: .leading, spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    StatusPill(systemImage: m.tracking == .normal ? "scope" : "exclamationmark.triangle.fill",
                               text: m.tracking.display + (m.trackingReason.map { " · \($0)" } ?? ""),
                               tint: m.tracking == .normal ? Theme.ok : Theme.warning)
                    StatusPill(systemImage: "camera.metering.matrix", text: depthText(m),
                               tint: (m.depthAvailabilityRecent ?? 1) < 0.9 ? Theme.warning : Theme.primary)
                    StatusPill(systemImage: "square.stack.3d.up", text: "\(m.keyframes) keyframes")
                    StatusPill(systemImage: "qrcode.viewfinder", text: markerText(m),
                               tint: m.markerVisible ? Theme.ok : (m.markerKeyframeObservations > 0 ? Theme.primary : Theme.faint))
                    StatusPill(systemImage: "thermometer.medium", text: m.thermal.rawValue.capitalized,
                               tint: m.thermal.requiresRest ? Theme.danger : (m.thermal == .fair ? Theme.warning : Theme.primary))
                    if view.segment > 0 { StatusPill(systemImage: "scissors", text: "Segment \(view.segment)") }
                }
            }
            ForEach(view.warnings) { w in
                Label(w.text, systemImage: w.critical ? "exclamationmark.octagon.fill" : "exclamationmark.triangle.fill")
                    .font(Theme.caption.weight(.semibold))
                    .foregroundStyle(w.critical ? Theme.danger : Theme.warning)
                    .padding(.horizontal, 10).padding(.vertical, 5)
                    .background(Theme.overlay, in: Capsule())
                    .accessibilityLabel("Warning: \(w.text)")
            }
            if expanded { details(m) }
        }
    }

    private func depthText(_ m: QAMetrics) -> String {
        if let c = m.highConfidenceLastKeyframe { return String(format: "Depth %.0f%% high", c * 100) }
        if let d = m.depthAvailabilityRecent { return String(format: "Depth %.0f%%", d * 100) }
        return "Depth —"
    }

    private func markerText(_ m: QAMetrics) -> String {
        if !view.markersEnabled { return "No markers" }
        if m.markerVisible { return "Marker visible" }
        return m.markerKeyframeObservations > 0 ? "\(m.markerKeyframeObservations) marker obs" : "Marker not seen"
    }

    @ViewBuilder private func details(_ m: QAMetrics) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            row("Frames / tracking normal", "\(m.frames) / \(String(format: "%.0f%%", m.trackingNormalFraction * 100))")
            row("Speed (1 s)", m.speed.map { String(format: "%.2f m/s (limit %.1f, P)", $0, 1.0) } ?? "—")
            row("Depth frames (total)", String(format: "%.0f%%", m.depthAvailabilityTotal * 100))
            row("High-confidence depth (mean)", m.highConfidenceMeanKeyframes.map { String(format: "%.0f%%", $0 * 100) } ?? "—")
            row("Frame gaps / est. missed", "\(m.gaps) / \(m.estimatedMissedFrames)")
            row("Keyframe queue / dropped", "\(view.frameSink?.queueDepth ?? 0) / \(m.droppedKeyframes)")
            row("Markers revisited", "\(m.markersRevisited)")
            row("Camera lock", view.cameraLock.map { $0.locked ? "locked (read back)" : "not locked: \($0.exposureMode)/\($0.focusMode)" } ?? "pending")
            if let v = view.video { row("Video frames / dropped", "\(v.appended) / \(v.droppedNotReady + v.droppedNoBuffer)") }
            row("Free storage", m.freeBytes.map(formatBytes) ?? "—")
            row("Observed area", String(format: "%.1f m² (observed, not reconstructed)", view.coverage.observedAreaM2))
            Text("(P) = provisional threshold pending device validation").font(Theme.caption).foregroundStyle(Theme.faint)
        }
        .padding(10)
        .background(Theme.overlay, in: RoundedRectangle(cornerRadius: Theme.radius))
    }

    private func row(_ l: String, _ v: String) -> some View {
        HStack { Text(l).foregroundStyle(Theme.muted); Spacer(); Text(v).foregroundStyle(Theme.primary) }.font(Theme.monoSmall)
    }
}

/// Top-down coverage: grey = surfaces observed by LiDAR, line = path walked, arrow = camera. North-up in ARKit x/z.
struct CoverageMapView: View {
    let coverage: CoverageSnapshot
    var size: CGFloat = 120

    var body: some View {
        Canvas { ctx, sz in
            let pts = coverage.trajectory
            guard let last = pts.last else { return }
            // view window: 8 m around the current position, so the map stays legible
            let span = 8.0, scale = Double(sz.width) / span
            func p(_ x: Double, _ z: Double) -> CGPoint { CGPoint(x: (x - last.x) * scale + sz.width / 2, y: (z - last.y) * scale + sz.height / 2) }
            let cs = coverage.cellSize
            for c in coverage.cells {
                let o = p(Double(c.x) * cs, Double(c.z) * cs)
                ctx.fill(Path(CGRect(x: o.x, y: o.y, width: cs * scale + 0.5, height: cs * scale + 0.5)), with: .color(.white.opacity(0.28)))
            }
            var path = Path()
            for (i, q) in pts.enumerated() { i == 0 ? path.move(to: p(q.x, q.y)) : path.addLine(to: p(q.x, q.y)) }
            ctx.stroke(path, with: .color(Theme.accent), lineWidth: 2)
            let c = p(last.x, last.y), h = coverage.heading
            var arrow = Path()
            arrow.move(to: CGPoint(x: c.x + 9 * sin(h), y: c.y + 9 * cos(h)))
            arrow.addLine(to: CGPoint(x: c.x + 5 * sin(h + 2.5), y: c.y + 5 * cos(h + 2.5)))
            arrow.addLine(to: CGPoint(x: c.x + 5 * sin(h - 2.5), y: c.y + 5 * cos(h - 2.5)))
            arrow.closeSubpath()
            ctx.fill(arrow, with: .color(.white))
        }
        .frame(width: size, height: size)
        .background(Theme.overlay, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(alignment: .bottomLeading) {
            Text(String(format: "%.0f m² observed · %.0f m walked", coverage.observedAreaM2, coverage.pathLength))
                .font(.system(size: 9, weight: .medium)).foregroundStyle(Theme.muted).padding(6)
        }
        .accessibilityElement()
        .accessibilityLabel(String(format: "Coverage map: %.0f square metres observed, %.0f metres walked", coverage.observedAreaM2, coverage.pathLength))
    }
}
