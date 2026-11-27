// M8: relocalisation maths and state (markers, conflicts, world maps vs refined pose sets, tap fallback, tracking
// loss, interruptions), the guidance state machine (planning, progress, replanning, arrival, failures), AR route
// geometry on a 2.5D floor, the transform smoother and the package loader. Injected observations only: none of this
// establishes physical AR accuracy, which needs the M8-B device runs.
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers
import simd
import NammaCore
@testable import NammaNavigation

func yawT(_ deg: Double, _ t: SIMD3<Double>) -> simd_double4x4 {
    let a = deg * .pi / 180, c = cos(a), s = sin(a)
    return simd_double4x4(columns: (SIMD4(c, 0, -s, 0), SIMD4(0, 1, 0, 0), SIMD4(s, 0, c, 0), SIMD4(t, 1)))
}

/// A wall-mounted marker in the scene: +y (normal) horizontal, facing into the room.
func wallMarker(x: Double, z: Double, facingYawDeg: Double) -> simd_double4x4 {
    let a = facingYawDeg * .pi / 180
    let n = SIMD3(sin(a), 0.0, cos(a)), down = SIMD3(0.0, -1.0, 0.0), right = simd_cross(n, down)
    return simd_double4x4(columns: (SIMD4(right, 0), SIMD4(n, 0), SIMD4(down, 0), SIMD4(x, 1.2, z, 1)))
}

let truthSceneFromArkit = yawT(32, SIMD3(1.7, -1.4, -0.6))
let M1 = MarkerRecord(id: "namma-marker-A", size: [0.15, 0.15], sceneFromMarker: wallMarker(x: 0.5, z: -2.0, facingYawDeg: 0))
let M2 = MarkerRecord(id: "namma-marker-B", size: [0.15, 0.15], sceneFromMarker: wallMarker(x: 3.0, z: 2.0, facingYawDeg: 180))
let M3 = MarkerRecord(id: "namma-marker-C", size: [0.15, 0.15], sceneFromMarker: wallMarker(x: 5.0, z: -2.0, facingYawDeg: 0))

func observed(_ m: MarkerRecord, t: Double, shift: SIMD3<Double> = .zero) -> LiveMarkerObservation {
    var T = truthSceneFromArkit.inverse * m.sceneFromMarker
    T.columns.3 += SIMD4(shift, 0)
    return LiveMarkerObservation(id: m.id, arkitFromMarker: T, time: t)
}

func close(_ a: simd_double4x4, _ b: simd_double4x4, _ tol: Double = 1e-9) -> Bool {
    (0..<4).allSatisfy { i in simd_length(a[i] - b[i]) < tol }
}

@Suite("M8 relocaliser")
struct RelocalizerTests {
    @Test func oneMarkerGivesAMediumConfidenceAlignmentAndTwoGiveHigh() {
        let r = Relocalizer(markers: [M1, M2, M3], poseSetIsRegisteredARKit: true)
        #expect(!r.guidanceAllowed)
        r.observe(observed(M1, t: 1))
        guard case .localised(let a1) = r.state else { Issue.record("\(r.state)"); return }
        #expect(close(a1.sceneFromArkit, truthSceneFromArkit) && a1.confidence == .medium && r.guidanceAllowed)
        r.observe(observed(M2, t: 2))
        #expect(r.alignment?.confidence == .high && close(r.alignment!.sceneFromArkit, truthSceneFromArkit))
        r.observe(LiveMarkerObservation(id: "not-in-this-package", arkitFromMarker: simd_double4x4(1), time: 3))
        #expect(r.alignment?.method == .markers(["namma-marker-A", "namma-marker-B"]))
    }

