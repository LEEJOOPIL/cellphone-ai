import Foundation

public enum ErrorCode: String, Encodable, Sendable {
    case accessibilityMissing = "accessibility_missing"
    case focusFailed = "focus_failed"
    case badRequest = "bad_request"
    case busy
    case wrongID = "wrong_id"
    case shortcutFailed = "shortcut_failed"
}

/// 서버가 앱에 보내는 명령.
public enum Command: Equatable, Sendable {
    case ping
    case begin(id: String)
    case end(id: String)
    case close(id: String)
    case cancel(id: String)

    public struct Invalid: Error, Equatable {
        public let message: String
        public let id: String?
    }

    public init(line: Data) throws(Invalid) {
        struct Raw: Decodable {
            let cmd: String
            let id: String?
        }
        guard String(data: line, encoding: .utf8) != nil,
            let raw = try? JSONDecoder().decode(Raw.self, from: line)
        else {
            throw Invalid(message: "명령은 문자열 cmd가 있는 UTF-8 JSON 객체여야 합니다.", id: nil)
        }
        if raw.cmd == "ping" {
            self = .ping
            return
        }
        guard let id = raw.id, !id.isEmpty else {
            throw Invalid(message: "id가 필요합니다.", id: nil)
        }
        switch raw.cmd {
        case "begin": self = .begin(id: id)
        case "end": self = .end(id: id)
        case "close": self = .close(id: id)
        case "cancel": self = .cancel(id: id)
        default: throw Invalid(message: "알 수 없는 명령입니다.", id: id)
        }
    }
}

/// 앱이 서버에 보내는 이벤트. 값이 없는 항목은 JSON에서 빠진다.
public struct Event: Encodable, Equatable, Sendable {
    public var event: String
    public var id: String?
    public var text: String?
    public var code: ErrorCode?
    public var message: String?
    public var accessibility: Bool?
    public var version: String?

    public static func pong(accessibility: Bool, version: String) -> Event {
        Event(event: "pong", accessibility: accessibility, version: version)
    }
    public static func started(_ id: String) -> Event { Event(event: "started", id: id) }
    public static func stopped(_ id: String) -> Event { Event(event: "stopped", id: id) }
    public static func idle(_ id: String) -> Event { Event(event: "idle", id: id) }
    public static func text(_ id: String, _ text: String) -> Event { Event(event: "text", id: id, text: text) }
    public static func focusLost(_ id: String) -> Event { Event(event: "focus_lost", id: id) }
    public static func error(_ code: ErrorCode, _ message: String, id: String? = nil) -> Event {
        Event(event: "error", id: id, code: code, message: message)
    }

    /// 줄바꿈으로 끝나는 JSON 한 줄.
    public func line() -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        // 문자열과 Bool만 담으므로 인코딩은 실패하지 않는다.
        return try! encoder.encode(self) + Data("\n".utf8)
    }
}

/// 받은 바이트를 줄 단위로 나눈다.
public struct LineFramer: Sendable {
    public static let maxLineBytes = 64 * 1024

    public enum Output: Equatable, Sendable {
        case line(Data)
        /// 너무 긴 줄. 그 줄의 나머지는 다음 줄바꿈까지 버린다.
        case tooLong
    }

    private var buffer = Data()
    private var skipping = false

    public init() {}

    public mutating func append(_ data: Data) -> [Output] {
        var outputs: [Output] = []
        var rest = data[...]
        while let newline = rest.firstIndex(of: UInt8(ascii: "\n")) {
            take(rest[..<newline], into: &outputs)
            if !skipping { outputs.append(.line(buffer)) }
            buffer = Data()
            skipping = false
            rest = rest[(newline + 1)...]
        }
        take(rest, into: &outputs)
        return outputs
    }

    private mutating func take(_ part: Data, into outputs: inout [Output]) {
        guard !skipping else { return }
        if buffer.count + part.count > Self.maxLineBytes {
            skipping = true
            buffer = Data()
            outputs.append(.tooLong)
        } else {
            buffer.append(part)
        }
    }
}
