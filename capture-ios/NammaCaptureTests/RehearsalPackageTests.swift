// M9-A integration harness, native half: the package the harness built (scripts/dev/rehearsal.sh) is imported from
// its ZIP into a fresh app package store, verified, loaded for AR navigation, and a route is planned from the spawn to
// every reachable destination with the shared A*. Runs only when the harness sets NAMMA_REHEARSAL_ZIP (skipped
// otherwise); writes its findings to NAMMA_REHEARSAL_OUT. Device AR behaviour is not exercised here.
import Foundation
import Testing
import NammaCore
import NammaLibrary
import NammaNavigation
import simd

private let env = ProcessInfo.processInfo.environment

@Suite("M9-A rehearsal: native import and navigation of the harness package", .enabled(if: env["NAMMA_REHEARSAL_ZIP"] != nil))
struct RehearsalPackageTests {
    @Test func importVerifyLoadAndRouteEveryDestination() throws {
        let zip = URL(fileURLWithPath: env["NAMMA_REHEARSAL_ZIP"]!)
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("rehearsal-store-\(UUID().uuidString)")
        let store = try ScenePackageStore(root: root)
        let t0 = Date()
        let (pkg, already) = try store.importZip(zip)
        #expect(!already)
        let importS = Date().timeIntervalSince(t0)
        let verified = try store.verify(pkg.venue, pkg.version)
        #expect(verified.contentHash == pkg.contentHash)
        let scene = try NavigationScene.load(packageDir: store.folder(pkg.venue, pkg.version))
        let spawn = XZ(x: scene.config.spawn.x, z: scene.config.spawn.z)
        var routes: [[String: Any]] = []
        for d in scene.destinations {
            let plan = scene.graph.planRoute(from: spawn, to: d.approach, destinationId: d.id, destinationLabel: d.label, rooms: scene.rooms)
            switch plan {
            case .route(let r):
                routes.append(["id": d.id, "status": "ok", "distanceM": r.distance, "cells": r.cells.count,
                               "instructions": r.instructions.map(\.text)])
            case .none(let why):
                routes.append(["id": d.id, "status": why.rawValue])
            }
        }
        // Marker-first relocalisation on the package's own marker poses (M9A-1): simulated live observations under a
        // known ARKit-world offset must give back that offset; then a guided walk reaches the first destination.
        var reloc: [String: Any] = ["markersInPackage": scene.markers.count]
        if scene.markers.count >= 2, let dest = scene.destinations.first {
            let truth = yawT(-47, SIMD3(-2.3, 0.4, 3.1))
            let r = Relocalizer(markers: scene.markers, zones: scene.zones, poseSetIsRegisteredARKit: scene.poseSetIsRegisteredARKit)
            for (i, m) in scene.markers.prefix(2).enumerated() {
                r.observe(LiveMarkerObservation(id: m.id, arkitFromMarker: truth.inverse * m.sceneFromMarker, time: Double(i)))
            }
            let a = try #require(r.alignment)
            let err = (0..<4).map { simd_length(a.sceneFromArkit[$0] - truth[$0]) }.max()!
            #expect(err < 1e-6 && a.confidence == .high && r.guidanceAllowed)
            let s = GuidanceSession(graph: scene.graph, destination: dest, rooms: scene.rooms)
            let cam = { (x: Double, z: Double) in truth.inverse * yawT(0, SIMD3(x, scene.graph.floorAt(x: x, z: z) + 1.5, z)) }
            _ = s.update(cameraArkit: cam(spawn.x, spawn.z), relocalizer: r, time: 2)
            let route = try #require(s.route)
            var t = 2.0, arrived = false
            for p in route.points.dropFirst() {
                t += 1
                if case .arrived = s.update(cameraArkit: cam(p.x, p.z), relocalizer: r, time: t) { arrived = true; break }
            }
            #expect(arrived)
            reloc = ["markersInPackage": scene.markers.count, "alignmentErrorMax": err, "confidence": a.confidence.rawValue,
                     "guidedWalkArrived": arrived, "walkDestination": dest.id]
        }
        #expect(!scene.destinations.isEmpty)
        #expect(routes.allSatisfy { ($0["status"] as? String) == "ok" }, "\(routes)")
        if let out = env["NAMMA_REHEARSAL_OUT"] {
            let rec: [String: Any] = ["venue": pkg.venue, "version": pkg.version, "contentHash": pkg.contentHash,
                                      "labels": verified.labels, "importSeconds": importS, "hasAR": verified.hasAR,
                                      "destinations": scene.destinations.count, "unreachable": scene.unreachable,
                                      "arProblems": scene.problems, "routes": routes, "relocalisation": reloc]
            try JSONSerialization.data(withJSONObject: rec, options: [.prettyPrinted, .sortedKeys]).write(to: URL(fileURLWithPath: out))
        }
        try? FileManager.default.removeItem(at: root)
    }
}
