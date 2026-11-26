import Foundation

/// The production capture lifecycle (M3-A.3). Every change goes through `CaptureLifecycle.next`, a pure transition
/// function: an event that is not valid in the current state is rejected and the state stays as it is, so repeated
/// taps, late callbacks and out-of-order events can never start a second session or skip finalisation.
public enum CaptureState: Equatable {
    case idle
    case configuring
    case awaitingPermissions
    case ready
    case capturing
    case paused(PauseReason)
    case finalising
    case completed
    case failed(CaptureFailure)
    case cancelled

    public enum PauseReason: Equatable {
        case operatorRequest
        case interruption      // ARSession interrupted (e.g. another app took the camera)
        case background        // the app left the foreground
        case thermal           // thermal state serious or critical: rest required (Architecture §8)
    }

    public var name: String {
        switch self {
        case .idle: return "idle"
        case .configuring: return "configuring"
        case .awaitingPermissions: return "awaitingPermissions"
        case .ready: return "ready"
        case .capturing: return "capturing"
        case .paused: return "paused"
        case .finalising: return "finalising"
        case .completed: return "completed"
        case .failed: return "failed"
        case .cancelled: return "cancelled"
        }
    }

    /// States in which the ARSession is (or may be) running and data is being staged.
    public var isActive: Bool {
        switch self { case .capturing, .paused, .finalising: return true; default: return false }
    }
    public var isPaused: Bool { if case .paused = self { return true } else { return false } }
    public var isTerminal: Bool {
        switch self { case .completed, .failed, .cancelled: return true; default: return false }
    }
}

public enum CaptureEvent: Equatable {
    case configure
    case configurationFailed(CaptureFailure)
    case needPermission
    case permissionGranted
    case permissionDenied
    case start
    case pause(CaptureState.PauseReason)
    case resume
    case finish
    case finalised
    case finalisationFailed(CaptureFailure)
    case sessionFailed(CaptureFailure)
    case cancel
    case reset
}

public enum CaptureLifecycle {
    /// The next state, or nil when `event` is not allowed in `state` (the caller keeps the current state).
    public static func next(_ state: CaptureState, _ event: CaptureEvent) -> CaptureState? {
        switch (state, event) {
        case (.idle, .configure): return .configuring
        case (.configuring, .configurationFailed(let f)): return .failed(f)
        case (.configuring, .needPermission): return .awaitingPermissions
        case (.configuring, .permissionGranted), (.awaitingPermissions, .permissionGranted): return .ready
        case (.configuring, .permissionDenied), (.awaitingPermissions, .permissionDenied): return .failed(.permissionDenied)
        case (.ready, .start): return .capturing
        case (.capturing, .pause(let r)): return .paused(r)
        case (.paused, .pause(let r)): return .paused(r)                    // a later, stronger reason replaces the first
        case (.paused, .resume): return .capturing
        case (.capturing, .finish), (.paused, .finish): return .finalising
        case (.finalising, .finalised): return .completed
        case (.finalising, .finalisationFailed(let f)): return .failed(f)
        case (.ready, .sessionFailed(let f)), (.capturing, .sessionFailed(let f)), (.paused, .sessionFailed(let f)): return .failed(f)
        case (.configuring, .cancel), (.awaitingPermissions, .cancel), (.ready, .cancel), (.capturing, .cancel), (.paused, .cancel):
            return .cancelled
        case (.completed, .reset), (.failed, .reset), (.cancelled, .reset), (.ready, .reset): return .idle
        default: return nil
        }
    }
}
