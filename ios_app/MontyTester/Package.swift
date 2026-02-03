// swift-tools-version:5.9
// MontyTester iOS App

import PackageDescription

let package = Package(
    name: "MontyTester",
    platforms: [
        .iOS(.v16)
    ],
    products: [
        .library(
            name: "MontyTester",
            targets: ["MontyTester"]
        ),
    ],
    dependencies: [
        // WebSocket client
        .package(url: "https://github.com/daltoniam/Starscream.git", from: "4.0.0"),
        // Protocol Buffers (optional, for schema)
        .package(url: "https://github.com/apple/swift-protobuf.git", from: "1.25.0"),
    ],
    targets: [
        .target(
            name: "MontyTester",
            dependencies: [
                "Starscream",
                .product(name: "SwiftProtobuf", package: "swift-protobuf"),
            ],
            path: "Sources"
        ),
        .testTarget(
            name: "MontyTesterTests",
            dependencies: ["MontyTester"],
            path: "Tests"
        ),
    ]
)