    @Test func aMovedOrWrongMarkerIsDroppedAsAConflict() {
        let r = Relocalizer(markers: [M1, M2, M3], poseSetIsRegisteredARKit: true)
        r.observe(observed(M1, t: 1)); r.observe(observed(M2, t: 1.5))
        r.observe(observed(M3, t: 2, shift: SIMD3(0.9, 0, 0.4)))     // C seen ~1 m from where the package has it
        #expect(r.conflicts.keys.contains("namma-marker-C"))
        #expect(close(r.alignment!.sceneFromArkit, truthSceneFromArkit, 1e-6) && r.alignment!.confidence == .high)
    }

    @Test func inconsistentObservationsOfOneMarkerAreNotTrusted() {
        let r = Relocalizer(markers: [M1], poseSetIsRegisteredARKit: true)
        r.observe(observed(M1, t: 1, shift: SIMD3(0.3, 0, 0)))
        r.observe(observed(M1, t: 2, shift: SIMD3(-0.3, 0, 0)))
        guard case .unresolved(let why) = r.state else { Issue.record("\(r.state)"); return }
        #expect(why.contains("residual"))
    }

    @Test func trackingLossPausesAndAnInterruptionDiscardsTheAlignment() {
        let r = Relocalizer(markers: [M1, M2], poseSetIsRegisteredARKit: true)
        r.observe(observed(M1, t: 1))
        r.trackingChanged(.limited("excessive motion"))
        #expect(!r.guidanceAllowed)
        if case .paused = r.state {} else { Issue.record("not paused") }
        r.trackingChanged(.normal)
        #expect(r.guidanceAllowed)
        r.sessionReset(reason: "Session interrupted")
        #expect(r.alignment == nil && !r.guidanceAllowed)
    }

    @Test func worldMapsAreTrustedOnlyForTheRegisteredPoseSet() {
        let zone = ZoneAlignment(zone: "zone-1", worldMap: "ar/zone-1.arworldmap", sceneFromArkit: truthSceneFromArkit)
        let ok = Relocalizer(markers: [M1], zones: [zone], poseSetIsRegisteredARKit: true)
        ok.worldMapRelocalised(zone: "zone-1", time: 1)
        #expect(ok.guidanceAllowed && ok.alignment?.confidence == .medium)
        let refined = Relocalizer(markers: [M1], zones: [zone], poseSetIsRegisteredARKit: false)
        refined.worldMapRelocalised(zone: "zone-1", time: 1)
        #expect(!refined.guidanceAllowed && refined.alignment?.confidence == .low)   // never assumed to match refined poses
        refined.observe(observed(M1, t: 2))                                          // a marker confirms
        #expect(refined.guidanceAllowed && refined.alignment?.method == .markers(["namma-marker-A"]))
    }

    @Test func tapFallbackPutsTheCameraWhereTheOperatorSaid() {
        let r = Relocalizer(markers: [], poseSetIsRegisteredARKit: false)
        let cam = yawT(-70, SIMD3(0.4, 0.2, 1.1))           // ARKit camera pose
        r.userAssisted(scenePosition: XZ(x: 2.0, z: 3.0), sceneFloorY: 0.45, sceneYaw: 0.3, arkitCamera: cam, eyeHeight: 1.5, time: 1)
        let a = r.alignment!
        let p = transformPoint(a.sceneFromArkit, SIMD3(cam.columns.3.x, cam.columns.3.y, cam.columns.3.z))
        #expect(abs(p.x - 2.0) < 1e-9 && abs(p.y - 1.95) < 1e-9 && abs(p.z - 3.0) < 1e-9)
        let f = a.sceneFromArkit * SIMD4(-cam.columns.2.x, -cam.columns.2.y, -cam.columns.2.z, 0)
        #expect(abs(atan2(-f.x, -f.z) - 0.3) < 1e-9)
        #expect(a.confidence == .low && a.method == .userAssisted && r.guidanceAllowed)
    }
}

