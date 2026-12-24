// swift-tools-version: 6.0
import PackageDescription

/// The views Atom's apps share: the About Me page, the feedback form and the
/// support page.
/// SwiftUI only, so the package builds wherever SwiftUI does. Localised in
/// English (the source language) and French, from this package's own strings.
let package = Package(
    name: "AtomShared",
    defaultLocalization: "en",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "AtomShared", targets: ["AtomShared"])
    ],
    targets: [
        .target(
            name: "AtomShared",
            resources: [.process("Resources")]
        ),
        .testTarget(name: "AtomSharedTests", dependencies: ["AtomShared"])
    ]
)
