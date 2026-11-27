import Combine
import Foundation
import NammaCore

/// The app's scene library state (M5-A): the scene list (fresh, or the cached copy when offline), installed
/// packages, downloads and imports, and the pending AR destination from a deep link. The destination is kept
/// (also across app launches) until the operator dismisses it, and is re-resolved whenever the library changes,
/// so installing the missing package leads straight back to it.
@MainActor
public final class SceneLibrary: ObservableObject {
    public enum IndexStatus: Equatable {
        case notConfigured
        case loading
        case online(Date)
        case offline(reason: String, cachedAt: Date?)
    }

    public enum Transfer: Equatable {
        case downloading(DownloadProgress)
        case importing
        /// Stopped by the operator; finished files are kept for resuming.
        case cancelled
        case failed(String)
    }

    @Published public private(set) var installed: [InstalledPackage] = []
    /// What to list: the fresh scene list, or the cached one while offline.
    @Published public private(set) var index: SceneIndex?
    @Published public private(set) var indexStatus: IndexStatus = .notConfigured
    @Published public private(set) var transfers: [String: Transfer] = [:]
    @Published public private(set) var pendingDestination: DeepLink?
    @Published public private(set) var resolution: DestinationResolution?
    @Published public private(set) var linkError: String?
    @Published public private(set) var notice: String?
    @Published public var viewerURL: String { didSet { defaults.set(viewerURL, forKey: Self.viewerKey); source = SceneSource(viewerURL: viewerURL) } }

    public let store: ScenePackageStore
    public private(set) var source: SceneSource?
    let downloader: SceneDownloader
    let defaults: UserDefaults
    private var freshIndex: SceneIndex?
    private var chosenVersion: Int?
    private var tasks: [String: Task<Void, Never>] = [:]

    public static let viewerKey = "NammaViewerURL"
    static let destinationKey = "NammaPendingDestination"

