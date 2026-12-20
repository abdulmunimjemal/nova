// swift-tools-version: 6.2
// Nova for macOS: the floating panel, the menu bar item and the main window. No third-party packages.
import PackageDescription

let package = Package(
    name: "NovaApp",
    platforms: [.macOS("27.0")],
    targets: [
        .executableTarget(name: "NovaApp", swiftSettings: [.defaultIsolation(MainActor.self)]),
        .testTarget(name: "NovaAppTests", dependencies: ["NovaApp"],
                    swiftSettings: [.defaultIsolation(MainActor.self)]),
    ]
)
