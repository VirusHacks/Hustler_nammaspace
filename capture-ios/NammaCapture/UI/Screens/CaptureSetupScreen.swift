import NammaCaptureEngine
import NammaCore
import SwiftUI

/// Capture setup: identity, device capability, marker measurement, storage, permission and a checklist. Start is
/// enabled only when every essential prerequisite is met.
struct CaptureSetupScreen: View {
    @ObservedObject var model: AppModel
    @State private var widthTexts: [String: String] = [:]   // per marker id, millimetres as typed

    var body: some View {
        let r = model.readiness
        let caps = model.view.capabilities
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header
                if let msg = model.view.message, case .failed = model.view.state {
                    VStack(alignment: .leading, spacing: 10) {
                        Label(msg, systemImage: "exclamationmark.triangle.fill").font(Theme.label).foregroundStyle(Theme.warning)
                        SecondaryButton(title: "Try again", systemImage: "arrow.clockwise") { model.resetToSetup() }
                    }
                    .padding(Theme.gutter).background(Theme.card, in: RoundedRectangle(cornerRadius: Theme.radius))
                }
                PanelSection(title: "Zone") {
                    field("Venue", text: $model.venue, prompt: "e.g. main-building", help: "Lowercase letters, digits and dashes.",
                          ok: !r.identityProblems.contains(.venueNotSlug))
                    field("Zone", text: $model.zone, prompt: "zone-1", help: "zone-<number>, one per ≤ 5-minute area.",
                          ok: !r.identityProblems.contains(.zoneInvalid))
                }
                PanelSection(title: "Reference markers") { markerRows }
                PanelSection(title: "Checklist") {
                    ChecklistRow(title: "LiDAR capture supported", detail: caps.isSupported ? "\(caps.deviceModel) · \(caps.systemVersion)" : caps.unsupportedReasons.joined(separator: " "), met: caps.isSupported)
                    ChecklistRow(title: "Camera permission", detail: permissionText(r.permission), met: r.permission != .denied, optional: r.permission == .notDetermined)
                    ChecklistRow(title: "Storage", detail: r.freeBytes.map { "\(formatBytes($0)) free (needs \(formatBytes(r.requiredBytes)))" } ?? "unknown", met: r.storageOK)
                    ChecklistRow(title: "Venue and zone", detail: r.identityProblems.isEmpty ? "\(model.venue) / \(model.zone)" : "Enter a valid venue and zone.", met: r.identityProblems.isEmpty)
                    ChecklistRow(title: "Markers measured", detail: r.unmeasuredMarkers.isEmpty ? "Measured widths are used for tracking." : "Measure each enabled print and enter its width: \(r.unmeasuredMarkers.joined(separator: ", ")).", met: r.unmeasuredMarkers.isEmpty)
                    Toggle(isOn: $model.recordVideo) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Record raw video").font(Theme.label)
                            Text("HEVC video.mov from the capture session. Keep the separate phone-camera backup recording.").font(Theme.caption).foregroundStyle(Theme.muted)
                        }
                    }
                    .tint(Theme.accent)
                }
                PanelSection(title: "Before you start") {
                    Text("Walk the zone once. Keep it under 5 minutes with ≥ 3 m overlap into neighbouring zones. Look at a marker at the start and again before finishing. Move slowly; rest the phone if it gets warm.")
                        .font(Theme.caption).foregroundStyle(Theme.muted)
                }
                if !model.incomplete.isEmpty { incompleteList }
                PrimaryButton(title: startTitle, systemImage: "record.circle", tint: Theme.record, enabled: r.canStart && model.view.state == .idle && model.syntheticLabel == nil) {
                    model.beginCapture()
                }
                .accessibilityHint("Starts the AR session and records the zone")
                Button { model.openDiagnostics() } label: {
                    Label("M2 device diagnostics", systemImage: "stethoscope").font(Theme.label).frame(maxWidth: .infinity, minHeight: Theme.touch)
                }
                .foregroundStyle(Theme.muted)
            }
            .padding(Theme.gutter)
        }
        .scrollDismissesKeyboard(.interactively)
        .onAppear {
            for m in model.registry.markers {
                widthTexts[m.id] = m.measuredWidthMetres.map { String(format: "%.1f", $0 * 1000) } ?? ""
            }
        }
    }

    private var startTitle: String {
        switch model.view.state {
        case .configuring: return "Checking…"
        case .awaitingPermissions: return "Waiting for camera permission…"
        case .ready: return "Starting…"
        default: return "Start capture"
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Image(systemName: "viewfinder").font(.system(size: 28, weight: .semibold)).foregroundStyle(Theme.accent)
            VStack(alignment: .leading, spacing: 2) {
                Text("Namma Capture").font(Theme.title)
                Text("LiDAR zone capture → bundle for the Mac pipeline").font(Theme.caption).foregroundStyle(Theme.muted)
            }
        }
        .padding(.top, 8)
        .accessibilityElement(children: .combine)
    }

    private func field(_ label: String, text: Binding<String>, prompt: String, help: String, ok: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.muted)
            TextField(prompt, text: text)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .font(.body.monospaced())
                .padding(10).frame(minHeight: Theme.touch)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(ok ? Color.clear : Theme.warning.opacity(0.7)))
            Text(help).font(Theme.caption).foregroundStyle(ok ? Theme.faint : Theme.warning)
        }
    }

    private func widthBinding(_ id: String) -> Binding<String> {
        Binding(get: { widthTexts[id] ?? "" }, set: { t in
            widthTexts[id] = t
            model.setMeasuredWidth(id, millimetres: Double(t.replacingOccurrences(of: ",", with: ".")))
        })
    }

    @ViewBuilder private var markerRows: some View {
        Text("Enable each marker you printed and taped up (each id once per venue), then enter its measured width.")
            .font(Theme.caption).foregroundStyle(Theme.muted)
        ForEach(model.registry.markers) { m in
            VStack(alignment: .leading, spacing: 8) {
                Toggle(isOn: Binding(get: { m.enabled }, set: { model.setMarkerEnabled(m.id, $0) })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(m.id).font(Theme.label.monospaced())
                        Text(String(format: "Printed design %.0f mm. Measure the black border edge to edge.", m.nominalWidthMetres * 1000))
                            .font(Theme.caption).foregroundStyle(Theme.muted)
                    }
                }
                .tint(Theme.accent)
                if m.enabled {
                    HStack {
                        Text("Measured width").font(Theme.label)
                        Spacer()
                        TextField("150.0", text: widthBinding(m.id))
                            .keyboardType(.decimalPad).multilineTextAlignment(.trailing).font(.body.monospaced())
                            .frame(width: 90).padding(8).background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                            .accessibilityLabel("Measured width of \(m.id) in millimetres")
                        Text("mm").foregroundStyle(Theme.muted)
                    }
                    if model.readiness.unmeasuredMarkers.contains(m.id), !(widthTexts[m.id] ?? "").isEmpty {
                        Text("Width must be within 50 % of the design size.").font(Theme.caption).foregroundStyle(Theme.warning)
                    }
                }
            }
        }
        if model.registry.enabled.isEmpty {
            Text("Markers off: the zone cannot be registered to its neighbours by marker; finishing will need an override.")
                .font(Theme.caption).foregroundStyle(Theme.warning)
        }
    }

    private var incompleteList: some View {
        PanelSection(title: "Incomplete captures (\(model.incomplete.count))") {
            Text("Kept after a cancel or a failed finalisation. They are not bundles; their files are in Files › Namma Capture › captures.")
                .font(Theme.caption).foregroundStyle(Theme.muted)
            ForEach(model.incomplete.prefix(5), id: \.self) { u in
                HStack {
                    Text("\(u.deletingLastPathComponent().lastPathComponent)/\(u.lastPathComponent)").font(Theme.monoSmall).lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Button(role: .destructive) { model.deleteIncomplete(u) } label: { Image(systemName: "trash").frame(width: Theme.touch, height: Theme.touch) }
                        .accessibilityLabel("Delete incomplete capture \(u.lastPathComponent)")
                }
            }
        }
    }

    private func permissionText(_ p: PermissionStatus) -> String {
        switch p {
        case .granted: return "Allowed"
        case .notDetermined: return "You will be asked when the capture starts."
        case .denied: return "Denied. Allow camera access in Settings › Privacy & Security › Camera."
        }
    }
}
