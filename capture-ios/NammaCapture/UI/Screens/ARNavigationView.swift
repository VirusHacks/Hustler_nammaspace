import ARKit
import AVFoundation
import Combine
import NammaCore
import NammaNavigation
import RealityKit
import SwiftUI
import simd

/// M8 AR navigation: one ARKit session (never while a capture runs), marker-first relocalisation with world-map and
/// tap fallbacks (NammaNavigation.Relocalizer), the shared A* in the scene frame (GuidanceSession) and a floor-following
/// RealityKit route. Nothing is shown as guidance unless the relocaliser trusts the alignment.
@MainActor
final class ARNavigationModel: NSObject, ObservableObject, ARSessionDelegate {
    enum Phase: Equatable { case checking, unsupported(String), denied, missing(String), running }

    @Published var phase: Phase = .checking
    @Published var guidance: GuidanceState = .needsLocalisation("Starting the camera…")
    @Published var localisation = "Look at a printed marker, or tap where you are"
    @Published var trackingNote: String?
    @Published var notes: [String] = []
    @Published var approximate = false

    let scene: NavigationScene
    let destination: Destination
    let relocalizer: Relocalizer
    let session: GuidanceSession
    let runLog: NavigationRunLog?
    @Published var savedRunLog: String?
    let eyeHeight: Double
    weak var arView: ARView?
    private var smoother = TransformSmoother()
    private let root = AnchorEntity(world: .zero)
    private var routeEntity: Entity?
    private var drawnVersion = -1
    private var lastUpdate = 0.0
    private var lastFrameTime = 0.0
    private var lastCamera = simd_double4x4(1)
    private var worldMapZone: String?

    init(scene: NavigationScene, destination: Destination, runLog: NavigationRunLog? = nil) {
        self.scene = scene
        self.destination = destination
        self.runLog = runLog
        relocalizer = Relocalizer(markers: scene.markers, zones: scene.zones, poseSetIsRegisteredARKit: scene.poseSetIsRegisteredARKit)
        session = GuidanceSession(graph: scene.graph, destination: destination, rooms: scene.rooms)
        eyeHeight = scene.config.resolvedEyeHeight
        notes = scene.problems
        super.init()
    }

