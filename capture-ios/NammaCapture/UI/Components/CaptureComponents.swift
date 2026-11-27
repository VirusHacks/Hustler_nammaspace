import NammaCaptureEngine
import NammaCore
import SwiftUI

/// Compact status chip used over the camera (tracking, depth, thermal, marker…).
struct StatusPill: View {
    let systemImage: String
    let text: String
    var tint: Color = Theme.primary

    var body: some View {
        Label { Text(text).font(Theme.caption.weight(.medium)).lineLimit(1) } icon: { Image(systemName: systemImage) }
            .foregroundStyle(tint)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(Theme.overlay, in: Capsule())
            .accessibilityElement(children: .combine)
    }
}

/// Primary action button (full width on setup/review screens).
struct PrimaryButton: View {
    let title: String
    var systemImage: String?
    var tint: Color = Theme.accent
    var enabled = true
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                if let systemImage { Image(systemName: systemImage) }
                Text(title).font(Theme.heading)
            }
            .frame(maxWidth: .infinity, minHeight: 50)
            .foregroundStyle(enabled ? Color.white : Theme.faint)
            .background(enabled ? tint : Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        }
        .disabled(!enabled)
        .buttonStyle(.plain)
    }
}

/// Secondary action (outlined).
struct SecondaryButton: View {
    let title: String
    var systemImage: String?
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                if let systemImage { Image(systemName: systemImage) }
                Text(title).font(Theme.label.weight(.medium))
            }
            .frame(maxWidth: .infinity, minHeight: Theme.touch)
            .foregroundStyle(Theme.primary)
            .overlay(RoundedRectangle(cornerRadius: Theme.radius).stroke(Theme.hairline))
        }
        .buttonStyle(.plain)
    }
}

/// One checklist line on the setup screen: met / not met, with an explanation.
struct ChecklistRow: View {
    let title: String
    let detail: String?
    let met: Bool
    var optional = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: met ? "checkmark.circle.fill" : (optional ? "exclamationmark.circle" : "xmark.circle"))
                .foregroundStyle(met ? Theme.ok : (optional ? Theme.warning : Theme.danger))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(Theme.label).foregroundStyle(Theme.primary)
                if let detail { Text(detail).font(Theme.caption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
            }
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(title): \(met ? "ready" : "not ready"). \(detail ?? "")")
    }
}

/// A titled section on the setup and review screens.
struct PanelSection<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title.uppercased()).font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.muted)
            VStack(alignment: .leading, spacing: 12) { content }
                .padding(Theme.gutter)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.card, in: RoundedRectangle(cornerRadius: Theme.radius))
        }
    }
}

/// Centre targeting reticle (Drop POI aims along the image centre ray).
struct Reticle: View {
    var active: Bool
    var body: some View {
        ZStack {
            Circle().stroke(Color.white.opacity(0.85), lineWidth: 1.5).frame(width: 34, height: 34)
            Circle().fill(active ? Theme.accent : Color.white).frame(width: 5, height: 5)
            ForEach(0..<4) { k in
                Rectangle().fill(Color.white.opacity(0.85)).frame(width: 1.5, height: 8)
                    .offset(y: -24).rotationEffect(.degrees(Double(k) * 90))
            }
        }
        .shadow(color: .black.opacity(0.6), radius: 2)
        .accessibilityHidden(true)
    }
}

/// Banner that marks synthetic UI states used for Simulator screenshots (DEBUG builds only).
struct SyntheticBanner: View {
    let text: String
    var body: some View {
        Text(text).font(Theme.caption.weight(.bold)).foregroundStyle(.black)
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(Theme.warning, in: Capsule())
            .accessibilityLabel("Synthetic interface state for screenshots, not a capture")
    }
}

extension TrackingState {
    var display: String { switch self { case .normal: return "Tracking"; case .limited: return "Limited"; case .notAvailable: return "No tracking" } }
}

func formatDuration(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }
func formatBytes(_ b: Int64) -> String { ByteCountFormatter.string(fromByteCount: b, countStyle: .file) }
