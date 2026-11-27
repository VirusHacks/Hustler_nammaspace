import NammaLibrary
import SwiftUI
import UniformTypeIdentifiers

/// Scenes tab (M5-A): the published scene list (or the cached copy offline), installed packages with their storage
/// and offline readiness, downloads with progress, cancel and retry, ZIP import from Files, and Explore in Safari.
struct LibraryScreen: View {
    @ObservedObject var model: AppModel
    @ObservedObject var library: SceneLibrary
    @Environment(\.openURL) private var openURL
    @State private var urlText = ""
    @State private var importing = false
    @State private var confirmDelete: InstalledPackage?
    @State private var verifyResult: [String: String] = [:]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header
                if let n = library.notice { NoticeCard(text: n, tint: Theme.ok) { library.dismissNotice() } }
                if case let .failed(msg)? = library.transfers["import"] {
                    NoticeCard(text: "Import refused: \(msg) Nothing was installed.", tint: Theme.danger) { library.clearImportError() }
                }
                sourceSection
                storageSection
                ForEach(venues, id: \.self) { venue in venueSection(venue) }
                if !webOnly.isEmpty { webOnlySection }
                if venues.isEmpty {
                    PanelSection(title: "Packages") {
                        Text(library.index == nil ? "No scene list yet. Set the viewer address and refresh, or import a scene package (.zip) from Files." :
                                "The scene list has no versioned scene packages yet.")
                            .font(Theme.caption).foregroundStyle(Theme.muted)
                    }
                }
            }
            .padding(Theme.gutter)
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.zip]) { result in
            if case let .success(url) = result { Task { await library.importZip(url) } }
        }
        .confirmationDialog("Delete this scene package?", isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } }),
                            titleVisibility: .visible, presenting: confirmDelete) { p in
            Button("Delete \(p.venue) v\(p.version)", role: .destructive) { library.delete(p.venue, p.version) }
        } message: { p in
            Text("\(formatBytes(Int64(p.bytes))) will be freed. AR destinations in this version will need the package again.")
        }
        .onAppear { urlText = library.viewerURL }
        .refreshable { await library.refreshIndex() }
    }

    // MARK: sections

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Scenes").font(Theme.title)
            HStack(spacing: 6) {
                Circle().fill(statusTint).frame(width: 8, height: 8)
                Text(statusText).font(Theme.caption).foregroundStyle(Theme.muted)
            }
            .accessibilityElement(children: .combine)
        }
    }

    private var statusText: String {
        switch library.indexStatus {
        case .notConfigured: return "No viewer address set. Installed packages work offline."
        case .loading: return "Loading the scene list…"
        case let .online(d): return "Online · scene list updated \(d.formatted(date: .omitted, time: .shortened))"
        case let .offline(reason, cached):
            return "Offline · \(cached.map { "showing the list from \($0.formatted(date: .abbreviated, time: .shortened))" } ?? "no saved list") · \(reason)"
        }
    }
    private var statusTint: Color {
        switch library.indexStatus {
        case .online: return Theme.ok
        case .loading: return Theme.accent
        case .notConfigured: return Theme.faint
        case .offline: return Theme.warning
        }
    }

    private var sourceSection: some View {
        PanelSection(title: "Viewer") {
            VStack(alignment: .leading, spacing: 6) {
                Text("Viewer address").font(Theme.label)
                TextField("https://… or http://<mac>:4173/", text: $urlText)
                    .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL).submitLabel(.go)
                    .font(Theme.mono).padding(10).frame(minHeight: Theme.touch)
                    .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                    .onSubmit(save)
                    .accessibilityLabel("Viewer address")
                Text("The hosted viewer, or the Mac's offline preview on the hotspot. Scene lists and packages download from it.")
                    .font(Theme.caption).foregroundStyle(Theme.muted)
                if !urlText.isEmpty && SceneSource(viewerURL: urlText) == nil {
                    Text("Enter an http(s) address without a query.").font(Theme.caption).foregroundStyle(Theme.danger)
                }
            }
            HStack(spacing: 10) {
                SecondaryButton(title: "Refresh list", systemImage: "arrow.clockwise") { save() }
                SecondaryButton(title: "Import .zip", systemImage: "square.and.arrow.down") { importing = true }
            }
            if library.transfers["import"] == .importing {
                HStack { ProgressView(); Text("Checking and installing the package…").font(Theme.caption).foregroundStyle(Theme.muted) }
            }
            PrimaryButton(title: "Explore in Safari", systemImage: "safari", enabled: library.source != nil) {
                if let u = library.source?.viewerURL() { openURL(u) }
            }
            .accessibilityHint("Opens the 3D viewer in Safari")
        }
    }

    private func save() {
        library.viewerURL = urlText
        Task { await library.refreshIndex() }
    }

    private var storageSection: some View {
        PanelSection(title: "On this iPhone") {
            let used = library.installed.reduce(Int64(0)) { $0 + Int64($1.bytes) }
            ChecklistRow(title: "\(library.installed.count) package\(library.installed.count == 1 ? "" : "s") installed",
                         detail: "\(formatBytes(used)) used\(library.store.freeBytes().map { " · \(formatBytes($0)) free" } ?? "") · available offline for Navigate",
                         met: library.installed.allSatisfy { $0.health == .ok }, optional: true)
        }
    }

    /// Versioned venues from the list plus anything installed that the list does not (or no longer) name.
    private var venues: [String] {
        var names = (library.index?.scenes ?? []).filter(\.isVersioned).map(\.name)
        for p in library.installed where !names.contains(p.venue) { names.append(p.venue) }
        return names
    }
    private var webOnly: [SceneIndex.Scene] { (library.index?.scenes ?? []).filter { !$0.isVersioned } }

    private func venueSection(_ venue: String) -> some View {
        let entry = library.index?.scene(venue)
        let listed = (entry?.versions ?? []).map(\.version)
        let local = library.installed.filter { $0.venue == venue }.map(\.version)
        let all = Array(Set(listed + local)).sorted(by: >)
        return PanelSection(title: entry?.displayTitle ?? venue) {
            ForEach(Array(all.enumerated()), id: \.element) { i, n in
                if i > 0 { Divider().overlay(Theme.hairline) }
                versionRow(venue: venue, entry: entry, version: n)
            }
        }
    }

    @ViewBuilder
    private func versionRow(venue: String, entry: SceneIndex.Scene?, version n: Int) -> some View {
        let listed = entry?.version(n)
        let inst = library.installedVersion(venue, n)
        let key = SceneLibrary.key(venue, n)
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text("v\(n)").font(Theme.heading)
                if entry?.active == n { Tag(text: "Active", tint: Theme.accent) }
                if listed?.channel == "development" { Tag(text: "Development", tint: Theme.warning) }
                Spacer()
                Text(sizeText(listed: listed, inst: inst)).font(Theme.caption).foregroundStyle(Theme.muted)
            }
            let labels = inst?.labels ?? listed?.labels ?? []
            if !labels.isEmpty { LabelRow(labels: labels) }
            Text("content \((inst?.contentHash ?? listed?.contentHash ?? "").prefix(12))").font(Theme.monoSmall).foregroundStyle(Theme.faint)
            status(venue: venue, n: n, listed: listed, inst: inst, transfer: library.transfers[key])
            if let r = verifyResult[key] { Text(r).font(Theme.caption).foregroundStyle(r.hasPrefix("Verified") ? Theme.ok : Theme.danger) }
        }
        .accessibilityElement(children: .contain)
    }

    private func sizeText(listed: SceneIndex.Version?, inst: InstalledPackage?) -> String {
        if let inst { return formatBytes(Int64(inst.bytes)) }
        return listed?.totalBytes.map { formatBytes(Int64($0)) } ?? ""
    }

    @ViewBuilder
    private func status(venue: String, n: Int, listed: SceneIndex.Version?, inst: InstalledPackage?, transfer: SceneLibrary.Transfer?) -> some View {
        let key = SceneLibrary.key(venue, n)
        switch transfer {
        case let .downloading(p)?:
            VStack(alignment: .leading, spacing: 6) {
                ProgressView(value: p.fraction).tint(Theme.accent)
                    .accessibilityLabel("Downloading \(venue) v\(n)").accessibilityValue("\(Int(p.fraction * 100)) percent")
                HStack {
                    Text("\(formatBytes(p.bytes)) of \(formatBytes(p.total)) · \(p.file)\(p.attempt > 1 ? " · retry \(p.attempt - 1)" : "")")
                        .font(Theme.caption).foregroundStyle(Theme.muted).lineLimit(1)
                    Spacer()
                    Button("Cancel") { library.cancel(venue, n) }.font(Theme.label).frame(minHeight: Theme.touch)
                }
            }
        case .cancelled?:
            HStack {
                Label("Download paused. Finished files are kept.", systemImage: "pause.circle").font(Theme.caption).foregroundStyle(Theme.warning)
                Spacer()
                Button("Resume") { library.download(venue, n) }.frame(minHeight: Theme.touch)
                Button("Discard", role: .destructive) { library.discard(venue, n) }.frame(minHeight: Theme.touch)
            }.font(Theme.label)
        case let .failed(msg)?:
            VStack(alignment: .leading, spacing: 6) {
                Label("Download failed: \(msg)", systemImage: "exclamationmark.triangle.fill").font(Theme.caption).foregroundStyle(Theme.danger)
                    .fixedSize(horizontal: false, vertical: true)
                if inst?.health == .ok { Text("The installed copy is unchanged.").font(Theme.caption).foregroundStyle(Theme.muted) }
                HStack(spacing: 10) {
                    SecondaryButton(title: "Retry", systemImage: "arrow.clockwise") { library.download(venue, n) }
                    SecondaryButton(title: "Dismiss") { library.discard(venue, n) }
                }
            }
        default:
            if let inst {
                if case let .damaged(why) = inst.health {
                    Label("Damaged: \(why)", systemImage: "xmark.octagon.fill").font(Theme.caption).foregroundStyle(Theme.danger)
                    HStack(spacing: 10) {
                        if listed != nil { SecondaryButton(title: "Download again", systemImage: "arrow.down.circle") { library.download(venue, n) } }
                        SecondaryButton(title: "Delete", systemImage: "trash") { confirmDelete = inst }
                    }
                } else {
                    Label(inst.hasAR ? "Installed · offline ready" : "Installed · offline ready · no AR data in this version",
                          systemImage: "checkmark.circle.fill").font(Theme.caption).foregroundStyle(Theme.ok)
                    if listed == nil { Text("Not in the current scene list (imported, or removed from the site).").font(Theme.caption).foregroundStyle(Theme.muted) }
                    HStack(spacing: 10) {
                        SecondaryButton(title: "Explore", systemImage: "safari") { if let u = library.source?.viewerURL(scene: venue, version: n) { openURL(u) } }
                            .disabled(library.source == nil || listed == nil)
                        SecondaryButton(title: "Verify", systemImage: "checkmark.shield") { Task { verifyResult[key] = await library.verify(venue, n) } }
                        SecondaryButton(title: "Delete", systemImage: "trash") { confirmDelete = inst }
                    }
                }
            } else if listed != nil {
                let online = { if case .online = library.indexStatus { return true }; return false }()
                PrimaryButton(title: "Download\(listed?.totalBytes.map { " (\(formatBytes(Int64($0))))" } ?? "")", systemImage: "arrow.down.circle",
                              enabled: library.source != nil && online) { library.download(venue, n) }
                if !online { Text("Connect to the viewer's network to download, or import the .zip.").font(Theme.caption).foregroundStyle(Theme.muted) }
            }
        }
    }

    private var webOnlySection: some View {
        PanelSection(title: "Web only") {
            ForEach(webOnly, id: \.name) { s in
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(s.displayTitle).font(Theme.label).lineLimit(2)
                        Text(s.synthetic == true ? "Synthetic · no package (cannot be used for AR)" : "No package (cannot be used for AR)").font(Theme.caption).foregroundStyle(Theme.muted)
                    }
                    Spacer()
                    Button { if let u = library.source?.viewerURL(scene: s.name) { openURL(u) } } label: { Image(systemName: "safari").frame(width: Theme.touch, height: Theme.touch) }
                        .accessibilityLabel("Explore \(s.displayTitle) in Safari")
                        .disabled(library.source == nil)
                }
            }
        }
    }
}