    func checkAvailability() {
        guard ARWorldTrackingConfiguration.isSupported else {
            phase = .unsupported("This device does not support ARKit world tracking, so AR navigation cannot run. Use the web view instead.")
            return
        }
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .denied, .restricted: phase = .denied; return
        default: break
        }
        if scene.markers.isEmpty && scene.zones.isEmpty {
            notes.insert("No markers or world maps in this package: only “Tap where you are” can localise (approximate).", at: 0)
        }
        phase = .running
    }

    func attach(_ view: ARView) {
        arView = view
        view.session.delegate = self
        view.scene.addAnchor(root)
        run(reset: false)
    }

    func run(reset: Bool) {
        guard let view = arView else { return }
        let config = ARWorldTrackingConfiguration()
        config.planeDetection = [.horizontal]
        config.worldAlignment = .gravity
        var images = Set<ARReferenceImage>()
        for m in scene.markers {
            guard let ui = UIImage(named: m.id), let cg = ui.cgImage, let w = m.size.first, w > 0 else {
                notes.append("Marker \(m.id) has no bundled reference image in this app: it cannot be detected"); continue
            }
            let ref = ARReferenceImage(cg, orientation: .up, physicalWidth: CGFloat(w))
            ref.name = m.id
            images.insert(ref)
        }
        config.detectionImages = images
        config.maximumNumberOfTrackedImages = min(4, images.count)
        if let zone = scene.zones.first,
           let data = try? Data(contentsOf: scene.packageDir.appendingPathComponent(zone.worldMap)),
           let map = try? NSKeyedUnarchiver.unarchivedObject(ofClass: ARWorldMap.self, from: data) {
            config.initialWorldMap = map
            worldMapZone = zone.zone
        }
        if reset { relocalizer.sessionReset(reason: "Relocalising"); smoother = TransformSmoother() }
        view.session.run(config, options: reset ? [.resetTracking, .removeExistingAnchors] : [])
    }

    func tapLocalise(at p: XZ, yaw: Double) {
        relocalizer.userAssisted(scenePosition: p, sceneFloorY: scene.graph.floorAt(x: p.x, z: p.z), sceneYaw: yaw,
                                 arkitCamera: lastCamera, eyeHeight: eyeHeight, time: lastFrameTime)
        refreshLocalisation()
    }

    func stop() {
        arView?.session.pause()
        saveRunLog(reason: "closed")
    }

    /// M8-B evidence: Documents/navigation/<stamp>-<destination>.json (Files / Finder visible). Written at arrival and
    /// rewritten (same file) when the screen closes.
    private func saveRunLog(reason: String) {
        guard let log = runLog, log.firstFrame != nil else { return }
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        savedRunLog = (try? log.write(to: docs.appendingPathComponent("navigation"), reason: reason))?.lastPathComponent
    }

    // MARK: ARSessionDelegate (called on the main queue: the delegate queue is not set)

    nonisolated func session(_ session: ARSession, didUpdate frame: ARFrame) {
        let cam = double4x4(frame.camera.transform)
        let t = frame.timestamp
        let tracking: TrackingQuality
        switch frame.camera.trackingState {
        case .normal: tracking = .normal
        case .notAvailable: tracking = .notAvailable
        case .limited(let r):
            switch r {
            case .relocalizing: tracking = .limited("relocalising against the world map")
            case .excessiveMotion: tracking = .limited("moving too fast")
            case .insufficientFeatures: tracking = .limited("not enough detail in view")
            case .initializing: tracking = .limited("starting")
            @unknown default: tracking = .limited("unknown")
            }
        }
        let mapping = frame.worldMappingStatus
        MainActor.assumeIsolated { self.frame(camera: cam, time: t, tracking: tracking, mapped: mapping) }
    }

    nonisolated func session(_ session: ARSession, didAdd anchors: [ARAnchor]) { images(anchors) }
    nonisolated func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) { images(anchors) }

    nonisolated private func images(_ anchors: [ARAnchor]) {
        let obs: [(String, simd_double4x4)] = anchors.compactMap { a in
            guard let img = a as? ARImageAnchor, img.isTracked, let name = img.referenceImage.name else { return nil }
            return (name, double4x4(img.transform))
        }
        guard !obs.isEmpty else { return }
        MainActor.assumeIsolated {
            for (id, T) in obs { self.relocalizer.observe(LiveMarkerObservation(id: id, arkitFromMarker: T, time: self.lastFrameTime)) }
            self.refreshLocalisation()
        }
    }

    nonisolated func sessionWasInterrupted(_ session: ARSession) {
        MainActor.assumeIsolated { self.relocalizer.sessionReset(reason: "The camera was interrupted"); self.refreshLocalisation() }
    }

    nonisolated func session(_ session: ARSession, didFailWithError error: Error) {
        MainActor.assumeIsolated { self.relocalizer.sessionReset(reason: "AR session failed (\(error.localizedDescription))"); self.refreshLocalisation() }
    }

    private var wasRelocalising = false

    private func frame(camera: simd_double4x4, time: Double, tracking: TrackingQuality, mapped: ARFrame.WorldMappingStatus) {
        let dt = lastFrameTime > 0 ? time - lastFrameTime : 0
        lastCamera = camera
        lastFrameTime = time
        runLog?.frame(time: time)
        relocalizer.trackingChanged(tracking)
        if case .limited(let why) = tracking { trackingNote = why; if why.hasPrefix("relocalising") { wasRelocalising = true } }
        else { trackingNote = tracking == .notAvailable ? "Tracking lost" : nil }
        if wasRelocalising && tracking == .normal, let z = worldMapZone {
            wasRelocalising = false
            relocalizer.worldMapRelocalised(zone: z, time: time)   // ARKit matched the zone's ARWorldMap
        }
        if let a = relocalizer.alignment {
            let m = smoother.update(target: a.sceneFromArkit.inverse, dt: dt)
            root.transform = Transform(matrix: simd_float4x4(SIMD4<Float>(m.columns.0), SIMD4<Float>(m.columns.1),
                                                               SIMD4<Float>(m.columns.2), SIMD4<Float>(m.columns.3)))
        }
        if time - lastUpdate >= 0.1 {
            lastUpdate = time
            guidance = session.update(cameraArkit: camera, relocalizer: relocalizer, time: time)
            refreshLocalisation()
            let camScene = relocalizer.alignment.map { transformPoint($0.sceneFromArkit, SIMD3(camera.columns.3.x, camera.columns.3.y, camera.columns.3.z)) }
            let wasArrived = runLog?.arrivedAtS != nil
            runLog?.guidance(guidance, routeVersion: session.routeVersion, cameraScene: camScene, time: time)
            if !wasArrived && runLog?.arrivedAtS != nil { saveRunLog(reason: "arrived") }
            redrawIfNeeded()
        }
    }

    private func refreshLocalisation() {
        runLog?.localisation(relocalizer.state, guidanceAllowed: relocalizer.guidanceAllowed, time: lastFrameTime)
        switch relocalizer.state {
        case .unresolved(let why): localisation = why; approximate = false
        case .paused(_, let why): localisation = why
        case .localised(let a):
            switch a.method {
            case .markers(let ids): localisation = "Localised on \(ids.count) marker\(ids.count == 1 ? "" : "s")" + (a.residualM.map { String(format: " (±%.0f cm)", $0 * 100) } ?? "")
            case .worldMap(let zone, _): localisation = relocalizer.guidanceAllowed ? "Localised with the \(zone) world map" : "World map matched; look at a marker to confirm"
            case .userAssisted: localisation = "Approximate position from your tap"
            }
            approximate = a.method == .userAssisted
            notes = Array(Set(scene.problems + a.notes + relocalizer.conflicts.values)).sorted()
        }
    }

    private func redrawIfNeeded() {
        guard let route = session.route, session.routeVersion != drawnVersion, relocalizer.guidanceAllowed else {
            if !relocalizer.guidanceAllowed { routeEntity?.isEnabled = false }
            return
        }
        drawnVersion = session.routeVersion
        routeEntity?.removeFromParent()
        let geo = routeGeometry(route, graph: scene.graph, arkitFromScene: simd_double4x4(1))  // scene frame: root carries the alignment
        let e = Entity()
        if !geo.ribbon.indices.isEmpty {
            var d = MeshDescriptor(name: "route")
            d.positions = MeshBuffers.Positions(geo.ribbon.positions)
            d.primitives = .triangles(geo.ribbon.indices + geo.ribbon.indices.chunked(3).flatMap { [$0[0], $0[2], $0[1]] })
            if let mesh = try? MeshResource.generate(from: [d]) {
                var mat = UnlitMaterial(color: UIColor(red: 0.31, green: 0.61, blue: 0.98, alpha: 1))
                mat.blending = .transparent(opacity: .init(floatLiteral: 0.6))
                e.addChild(ModelEntity(mesh: mesh, materials: [mat]))
            }
        }
        let chevronMesh = MeshResource.generateBox(width: 0.10, height: 0.004, depth: 0.04, cornerRadius: 0.01)
        let white = UnlitMaterial(color: .white)
        for c in geo.chevrons {
            let m = ModelEntity(mesh: chevronMesh, materials: [white])
            m.position = c.position
            m.orientation = simd_quatf(angle: c.yaw, axis: [0, 1, 0])
            e.addChild(m)
        }
        let pin = ModelEntity(mesh: .generateBox(width: 0.06, height: 1.4, depth: 0.06),
                              materials: [UnlitMaterial(color: UIColor(red: 0.31, green: 0.61, blue: 0.98, alpha: 1))])
        pin.position = geo.destination + SIMD3<Float>(0, 0.7, 0)
        let ring = ModelEntity(mesh: .generateBox(width: 0.5, height: 0.004, depth: 0.5, cornerRadius: 0.25),
                               materials: [UnlitMaterial(color: UIColor(red: 0.31, green: 0.61, blue: 0.98, alpha: 1))])
        ring.position = geo.destination + SIMD3<Float>(0, 0.03, 0)
        e.addChild(pin)
        e.addChild(ring)
        root.addChild(e)
        routeEntity = e
    }
}

