// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "ChiefShip",
    targets: [
        .target(name: "Shipping"),
        .executableTarget(name: "chief-driver", dependencies: ["Shipping"]),
    ]
)