// MARK: - small shared pieces

struct Tag: View {
    let text: String
    let tint: Color
    var body: some View {
        Text(text).font(Theme.caption.weight(.semibold)).foregroundStyle(tint)
            .padding(.horizontal, 8).padding(.vertical, 2)
            .background(tint.opacity(0.16), in: Capsule())
    }
}

/// Release labels from the package / scene list, always shown (development, synthetic and partial data are
/// never presented as a finished production venue).
struct LabelRow: View {
    let labels: [String]
    static let text: [String: String] = ["synthetic": "Synthetic data", "gate-failed": "Quality gate failed", "gate-overridden": "Gate overridden",
                                         "gate-unknown": "Gate unknown", "partial": "Partial capture", "coverage-unknown": "Coverage unknown",
                                         "drift-gate-failed": "Drift gate failed", "drift-gate-incomplete": "Drift gate incomplete"]
    var body: some View {
        FlowRow(spacing: 6) { ForEach(labels, id: \.self) { Tag(text: Self.text[$0] ?? $0, tint: Theme.warning) } }
            .accessibilityElement(children: .combine)
            .accessibilityLabel("Labels: " + labels.map { Self.text[$0] ?? $0 }.joined(separator: ", "))
    }
}

struct NoticeCard: View {
    let text: String
    let tint: Color
    let dismiss: () -> Void
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: tint == Theme.danger ? "exclamationmark.triangle.fill" : "checkmark.circle.fill").foregroundStyle(tint)
            Text(text).font(Theme.caption).foregroundStyle(Theme.primary).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            Button(action: dismiss) { Image(systemName: "xmark").frame(width: 32, height: 32) }.accessibilityLabel("Dismiss").foregroundStyle(Theme.muted)
        }
        .padding(12).background(tint.opacity(0.12), in: RoundedRectangle(cornerRadius: Theme.radius))
    }
}

/// Wrapping horizontal layout for tags.
struct FlowRow: Layout {
    var spacing: CGFloat = 6
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, row: CGFloat = 0, maxX: CGFloat = 0
        for s in subviews {
            let sz = s.sizeThatFits(.unspecified)
            if x > 0 && x + sz.width > width { y += row + spacing; x = 0; row = 0 }
            x += sz.width + spacing
            row = max(row, sz.height)
            maxX = max(maxX, x - spacing)
        }
        return CGSize(width: min(maxX, width), height: y + row)
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, row: CGFloat = 0
        for s in subviews {
            let sz = s.sizeThatFits(.unspecified)
            if x > bounds.minX && x + sz.width > bounds.maxX { y += row + spacing; x = bounds.minX; row = 0 }
            s.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(sz))
            x += sz.width + spacing
            row = max(row, sz.height)
        }
    }
}
