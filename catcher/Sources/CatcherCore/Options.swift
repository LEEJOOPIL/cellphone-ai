/// 앱을 시작할 수 없는 이유.
public struct StartupError: Error, Equatable, CustomStringConvertible {
    public let description: String

    public init(_ description: String) {
        self.description = description
    }
}

public struct Options: Equatable, Sendable {
    public static let defaultShortcut = "ctrl+opt+cmd+d"

    public var socketPath: String
    public var shortcut: Shortcut
    public var dryRun = false

    /// arguments에는 실행 파일 이름을 넣지 않는다.
    public init(arguments: [String], defaultSocketPath: String) throws(StartupError) {
        socketPath = defaultSocketPath
        var shortcutText = Self.defaultShortcut
        var rest = arguments[...]
        while let option = rest.popFirst() {
            switch option {
            case "--dry-run":
                dryRun = true
            case "--socket", "--shortcut":
                guard let value = rest.popFirst(), !value.isEmpty else {
                    throw StartupError("\(option) 뒤에 값이 필요합니다.")
                }
                if option == "--socket" { socketPath = value } else { shortcutText = value }
            default:
                throw StartupError("알 수 없는 옵션입니다: \(option)")
            }
        }
        shortcut = try Shortcut(parsing: shortcutText)
    }
}
