import ARKit
import NammaCaptureEngine
import NammaCore
import RealityKit
import SwiftUI

/// Camera-first live capture: full-screen AR preview, compact QA HUD, centre reticle, Drop POI, coverage,
/// pause/resume and finish. Expanded technical details only on request.
struct LiveCaptureScreen: View {
    @ObservedObject var model: AppModel
    @State private var details = false
    @State private var poiLabel = ""
    @State private var poiCategory = ""
    @State private var showGates = false
    @State private var confirmCancel = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let v = model.view
        GeometryReader { geo in
            let landscape = geo.size.width > geo.size.height
            ZStack {
                if model.syntheticLabel == nil { CaptureARView(session: model.sensor.session).ignoresSafeArea() } else { Theme.surface.ignoresSafeArea() }
                Reticle(active: v.pendingPOI != nil)
                VStack(spacing: 10) {
                    topBar(v)
                    QAHUDView(view: v, expanded: $details)
                    Spacer()
                    if let msg = v.poiMessage { toast(msg) }
                    if v.state.isPaused { pausedBanner(v) }
                    bottomBar(v, landscape: landscape)
                }
                .padding(.horizontal, Theme.gutter)
                .padding(.vertical, 8)
                if let p = v.pendingPOI { poiSheet(p) }
            }
        }
        .animation(Theme.motion(reduceMotion), value: v.pendingPOI)
        .animation(Theme.motion(reduceMotion), value: v.state)
        .sheet(isPresented: $showGates) { FinishGatesSheet(model: model, isPresented: $showGates) }
        .onChange(of: v.blockingGates) { _, g in if !g.isEmpty, !showGates, model.syntheticLabel == nil { showGates = true } }
        .onAppear { if model.syntheticLabel != nil, !v.blockingGates.isEmpty { showGates = true } }
        .confirmationDialog("Cancel this capture?", isPresented: $confirmCancel, titleVisibility: .visible) {
            Button("Cancel capture", role: .destructive) { model.coordinator.cancel() }
            Button("Keep capturing", role: .cancel) {}
        } message: { Text("The data captured so far is kept as an incomplete capture; it will not become a bundle.") }
        .sensoryFeedback(.success, trigger: v.pois.count)
        .sensoryFeedback(.warning, trigger: v.warnings.contains(.thermalRest))
        .statusBarHidden(true)
    }

    private func topBar(_ v: CaptureViewState) -> some View {
        HStack(spacing: 8) {
            HStack(spacing: 6) {
                Circle().fill(v.state == .capturing ? Theme.record : Theme.warning).frame(width: 8, height: 8)
                Text(v.state == .capturing ? "REC" : "PAUSED").font(Theme.caption.weight(.bold))
                Text(formatDuration(v.metrics.elapsed)).font(Theme.mono)
            }
            .padding(.horizontal, 10).padding(.vertical, 6).background(Theme.overlay, in: Capsule())
            .accessibilityElement(children: .combine)
            .accessibilityLabel("\(v.state == .capturing ? "Recording" : "Paused"), \(formatDuration(v.metrics.elapsed))")
            Text("\(v.identity?.venue ?? "") / \(v.identity?.zone ?? "")").font(Theme.caption).foregroundStyle(Theme.muted).lineLimit(1)
            Spacer()
            Button { details.toggle() } label: {
                Image(systemName: details ? "info.circle.fill" : "info.circle").frame(width: Theme.touch, height: Theme.touch)
            }
            .accessibilityLabel(details ? "Hide technical details" : "Show technical details")
        }
        .foregroundStyle(Theme.primary)
    }

    private func bottomBar(_ v: CaptureViewState, landscape: Bool) -> some View {
        HStack(alignment: .bottom, spacing: 14) {
            CoverageMapView(coverage: v.coverage, size: landscape ? 110 : 120)
            Spacer()
            VStack(spacing: 12) {
                round("mappin.and.ellipse", "Drop POI", enabled: v.state == .capturing && v.pendingPOI == nil) { model.coordinator.dropPOI() }
                if v.state.isPaused {
                    round("play.fill", "Resume", enabled: true) { model.coordinator.resume() }
                } else {
                    round("pause.fill", "Pause", enabled: v.state == .capturing) { model.coordinator.pause() }
                }
            }
            VStack(spacing: 12) {
                round("xmark", "Cancel", enabled: true, tint: Theme.overlay) { confirmCancel = true }
                Button { model.coordinator.finish(); model.coordinator.evaluateGates() } label: {
                    VStack(spacing: 2) {
                        Image(systemName: "stop.fill").font(.system(size: 22, weight: .bold))
                        Text("Finish").font(.system(size: 11, weight: .semibold))
                    }
                    .foregroundStyle(.white).frame(width: 72, height: 72).background(Theme.record, in: Circle())
                    .overlay(Circle().stroke(.white.opacity(0.85), lineWidth: 3).padding(-4))
                }
                .accessibilityLabel("Finish zone capture")
            }
        }
    }

    private func round(_ icon: String, _ label: String, enabled: Bool, tint: Color = Theme.overlay, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 2) {
                Image(systemName: icon).font(.system(size: 18, weight: .semibold))
                Text(label).font(.system(size: 10, weight: .medium))
            }
            .foregroundStyle(enabled ? Theme.primary : Theme.faint)
            .frame(width: 60, height: 60).background(tint, in: Circle())
        }
        .disabled(!enabled)
        .accessibilityLabel(label)
    }

    private func toast(_ msg: String) -> some View {
        Text(msg).font(Theme.caption.weight(.medium)).foregroundStyle(Theme.primary).multilineTextAlignment(.center)
            .padding(.horizontal, 12).padding(.vertical, 8).background(Theme.overlay, in: Capsule())
    }

    private func pausedBanner(_ v: CaptureViewState) -> some View {
        let why: String = {
            switch v.state {
            case .paused(.thermal): return "Paused: the phone is too warm. Let it rest, then resume."
            case .paused(.interruption): return "Paused: the camera session was interrupted. Point at a familiar area, then resume."
            case .paused(.background): return "Paused while the app was in the background."
            default: return "Paused. Nothing is recorded until you resume."
            }
        }()
        return VStack(spacing: 4) {
            Text(why).font(Theme.label.weight(.medium))
            if let m = v.message { Text(m).font(Theme.caption).foregroundStyle(Theme.warning) }
        }
        .multilineTextAlignment(.center).padding(12).frame(maxWidth: .infinity)
        .background(Theme.overlay, in: RoundedRectangle(cornerRadius: Theme.radius))
    }

    private func poiSheet(_ p: PendingPOI) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("POI marked", systemImage: "mappin.circle.fill").font(Theme.heading).foregroundStyle(Theme.accent)
            Text(String(format: "%.2f m ahead · keyframe %@ · %.0f%% high-confidence depth", p.hit.depth, p.keyframeId, p.hit.highConfidenceFraction * 100))
                .font(Theme.caption).foregroundStyle(Theme.muted)
            TextField("Name (e.g. Main whiteboard)", text: $poiLabel)
                .padding(10).frame(minHeight: Theme.touch).background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                .submitLabel(.done).onSubmit(save)
            TextField("Category (optional)", text: $poiCategory)
                .textInputAutocapitalization(.never)
                .padding(10).frame(minHeight: Theme.touch).background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
            HStack(spacing: 10) {
                SecondaryButton(title: "Discard") { poiLabel = ""; poiCategory = ""; model.coordinator.cancelPOI() }
                PrimaryButton(title: "Save POI", enabled: !poiLabel.trimmingCharacters(in: .whitespaces).isEmpty, action: save)
            }
            Text("Capture keeps running while you type; the POI stays tied to the frame it was marked in.").font(Theme.caption).foregroundStyle(Theme.faint)
        }
        .padding(Theme.gutter)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 16))
        .padding(Theme.gutter)
        .frame(maxHeight: .infinity, alignment: .bottom)
        .transition(.move(edge: .bottom).combined(with: .opacity))
    }

    private func save() {
        let l = poiLabel
        guard !l.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        model.coordinator.confirmPOI(label: l, category: poiCategory)
        poiLabel = ""; poiCategory = ""
    }
}