func openGraph(_ w: Int = 140, _ h: Int = 80, heights: HeightField = HeightField(values: nil), stairs: [UInt8]? = nil,
               blocked: (Int, Int) -> Bool = { _, _ in false }) -> NavGraph {
    var walk = [UInt8](repeating: 1, count: w * h)
    for r in 0..<h { for c in 0..<w where blocked(c, r) { walk[r * w + c] = 0 } }
    return NavGraph(width: w, height: h, cellSize: 0.05, originX: 0, originZ: 0, walkable: walk, heights: heights, stairs: stairs)
}

/// ARKit camera pose that puts the camera at a scene position (eye 1.5 m above the floor).
func cameraAt(_ x: Double, _ z: Double, floor: Double = 0) -> simd_double4x4 {
    truthSceneFromArkit.inverse * yawT(0, SIMD3(x, floor + 1.5, z))
}

@Suite("M8 guidance")
struct GuidanceTests {
    func localised() -> Relocalizer {
        let r = Relocalizer(markers: [M1, M2], poseSetIsRegisteredARKit: true)
        r.observe(observed(M1, t: 0)); r.observe(observed(M2, t: 0))
        return r
    }

    @Test func walksARouteToArrivalWithDecreasingDistance() {
        let g = openGraph(blocked: { c, r in (60...75).contains(c) && (20...59).contains(r) })   // a pillar
        let s = GuidanceSession(graph: g, destination: Destination(id: "desk", label: "Desk", approach: XZ(x: 6.0, z: 2.0)))
        let r = localised()
        guard case .guiding(let first) = s.update(cameraArkit: cameraAt(0.6, 2.0), relocalizer: r, time: 0) else { Issue.record("\(s.state)"); return }
        #expect(first.remainingM > 5.4 && !first.approximate && s.route != nil)
        var last = first.remainingM, t = 0.0, arrived = false
        for p in s.route!.points.dropFirst() {          // walk the route's own waypoints
            t += 1
            switch s.update(cameraArkit: cameraAt(p.x, p.z), relocalizer: r, time: t) {
            case .guiding(let st): #expect(st.remainingM <= last + 1e-6); last = st.remainingM
            case .arrived: arrived = true
            default: Issue.record("\(s.state)")
            }
        }
        #expect(arrived)
    }

    @Test func goingMoreThan1_5mOffRouteReplansAtTheOneSecondCadence() {
        let g = openGraph()
        let s = GuidanceSession(graph: g, destination: Destination(id: "d", label: "D", approach: XZ(x: 6.0, z: 2.0)))
        let r = localised()
        s.update(cameraArkit: cameraAt(0.6, 2.0), relocalizer: r, time: 0)
        let v0 = s.routeVersion
        s.update(cameraArkit: cameraAt(2.0, 0.3), relocalizer: r, time: 0.5)  // 1.7 m off, but < 1 s since the plan
        #expect(s.routeVersion == v0)
        s.update(cameraArkit: cameraAt(2.0, 0.3), relocalizer: r, time: 1.2)
        #expect(s.routeVersion == v0 + 1 && s.route!.start.z < 0.5)
    }

    @Test func noLocalisationOrPausedTrackingMeansNoGuidance() {
        let g = openGraph()
        let s = GuidanceSession(graph: g, destination: Destination(id: "d", label: "D", approach: XZ(x: 6, z: 2)))
        let none = Relocalizer(markers: [M1], poseSetIsRegisteredARKit: true)
        if case .needsLocalisation = s.update(cameraArkit: cameraAt(1, 2), relocalizer: none, time: 0) {} else { Issue.record("\(s.state)") }
        let r = localised()
        r.trackingChanged(.limited("insufficient features"))
        if case .paused = s.update(cameraArkit: cameraAt(1, 2), relocalizer: r, time: 1) {} else { Issue.record("\(s.state)") }
    }

    @Test func unreachableDestinationsFailWithAReason() {
        let g = openGraph(blocked: { c, _ in c == 80 })
        let s = GuidanceSession(graph: g, destination: Destination(id: "d", label: "Lab", approach: XZ(x: 6, z: 2)))
        guard case .failed(let why) = s.update(cameraArkit: cameraAt(1, 2), relocalizer: localised(), time: 0) else { Issue.record("\(s.state)"); return }
        #expect(why.contains("cannot be reached"))
    }
}

