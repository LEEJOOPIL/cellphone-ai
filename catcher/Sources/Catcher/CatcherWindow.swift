import AppKit

/// 글을 받는 입력창과 상태 줄.
final class CatcherWindow: NSObject, NSWindowDelegate, NSTextStorageDelegate {
    var onText: (String) -> Void = { _ in }
    var onFocusLost: () -> Void = {}

    private let window: NSWindow
    private let textView: NSTextView
    private let status = NSTextField(labelWithString: "")
    private var lastText = ""
    private var previousApp: NSRunningApplication?
    private var focusTimer: Timer?

    override init() {
        // 닫기 버튼을 두지 않는다. 창이 없으면 글을 받을 수 없다.
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 420, height: 180),
            styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        let scrollView = NSTextView.scrollablePlainDocumentContentTextView()
        textView = scrollView.documentView as! NSTextView
        super.init()

        // 받은 글을 시스템이 고치지 않게 한다.
        textView.isRichText = false
        textView.isAutomaticSpellingCorrectionEnabled = false
        textView.isAutomaticQuoteSubstitutionEnabled = false
        textView.isAutomaticDashSubstitutionEnabled = false
        textView.isAutomaticTextReplacementEnabled = false
        textView.isAutomaticTextCompletionEnabled = false
        textView.isContinuousSpellCheckingEnabled = false
        textView.isGrammarCheckingEnabled = false
        textView.smartInsertDeleteEnabled = false
        textView.inlinePredictionType = .no
        textView.font = .systemFont(ofSize: 14)
        textView.textStorage?.delegate = self

        status.textColor = .secondaryLabelColor
        status.lineBreakMode = .byTruncatingTail
        status.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let stack = NSStackView(views: [scrollView, status])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.edgeInsets = NSEdgeInsets(top: 8, left: 8, bottom: 8, right: 8)
        scrollView.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -16).isActive = true

        window.title = "받아쓰기 입력창"
        window.contentView = stack
        window.contentMinSize = NSSize(width: 260, height: 120)
        window.setContentSize(NSSize(width: 420, height: 180))
        window.level = .floating
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        window.delegate = self
        window.center()
        window.orderFrontRegardless()
    }

    func setStatus(_ text: String) {
        status.stringValue = text
    }

    func clear() {
        lastText = ""
        textView.string = ""
    }

    /// 창을 앞으로 가져오고, 실제로 입력을 받을 수 있는지 최대 2초 동안 확인한다.
    func focus(completion: @escaping @MainActor (Bool) -> Void) {
        let front = NSWorkspace.shared.frontmostApplication
        if front != .current { previousApp = front }
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(textView)

        focusTimer?.invalidate()
        var remaining = 40
        focusTimer = .scheduledTimer(withTimeInterval: 0.05, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self else { return }
                remaining -= 1
                guard self.hasFocus || remaining == 0 else { return }
                self.focusTimer?.invalidate()
                completion(self.hasFocus)
            }
        }
    }

    /// begin 전에 쓰던 앱으로 돌아간다. 그사이 사용자가 다른 앱으로 옮겼으면 그대로 둔다.
    func restoreFocus() {
        focusTimer?.invalidate()
        defer { previousApp = nil }
        guard NSApp.isActive, let previousApp, !previousApp.isTerminated else { return }
        NSApp.yieldActivation(to: previousApp)
        previousApp.activate(from: .current)
    }

    private var hasFocus: Bool {
        NSApp.isActive && NSWorkspace.shared.frontmostApplication == .current
            && window.isKeyWindow && window.firstResponder === textView
    }

    func windowDidResignKey(_ notification: Notification) {
        onFocusLost()
    }

    // 타이핑, 붙여넣기, 손쉬운 사용 API 중 무엇으로 글이 들어와도 알 수 있도록 저장소의 변경을 지켜본다.
    func textStorage(
        _ textStorage: NSTextStorage, didProcessEditing editedMask: NSTextStorageEditActions,
        range editedRange: NSRange, changeInLength delta: Int
    ) {
        guard editedMask.contains(.editedCharacters) else { return }
        // 편집이 끝나기 전에는 글을 지울 수 없으므로 다음 차례에 처리한다.
        DispatchQueue.main.async { [weak self] in
            MainActor.assumeIsolated { self?.reportText() }
        }
    }

    private func reportText() {
        let text = textView.string
        guard text != lastText else { return }
        lastText = text
        onText(text)
    }
}
