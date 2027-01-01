import AppKit
import CatcherCore

/// 받아쓰기 단축키를 누른다. dryRun이면 로그만 남긴다.
struct KeyPresser {
    let shortcut: Shortcut
    let dryRun: Bool

    /// 권한 요청 창을 띄우지 않고 현재 상태만 확인한다.
    var accessibility: Bool { dryRun || AXIsProcessTrusted() }

    /// 권한이 없으면 macOS의 요청 창을 띄운다. 이때 앱이 손쉬운 사용 목록에 추가된다.
    func requestAccessibility() {
        guard !dryRun else { return }
        // kAXTrustedCheckOptionPrompt의 값. 전역 변수라 Swift 6에서 바로 쓸 수 없다.
        _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
    }

    func press() -> PressFailure? {
        if dryRun {
            FileHandle.standardError.write(Data("[dry-run] 단축키 누름\n".utf8))
            return nil
        }
        guard accessibility else {
            return PressFailure(.accessibilityMissing, "손쉬운 사용 권한이 없어 단축키를 누르지 못했습니다.")
        }
        let source = CGEventSource(stateID: .hidSystemState)
        guard let down = CGEvent(keyboardEventSource: source, virtualKey: shortcut.keyCode, keyDown: true),
            let up = CGEvent(keyboardEventSource: source, virtualKey: shortcut.keyCode, keyDown: false)
        else {
            return PressFailure(.shortcutFailed, "단축키 입력을 만들지 못했습니다.")
        }
        for event in [down, up] {
            event.flags = flags
            event.post(tap: .cghidEventTap)
        }
        return nil
    }

    private var flags: CGEventFlags {
        var flags: CGEventFlags = []
        for modifier in shortcut.modifiers {
            switch modifier {
            case .ctrl: flags.insert(.maskControl)
            case .opt: flags.insert(.maskAlternate)
            case .cmd: flags.insert(.maskCommand)
            case .shift: flags.insert(.maskShift)
            }
        }
        return flags
    }
}
