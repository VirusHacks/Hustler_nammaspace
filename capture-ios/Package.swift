// swift-tools-version:5.10
// NammaCapture shared code as a Swift package:
//   NammaCore         shared contracts, camera model (NammaCapture/Core)
//   NammaDiagnostics  M2 diagnostic metrics and records, platform-independent (NammaCapture/Diagnostics/Shared)
//   NammaCaptureEngine production capture engine (M3-A): lifecycle, FrameSink, video, markers, mesh, Drop POI, QA,
//                      bundle writer (NammaCapture/Capture). Platform-neutral except Capture/CaptureSession.swift,
//                      the ARKit sensor, which compiles only for iOS.
//   NammaLibrary       scene package library and deep links (M5-A): static scene index, versioned package downloads,
//                      safe ZIP import, verification, atomic installation, destination resolution
//                      (NammaCapture/Library). Foundation, CryptoKit and Compression only; platform-neutral.
//   NammaNavigation    AR navigation core (M8): height field, clearance, A*, smoothing, routes (exact ports of the
//                      viewer's engine), relocalisation maths and the guidance state machine, AR route geometry
//                      (NammaCapture/Navigate). Foundation + simd only; the ARKit/RealityKit views live in the app.
// The iOS app (NammaCapture.xcodeproj) depends on all three; the M2 diagnostic device code stays in the app target.
import PackageDescription

let package = Package(
    name: "NammaCapture",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "NammaCore", targets: ["NammaCore"]),
        .library(name: "NammaDiagnostics", targets: ["NammaDiagnostics"]),
        .library(name: "NammaCaptureEngine", targets: ["NammaCaptureEngine"]),
        .library(name: "NammaLibrary", targets: ["NammaLibrary"]),
        .library(name: "NammaNavigation", targets: ["NammaNavigation"]),
    ],
    targets: [
        .target(name: "NammaCore", path: "NammaCapture/Core"),
        .target(name: "NammaDiagnostics", dependencies: ["NammaCore"], path: "NammaCapture/Diagnostics/Shared"),
        .target(name: "NammaCaptureEngine", dependencies: ["NammaCore", "NammaDiagnostics"], path: "NammaCapture/Capture"),
        .target(name: "NammaLibrary", dependencies: ["NammaCore"], path: "NammaCapture/Library"),
        .target(name: "NammaNavigation", dependencies: ["NammaCore", "NammaLibrary"], path: "NammaCapture/Navigate"),
        .testTarget(name: "NammaCaptureTests", dependencies: ["NammaCore", "NammaDiagnostics", "NammaCaptureEngine", "NammaLibrary", "NammaNavigation"], path: "NammaCaptureTests"),
    ]
)
