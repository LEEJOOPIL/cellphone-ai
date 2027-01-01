import Testing

@testable import CatcherCore

/// 단축키를 누른 횟수를 세고, 정해 둔 횟수만큼 실패한다.
private final class Keys {
    var presses = 0
    var failures = 0

    func press() -> PressFailure? {
        if failures > 0 {
            failures -= 1
            return PressFailure(.shortcutFailed, "실패")
        }
        presses += 1
        return nil
    }
}

private func focusing(_ id: String = "a") -> SegmentMachine {
    var machine = SegmentMachine()
    _ = machine.begin(id: id, accessibility: true)
    return machine
}

private func dictating(_ id: String = "a") -> SegmentMachine {
    var machine = focusing(id)
    _ = machine.focusResult(true) { nil }
    return machine
}

private func stopped(_ id: String = "a") -> SegmentMachine {
    var machine = dictating(id)
    _ = machine.end(id: id) { nil }
    return machine
}

private func cancelled(_ id: String = "a") -> SegmentMachine {
    var machine = dictating(id)
    _ = machine.cancel(id: id) { nil }
    return machine
}

private func errorCode(_ actions: [SegmentMachine.Action]) -> ErrorCode? {
    guard actions.count == 1, case .send(let event) = actions[0] else { return nil }
    return event.code
}

@Test func normalFlow() {
    let keys = Keys()
    var machine = SegmentMachine()
    #expect(machine.begin(id: "a", accessibility: true) == [.clearText, .focusWindow])
    #expect(keys.presses == 0)
    #expect(machine.focusResult(true, press: keys.press) == [.clearText, .send(.started("a"))])
    #expect(keys.presses == 1)
    #expect(machine.textChanged("안녕") == [.send(.text("a", "안녕"))])
    #expect(machine.end(id: "a", press: keys.press) == [.send(.stopped("a"))])
    #expect(keys.presses == 2)
    #expect(machine.textChanged("안녕하세요.") == [.send(.text("a", "안녕하세요."))])
    #expect(machine.close(id: "a") == [.clearText, .restoreFocus])
    #expect(machine.phase == .idle)
    #expect(machine.textChanged("닫은 뒤") == [])
    #expect(machine.begin(id: "b", accessibility: true) == [.clearText, .focusWindow])
    #expect(keys.presses == 2)
}

@Test func missingAccessibilityPressesNothing() {
    var machine = SegmentMachine()
    #expect(errorCode(machine.begin(id: "a", accessibility: false)) == .accessibilityMissing)
    #expect(machine.phase == .idle)
}

@Test func failedFocusPressesNothing() {
    let keys = Keys()
    var machine = focusing()
    let actions = machine.focusResult(false, press: keys.press)
    #expect(actions.dropLast() == [.clearText, .restoreFocus])
    #expect(errorCode(actions.suffix(1)) == .focusFailed)
    #expect(machine.phase == .idle)
    #expect(keys.presses == 0)
}

@Test func failedStartPressLeavesNothingToStop() {
    let keys = Keys()
    keys.failures = 1
    var machine = focusing()
    let actions = machine.focusResult(true, press: keys.press)
    #expect(actions == [.clearText, .restoreFocus, .send(.error(.shortcutFailed, "실패", id: "a"))])
    #expect(machine.phase == .idle)
    #expect(errorCode(machine.end(id: "a", press: keys.press)) == .wrongID)
    #expect(machine.disconnected(press: keys.press) == [])
    #expect(keys.presses == 0)
}

@Test func failedStopPressCanBeRetried() {
    let keys = Keys()
    var ending = dictating()
    keys.failures = 1
    #expect(errorCode(ending.end(id: "a", press: keys.press)) == .shortcutFailed)
    #expect(ending.phase == .dictating("a"))
    #expect(ending.end(id: "a", press: keys.press) == [.send(.stopped("a"))])
    #expect(keys.presses == 1)

    var cancelling = dictating()
    keys.failures = 1
    #expect(errorCode(cancelling.cancel(id: "a", press: keys.press)) == .shortcutFailed)
    #expect(cancelling.phase == .dictating("a"))
    #expect(cancelling.cancel(id: "a", press: keys.press).last == .send(.stopped("a")))
    #expect(keys.presses == 2)
}

@Test func failedStopAfterDisconnectIsRetriedUntilItWorks() {
    let keys = Keys()
    keys.failures = 2
    var machine = dictating()
    #expect(machine.disconnected(press: keys.press) == [.clearText, .startQuietTimer])
    #expect(machine.phase == .unstopped("a"))
    #expect(errorCode(machine.begin(id: "b", accessibility: true)) == .busy)
    #expect(machine.textChanged("버릴 글") == [.clearText])
    #expect(machine.quietTimerFired(press: keys.press) == [.clearText, .startQuietTimer])
    #expect(machine.phase == .unstopped("a"))
    #expect(machine.quietTimerFired(press: keys.press) == [.clearText, .startQuietTimer])
    #expect(machine.phase == .cancelled("a"))
    #expect(keys.presses == 1)
    #expect(machine.quietTimerFired(press: keys.press) == [.clearText, .restoreFocus, .send(.idle("a"))])
    #expect(keys.presses == 1)
}

