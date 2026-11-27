import SwiftUI

/// Visual tokens for every screen: a dark, restrained foundation so the camera image stays the focus.
/// One accent, semantic status colours, native typography, 8-pt spacing, ≥ 44-pt touch targets.
enum Theme {
    // surfaces
    static let background = Color(red: 0.055, green: 0.059, blue: 0.071)
    static let card = Color(red: 0.07, green: 0.078, blue: 0.10)
    static let surface = Color(red: 0.10, green: 0.11, blue: 0.13)
    static let hairline = Color.white.opacity(0.10)
    /// Translucent backing for controls over the live camera (solid enough for contrast, no heavy blur).
    static let overlay = Color.black.opacity(0.55)

    // content
    static let primary = Color.white
    static let muted = Color.white.opacity(0.6)
    static let faint = Color.white.opacity(0.38)

    // semantic
    static let accent = Color(red: 0.31, green: 0.61, blue: 0.98)
    static let ok = Color(red: 0.31, green: 0.78, blue: 0.47)
    static let warning = Color(red: 1.0, green: 0.78, blue: 0.34)
    static let danger = Color(red: 0.90, green: 0.28, blue: 0.30)
    static let record = Color(red: 0.95, green: 0.27, blue: 0.27)

    // metrics
    static let spacing: CGFloat = 12
    static let gutter: CGFloat = 16
    static let radius: CGFloat = 12
    static let pillRadius: CGFloat = 999
    static let touch: CGFloat = 44

    // type
    static let mono = Font.system(.footnote, design: .monospaced)
    static let monoSmall = Font.system(.caption, design: .monospaced)
    static let title = Font.system(.title2, design: .default).weight(.semibold)
    static let heading = Font.system(.headline)
    static let label = Font.system(.subheadline)
    static let caption = Font.system(.caption)

    /// Short, purposeful motion; none when the operator asks for reduced motion.
    static func motion(_ reduce: Bool) -> Animation? { reduce ? nil : .easeOut(duration: 0.18) }
}
