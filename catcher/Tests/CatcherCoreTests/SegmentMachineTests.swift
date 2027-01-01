import Testing

@testable import CatcherCore

private func dictating(_ id: String = "a") -> SegmentMachine {
    var machine = SegmentMachine()
    _ = machine.begin(id: id, accessibility: true)
    _ = machine.focusResult(true)
    return machine
}

private func stopped(_ id: String = "a") -> SegmentMachine {
    var machine = dictating(id)
    _ = machine.end(id: id)
    return machine
}

private func errorCode(_ actions: [SegmentMachine.Action]) -> ErrorCode? {
    guard actions.count == 1, case .send(let event) = actions[0] else { return nil }
    return event.code
}

@Test func normalFlow() {
    var machine = SegmentMachine()
    #expect(machine.begin(id: "a", accessibility: true) == [.clearText, .focusWindow])
    #expect(machine.textChanged("받아쓰기 전") == [])
    #expect(machine.focusResult(true) == [.pressShortcut, .send(.started("a"))])
    #expect(machine.textChanged("안녕") == [.send(.text("a", "안녕"))])
    #expect(machine.end(id: "a") == [.pressShortcut, .send(.stopped("a"))])
    #expect(machine.textChanged("안녕하세요.") == [.send(.text("a", "안녕하세요."))])
    #expect(machine.close(id: "a") == [.clearText, .restoreFocus])
    #expect(machine.phase == .idle)
    #expect(machine.textChanged("닫은 뒤") == [])
    #expect(machine.begin(id: "b", accessibility: true) == [.clearText, .focusWindow])
}

@Test func missingAccessibilityPressesNothing() {
    var machine = SegmentMachine()
    #expect(errorCode(machine.begin(id: "a", accessibility: false)) == .accessibilityMissing)
    #expect(machine.phase == .idle)
}

@Test func failedFocusPressesNothing() {
    var machine = SegmentMachine()
    _ = machine.begin(id: "a", accessibility: true)
    let actions = machine.focusResult(false)
    #expect(actions.first == .restoreFocus)
    #expect(errorCode(Array(actions.dropFirst())) == .focusFailed)
    #expect(machine.phase == .idle)
}

@Test func cancelWhileDictatingStopsAndDiscardsLateText() {
    var machine = dictating()
    #expect(machine.cancel(id: "a") == [.pressShortcut, .clearText, .send(.stopped("a"))])
    #expect(machine.textChanged("늦은 글") == [.clearText])
    #expect(machine.textChanged("더 늦은 글") == [.clearText])
    #expect(machine.focusLost() == [])
    #expect(machine.begin(id: "b", accessibility: true) == [.clearText, .focusWindow])
}

@Test func cancelAfterEndDoesNotPressAgain() {
    var machine = stopped()
    #expect(machine.cancel(id: "a") == [.clearText, .send(.stopped("a"))])
    #expect(machine.cancel(id: "a") == [.clearText, .send(.stopped("a"))])
    #expect(machine.textChanged("늦은 글") == [.clearText])
    #expect(machine.close(id: "a") == [.clearText, .restoreFocus])
}

@Test func stoppingBeforeFocusNeverPresses() {
    var ended = SegmentMachine()
    _ = ended.begin(id: "a", accessibility: true)
    #expect(ended.end(id: "a") == [.send(.stopped("a"))])
    #expect(ended.focusResult(true) == [])

    var cancelled = SegmentMachine()
    _ = cancelled.begin(id: "a", accessibility: true)
    #expect(cancelled.cancel(id: "a") == [.clearText, .send(.stopped("a"))])
    #expect(cancelled.focusResult(true) == [])
}

@Test func beginDuringActiveSegmentIsBusy() {
    var focusing = SegmentMachine()
    _ = focusing.begin(id: "a", accessibility: true)
    for var machine in [focusing, dictating(), stopped()] {
        let before = machine.phase
        #expect(errorCode(machine.begin(id: "b", accessibility: true)) == .busy)
        #expect(machine.phase == before)
    }
}

@Test func otherIDsAreRefusedWithoutSideEffects() {
    for var machine in [SegmentMachine(), dictating(), stopped()] {
        let before = machine.phase
        #expect(errorCode(machine.end(id: "b")) == .wrongID)
        #expect(errorCode(machine.close(id: "b")) == .wrongID)
        #expect(errorCode(machine.cancel(id: "b")) == .wrongID)
        #expect(machine.phase == before)
    }
}

@Test func commandsOutOfOrderAreRefused() {
    var machine = dictating()
    #expect(errorCode(machine.close(id: "a")) == .badRequest)
    #expect(machine.phase == .dictating("a"))
    _ = machine.end(id: "a")
    #expect(errorCode(machine.end(id: "a")) == .badRequest)
}

@Test func disconnectStopsDictationOnce() {
    var machine = dictating()
    #expect(machine.disconnected() == [.pressShortcut, .clearText])
    #expect(machine.disconnected() == [])
    #expect(machine.textChanged("늦은 글") == [.clearText])
}

@Test func disconnectOutsideDictationPressesNothing() {
    var idle = SegmentMachine()
    #expect(idle.disconnected() == [])

    var focusing = SegmentMachine()
    _ = focusing.begin(id: "a", accessibility: true)
    #expect(focusing.disconnected() == [.clearText, .restoreFocus])
    #expect(focusing.focusResult(true) == [])

    var waiting = stopped()
    #expect(waiting.disconnected() == [.clearText])
}

@Test func focusLossIsReportedOnlyDuringASegment() {
    #expect(SegmentMachine().focusLost() == [])
    #expect(dictating().focusLost() == [.send(.focusLost("a"))])
    #expect(stopped().focusLost() == [.send(.focusLost("a"))])
}
