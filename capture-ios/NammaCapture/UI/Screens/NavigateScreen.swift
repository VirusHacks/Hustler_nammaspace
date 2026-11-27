import NammaCore
import NammaLibrary
import NammaNavigation
import SwiftUI
import UniformTypeIdentifiers

/// Navigate tab: resolves a destination (from a "Navigate in AR" link, or chosen here) against an installed, verified
/// scene package (M5-A), then starts AR navigation (M8): relocalisation, the shared A* and camera guidance.
struct NavigateScreen: View {
    @ObservedObject var model: AppModel
    @ObservedObject var library: SceneLibrary
    @Environment(\.openURL) private var openURL
    @State private var importing = false
    @State private var pickVenue: String?
    @State private var pickVersion: Int?
    @State private var arSession: ARNavigationModel?
    @State private var arError: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text("Navigate").font(Theme.title)
                if let e = arError {
                    NoticeCard(text: e, tint: Theme.danger) { arError = nil }
                }
                if let e = library.linkError {
                    NoticeCard(text: "That link could not be used: \(e)", tint: Theme.danger) { library.dismissLinkError() }
                }
                if let link = library.pendingDestination {
                    destinationSection(link)
                } else {
                    chooser
                }
            }
            .padding(Theme.gutter)
        }
        .fullScreenCover(item: Binding(get: { arSession.map(ARSessionBox.init) }, set: { if $0 == nil { endAR() } })) { box in
            ARNavigationView(model: box.model) { endAR() }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.zip]) { result in
            if case let .success(url) = result { Task { await library.importZip(url) } }
        }
    }

    private func startAR(venue: String, version: Int, poi: String) {
        guard !model.fullScreenCapture else { arError = "A capture is running: finish it before starting AR navigation."; return }
        do {
            let scene = try NavigationScene.load(packageDir: library.store.folder(venue, version))
            guard let dest = scene.destination(poi) else {
                arError = "\(poi) has no reachable approach point in \(venue) v\(version): it cannot be navigated to on foot."
                return
            }
            model.navigationActive = true
            let hash = library.store.installed().first { $0.venue == venue && $0.version == version }?.contentHash
            arSession = ARNavigationModel(scene: scene, destination: dest,
                                          runLog: NavigationRunLog(venue: venue, version: version, contentHash: hash, destination: dest))
        } catch {
            arError = "This scene cannot be navigated: \(error)"
        }
    }

    private func endAR() {
        arSession?.stop()
        arSession = nil
        model.navigationActive = false
    }

    // MARK: a destination from a link (or chosen)

    @ViewBuilder
    private func destinationSection(_ link: DeepLink) -> some View {
        PanelSection(title: "Destination") {
            VStack(alignment: .leading, spacing: 4) {
                Text(link.poi).font(Theme.mono)
                Text("\(library.index?.scene(link.scene)?.displayTitle ?? link.scene)\(link.version.map { " · v\($0)" } ?? " · version not named")")
                    .font(Theme.caption).foregroundStyle(Theme.muted)
                if let h = link.contentHash { Text("content \(h.prefix(12))").font(Theme.monoSmall).foregroundStyle(Theme.faint) }
            }
            .accessibilityElement(children: .combine)
            resolutionView(link)
            SecondaryButton(title: "Clear destination", systemImage: "xmark.circle") { library.clearDestination() }
        }
    }

    @ViewBuilder
    private func resolutionView(_ link: DeepLink) -> some View {
        switch library.resolution {
        case let .ready(venue, version, hash, poi, confirmation)?:
            VStack(alignment: .leading, spacing: 8) {
                ChecklistRow(title: poi.label, detail: [poi.category?.capitalized, poi.room].compactMap { $0 }.joined(separator: " · ").nilIfEmpty, met: true)
                ChecklistRow(title: "Scene package on this iPhone", detail: "\(venue) v\(version) · content \(hash.prefix(12)) · works offline", met: true)
                ChecklistRow(title: confirmationTitle(confirmation), detail: confirmationDetail(confirmation, version), met: confirmation != .chosenByOperator, optional: true)
                if let inst = library.installedVersion(venue, version) {
                    if !inst.labels.isEmpty { LabelRow(labels: inst.labels) }
                    ChecklistRow(title: inst.hasAR ? "AR data present" : "No AR data in this version",
                                 detail: inst.hasAR ? "World maps are in the package: relocalisation can use them." : "No world maps: localise with a printed marker or by tapping where you are.",
                                 met: inst.hasAR, optional: true)
                }
            }
            PrimaryButton(title: "Start AR navigation", systemImage: "location.north.line", enabled: !model.fullScreenCapture) {
                startAR(venue: venue, version: version, poi: poi.id)
            }
            .accessibilityHint(model.fullScreenCapture ? "Finish the capture first: only one camera session can run" : "Opens the camera with route guidance")
            SecondaryButton(title: "View the scene in Safari", systemImage: "safari") {
                if let u = library.source?.viewerURL(scene: venue, version: version) { openURL(u) }
            }
            .disabled(library.source == nil)
        case let .needsPackage(venue, version, _, bytes, downloadable, reason)?:
            ChecklistRow(title: "Scene package needed", detail: reason, met: false)
            if let version, let t = library.transfers[SceneLibrary.key(venue, version)] { transferView(t, venue: venue, version: version) }
            else if let version, downloadable {
                PrimaryButton(title: "Download \(venue) v\(version)\(bytes.map { " (\(formatBytes(Int64($0))))" } ?? "")", systemImage: "arrow.down.circle") {
                    library.download(venue, version)
                }
            }
            SecondaryButton(title: "Import package .zip", systemImage: "square.and.arrow.down") { importing = true }
            Text("The destination is kept while the package installs, also if the app is closed.").font(Theme.caption).foregroundStyle(Theme.muted)
        case let .needsVersionChoice(venue, installed)?:
            ChecklistRow(title: "Which version?", detail: "The link names no version and the scene list cannot be checked now. Choose an installed version; it may not be the one the website shows.", met: false, optional: true)
            ForEach(installed, id: \.self) { n in
                SecondaryButton(title: "Use \(venue) v\(n) (installed)", systemImage: "checkmark") { library.chooseVersion(n) }
            }
        case let .versionUnavailable(venue, version, published)?:
            ChecklistRow(title: "v\(version) is not published", detail: "\(venue) has \(published.map { "v\($0)" }.joined(separator: ", ")). The link may be old.", met: false)
            if let latest = library.index?.scene(venue)?.active {
                SecondaryButton(title: "Use the active v\(latest) instead", systemImage: "arrow.uturn.right") {
                    library.setDestination(DeepLink(scene: venue, poi: link.poi, version: latest, contentHash: library.index?.scene(venue)?.version(latest)?.contentHash))
                }
            }
        case let .contentMismatch(venue, version, expected, found)?:
            ChecklistRow(title: "Different content for \(venue) v\(version)", detail: "The link expects \(expected.prefix(12)) but this iPhone/scene list has \(found.prefix(12)). The destination is not resolved against a different scene.", met: false)
        case let .unknownPOI(venue, version, poi, available)?:
            ChecklistRow(title: "\(poi) is not in \(venue) v\(version)", detail: "\(available.count) destinations exist in this version. The link may be from another version.", met: false)
        case let .unknownScene(venue)?:
            ChecklistRow(title: "\(venue) is not published", detail: "The scene list does not contain this venue. Import its package (.zip) if you have it.", met: false)
            SecondaryButton(title: "Import package .zip", systemImage: "square.and.arrow.down") { importing = true }
        case let .notVersioned(venue)?:
            ChecklistRow(title: "\(venue) is a web-only scene", detail: "It has no scene package, so it cannot be used for AR.", met: false)
        case let .malformed(msg)?:
            ChecklistRow(title: "Invalid destination", detail: msg, met: false)
        case nil:
            ProgressView()
        }
    }

    @ViewBuilder
    private func transferView(_ t: SceneLibrary.Transfer, venue: String, version: Int) -> some View {
        switch t {
        case let .downloading(p):
            ProgressView(value: p.fraction).tint(Theme.accent)
            HStack {
                Text("\(formatBytes(p.bytes)) of \(formatBytes(p.total))").font(Theme.caption).foregroundStyle(Theme.muted)
                Spacer()
                Button("Cancel") { library.cancel(venue, version) }.frame(minHeight: Theme.touch)
            }
        case .cancelled:
            SecondaryButton(title: "Resume download", systemImage: "arrow.clockwise") { library.download(venue, version) }
        case let .failed(msg):
            Label("Download failed: \(msg)", systemImage: "exclamationmark.triangle.fill").font(Theme.caption).foregroundStyle(Theme.danger)
            SecondaryButton(title: "Retry", systemImage: "arrow.clockwise") { library.download(venue, version) }
        case .importing:
            ProgressView()
        }
    }

    private func confirmationTitle(_ c: DestinationResolution.Confirmation) -> String {
        switch c {
        case .exact: return "Exact version from the link"
        case .activeVersion: return "Active version from the scene list"
        case .chosenByOperator: return "Version chosen by you"
        }
    }
    private func confirmationDetail(_ c: DestinationResolution.Confirmation, _ v: Int) -> String {
        switch c {
        case .exact: return "The installed v\(v) matches the version and checksum the website showed."
        case .activeVersion: return "The link named no version; v\(v) is the published active version."
        case .chosenByOperator: return "Not confirmed as the version the website shows."
        }
    }

    // MARK: choose a destination here

    private var chooser: some View {
        PanelSection(title: "Choose a destination") {
            let ready = library.installed.filter { $0.health == .ok }
            if ready.isEmpty {
                Text("No scene package on this iPhone yet. Install one in Scenes, or tap “Navigate in AR” on a place card in the viewer (iPhone Safari).")
                    .font(Theme.caption).foregroundStyle(Theme.muted)
            } else {
                ForEach(ready) { p in
                    DisclosureGroup(isExpanded: Binding(get: { pickVenue == p.venue && pickVersion == p.version },
                                                        set: { open in pickVenue = open ? p.venue : nil; pickVersion = open ? p.version : nil })) {
                        let pois = library.store.pois(p.venue, p.version) ?? []
                        if pois.isEmpty { Text("This version has no destinations.").font(Theme.caption).foregroundStyle(Theme.muted) }
                        ForEach(pois, id: \.id) { poi in
                            Button {
                                library.setDestination(DeepLink(scene: p.venue, poi: poi.id, version: p.version, contentHash: p.contentHash))
                            } label: {
                                HStack {
                                    Text(poi.label).font(Theme.label)
                                    Spacer()
                                    Image(systemName: "chevron.right").foregroundStyle(Theme.faint)
                                }
                                .frame(minHeight: Theme.touch).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    } label: {
                        Text("\(library.index?.scene(p.venue)?.displayTitle ?? p.venue) · v\(p.version)").font(Theme.label)
                    }
                    .tint(Theme.primary)
                }
            }
        }
    }
}

private extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}

/// Identifiable wrapper so one AR navigation session can be presented full screen.
struct ARSessionBox: Identifiable {
    let model: ARNavigationModel
    var id: ObjectIdentifier { ObjectIdentifier(model) }
}
