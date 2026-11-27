import NammaCaptureEngine
import NammaCore
import SwiftUI

/// After a capture: finalisation progress, then identifiers, counts, quality summary, warnings/overrides, bundle
/// status and validation result. It never presents quality as a successful reconstruction (that happens on the Mac).
struct CaptureReviewScreen: View {
    @ObservedObject var model: AppModel

    var body: some View {
        let v = model.view
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                status(v)
                PanelSection(title: "Zone") {
                    row("Venue", v.identity?.venue ?? "—")
                    row("Zone", v.identity?.zone ?? "—")
                    row("Duration", formatDuration(v.metrics.elapsed))
                    row("Segments", "\(max(v.segment + 1, v.result?.manifest.counts.segments ?? 0))")
                }
                PanelSection(title: "Captured") {
                    row("Keyframes", "\(v.result?.manifest.counts.keyframes ?? v.metrics.keyframes)")
                    row("Marker observations", "\(v.result?.manifest.counts.markerObservations ?? v.metrics.markerKeyframeObservations)")
                    row("POIs", "\(v.result?.manifest.counts.pois ?? v.pois.count)")
                    ForEach(v.pois, id: \.id) { p in
                        Text("• \(p.label)  ·  \(p.id)").font(Theme.caption).foregroundStyle(Theme.muted)
                    }
                }
                PanelSection(title: "Capture quality (measured on the phone)") {
                    row("Tracking normal", String(format: "%.0f%%", v.metrics.trackingNormalFraction * 100))
                    row("Frames with depth", String(format: "%.0f%%", v.metrics.depthAvailabilityTotal * 100))
                    row("High-confidence depth", v.metrics.highConfidenceMeanKeyframes.map { String(format: "%.0f%%", $0 * 100) } ?? "—")
                    row("Frame gaps / est. missed", "\(v.metrics.gaps) / \(v.metrics.estimatedMissedFrames)")
                    row("Max thermal state", v.metrics.maxThermal.rawValue)
                    row("Observed area", String(format: "%.0f m² (observed only)", v.coverage.observedAreaM2))
                    ForEach(v.gates.filter { !$0.passed }) { g in
                        let o = v.overrides.first { $0.gate == g.id }
                        Label("\(g.title): \(g.measured) (limit \(g.limit))" + (o.map { " — overridden: \($0.reason)" } ?? ""), systemImage: "exclamationmark.triangle.fill")
                            .font(Theme.caption).foregroundStyle(Theme.warning)
                    }
                    Text("Reconstruction quality is decided by the Mac pipeline, not by this summary.").font(Theme.caption).foregroundStyle(Theme.faint)
                }
                if !v.notes.isEmpty {
                    PanelSection(title: "Notes") { ForEach(v.notes, id: \.self) { Text($0).font(Theme.caption).foregroundStyle(Theme.muted) } }
                }
                actions(v)
            }
            .padding(Theme.gutter)
        }
    }

    @ViewBuilder private func status(_ v: CaptureViewState) -> some View {
        switch v.state {
        case .finalising:
            HStack(spacing: 12) {
                ProgressView().tint(Theme.accent)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Finalising bundle…").font(Theme.title)
                    Text("Writing keyframes, mesh, world map and video, then checksums and validation.").font(Theme.caption).foregroundStyle(Theme.muted)
                }
            }
            .padding(.top, 8)
        case .completed:
            header("checkmark.seal.fill", Theme.ok, "Bundle ready", "Validated: manifest, checksums, files and references (bundle-check rules).")
        case let .failed(f):
            header("xmark.octagon.fill", Theme.danger, "Bundle not created", f.message)
        case .cancelled:
            header("stop.circle", Theme.warning, "Capture cancelled", "The data is kept as an incomplete capture. It is not a bundle.")
        default:
            EmptyView()
        }
    }

    private func header(_ icon: String, _ tint: Color, _ title: String, _ detail: String) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon).font(.system(size: 30)).foregroundStyle(tint)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(Theme.title)
                Text(detail).font(Theme.caption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.top, 8)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private func actions(_ v: CaptureViewState) -> some View {
        switch v.state {
        case .completed:
            PrimaryButton(title: "Continue to export", systemImage: "square.and.arrow.up") { model.showExport = true }
        case .failed, .cancelled:
            if let s = v.stagingURL { Text("Incomplete capture: \(s.lastPathComponent)").font(Theme.monoSmall).foregroundStyle(Theme.faint) }
            PrimaryButton(title: "Back to setup", systemImage: "arrow.uturn.left") { model.resetToSetup() }
        default:
            EmptyView()
        }
    }

    private func row(_ l: String, _ r: String) -> some View {
        HStack { Text(l).font(Theme.label).foregroundStyle(Theme.muted); Spacer(); Text(r).font(Theme.mono).foregroundStyle(Theme.primary) }
            .accessibilityElement(children: .combine)
    }
}

