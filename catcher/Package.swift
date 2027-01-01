// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "Catcher",
    platforms: [.macOS(.v14)],
    targets: [
        // 화면과 무관한 로직. 테스트는 이 타깃만 대상으로 한다.
        .target(name: "CatcherCore"),
        .executableTarget(
            name: "Catcher",
            dependencies: ["CatcherCore"],
            swiftSettings: [.defaultIsolation(MainActor.self)]
        ),
        .testTarget(name: "CatcherCoreTests", dependencies: ["CatcherCore"]),
    ]
)
