/// 구간 하나의 진행 상태를 관리한다. 화면과 키 입력은 모르고, 할 일을 Action으로 돌려준다.
public struct SegmentMachine: Sendable {
    public enum Phase: Equatable, Sendable {
        case idle
        /// 창이 실제로 포커스를 받았는지 확인하는 중. 단축키는 아직 누르지 않았다.
        case focusing(String)
        case dictating(String)
        /// 받아쓰기를 멈추고 정리된 글을 기다리는 중.
        case stopped(String)
        /// 늦게 들어오는 글을 버리는 중. 포커스를 바로 돌려주면 그 글이 다른 앱에 찍히므로 창이 계속 붙잡는다.
        case cancelled(String)
    }

    public enum Action: Equatable, Sendable {
        case clearText
        /// 창을 앞으로 가져오고, 결과를 focusResult로 알려 달라는 요청.
        case focusWindow
        case restoreFocus
        case pressShortcut
        case send(Event)
    }

    public private(set) var phase = Phase.idle

    public init() {}

    public mutating func begin(id: String, accessibility: Bool) -> [Action] {
        switch phase {
        case .focusing, .dictating, .stopped:
            return [.send(.error(.busy, "이미 진행 중인 구간이 있습니다.", id: id))]
        case .idle, .cancelled:
            break
        }
        guard accessibility else {
            return [.send(.error(.accessibilityMissing, "손쉬운 사용 권한이 필요합니다.", id: id))]
        }
        phase = .focusing(id)
        return [.clearText, .focusWindow]
    }

    public mutating func focusResult(_ focused: Bool) -> [Action] {
        guard case .focusing(let id) = phase else { return [] }
        guard focused else {
            phase = .idle
            return [.restoreFocus, .send(.error(.focusFailed, "입력창에 포커스를 둘 수 없습니다.", id: id))]
        }
        phase = .dictating(id)
        return [.pressShortcut, .send(.started(id))]
    }

    public mutating func end(id: String) -> [Action] {
        switch phase {
        case .focusing(id):
            phase = .stopped(id)
            return [.send(.stopped(id))]
        case .dictating(id):
            phase = .stopped(id)
            return [.pressShortcut, .send(.stopped(id))]
        case .stopped(id), .cancelled(id):
            return [.send(.error(.badRequest, "이미 받아쓰기를 멈춘 구간입니다.", id: id))]
        default:
            return [wrongID(id)]
        }
    }

    public mutating func close(id: String) -> [Action] {
        switch phase {
        case .stopped(id), .cancelled(id):
            phase = .idle
            return [.clearText, .restoreFocus]
        case .focusing(id), .dictating(id):
            return [.send(.error(.badRequest, "먼저 end나 cancel로 받아쓰기를 멈춰야 합니다.", id: id))]
        default:
            return [wrongID(id)]
        }
    }

    public mutating func cancel(id: String) -> [Action] {
        switch phase {
        case .focusing(id), .dictating(id), .stopped(id), .cancelled(id):
            return discard(id) + [.send(.stopped(id))]
        default:
            return [wrongID(id)]
        }
    }

    public mutating func disconnected() -> [Action] {
        switch phase {
        case .idle, .cancelled:
            return []
        case .focusing:
            // 단축키를 누르기 전이라 늦게 들어올 글이 없다.
            phase = .idle
            return [.clearText, .restoreFocus]
        case .dictating(let id), .stopped(let id):
            return discard(id)
        }
    }

    public mutating func textChanged(_ text: String) -> [Action] {
        switch phase {
        case .dictating(let id), .stopped(let id): return [.send(.text(id, text))]
        case .cancelled: return [.clearText]
        case .idle, .focusing: return []
        }
    }

    public func focusLost() -> [Action] {
        switch phase {
        case .dictating(let id), .stopped(let id): return [.send(.focusLost(id))]
        case .idle, .focusing, .cancelled: return []
        }
    }

    private mutating func discard(_ id: String) -> [Action] {
        let wasDictating = phase == .dictating(id)
        phase = .cancelled(id)
        return (wasDictating ? [.pressShortcut] : []) + [.clearText]
    }

    private func wrongID(_ id: String) -> Action {
        .send(.error(.wrongID, "진행 중인 구간의 id가 아닙니다.", id: id))
    }
}
