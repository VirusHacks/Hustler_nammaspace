// Loads an installed, verified scene package (NammaLibrary ScenePackageStore) into everything AR navigation needs:
// the navigation graph (grid.png + height.png + edits.json stair areas + scene.json nav), the reachable destinations
// (merged POIs with their approach points), room polygons, and the AR metadata (ar/markers.json, ar.zones world maps).
// Missing AR data is reported, never invented: without markers or world maps only the tap fallback can localise.
import Foundation
import simd
import NammaCore
import NammaLibrary

public struct NavigationScene {
    public let graph: NavGraph
    public let config: SceneConfig
    public let destinations: [Destination]
    public let unreachable: [String]
    public let rooms: [RoomArea]
    public let markers: [MarkerRecord]
    public let zones: [ZoneAlignment]
    public let poseSetIsRegisteredARKit: Bool
    public let problems: [String]
    public let packageDir: URL

    public enum LoadError: Error, CustomStringConvertible, Equatable {
        case noGrid, unreadable(String), sizeMismatch(String)
        public var description: String {
            switch self {
            case .noGrid: return "this scene has no walkability grid: AR navigation needs one"
            case .unreadable(let f): return "\(f) could not be read"
            case .sizeMismatch(let f): return "\(f) does not match the grid size"
            }
        }
    }

    public static func load(packageDir dir: URL) throws -> NavigationScene {
        let sceneData = try Data(contentsOf: dir.appendingPathComponent("scene.json"))
        let config = try JSONDecoder().decode(SceneConfig.self, from: sceneData)
        guard let gm = config.grid else { throw LoadError.noGrid }
        guard let gridPng = try? GrayImage(contentsOf: dir.appendingPathComponent(gm.url)) else { throw LoadError.unreadable(gm.url) }
        guard gridPng.width == gm.width && gridPng.height == gm.height else { throw LoadError.sizeMismatch(gm.url) }
        let walk = gridPng.pixels.map { GridMeta.isWalkable($0) ? UInt8(1) : 0 }
        var heights = HeightField(values: nil)
        if let hm = config.height {
            guard let hp = try? GrayImage(contentsOf: dir.appendingPathComponent(hm.url)) else { throw LoadError.unreadable(hm.url) }
            guard hp.width == gm.width && hp.height == gm.height else { throw LoadError.sizeMismatch(hm.url) }
            heights = HeightField(values: hp.pixels, origin: hm.origin, step: hm.step)
        }
        var problems: [String] = []
        var stairs: [UInt8]? = nil
        if let e = config.edits, let data = try? Data(contentsOf: dir.appendingPathComponent(e.url)),
           let edits = try? JSONDecoder().decode(Edits.self, from: data) {
            stairs = rectMask(width: gm.width, height: gm.height, cellSize: gm.cellSize, originX: gm.originX,
                              originZ: gm.originZ, rects: (edits.stairs ?? []).compactMap(\.rect))
        }
        let nav = config.resolvedNav
        let graph = NavGraph(width: gm.width, height: gm.height, cellSize: gm.cellSize, originX: gm.originX, originZ: gm.originZ,
                             walkable: walk, heights: heights, stairs: stairs,
                             params: NavConfig(agentRadius: nav.agentRadius, clearance: nav.clearance, maxRise: nav.maxRise,
                                               riseWindow: nav.riseWindow))
        let pois = (try? PackageVerifier.mergedPOIs(dir, scene: config)) ?? []
        var dests: [Destination] = [], unreachable: [String] = []
        for p in pois {
            if let a = p.approach { dests.append(Destination(id: p.id, label: p.label, approach: XZ(x: a.x, z: a.z))) }
            else { unreachable.append(p.id) }
        }
        let rooms = pois.compactMap { p in p.polygon.map { RoomArea(id: p.id, label: p.label, polygon: $0) } }
        // AR metadata: markers (scene-frame poses) and world maps; nothing is fabricated
        var markers: [MarkerRecord] = []
        if let mref = config.ar?.markers {
            if let data = try? Data(contentsOf: dir.appendingPathComponent(mref)),
               let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let list = obj["markers"] as? [[String: Any]] {
                for m in list {
                    guard let id = m["id"] as? String, let size = (m["size"] as? [NSNumber])?.map(\.doubleValue),
                          let T = ((m["sceneFromMarker"] as? [NSNumber])?.map(\.doubleValue)).flatMap(matrixFromColumnMajor) else {
                        problems.append("ar/markers.json: an entry is malformed"); continue
                    }
                    markers.append(MarkerRecord(id: id, size: size, sceneFromMarker: T))
                }
            } else { problems.append("\(mref) is listed but unreadable") }
        } else {
            problems.append("This package has no marker metadata (ar.markers): marker relocalisation is unavailable")
        }
        var zones: [ZoneAlignment] = []
        for (n, z) in (config.ar?.zones ?? []).enumerated() {
            guard let T = matrixFromColumnMajor(z.worldFromArkit) else { problems.append("ar.zones[\(n)].worldFromArkit is malformed"); continue }
            guard FileManager.default.fileExists(atPath: dir.appendingPathComponent(z.worldMap).path) else {
                problems.append("\(z.worldMap) is listed but missing"); continue
            }
            let name = URL(fileURLWithPath: z.worldMap).deletingPathExtension().lastPathComponent
            zones.append(ZoneAlignment(zone: name, worldMap: z.worldMap, sceneFromArkit: T))
        }
        if zones.isEmpty { problems.append("No ARWorldMap in this package: world-map relocalisation is unavailable") }
        // which pose set built the package (M6): world maps are trusted only for the registered ARKit pose set
        var registered = false
        if let b = try? Data(contentsOf: dir.appendingPathComponent("build.json")),
           let obj = try? JSONSerialization.jsonObject(with: b) as? [String: Any],
           let prov = obj["provenance"] as? [String: Any], let ps = prov["poseSet"] as? [String: Any] {
            registered = (ps["source"] as? String) == "arkit-registered"
        }
        return NavigationScene(graph: graph, config: config, destinations: dests, unreachable: unreachable, rooms: rooms,
                               markers: markers, zones: zones, poseSetIsRegisteredARKit: registered, problems: problems,
                               packageDir: dir)
    }

    public func destination(_ id: String) -> Destination? { destinations.first { $0.id == id } }
}