private extension Array {
    func chunked(_ n: Int) -> [[Element]] { stride(from: 0, to: count, by: n).map { Array(self[$0..<Swift.min($0 + n, count)]) } }
}

struct ARViewContainer: UIViewRepresentable {
    let model: ARNavigationModel
    func makeUIView(context: Context) -> ARView {
        let v = ARView(frame: .zero, cameraMode: .ar, automaticallyConfigureSession: false)
        model.attach(v)
        return v
    }
    func updateUIView(_ uiView: ARView, context: Context) {}
}

struct ARNavigationView: View {
    @StateObject var model: ARNavigationModel
    @Environment(\.openURL) private var openURL
    let onClose: () -> Void
    @State private var tapping = false

    var body: some View {
        ZStack {
            switch model.phase {
            case .running:
                ARViewContainer(model: model).ignoresSafeArea()
                overlay
            case .checking:
                ProgressView().onAppear { model.checkAvailability() }
            case .unsupported(let why):
                message("AR navigation is not available", why, system: "arkit")
            case .denied:
                message("Camera access is off", "AR navigation needs the camera. Turn it on in Settings › Namma Capture › Camera.", system: "camera") {
                    if let u = URL(string: UIApplication.openSettingsURLString) { openURL(u) }
                }
            case .missing(let why):
                message("Scene data missing", why, system: "exclamationmark.triangle")
            }
        }
        .sheet(isPresented: $tapping) {
            TapLocaliseSheet(scene: model.scene) { p, yaw in model.tapLocalise(at: p, yaw: yaw); tapping = false }
        }
        .onDisappear { model.stop() }
    }

