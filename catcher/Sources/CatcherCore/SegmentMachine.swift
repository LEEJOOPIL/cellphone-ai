/// 단축키를 누르지 못한 이유.
public struct PressFailure: Equatable, Sendable {
    public let code: ErrorCode
    public let message: String

    public init(_ code: ErrorCode, _ message: String) {
        self.code = code
        self.message = message
    }
}

/// 구간 하나의 진행 상태를 관리한다. 화면은 모르고, 할 일을 Action으로 돌려준다.
///
/// 단축키는 시작과 멈춤이 같은 키라서, 누르지 못한 것을 누른 것으로 여기면 그다음 입력이 반대로
/// 동작한다. 그래서 `press`의 결과를 확인한 뒤에만 상태를 바꾼다.
public struct SegmentMachine: Sendable {
    public typealias Press = () -> PressFailure?

    public enum Phase: Equatable, Sendable {
        case idle
        /// 창이 실제로 포커스를 받았는지 확인하는 중. 단축키는 아직 누르지 않았다.
        case focusing(String)
        case dictating(String)
        /// 받아쓰기를 멈추고 정리된 글을 기다리는 중.
        case stopped(String)
        /// 늦게 들어오는 글을 버리는 중. 포커스를 바로 돌려주면 그 글이 다른 앱에 찍히고, 바로 새 구간을
        /// 시작하면 그 구간에 섞이므로 잠잠해질 때까지 기다린다.
        case cancelled(String)
        /// 연결이 끊겼는데 단축키를 누르지 못해 받아쓰기가 켜져 있는 상태. 멈출 때까지 다시 누른다.
        case unstopped(String)
    }

    public enum Action: Equatable, Sendable {
        case clearText
        /// 창을 앞으로 가져오고, 결과를 focusResult로 알려 달라는 요청.
        case focusWindow
        case restoreFocus
        /// 타이머를 처음부터 다시 재고, 끝나면 quietTimerFired를 불러 달라는 요청.
        case startQuietTimer
        case send(Event)
    }

    public private(set) var phase = Phase.idle

    public init() {}

    public mutating func begin(id: String, accessibility: Bool) -> [Action] {
        guard phase == .idle else {
            return [.send(.error(.busy, "이전 구간이 아직 끝나지 않았습니다.", id: id))]
        }
        guard accessibility else {
            return [.send(.error(.accessibilityMissing, "손쉬운 사용 권한이 필요합니다.", id: id))]
        }
        phase = .focusing(id)
        return [.clearText, .focusWindow]
    }

    public mutating func focusResult(_ focused: Bool, press: Press) -> [Action] {
        guard case .focusing(let id) = phase else { return [] }
        let failure = focused ? press() : PressFailure(.focusFailed, "입력창에 포커스를 둘 수 없습니다.")
        if let failure {
            phase = .idle
            return [.clearText, .restoreFocus, report(failure, id)]
        }
        phase = .dictating(id)
        return [.clearText, .send(.started(id))]
    }

    public mutating func end(id: String, press: Press) -> [Action] {
        switch phase {
        case .focusing(id):
            phase = .stopped(id)
            return [.send(.stopped(id))]
        case .dictating(id):
            if let failure = press() { return [report(failure, id)] }
            phase = .stopped(id)
            return [.send(.stopped(id))]
        case .stopped(id), .cancelled(id):
            return [.send(.error(.badRequest, "이미 받아쓰기를 멈춘 구간입니다.", id: id))]
        default:
            return [wrongID(id)]
        }
    }

    public mutating func close(id: String) -> [Action] {
        switch phase {
        case .stopped(id):
            phase = .idle
            return [.clearText, .restoreFocus]
        case .focusing(id), .dictating(id):
            return [.send(.error(.badRequest, "먼저 end나 cancel로 받아쓰기를 멈춰야 합니다.", id: id))]
        case .cancelled(id):
            return [.send(.error(.badRequest, "취소한 구간은 자동으로 끝납니다.", id: id))]
        default:
            return [wrongID(id)]
        }
    }

    public mutating func cancel(id: String, press: Press) -> [Action] {
        switch phase {
        case .focusing(id):
            // 단축키를 누르기 전이라 늦게 들어올 글이 없다.
            phase = .idle
            return [.clearText, .restoreFocus, .send(.stopped(id)), .send(.idle(id))]
        case .dictating(id):
            if let failure = press() { return [report(failure, id)] }
            return discard(id) + [.send(.stopped(id))]
        case .stopped(id):
            return discard(id) + [.send(.stopped(id))]
        case .cancelled(id):
            return [.send(.stopped(id))]
        default:
            return [wrongID(id)]
        }
    }

    public mutating func disconnected(press: Press) -> [Action] {
        switch phase {
        case .idle, .cancelled:
            return []
        case .focusing:
            phase = .idle
            return [.clearText, .restoreFocus]
        case .stopped(let id):
            return discard(id)
        case .dictating(let id), .unstopped(let id):
            return stopAbandoned(id, press)
        }
    }

    public mutating func quietTimerFired(press: Press) -> [Action] {
        switch phase {
        case .cancelled(let id):
            phase = .idle
            return [.clearText, .restoreFocus, .send(.idle(id))]
        case .unstopped(let id):
            return stopAbandoned(id, press)
        case .idle, .focusing, .dictating, .stopped:
            return []
        }
    }

    public mutating func textChanged(_ text: String) -> [Action] {
        switch phase {
        case .dictating(let id), .stopped(let id): return [.send(.text(id, text))]
        case .cancelled: return [.clearText, .startQuietTimer]
        case .focusing, .unstopped: return [.clearText]
        case .idle: return []
        }
    }

    public func focusLost() -> [Action] {
        switch phase {
        case .dictating(let id), .stopped(let id), .cancelled(let id), .unstopped(let id):
            return [.send(.focusLost(id))]
        case .idle, .focusing:
            return []
        }
    }

    private mutating func discard(_ id: String) -> [Action] {
        phase = .cancelled(id)
        return [.clearText, .startQuietTimer]
    }

    private mutating func stopAbandoned(_ id: String, _ press: Press) -> [Action] {
        if press() == nil { return discard(id) }
        phase = .unstopped(id)
        return [.clearText, .startQuietTimer]
    }

    private func report(_ failure: PressFailure, _ id: String) -> Action {
        .send(.error(failure.code, failure.message, id: id))
    }

    private func wrongID(_ id: String) -> Action {
        .send(.error(.wrongID, "진행 중인 구간의 id가 아닙니다.", id: id))
    }
}
