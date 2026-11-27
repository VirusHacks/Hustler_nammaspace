import NammaDiagnostics
import SwiftUI

/// Engineering diagnostic screen for the M2 spikes: capabilities, live session metrics, experiment controls, export.
struct DiagnosticsScreen: View {
    @ObservedObject var session: DiagnosticSession
    @State private var experiment: Experiment = .streams
    @State private var showMesh = false
    @State private var markerWidthMM = String(format: "%.1f", MarkerProbe.measuredWidth * 1000)

    var body: some View {
        let s = session.status
        let cap = session.capability
        ZStack(alignment: .bottom) {
            if session.isSupported {
                ARPreview(session: session.session, showMesh: showMesh).ignoresSafeArea()
            } else {
                Theme.background.ignoresSafeArea()
            }
            ScrollView {
                VStack(spacing: Theme.spacing) {
                    DiagnosticCard(title: "Device") {
                        MetricRow(label: "Model", value: cap.deviceModel)
                        MetricRow(label: "System", value: cap.systemVersion)
                        if cap.isSimulator { Text("Simulator: no camera, LiDAR or tracking. Physical experiments need a LiDAR iPhone.").font(.caption).foregroundStyle(Theme.warning) }
                        FlowBadges(cap: cap)
                        MetricRow(label: "1920×1440 format", value: FormatSelection.approvedFormatIndex(cap.videoFormats) != nil ? "available" : "not available",
                                  tint: FormatSelection.approvedFormatIndex(cap.videoFormats) != nil ? Theme.ok : Theme.danger)
                        MetricRow(label: "Video formats", value: cap.videoFormats.isEmpty ? "none" : cap.videoFormats.map { "\($0.width)×\($0.height)@\($0.framesPerSecond)" }.joined(separator: " "))
                        if let free = cap.freeStorageBytes { MetricRow(label: "Free storage", value: ByteCountFormatter.string(fromByteCount: free, countStyle: .file)) }
                    }
                    DiagnosticCard(title: "Session") {
                        MetricRow(label: "State", value: s.running ? "running \(s.experiment.title)" : "idle", tint: s.running ? Theme.ok : .white)
                        MetricRow(label: "Format", value: s.format)
                        MetricRow(label: "RGB / depth", value: "\(s.rgb) / \(s.depth)")
                        MetricRow(label: "Frame rate", value: String(format: "%.1f fps", s.fps))
                        MetricRow(label: "Frames / gaps", value: "\(s.frames) / \(s.gaps)")
                        MetricRow(label: "Dropped samples / queue", value: "\(s.droppedSamples) / \(s.queueDepth)")
                        MetricRow(label: "Duration", value: String(format: "%.0f s", s.elapsed))
                        MetricRow(label: "Tracking", value: s.tracking, tint: s.tracking == "normal" ? Theme.ok : Theme.warning)
                        MetricRow(label: "Thermal", value: s.thermal.rawValue, tint: s.thermal.requiresRest ? Theme.danger : .white)
                        MetricRow(label: "Memory", value: String(format: "%.0f MB", s.memoryMB))
                        MetricRow(label: "Mesh anchors", value: "\(s.meshAnchors)")
                        MetricRow(label: "Marker", value: s.markerSeen ? "\(s.markerObservations) obs · \(s.lastMarkerCheck)" : "not seen")
                        MetricRow(label: "Camera lock", value: s.cameraLock)
                        if s.experiment == .video { MetricRow(label: "Video frames", value: "\(s.videoFrames)") }
                    }
                    DiagnosticCard(title: "Experiment") {
                        Picker("Experiment", selection: $experiment) {
                            ForEach(Experiment.allCases) { Text($0.title).tag($0) }
                        }
                        .pickerStyle(.segmented)
                        .disabled(s.running)
                        HStack {
                            Text("Marker width (measured, mm)").font(.footnote).foregroundStyle(Theme.muted)
                            TextField("150.0", text: $markerWidthMM)
                                .keyboardType(.decimalPad).multilineTextAlignment(.trailing).font(Theme.mono)
                                .onSubmit(saveWidth)
                        }
                        Toggle("Show mesh", isOn: $showMesh).font(.footnote)
                        HStack {
                            Button(s.running ? "Stop & export" : "Start") {
                                saveWidth()
                                s.running ? session.stop() : session.start(experiment)
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(!session.isSupported && !s.running)
                            if let url = s.exportURL {
                                ShareLink(item: url) { Label("Export", systemImage: "square.and.arrow.up") }
                                    .buttonStyle(.bordered)
                            }
                        }
                        if !s.message.isEmpty { Text(s.message).font(.caption).foregroundStyle(Theme.warning) }
                    }
                }
                .padding(Theme.spacing)
            }
            .frame(maxHeight: 520)
            .scrollContentBackground(.hidden)
        }
        .background(Theme.background)
    }

    private func saveWidth() {
        if let mm = Double(markerWidthMM.replacingOccurrences(of: ",", with: ".")), mm > 20, mm < 1000 { MarkerProbe.measuredWidth = mm / 1000 }
    }
}

/// Capability badges, wrapped.
private struct FlowBadges: View {
    let cap: CapabilityReport
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 10) {
                CapabilityBadge(label: "World tracking", supported: cap.worldTracking)
                CapabilityBadge(label: "Scene depth", supported: cap.sceneDepth)
            }
            HStack(spacing: 10) {
                CapabilityBadge(label: "Smoothed depth", supported: cap.smoothedSceneDepth)
                CapabilityBadge(label: "Mesh", supported: cap.sceneReconstructionMesh)
            }
            HStack(spacing: 10) {
                CapabilityBadge(label: "Image tracking", supported: cap.imageTracking)
                CapabilityBadge(label: "Camera control", supported: cap.configurableCaptureDevice)
            }
            CapabilityBadge(label: "LiDAR capture (depth + mesh)", supported: cap.hasLiDARCapture)
        }
    }
}