    public init(store: ScenePackageStore, defaults: UserDefaults = .standard, configuration: URLSessionConfiguration = .default,
                retry: SceneDownloader.RetryPolicy = .init(), perFileDelay: Double = 0,
                sleep: @escaping @Sendable (Double) async throws -> Void = { try await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.store = store
        self.defaults = defaults
        downloader = SceneDownloader(store: store, configuration: configuration, retry: retry, perFileDelay: perFileDelay, sleep: sleep)
        viewerURL = defaults.string(forKey: Self.viewerKey) ?? ""
        source = SceneSource(viewerURL: viewerURL)
        if let d = defaults.data(forKey: Self.destinationKey), let link = try? JSONDecoder().decode(DeepLink.self, from: d) { pendingDestination = link }
        let notes = store.recover()
        if !notes.isEmpty { notice = "Recovered: \(notes.joined(separator: "; "))" }
        if let cached = store.cachedIndex() {
            index = cached.index
            indexStatus = .offline(reason: "Not refreshed yet", cachedAt: cached.fetchedAt)
        }
        reloadInstalled()
    }

    public static func key(_ venue: String, _ version: Int) -> String { "\(venue)/v\(version)" }

    // MARK: scene list

    public var hasFreshIndex: Bool { freshIndex != nil }

    public func refreshIndex() async {
        guard let source else {
            freshIndex = nil
            indexStatus = .notConfigured
            resolve()
            return
        }
        indexStatus = .loading
        do {
            let idx = try await downloader.fetchIndex(source)
            freshIndex = idx
            index = idx
            indexStatus = .online(Date())
        } catch {
            freshIndex = nil
            let cached = store.cachedIndex()
            if let cached, cached.source == source.indexURL.absoluteString { index = cached.index } else if cached == nil { index = nil }
            indexStatus = .offline(reason: (error as? PackageError)?.description ?? error.localizedDescription, cachedAt: cached?.fetchedAt)
        }
        resolve()
    }

    // MARK: packages

    public func reloadInstalled() {
        installed = store.installed()
        resolve()
    }

    public func installedVersion(_ venue: String, _ version: Int) -> InstalledPackage? {
        installed.first { $0.venue == venue && $0.version == version }
    }

    public func download(_ venue: String, _ version: Int) {
        let key = Self.key(venue, version)
        guard tasks[key] == nil, let source, let listed = index?.scene(venue)?.version(version) else { return }
        transfers[key] = .downloading(DownloadProgress(bytes: 0, total: Int64(listed.totalBytes ?? 0), file: "build.json", attempt: 1))
        let hash = listed.contentHash
        tasks[key] = Task { [weak self] in
            guard let self else { return }
            do {
                let v = try await self.downloader.download(source, venue: venue, version: version, contentHash: hash) { p in
                    Task { @MainActor [weak self] in
                        if case .downloading = self?.transfers[key] { self?.transfers[key] = .downloading(p) }
                    }
                }
                self.transfers[key] = nil
                self.notice = "Installed \(v.venue) v\(v.version) (\(v.poiCount) destinations)."
            } catch let e as PackageError where e == .cancelled {
                self.transfers[key] = .cancelled
            } catch {
                self.transfers[key] = .failed((error as? PackageError)?.description ?? error.localizedDescription)
            }
            self.tasks[key] = nil
            self.reloadInstalled()
        }
    }

    public func cancel(_ venue: String, _ version: Int) {
        tasks[Self.key(venue, version)]?.cancel()
    }

    /// Forget a cancelled or failed download, including its partial files.
    public func discard(_ venue: String, _ version: Int) {
        let key = Self.key(venue, version)
        guard tasks[key] == nil else { return }
        if let hash = index?.scene(venue)?.version(version)?.contentHash { store.discardPartial(venue, version, hash) }
        transfers[key] = nil
    }

    public func importZip(_ url: URL) async {
        let key = "import"
        transfers[key] = .importing
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let store = self.store
        let result = await Task.detached { () -> Result<(VerifiedPackage, Bool), Error> in
            Result { try store.importZip(url) }
        }.value
        switch result {
        case let .success((v, already)):
            transfers[key] = nil
            notice = already ? "\(v.venue) v\(v.version) is already installed (identical)." : "Imported \(v.venue) v\(v.version) (\(v.poiCount) destinations)."
        case let .failure(e):
            transfers[key] = .failed((e as? PackageError)?.description ?? e.localizedDescription)
        }
        reloadInstalled()
    }

    public func clearImportError() { transfers["import"] = nil }

    public func delete(_ venue: String, _ version: Int) {
        do {
            try store.delete(venue, version)
            notice = "Deleted \(venue) v\(version)."
        } catch {
            notice = "Could not delete \(venue) v\(version): \(error)"
        }
        reloadInstalled()
    }

    /// Full checksum verification of one installed package.
    public func verify(_ venue: String, _ version: Int) async -> String {
        let store = self.store
        let r = await Task.detached { Result { try store.verify(venue, version) } }.value
        switch r {
        case let .success(v): return "Verified: \(v.contentHash.prefix(12)), \(v.poiCount) destinations, every checksum matches."
        case let .failure(e): return "Damaged: \((e as? PackageError)?.description ?? "\(e)")"
        }
    }

    public func dismissNotice() { notice = nil }

    // MARK: deep links and destinations

    /// A `nammacapture://` URL (cold or warm launch). Invalid links are reported and replace nothing.
    public func handle(_ url: URL) {
        do {
            let link = try DeepLink.parse(url)
            linkError = nil
            setDestination(link)
        } catch let e as DeepLink.ParseError {
            linkError = e.message
        } catch {
            linkError = "The link could not be read."
        }
    }

    public func setDestination(_ link: DeepLink) {
        pendingDestination = link
        chosenVersion = nil
        if let d = try? JSONEncoder().encode(link) { defaults.set(d, forKey: Self.destinationKey) }
        resolve()
    }

    public func chooseVersion(_ n: Int) {
        chosenVersion = n
        resolve()
    }

    public func dismissLinkError() { linkError = nil }

    public func clearDestination() {
        pendingDestination = nil
        resolution = nil
        chosenVersion = nil
        linkError = nil
        defaults.removeObject(forKey: Self.destinationKey)
    }

    public func resolve() {
        guard let link = pendingDestination else { resolution = nil; return }
        var installedMap: [String: [Int: String]] = [:]
        for p in installed where p.health == .ok { installedMap[p.venue, default: [:]][p.version] = p.contentHash }
        let store = self.store
        let ctx = ResolutionContext(installed: installedMap, freshIndex: freshIndex, cachedIndex: index, canDownload: source != nil,
                                    pois: { store.pois($0, $1) })
        resolution = DestinationResolver.resolve(link, in: ctx, chosenVersion: chosenVersion)
    }
}