@Suite("M8 AR route geometry")
struct ARGeometryTests {
    @Test func ribbonAndChevronsFollowTheFloorAndAreTransformedIntoARKit() {
        // a 0.02 m rise every 3 cells: a ramp; the ribbon must sit 2.5 cm above each sample's floor
        let w = 140, h = 80
        var vals = [UInt8](repeating: 0, count: w * h)
        for r in 0..<h { for c in 0..<w { vals[r * w + c] = UInt8(c / 3) } }
        let g = openGraph(w, h, heights: HeightField(values: vals, origin: 0, step: 0.02))
        guard case .route(let route) = g.planRoute(from: XZ(x: 0.6, z: 2.0), to: XZ(x: 6.0, z: 2.0), destinationId: nil, destinationLabel: "x") else {
            Issue.record("no route"); return
        }
        let arkitFromScene = truthSceneFromArkit.inverse
        let geo = routeGeometry(route, graph: g, arkitFromScene: arkitFromScene)
        #expect(geo.ribbon.positions.count % 2 == 0 && geo.ribbon.indices.count == (geo.ribbon.positions.count / 2 - 1) * 6)
        // each cross-section (vertex pair) sits 2.5 cm above the floor at its centreline sample
        for i in stride(from: 0, to: geo.ribbon.positions.count, by: 2) {
            let a = transformPoint(truthSceneFromArkit, SIMD3<Double>(geo.ribbon.positions[i]))
            let b = transformPoint(truthSceneFromArkit, SIMD3<Double>(geo.ribbon.positions[i + 1]))
            let m = (a + b) / 2
            // a sample exactly on a cell boundary may round to either cell after the Float conversion
            let floors = [-1e-4, 0, 1e-4].map { g.floorAt(x: m.x + $0, z: m.z) + 0.025 }
            #expect(floors.contains { abs(m.y - $0) < 2e-3 } && abs(a.y - b.y) < 1e-4, "ribbon at \(m)")
        }
        #expect(geo.chevrons.count >= 5)
        let end = transformPoint(truthSceneFromArkit, SIMD3<Double>(geo.destination))
        #expect(abs(end.x - 6.025) < 0.03 && abs(end.y - g.floorAt(x: end.x, z: end.z)) < 1e-4)
        // a +x route: chevrons point along +x in the scene; in ARKit their yaw is offset by the frame rotation
        let seg = zip(route.points, route.points.dropFirst()).first { hypot($1.x - $0.x, $1.z - $0.z) > 0.6 }!
        let fwdScene = simd_normalize(SIMD3(seg.1.x - seg.0.x, 0, seg.1.z - seg.0.z))
        let fwdArkit = arkitFromScene * SIMD4(fwdScene, 0)
        let expectYaw = atan2(-fwdArkit.x, -fwdArkit.z)
        #expect(abs(Double(geo.chevrons[0].yaw) - expectYaw).truncatingRemainder(dividingBy: 2 * .pi) < 1e-4)
    }

    @Test func smallAlignmentCorrectionsAreEasedAndLargeOnesSnap() {
        var sm = TransformSmoother()
        let a = yawT(10, SIMD3(0, 0, 0))
        _ = sm.update(target: a, dt: 0.016)
        let near = yawT(10, SIMD3(0.05, 0, 0))
        let m = sm.update(target: near, dt: 0.016)
        #expect(m.columns.3.x > 0 && m.columns.3.x < 0.05)
        let far = yawT(40, SIMD3(1.0, 0, 0))
        #expect(close(sm.update(target: far, dt: 0.016), far))
    }
}