@Test func cancelWhileDictatingStopsAndDiscardsLateText() {
    let keys = Keys()
    var machine = dictating()
    #expect(machine.cancel(id: "a", press: keys.press) == [.clearText, .startQuietTimer, .send(.stopped("a"))])
    #expect(keys.presses == 1)
    #expect(machine.textChanged("늦은 글") == [.clearText, .startQuietTimer])
    #expect(machine.textChanged("더 늦은 글") == [.clearText, .startQuietTimer])
}

@Test func nextSegmentWaitsUntilACancelledOneIsQuiet() {
    var machine = cancelled()
    #expect(errorCode(machine.begin(id: "b", accessibility: true)) == .busy)
    #expect(errorCode(machine.close(id: "a")) == .badRequest)
    #expect(machine.phase == .cancelled("a"))
    #expect(machine.quietTimerFired { nil } == [.clearText, .restoreFocus, .send(.idle("a"))])
    #expect(machine.begin(id: "b", accessibility: true) == [.clearText, .focusWindow])
}

@Test func textBeforeDictationIsCleared() {
    var machine = focusing("b")
    #expect(machine.textChanged("앞 구간의 늦은 글") == [.clearText])
    #expect(machine.focusResult(true) { nil } == [.clearText, .send(.started("b"))])
}

@Test func cancelAfterEndDoesNotPressAgain() {
    let keys = Keys()
    var machine = stopped()
    #expect(machine.cancel(id: "a", press: keys.press) == [.clearText, .startQuietTimer, .send(.stopped("a"))])
    #expect(machine.cancel(id: "a", press: keys.press) == [.send(.stopped("a"))])
    #expect(keys.presses == 0)
}

@Test func stoppingBeforeFocusNeverPresses() {
    let keys = Keys()
    var ended = focusing()
    #expect(ended.end(id: "a", press: keys.press) == [.send(.stopped("a"))])
    #expect(ended.focusResult(true, press: keys.press) == [])

    var cancelled = focusing()
    #expect(
        cancelled.cancel(id: "a", press: keys.press)
            == [.clearText, .restoreFocus, .send(.stopped("a")), .send(.idle("a"))])
    #expect(cancelled.phase == .idle)
    #expect(cancelled.focusResult(true, press: keys.press) == [])
    #expect(keys.presses == 0)
}

@Test func beginDuringActiveSegmentIsBusy() {
    for var machine in [focusing(), dictating(), stopped()] {
        let before = machine.phase
        #expect(errorCode(machine.begin(id: "b", accessibility: true)) == .busy)
        #expect(machine.phase == before)
    }
}

@Test func otherIDsAreRefusedWithoutSideEffects() {
    let keys = Keys()
    for var machine in [SegmentMachine(), dictating(), stopped(), cancelled()] {
        let before = machine.phase
        #expect(errorCode(machine.end(id: "b", press: keys.press)) == .wrongID)
        #expect(errorCode(machine.close(id: "b")) == .wrongID)
        #expect(errorCode(machine.cancel(id: "b", press: keys.press)) == .wrongID)
        #expect(machine.phase == before)
    }
    #expect(keys.presses == 0)
}

@Test func commandsOutOfOrderAreRefused() {
    let keys = Keys()
    var machine = dictating()
    #expect(errorCode(machine.close(id: "a")) == .badRequest)
    #expect(machine.phase == .dictating("a"))
    _ = machine.end(id: "a", press: keys.press)
    #expect(errorCode(machine.end(id: "a", press: keys.press)) == .badRequest)
    #expect(keys.presses == 1)
}

@Test func disconnectStopsDictationOnce() {
    let keys = Keys()
    var machine = dictating()
    #expect(machine.disconnected(press: keys.press) == [.clearText, .startQuietTimer])
    #expect(machine.disconnected(press: keys.press) == [])
    #expect(keys.presses == 1)
    #expect(machine.textChanged("늦은 글") == [.clearText, .startQuietTimer])
}

@Test func disconnectOutsideDictationPressesNothing() {
    let keys = Keys()
    var idle = SegmentMachine()
    #expect(idle.disconnected(press: keys.press) == [])

    var starting = focusing()
    #expect(starting.disconnected(press: keys.press) == [.clearText, .restoreFocus])
    #expect(starting.focusResult(true, press: keys.press) == [])

    var waiting = stopped()
    #expect(waiting.disconnected(press: keys.press) == [.clearText, .startQuietTimer])
    #expect(keys.presses == 0)
}

@Test func quietTimerDoesNothingDuringASegment() {
    let keys = Keys()
    for var machine in [SegmentMachine(), focusing(), dictating(), stopped()] {
        let before = machine.phase
        #expect(machine.quietTimerFired(press: keys.press) == [])
        #expect(machine.phase == before)
    }
    #expect(keys.presses == 0)
}

@Test func focusLossIsReportedWhileTextCanStillArrive() {
    #expect(SegmentMachine().focusLost() == [])
    for machine in [dictating(), stopped(), cancelled()] {
        #expect(machine.focusLost() == [.send(.focusLost("a"))])
    }
}
