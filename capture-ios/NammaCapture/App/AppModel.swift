import Combine
import Foundation
import NammaCaptureEngine
import NammaCore
import NammaLibrary
import SwiftUI

/// Dependency composition and app-level navigation. Owns the production capture coordinator (with the single ARKit
/// sensor) and, only when opened, the M2 diagnostic session. The two never run an AR session at the same time:
/// diagnostics open only when no capture is active, and leaving diagnostics stops any running experiment.
@MainActor
final class AppModel: ObservableObject {
    enum Mode { case capture, diagnostics }
    enum CaptureRoute { case setup, live, review, export }
    /// M5-A entry points: Capture (M3-A, unchanged), Scenes (package library, Explore in Safari), Navigate.
    enum Tab: Hashable { case capture, scenes, navigate }

    @Published var mode: Mode = .capture
    @Published var tab: Tab = .capture
    @Published var view: CaptureViewState
    @Published var venue: String { didSet { UserDefaults.standard.set(venue, forKey: "captureVenue") } }
    @Published var zone: String { didSet { UserDefaults.standard.set(zone, forKey: "captureZone") } }
    @Published var registry: MarkerRegistry
    @Published var recordVideo: Bool { didSet { UserDefaults.standard.set(recordVideo, forKey: "captureRecordVideo"); coordinator.setRecordVideo(recordVideo) } }
    @Published var showExport = false
    /// M8: an AR navigation session owns the camera; capture cannot start until it ends (one ARSession at a time).
    @Published var navigationActive = false
    @Published private(set) var incomplete: [URL] = []
    /// DEBUG-only synthetic UI state for Simulator screenshots (launch argument `-NammaUIState <name>`); never a capture.
    @Published private(set) var syntheticLabel: String?

    let sensor: ARKitCaptureSession
    let coordinator: CaptureCoordinator
    /// Scene packages and AR destinations (M5-A); works offline from installed packages.
    let library: SceneLibrary
    let capturesRoot: URL
    private(set) var diagnostics: DiagnosticSession?
    private var pendingStart = false
    private var bag = Set<AnyCancellable>()