/// Writes an 8-bit grayscale PNG (test packages only).
func writeGrayPNG(_ url: URL, width: Int, height: Int, pixels: [UInt8]) throws {
    let provider = CGDataProvider(data: Data(pixels) as CFData)!
    let img = CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 8, bytesPerRow: width,
                      space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGBitmapInfo(rawValue: 0), provider: provider,
                      decode: nil, shouldInterpolate: false, intent: .defaultIntent)!
    let dest = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(dest, img, nil)
    #expect(CGImageDestinationFinalize(dest))
}

@Suite("M8 package loader")
struct SceneNavigationLoaderTests {
    @Test func loadsGridHeightStairsPoisAndMarkersAndReportsMissingAR() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("m8-pkg-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir.appendingPathComponent("ar"), withIntermediateDirectories: true)
        let w = 60, h = 40
        try writeGrayPNG(dir.appendingPathComponent("grid.png"), width: w, height: h, pixels: [UInt8](repeating: 255, count: w * h))
        try writeGrayPNG(dir.appendingPathComponent("height.png"), width: w, height: h, pixels: (0..<(w * h)).map { UInt8(($0 % w) >= 30 ? 8 : 0) })
        let scene: [String: Any] = ["version": 1, "splat": ["url": "splat.spz", "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]],
                                    "spawn": ["x": 0.5, "z": 1.0, "yaw": 0],
                                    "grid": ["url": "grid.png", "cellSize": 0.05, "originX": 0, "originZ": 0, "width": w, "height": h],
                                    "height": ["url": "height.png", "origin": 0.0, "step": 0.02],
                                    "edits": ["url": "edits.json"], "pois": ["url": "pois.json"], "ar": ["markers": "ar/markers.json"]]
        try JSONSerialization.data(withJSONObject: scene).write(to: dir.appendingPathComponent("scene.json"))
        try JSONSerialization.data(withJSONObject: ["version": 1, "stairs": [["rect": [1.3, 0.0, 1.7, 2.0]]]]).write(to: dir.appendingPathComponent("edits.json"))
        try JSONSerialization.data(withJSONObject: ["version": 1, "pois": [
            ["id": "stage", "label": "Stage", "position": [2.5, 0.5, 1.0], "approach": ["x": 2.525, "z": 1.025]],
            ["id": "attic", "label": "Attic", "position": [9.0, 3.0, 9.0]]]]).write(to: dir.appendingPathComponent("pois.json"))
        let cm = (0..<4).flatMap { c in (0..<4).map { r in M1.sceneFromMarker[c][r] } }
        try JSONSerialization.data(withJSONObject: ["version": 1, "markers": [["id": M1.id, "size": [0.15, 0.15], "sceneFromMarker": cm]]]).write(to: dir.appendingPathComponent("ar/markers.json"))
        let s = try NavigationScene.load(packageDir: dir)
        #expect(s.graph.width == w && !s.graph.heights.flat && s.graph.stairs.reduce(0) { $0 + Int($1) } > 0)
        #expect(s.destinations.map(\.id) == ["stage"] && s.unreachable == ["attic"])
        #expect(s.markers.count == 1 && close(s.markers[0].sceneFromMarker, M1.sceneFromMarker))
        #expect(s.zones.isEmpty && s.problems.contains { $0.contains("No ARWorldMap") } && !s.poseSetIsRegisteredARKit)
        // the 0.16 m rise at x = 1.5 m lies inside the stair area: the stage is reachable
        guard case .route = s.graph.planRoute(from: XZ(x: 0.5, z: 1.0), to: XZ(x: 2.525, z: 1.025), destinationId: "stage", destinationLabel: "Stage") else {
            Issue.record("stage unreachable"); return
        }
    }

    @Test func aPackageWithoutAGridCannotBeNavigated() {
        #expect(throws: NavigationScene.LoadError.noGrid) {
            try NavigationScene.load(packageDir: Repo.fixtures.appendingPathComponent("packages/tiny-room/v1"))
        }
    }
}

