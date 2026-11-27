import NammaCaptureEngine
import NammaLibrary
import SwiftUI

/// NammaCapture: production zone capture (M3-A) plus the M2 diagnostics as a separate mode, and (M5-A) the scene
/// package library, Explore in Safari, and Navigate, which resolves AR destinations from `nammacapture://` links.
/// AR guidance itself is M8.
@main
struct NammaCaptureApp: App {
    @StateObject private var model = AppModel()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            RootView(model: model, library: model.library)
                .preferredColorScheme(.dark)
                .onChange(of: phase) { _, p in model.scenePhaseChanged(p) }
                .onOpenURL { model.open($0) }   // cold and warm launch
        }
    }
}

struct RootView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var library: SceneLibrary

    var body: some View {
        ZStack(alignment: .top) {
            Theme.background.ignoresSafeArea()
            if model.fullScreenCapture {
                captureContent
            } else {
                TabView(selection: $model.tab) {
                    captureContent
                        .tabItem { Label("Capture", systemImage: "camera.viewfinder") }.tag(AppModel.Tab.capture)
                    LibraryScreen(model: model, library: library)
                        .background(Theme.background.ignoresSafeArea())
                        .tabItem { Label("Scenes", systemImage: "square.stack.3d.up") }.tag(AppModel.Tab.scenes)
                    NavigateScreen(model: model, library: library)
                        .background(Theme.background.ignoresSafeArea())
                        .tabItem { Label("Navigate", systemImage: "location.north.line") }.tag(AppModel.Tab.navigate)
                        .badge(library.pendingDestination != nil && model.tab != .navigate ? Text("1") : nil)
                }
                .tint(Theme.accent)
                .toolbarBackground(Theme.card, for: .tabBar)
                .toolbarBackground(.visible, for: .tabBar)
            }
            if let label = model.syntheticLabel { SyntheticBanner(text: label).padding(.top, 2) }
        }
    }

    @ViewBuilder
    private var captureContent: some View {
        ZStack(alignment: .top) {
            Theme.background.ignoresSafeArea()
            switch model.mode {
            case .diagnostics:
                if let d = model.diagnostics {
                    DiagnosticsScreen(session: d)
                        .safeAreaInset(edge: .top) {
                            HStack {
                                Button { model.closeDiagnostics() } label: { Label("Capture", systemImage: "chevron.left").frame(minHeight: Theme.touch) }
                                Spacer()
                                Text("M2 Diagnostics").font(Theme.heading)
                                Spacer()
                                Color.clear.frame(width: 80, height: 1)
                            }
                            .padding(.horizontal, Theme.gutter)
                            .background(Theme.background.opacity(0.9))
                        }
                }
            case .capture:
                switch model.route {
                case .setup: CaptureSetupScreen(model: model)
                case .live: LiveCaptureScreen(model: model)
                case .review: CaptureReviewScreen(model: model)
                case .export: CaptureExportScreen(model: model)
                }
            }
        }
    }
}