    init() {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        capturesRoot = docs.appendingPathComponent("captures", isDirectory: true)
        try? FileManager.default.createDirectory(at: capturesRoot, withIntermediateDirectories: true)
        let video = UserDefaults.standard.object(forKey: "captureRecordVideo") as? Bool ?? true
        let reg = MarkerStore.load()
        let sensor = ARKitCaptureSession()
        var options = CaptureOptions()
        options.recordVideo = video
        options.appVersion = "NammaCapture " + ((Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "dev")
        let c = CaptureCoordinator(sensor: sensor, storageRoot: capturesRoot, registry: reg,
                                   conditions: .system(storage: capturesRoot), options: options)
        self.sensor = sensor
        coordinator = c
        venue = UserDefaults.standard.string(forKey: "captureVenue") ?? ""
        zone = UserDefaults.standard.string(forKey: "captureZone") ?? "zone-1"
        recordVideo = video
        registry = reg
        view = c.view
        var downloadDelay = 0.0
        #if DEBUG
        downloadDelay = UserDefaults.standard.double(forKey: "NammaDownloadDelay")   // -NammaDownloadDelay <s>: screenshots only
        #endif
        let store = (try? ScenePackageStore(root: ScenePackageStore.defaultRoot()))
            ?? (try! ScenePackageStore(root: FileManager.default.temporaryDirectory.appendingPathComponent("ScenePackages")))
        library = SceneLibrary(store: store, perFileDelay: downloadDelay)
        coordinator.$view.receive(on: RunLoop.main).sink { [weak self] v in self?.received(v) }.store(in: &bag)
        refreshIncomplete()
        if library.pendingDestination != nil { tab = .navigate }   // a destination kept from an earlier launch
        Task { await library.refreshIndex() }
        #if DEBUG
        applySyntheticUIStateIfRequested()
        applyLibraryDebugArguments()
        #endif
    }

    /// Capture and diagnostics take the whole screen while they run; everything else shows the tab bar.
    var fullScreenCapture: Bool { mode == .diagnostics || route == .live }

    /// `nammacapture://navigate?...` (cold or warm launch). An active capture is never interrupted: the destination
    /// is kept and the Navigate tab is badged until the capture ends.
    func open(_ url: URL) {
        library.handle(url)
        if !fullScreenCapture { tab = .navigate }
    }

    var identity: CaptureIdentity { CaptureIdentity(venue: venue.trimmingCharacters(in: .whitespaces), zone: zone.trimmingCharacters(in: .whitespaces)) }
    var readiness: CaptureCoordinator.Readiness { coordinator.readiness(identity, registry: registry) }

    var route: CaptureRoute {
        switch view.state {
        case .idle, .configuring, .awaitingPermissions, .ready: return .setup
        case .capturing, .paused: return .live
        case .finalising, .cancelled: return .review
        case .completed: return showExport ? .export : .review
        case .failed: return view.stagingURL == nil ? .setup : .review
        }
    }

    // MARK: actions

    func setMeasuredWidth(_ id: String, millimetres: Double?) {
        registry.setMeasuredWidth(id, metres: millimetres.map { $0 / 1000 })
        MarkerStore.save(registry)
        coordinator.updateRegistry(registry)
    }

    func setMarkerEnabled(_ id: String, _ on: Bool) {
        registry.setEnabled(id, on)
        MarkerStore.save(registry)
        coordinator.updateRegistry(registry)
    }

    /// One operator intent: configure (permission, checks) and start as soon as the coordinator is ready.
    func beginCapture() {
        guard syntheticLabel == nil, !navigationActive, readiness.canStart, view.state == .idle else { return }
        coordinator.updateRegistry(registry)
        coordinator.setRecordVideo(recordVideo)
        pendingStart = true
        coordinator.configure(identity)
    }

    func resetToSetup() {
        showExport = false
        pendingStart = false
        coordinator.reset()
        refreshIncomplete()
    }

    func nextZone() {
        if let n = Int(zone.replacingOccurrences(of: "zone-", with: "")) { zone = "zone-\(n + 1)" }
        resetToSetup()
    }

    func openDiagnostics() {
        guard !view.state.isActive else { return }
        if diagnostics == nil { diagnostics = DiagnosticSession() }
        mode = .diagnostics
    }

    func closeDiagnostics() {
        if let d = diagnostics, d.status.running { d.stop() }
        mode = .capture
    }

    func scenePhaseChanged(_ phase: ScenePhase) {
        if phase == .background { coordinator.appDidEnterBackground() }
        if phase == .active {
            refreshIncomplete()
            Task { await library.refreshIndex() }
        }
    }

    func refreshIncomplete() { incomplete = BundleExport.incompleteCaptures(in: capturesRoot) }

    func deleteIncomplete(_ url: URL) {
        guard url.lastPathComponent.hasSuffix(BundleStaging.suffix), url.path.hasPrefix(capturesRoot.path) else { return }
        try? FileManager.default.removeItem(at: url)
        refreshIncomplete()
    }

    private func received(_ v: CaptureViewState) {
        guard syntheticLabel == nil else { return }
        view = v
        if v.state == .ready, pendingStart { pendingStart = false; coordinator.start() }
        if v.state.isTerminal { pendingStart = false }
    }

    #if DEBUG
    /// Simulator evidence without UI automation (DEBUG builds only, never a synthetic state): `-NammaTab capture|scenes|navigate`
    /// opens a tab; `-NammaAutoDownload YES` starts the download a pending destination needs, as the button would;
    /// `-NammaImportZip <path>` imports a package zip exactly as the Files picker does; `-NammaSelfOpenURL <link>`
    /// hands a deep link to iOS, which routes it back through `.onOpenURL` (no simctl confirmation prompt to tap).
    private func applyLibraryDebugArguments() {
        let d = UserDefaults.standard
        switch d.string(forKey: "NammaTab") {
        case "scenes": tab = .scenes
        case "navigate": tab = .navigate
        case "capture": tab = .capture
        default: break
        }
        if let link = d.string(forKey: "NammaSelfOpenURL"), let url = URL(string: link) {
            // Hands the link to iOS (UIApplication.open), which delivers it back through .onOpenURL like any link.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { UIApplication.shared.open(url) }
        }
        if let zip = d.string(forKey: "NammaImportZip") {   // the same import path the Files picker calls
            Task { await library.importZip(URL(fileURLWithPath: zip)) }
        }
        if d.bool(forKey: "NammaAutoDownload") {
            library.$resolution.receive(on: RunLoop.main).sink { [weak self] r in
                guard let self, case let .needsPackage(venue, version?, _, _, true, _)? = r,
                      self.library.transfers[SceneLibrary.key(venue, version)] == nil else { return }
                self.library.download(venue, version)
            }.store(in: &bag)
        }
    }

    /// Render a fixed, clearly-labelled view state (for Simulator screenshots of screens the Simulator cannot
    /// reach). It never touches the coordinator, never writes data and is compiled out of release builds.
    private func applySyntheticUIStateIfRequested() {
        let args = ProcessInfo.processInfo.arguments
        if args.contains("-NammaOpenDiagnostics") { openDiagnostics(); return }   // the real M2 diagnostics screen
        guard let i = args.firstIndex(of: "-NammaUIState"), i + 1 < args.count else { return }
        guard let state = SyntheticUIStates.make(args[i + 1], base: view) else { return }
        syntheticLabel = "SYNTHETIC UI STATE · \(args[i + 1]) · not a capture"
        view = state.view
        venue = state.view.identity?.venue ?? venue
        zone = state.view.identity?.zone ?? zone
        showExport = state.showExport
        if state.measured { registry.setMeasuredWidth("namma-marker-A", metres: 0.1503) }
    }
    #endif
}

/// Measured marker widths persist across launches. The bundled marker shares its stored width with the M2
/// diagnostics (MarkerProbe), so the same physical print is measured once.
enum MarkerStore {
    static func key(_ id: String) -> String { id == "namma-marker-A" ? MarkerProbe.measuredWidthKey : "markerMeasuredWidth.\(id)" }

    static func load() -> MarkerRegistry {
        var r = MarkerRegistry.bundled
        for m in r.markers {
            let w = UserDefaults.standard.double(forKey: key(m.id))
            r.setMeasuredWidth(m.id, metres: w > 0 ? w : nil)
            if UserDefaults.standard.object(forKey: "markerEnabled.\(m.id)") != nil { r.setEnabled(m.id, UserDefaults.standard.bool(forKey: "markerEnabled.\(m.id)")) }
        }
        return r
    }

    static func save(_ r: MarkerRegistry) {
        for m in r.markers {
            if let w = m.measuredWidthMetres { UserDefaults.standard.set(w, forKey: key(m.id)) } else { UserDefaults.standard.removeObject(forKey: key(m.id)) }
            UserDefaults.standard.set(m.enabled, forKey: "markerEnabled.\(m.id)")
        }
    }
}
