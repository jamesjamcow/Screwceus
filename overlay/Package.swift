// swift-tools-version: 6.0
import PackageDescription

// Screwceus overlay: a menu-bar app that floats over Fusion 360 and talks to the
// local daemon (docs/contracts.md section 3).
//
// - OverlayCore: pure logic (models, JSON, daemon client, hotkey state machine,
//   key routing, debouncer). No AppKit.
// - ScrewceusOverlay: the AppKit/SwiftUI app.
// - OverlayCoreChecks: `swift run OverlayCoreChecks`. Stands in for `swift test`,
//   because the Command Line Tools ship neither XCTest nor the Swift Testing
//   macro plugin.
let package = Package(
    name: "ScrewceusOverlay",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "ScrewceusOverlay", targets: ["ScrewceusOverlay"]),
    ],
    targets: [
        .target(name: "OverlayCore"),
        .executableTarget(name: "ScrewceusOverlay", dependencies: ["OverlayCore"]),
        .executableTarget(name: "OverlayCoreChecks", dependencies: ["OverlayCore"]),
    ]
)
