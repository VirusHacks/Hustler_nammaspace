import Foundation

/// One contract violation. `path` is the dotted field path (`height.step`, `pois[1].id`) that the Python and
/// JavaScript validators report too (shared/fixtures/contracts/cases.json).
public struct ContractProblem: Error, Equatable, CustomStringConvertible {
    public let path: String
    public let message: String
    public init(_ path: String, _ message: String) {
        self.path = path
        self.message = message
    }
    public var description: String { "\(path.isEmpty ? "<root>" : path): \(message)" }
}

public struct ContractError: Error, CustomStringConvertible {
    public let contract: String
    public let problems: [ContractProblem]
    public var description: String { "invalid \(contract): " + problems.map(\.description).joined(separator: "; ") }
}

/// A decoded contract type that can check what Codable can't (ranges, lengths, patterns, uniqueness).
public protocol ContractModel: Decodable {
    func problems() -> [ContractProblem]
}

public enum Contract: String, CaseIterable {
    case scene
    case pois
    case edits
    case bundleManifest = "bundle-manifest"
    case frame
    case markerObservation = "marker-observation"
    case capturePOI = "capture-poi"

    var type: ContractModel.Type {
        switch self {
        case .scene: return SceneConfig.self
        case .pois: return POIList.self
        case .edits: return Edits.self
        case .bundleManifest: return BundleManifest.self
        case .frame: return FrameRecord.self
        case .markerObservation: return MarkerObservation.self
        case .capturePOI: return CapturePOI.self
        }
    }
}

public enum Contracts {
    /// Problems with `data` as an instance of `contract` (empty = valid).
    public static func validate(_ contract: Contract, data: Data) -> [ContractProblem] {
        do {
            let model = try JSONDecoder().decode(contract.type, from: data)
            return model.problems()
        } catch let error as DecodingError {
            return [problem(from: error)]
        } catch {
            return [ContractProblem("", "\(error)")]
        }
    }

    /// Decode and validate, or throw `ContractError`.
    public static func decode<T: ContractModel>(_ type: T.Type, from data: Data, contract: String) throws -> T {
        let model: T
        do {
            model = try JSONDecoder().decode(T.self, from: data)
        } catch let error as DecodingError {
            throw ContractError(contract: contract, problems: [problem(from: error)])
        }
        let problems = model.problems()
        if !problems.isEmpty { throw ContractError(contract: contract, problems: problems) }
        return model
    }

    static func problem(from error: DecodingError) -> ContractProblem {
        switch error {
        case let .keyNotFound(key, ctx):
            return ContractProblem(dotted(ctx.codingPath + [key]), "required")
        case let .typeMismatch(_, ctx), let .valueNotFound(_, ctx), let .dataCorrupted(ctx):
            return ContractProblem(dotted(ctx.codingPath), ctx.debugDescription)
        @unknown default:
            return ContractProblem("", "\(error)")
        }
    }

    static func dotted(_ path: [CodingKey]) -> String {
        var out = ""
        for key in path {
            if let i = key.intValue { out += "[\(i)]" } else { out += out.isEmpty ? key.stringValue : ".\(key.stringValue)" }
        }
        return out
    }
}

// MARK: - helpers shared by the models

enum Check {
    static let slug = try! NSRegularExpression(pattern: "^[a-z0-9]+(-[a-z0-9]+)*$")
    static let sha256 = try! NSRegularExpression(pattern: "^[0-9a-f]{64}$")
    static let zone = try! NSRegularExpression(pattern: "^zone-[0-9]+$")
    static let keyframeId = try! NSRegularExpression(pattern: "^kf_[0-9]{4,}$")

    static func matches(_ re: NSRegularExpression, _ s: String) -> Bool {
        re.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) != nil
    }

    static func isSlug(_ s: String) -> Bool { s.count <= 64 && matches(slug, s) }

    static func count(_ a: [Double]?, _ n: Int, _ path: String, into out: inout [ContractProblem]) {
        if let a, a.count != n { out.append(ContractProblem(path, "expected \(n) numbers")) }
    }

    static func positive(_ v: Double?, _ path: String, into out: inout [ContractProblem]) {
        if let v, !(v > 0) { out.append(ContractProblem(path, "must be > 0")) }
    }
}

/// `{ "url": "..." }` references in scene.json.
public struct URLRef: Codable, Equatable {
    public let url: String
}