@Suite("M9-A navigation run log (M8-B evidence)")
struct NavigationRunLogTests {
    @Test func timeToGuidanceArrivalAndEventsFollowTheARKitClock() throws {
        let dest = Destination(id: "desk", label: "Desk", approach: XZ(x: 6.0, z: 2.0))
        let log = NavigationRunLog(venue: "hall", version: 3, contentHash: "abc", destination: dest)
        let r = Relocalizer(markers: [M1, M2], poseSetIsRegisteredARKit: true)
        log.localisation(r.state, guidanceAllowed: r.guidanceAllowed, time: 0)      // before any frame: t = 0, no origin
        #expect(log.firstFrame == nil)
        log.frame(time: 100.0)
        log.frame(time: 100.5)
        r.observe(observed(M1, t: 103.25))
        log.localisation(r.state, guidanceAllowed: r.guidanceAllowed, time: 103.25)
        #expect(log.timeToGuidanceS == 3.25)
        r.observe(observed(M2, t: 104))
        log.localisation(r.state, guidanceAllowed: r.guidanceAllowed, time: 104)     // confidence medium -> high
        log.localisation(r.state, guidanceAllowed: r.guidanceAllowed, time: 104.1)   // unchanged: no new event
        r.trackingChanged(.notAvailable)
        log.localisation(r.state, guidanceAllowed: r.guidanceAllowed, time: 105)
        r.trackingChanged(.normal)
        log.localisation(r.state, guidanceAllowed: r.guidanceAllowed, time: 106)
        log.guidance(.needsLocalisation("x"), routeVersion: 0, cameraScene: nil, time: 106)
        log.guidance(.needsLocalisation("x"), routeVersion: 1, cameraScene: SIMD3(1, 1.5, 2), time: 107)
        log.guidance(.arrived("You have arrived at Desk"), routeVersion: 1, cameraScene: SIMD3(5.9, 1.5, 2.1), time: 112.5)
        log.guidance(.arrived("You have arrived at Desk"), routeVersion: 1, cameraScene: SIMD3(5.9, 1.5, 2.1), time: 113)
        #expect(log.timeToGuidanceS == 3.25 && log.arrivedAtS == 12.5)
        #expect(log.events.map(\.kind) == ["localised", "localised", "paused", "resumed", "replanned", "arrived"])
        #expect(log.events[0].method == "markers" && log.events[0].confidence == 2 && log.events[1].confidence == 3)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("runlog-\(UUID().uuidString)")
        let url = try log.write(to: dir, reason: "arrived")
        let rec = try #require(try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        let acc = try #require(rec["acceptance"] as? [String: Any])
        #expect(rec["format"] as? String == "namma-navigation-run" && rec["sceneVersion"] as? Int == 3 && rec["replans"] as? Int == 1)
        #expect(acc["timeToGuidanceS"] as? Double == 3.25 && acc["relocalisationUnder10s"] as? Bool == true)
        #expect((acc["destinationErrorM"] as? String)?.hasPrefix("MEASURE WITH A TAPE") == true)   // never claimed by the app
        try? FileManager.default.removeItem(at: dir)
    }

    @Test func aTapOnlyRunIsRecordedAsApproximateAndASlowOneFailsTheTarget() {
        let log = NavigationRunLog(venue: "hall", version: nil, contentHash: nil, destination: Destination(id: "d", label: "D", approach: XZ(x: 1, z: 1)))
        let r = Relocalizer(markers: [], poseSetIsRegisteredARKit: false)
        log.frame(time: 10)
        r.userAssisted(scenePosition: XZ(x: 0, z: 0), sceneFloorY: 0, sceneYaw: 0, arkitCamera: simd_double4x4(1), eyeHeight: 1.5, time: 22)
        log.localisation(r.state, guidanceAllowed: r.guidanceAllowed, time: 22)
        #expect(log.events.first?.method == "userAssisted" && log.events.first?.confidence == 1)
        let acc = log.record()["acceptance"] as? [String: Any]
        #expect((acc?["relocalisationUnder10s"] as? Bool) == (r.guidanceAllowed ? false : nil))
    }
}
