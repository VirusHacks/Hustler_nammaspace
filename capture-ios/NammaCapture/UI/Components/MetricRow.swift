import SwiftUI

/// One label/value line of the diagnostic panel.
struct MetricRow: View {
    let label: String
    let value: String
    var tint: Color = .white

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(label).foregroundStyle(Theme.muted)
            Spacer(minLength: 8)
            Text(value).font(Theme.mono).foregroundStyle(tint).multilineTextAlignment(.trailing)
        }
        .font(.footnote)
        .accessibilityElement(children: .combine)
    }
}

/// A titled group of rows.
struct DiagnosticCard<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title.uppercased()).font(.caption.weight(.semibold)).foregroundStyle(Theme.accent)
            content
        }
        .padding(Theme.spacing)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: Theme.radius))
    }
}

/// Capability indicator: supported / not supported, never guessed.
struct CapabilityBadge: View {
    let label: String
    let supported: Bool

    var body: some View {
        Label(label, systemImage: supported ? "checkmark.circle.fill" : "xmark.circle")
            .font(.caption)
            .foregroundStyle(supported ? Theme.ok : Theme.danger)
            .accessibilityLabel("\(label): \(supported ? "supported" : "not supported")")
    }
}
