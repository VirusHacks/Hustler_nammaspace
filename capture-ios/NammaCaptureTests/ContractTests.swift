import Foundation
import Testing
@testable import NammaCore

struct ContractCase: CustomTestStringConvertible, Sendable {
    let contract: String
    let name: String
    let valid: Bool
    let error: String?
    let doc: Data
    var testDescription: String { "\(contract): \(name)" }
}

func loadCases() throws -> [ContractCase] {
    let root = try Repo.json("shared/fixtures/contracts/cases.json") as! [String: Any]
    return try (root["cases"] as! [[String: Any]]).map {
        ContractCase(contract: $0["contract"] as! String, name: $0["name"] as! String, valid: $0["valid"] as! Bool,
                     error: $0["error"] as? String, doc: try JSONSerialization.data(withJSONObject: $0["doc"]!))
    }
}

let swiftContracts = Set(Contract.allCases.map(\.rawValue))
let sharedCases: [ContractCase] = (try? loadCases().filter { swiftContracts.contains($0.contract) }) ?? []

@Suite("Shared contract cases (shared/fixtures/contracts/cases.json)")
struct SharedContractCases {
    @Test("Swift covers the contracts the app reads or writes")
    func coverage() {
        #expect(Set(sharedCases.map(\.contract)) == swiftContracts)
        #expect(sharedCases.count > 40)
    }

    @Test(arguments: sharedCases)
    func sharedCase(_ c: ContractCase) throws {
        let problems = Contracts.validate(Contract(rawValue: c.contract)!, data: c.doc)
        if c.valid {
            #expect(problems.isEmpty, "\(problems)")
        } else {
            let prefix = try #require(c.error)
            #expect(problems.contains { $0.path.hasPrefix(prefix) }, "\(problems)")
        }
    }
}

@Suite("Existing scenes stay compatible")
struct SceneCompatibility {
    @Test(arguments: (try? Repo.sceneFiles()) ?? [])
    func oldSceneDecodes(_ rel: String) throws {
        let scene = try Contracts.decode(SceneConfig.self, from: Repo.data(rel), contract: "scene")
        #expect(scene.version == 1)
        #expect(scene.grid?.cellSize == 0.05)
        #expect(scene.height == nil)  // old scenes: flat floor
        #expect(scene.resolvedNav == NavParams.defaults)
        #expect(scene.splat.matrix.count == 16)
    }

    // Round 2: the Round 1 sample scene (not our capture) was removed; the flat legacy scenes are demo + test/sample.
    // Versioned packages (with height) are covered by the package/navigation suites.
    @Test func theLegacyScenesAreFound() throws {
        #expect(Set(try Repo.sceneFiles()) == ["viewer/public/scenes/demo/scene.json", "test/sample/scene/scene.json"])
    }
}

@Suite struct Metadata {
    @Test func navDefaultsMatchTheArchitecture() {
        #expect(NavParams.defaults == .init(agentRadius: 0.25, clearance: 0.30, maxRise: 0.18, riseWindow: 0.30))
        #expect(NavParams(clearance: 0.4).resolved.clearance == 0.4)
    }

    @Test func heightDecoding() {
        let meta = HeightMeta(url: "height.png", origin: -0.4, step: 0.02)
        #expect(meta.decode(0) == -0.4)
        #expect(abs(meta.decode(28) - 0.16) < 1e-12)
        #expect(abs(meta.decode(255) - 4.7) < 1e-12)
    }

    @Test func gridSemantics() {
        #expect(GridMeta.isWalkable(255) && GridMeta.isWalkable(128))
        #expect(!GridMeta.isWalkable(127) && !GridMeta.isWalkable(0))
    }
}

@Suite("M0.1 contract fixtures")
struct M01ContractFixtures {
    @Test func pinnedGridBounds() throws {
        let root = try Repo.json("shared/fixtures/contracts/grid-lineage.json") as! [String: Any]
        let cases = root["cases"] as! [[String: Any]]
        #expect(cases.count >= 7)
        for c in cases {
            let prev = try JSONDecoder().decode(GridMeta.self, from: JSONSerialization.data(withJSONObject: c["previous"]!))
            let cur = try JSONDecoder().decode(GridMeta.self, from: JSONSerialization.data(withJSONObject: c["current"]!))
            #expect(cur.boundsProblems(previous: prev).map(\.path) == c["errors"] as! [String], "\(c["name"]!)")
        }
    }

    @Test func poiMergeDocumentsAgreeWithTheContracts() throws {
        let root = try Repo.json("shared/fixtures/contracts/poi-merge.json") as! [String: Any]
        for s in root["scenarios"] as! [[String: Any]] {
            let expected = s["expected"] as! [String: Any]
            let gen = Contracts.validate(.pois, data: try JSONSerialization.data(withJSONObject: s["generated"]!))
            if expected["valid"] as! Bool {
                #expect(gen.isEmpty, "\(s["name"]!)")
                let merged = try JSONSerialization.data(withJSONObject: expected["merged"]!)
                #expect(Contracts.validate(.pois, data: merged).isEmpty, "\(s["name"]!)")
            } else if (expected["error"] as! String).hasPrefix("generated:") {
                #expect(gen.contains { "generated:\($0.path)".hasPrefix(expected["error"] as! String) })
            }
        }
    }

    @Test func stepRuleTableHasStairEntryAndExitCases() throws {
        let rules = try Repo.json("shared/fixtures/height/step-rule.json") as! [String: Any]
        let edges = rules["edges"] as! [[String: Any]]
        #expect(edges.count >= 18)
        #expect(edges.contains { !($0["fromStairs"] as! Bool) && ($0["toStairs"] as! Bool) })
        #expect(edges.contains { ($0["fromStairs"] as! Bool) && !($0["toStairs"] as! Bool) })
    }
}
