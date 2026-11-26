import Foundation

/// Paths into the repository, so the tests read the same shared/fixtures files as pytest and Vitest.
enum Repo {
    static let root = URL(fileURLWithPath: #filePath)  // capture-ios/NammaCaptureTests/Support.swift
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    static let fixtures = root.appendingPathComponent("shared/fixtures")

    static func data(_ rel: String) throws -> Data { try Data(contentsOf: root.appendingPathComponent(rel)) }

    static func json(_ rel: String) throws -> Any { try JSONSerialization.jsonObject(with: data(rel)) }

    /// Every committed scene.json (viewer scenes + the test/sample precomputed scene).
    static func sceneFiles() throws -> [String] {
        let dir = root.appendingPathComponent("viewer/public/scenes")
        let names = try FileManager.default.contentsOfDirectory(atPath: dir.path).sorted()
        let scenes = names.filter { FileManager.default.fileExists(atPath: dir.appendingPathComponent("\($0)/scene.json").path) }
            .map { "viewer/public/scenes/\($0)/scene.json" }
        return scenes + ["test/sample/scene/scene.json"]
    }
}