    private var overlay: some View {
        VStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 6) {
                Text(model.destination.label).font(Theme.label.weight(.semibold))
                Label(model.localisation, systemImage: model.relocalizer.guidanceAllowed ? "location.fill" : "location.slash")
                    .font(Theme.caption)
                if let t = model.trackingNote { Label(t, systemImage: "exclamationmark.triangle").font(Theme.caption).foregroundStyle(Theme.warning) }
                ForEach(model.notes.prefix(2), id: \.self) { Text($0).font(Theme.caption).foregroundStyle(Theme.muted) }
            }
            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: Theme.radius))
            Spacer()
            guidanceCard
            HStack(spacing: 10) {
                SecondaryButton(title: "Relocalise", systemImage: "arrow.triangle.2.circlepath") { model.run(reset: true) }
                SecondaryButton(title: "Tap where you are", systemImage: "hand.tap") { tapping = true }
                SecondaryButton(title: "End", systemImage: "xmark") { onClose() }
            }
        }
        .padding(Theme.gutter)
    }

    @ViewBuilder private var guidanceCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            switch model.guidance {
            case .guiding(let s):
                Text(s.instruction).font(Theme.title)
                Text("\(formatDistance(s.toNextM)) to the next step · \(formatDistance(s.remainingM)) left · \(formatEta(s.etaS))").font(Theme.caption)
                if s.approximate { Text("Approximate: look at a marker for an accurate position").font(Theme.caption).foregroundStyle(Theme.warning) }
            case .arrived(let msg):
                Label(msg, systemImage: "flag.checkered").font(Theme.title)
                if let f = model.savedRunLog {
                    Text("Run log: Files › Namma Capture › navigation › \(f)").font(Theme.caption).foregroundStyle(.secondary)
                }
            case .needsLocalisation(let why), .paused(let why):
                Label(why, systemImage: "location.magnifyingglass").font(Theme.label)
            case .failed(let why):
                Label(why, systemImage: "xmark.octagon").font(Theme.label).foregroundStyle(Theme.danger)
            }
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: Theme.radius))
        .accessibilityElement(children: .combine)
    }

    private func message(_ title: String, _ body: String, system: String, action: (() -> Void)? = nil) -> some View {
        VStack(spacing: 14) {
            Image(systemName: system).font(.largeTitle).foregroundStyle(Theme.warning)
            Text(title).font(Theme.title)
            Text(body).font(Theme.label).multilineTextAlignment(.center).foregroundStyle(Theme.muted)
            if let action { PrimaryButton(title: "Open Settings", systemImage: "gear", action: action) }
            SecondaryButton(title: "Close", systemImage: "xmark") { onClose() }
        }
        .padding(Theme.gutter)
    }
}