/// Export: bundle readiness, id, size, validation and the share sheet (AirDrop / Files) — no cloud, no backend.
struct CaptureExportScreen: View {
    @ObservedObject var model: AppModel
    @State private var zip: URL?
    @State private var zipError: String?
    @State private var preparing = false

    var body: some View {
        let v = model.view
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HStack(spacing: 12) {
                    Image(systemName: "shippingbox.fill").font(.system(size: 30)).foregroundStyle(Theme.accent)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Export bundle").font(Theme.title)
                        Text("Send it to the Mac and save it as data/<venue>/<zone>/.").font(Theme.caption).foregroundStyle(Theme.muted)
                    }
                }
                .padding(.top, 8)
                if let b = v.result {
                    PanelSection(title: "Bundle") {
                        HStack { Text("Status").foregroundStyle(Theme.muted); Spacer(); Label("Ready · validated", systemImage: "checkmark.seal.fill").foregroundStyle(Theme.ok) }.font(Theme.label)
                        row("Bundle", b.bundleId)
                        row("Size", formatBytes(b.totalBytes))
                        row("Files", "\(b.manifest.files.count)")
                        row("Keyframes / markers / POIs", "\(b.manifest.counts.keyframes) / \(b.manifest.counts.markerObservations) / \(b.manifest.counts.pois)")
                        ForEach(b.manifest.omitted ?? [], id: \.path) { o in
                            Text("Omitted \(o.path): \(o.reason)").font(Theme.caption).foregroundStyle(Theme.warning)
                        }
                    }
                    if let zip {
                        ShareLink(item: zip) {
                            Label("Share bundle (.zip)", systemImage: "square.and.arrow.up").font(Theme.heading)
                                .frame(maxWidth: .infinity, minHeight: 50).foregroundStyle(.white)
                                .background(Theme.accent, in: RoundedRectangle(cornerRadius: Theme.radius))
                        }
                    } else if preparing {
                        HStack { ProgressView(); Text("Preparing .zip…").foregroundStyle(Theme.muted) }
                    } else {
                        PrimaryButton(title: "Prepare .zip for sharing", systemImage: "doc.zipper", enabled: model.syntheticLabel == nil) { prepare(b) }
                    }
                    if let zipError { Text(zipError).font(Theme.caption).foregroundStyle(Theme.danger) }
                    Text("The bundle folder is also in Files › On My iPhone › Namma Capture › captures › \(b.manifest.venue ?? "") (and in Finder when the phone is connected).")
                        .font(Theme.caption).foregroundStyle(Theme.muted)
                }
                SecondaryButton(title: "Start another zone", systemImage: "plus") { model.nextZone() }
                Button("Back to review") { model.showExport = false }.font(Theme.label).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, minHeight: Theme.touch)
            }
            .padding(Theme.gutter)
        }
    }

    private func prepare(_ b: CompletedBundle) {
        preparing = true; zipError = nil
        let name = "\(b.manifest.venue ?? "venue")_\(b.url.lastPathComponent)"
        DispatchQueue.global(qos: .userInitiated).async {
            let r = Result { try BundleExport.zip(b.url, name: name) }
            DispatchQueue.main.async {
                preparing = false
                switch r { case let .success(u): zip = u; case let .failure(e): zipError = (e as? CaptureFailure)?.message ?? e.localizedDescription }
            }
        }
    }

    private func row(_ l: String, _ r: String) -> some View {
        HStack { Text(l).font(Theme.label).foregroundStyle(Theme.muted); Spacer(); Text(r).font(Theme.mono).lineLimit(1).truncationMode(.middle) }
    }
}