/// End-of-zone gates. A failed gate blocks finishing until it gets an explicit, reasoned override; the failed
/// measurement stays failed and is written to capture_log.csv with the reason.
struct FinishGatesSheet: View {
    @ObservedObject var model: AppModel
    @Binding var isPresented: Bool
    @State private var reasons: [QAGate.ID: String] = [:]

    var body: some View {
        let v = model.view
        NavigationStack {
            List {
                SwiftUI.Section {
                    ForEach(v.gates) { g in
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Image(systemName: g.passed ? "checkmark.circle.fill" : "xmark.octagon.fill").foregroundStyle(g.passed ? Theme.ok : Theme.danger)
                                Text(g.title).font(Theme.label)
                                Spacer()
                                Text("\(g.measured) (\(g.limit))\(g.provisional ? " P" : "")").font(Theme.monoSmall).foregroundStyle(Theme.muted)
                            }
                            if !g.passed {
                                if let o = v.overrides.first(where: { $0.gate == g.id }) {
                                    Text("Overridden: \(o.reason)").font(Theme.caption).foregroundStyle(Theme.warning)
                                } else if g.overridable {
                                    HStack {
                                        TextField("Reason for override", text: Binding(get: { reasons[g.id] ?? "" }, set: { reasons[g.id] = $0 }))
                                            .font(Theme.caption)
                                        Button("Override") { model.coordinator.override(g.id, reason: reasons[g.id] ?? "") }
                                            .disabled((reasons[g.id] ?? "").trimmingCharacters(in: .whitespaces).isEmpty)
                                    }
                                } else {
                                    Text("Cannot be overridden: there is nothing to write into a bundle. Keep capturing or cancel.").font(Theme.caption).foregroundStyle(Theme.danger)
                                }
                            }
                        }
                        .padding(.vertical, 4)
                    }
                } footer: {
                    Text("P = provisional threshold pending device validation. An override records the failure and your reason; it does not turn the measurement into a pass.")
                }
            }
            .navigationTitle("Finish zone")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Keep capturing") { isPresented = false } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Finish") { model.coordinator.finish(); isPresented = false }.disabled(!v.blockingGates.isEmpty)
                }
            }
        }
        .presentationDetents([.medium, .large])
        .preferredColorScheme(.dark)
    }
}

/// The production AR preview: renders the coordinator's ARKit session, never creates or runs its own.
struct CaptureARView: UIViewRepresentable {
    let session: ARSession
    func makeUIView(context: Context) -> ARView {
        let v = ARView(frame: .zero, cameraMode: .ar, automaticallyConfigureSession: false)
        v.session = session
        v.renderOptions.insert(.disableMotionBlur)
        return v
    }
    func updateUIView(_ uiView: ARView, context: Context) {}
}
