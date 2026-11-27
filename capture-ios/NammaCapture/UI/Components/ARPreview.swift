import ARKit
import RealityKit
import SwiftUI

/// Camera preview for the diagnostic session. The view renders the session owned by DiagnosticSession; it never
/// creates or runs its own session. Optional mesh overlay (scene understanding debug) for the mesh spike.
struct ARPreview: UIViewRepresentable {
    let session: ARSession
    var showMesh: Bool

    func makeUIView(context: Context) -> ARView {
        let view = ARView(frame: .zero, cameraMode: .ar, automaticallyConfigureSession: false)
        view.session = session
        view.renderOptions.insert(.disableMotionBlur)
        return view
    }

    func updateUIView(_ view: ARView, context: Context) {
        if showMesh { view.debugOptions.insert(.showSceneUnderstanding) } else { view.debugOptions.remove(.showSceneUnderstanding) }
    }
}