/// "Tap where you are": the walkability map; tap your position, turn the arrow to the way you face, confirm.
struct TapLocaliseSheet: View {
    let scene: NavigationScene
    let done: (XZ, Double) -> Void
    @State private var point: XZ?
    @State private var yawDeg = 0.0

    var body: some View {
        NavigationStack {
            VStack(spacing: 12) {
                Text("Tap where you stand on the map, then turn the arrow to the way the phone faces.").font(Theme.caption)
                GeometryReader { geo in
                    let g = scene.graph
                    let s = min(geo.size.width / Double(g.width), geo.size.height / Double(g.height))
                    ZStack(alignment: .topLeading) {
                        Canvas { ctx, _ in
                            for r in 0..<g.height { for c in 0..<g.width where g.walkable[r * g.width + c] == 1 {
                                ctx.fill(Path(CGRect(x: Double(c) * s, y: Double(r) * s, width: s, height: s)), with: .color(.white.opacity(0.85)))
                            } }
                            if let p = point {
                                let px = (p.x - g.originX) / g.cellSize * s, pz = (p.z - g.originZ) / g.cellSize * s
                                let a = yawDeg * .pi / 180
                                var path = Path()
                                path.move(to: CGPoint(x: px, y: pz))
                                path.addLine(to: CGPoint(x: px - sin(a) * 24, y: pz - cos(a) * 24))
                                ctx.stroke(path, with: .color(.blue), lineWidth: 3)
                                ctx.fill(Path(ellipseIn: CGRect(x: px - 6, y: pz - 6, width: 12, height: 12)), with: .color(.blue))
                            }
                        }
                        .frame(width: Double(g.width) * s, height: Double(g.height) * s)
                        .background(Color.black.opacity(0.8))
                        .contentShape(Rectangle())
                        .onTapGesture { loc in
                            let p = XZ(x: g.originX + loc.x / s * g.cellSize, z: g.originZ + loc.y / s * g.cellSize)
                            if g.cellAt(x: p.x, z: p.z) >= 0 && g.walkable[g.cellAt(x: p.x, z: p.z)] == 1 { point = p }
                        }
                    }
                }
                Slider(value: $yawDeg, in: -180...180, step: 5) { Text("Facing") }
                PrimaryButton(title: "Use this position (approximate)", systemImage: "checkmark", enabled: point != nil) {
                    if let p = point { done(p, yawDeg * .pi / 180) }
                }
            }
            .padding(Theme.gutter)
            .navigationTitle("Tap where you are")
        }
    }
}

/// simd_float4x4 (ARKit) -> simd_double4x4 (NammaNavigation maths).
func double4x4(_ m: simd_float4x4) -> simd_double4x4 {
    simd_double4x4(columns: (SIMD4<Double>(m.columns.0), SIMD4<Double>(m.columns.1), SIMD4<Double>(m.columns.2), SIMD4<Double>(m.columns.3)))
}
