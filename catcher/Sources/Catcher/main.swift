import AppKit
import CatcherCore

final class AppDelegate: NSObject, NSApplicationDelegate {
    /// 취소한 뒤 글이 이만큼 들어오지 않으면 더 올 글이 없다고 본다(초).
    private static let quietTime = 5.0

    private let server: Server
    private let keys: KeyPresser
    private let window = CatcherWindow()
    private let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "개발"
    private var machine = SegmentMachine()
    private var signals: [DispatchSourceSignal] = []
    private var activity: NSObjectProtocol?
    private var quietTimer: Timer?

    init(server: Server, keys: KeyPresser) {
        self.server = server
        self.keys = keys
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 창이 가려져 있어도 명령을 늦지 않게 처리하도록 App Nap을 막는다.
        activity = ProcessInfo.processInfo.beginActivity(
            options: .userInitiatedAllowingIdleSystemSleep, reason: "받아쓰기 명령 대기")
        window.onText = { [unowned self] in perform(machine.textChanged($0)) }
        window.onFocusLost = { [unowned self] in perform(machine.focusLost()) }
        server.onOutput = { [unowned self] in receive($0) }
        server.onDisconnect = { [unowned self] in perform(machine.disconnected(press: keys.press)) }
        server.start()
        quitOnSignals()
        keys.requestAccessibility()
        updateStatus()
    }

    func applicationWillTerminate(_ notification: Notification) {
        // 받아쓰기 중이었다면 단축키를 눌러 멈춘다.
        perform(machine.disconnected(press: keys.press))
        server.stop()
    }

    private func receive(_ output: LineFramer.Output) {
        guard case .line(let line) = output else {
            server.send(.error(.badRequest, "한 줄은 64KiB를 넘을 수 없습니다."))
            return
        }
        do {
            switch try Command(line: line) {
            case .ping:
                server.send(.pong(accessibility: keys.accessibility, version: version))
                updateStatus()
            case .begin(let id): perform(machine.begin(id: id, accessibility: keys.accessibility))
            case .end(let id): perform(machine.end(id: id, press: keys.press))
            case .close(let id): perform(machine.close(id: id))
            case .cancel(let id): perform(machine.cancel(id: id, press: keys.press))
            }
        } catch {
            server.send(.error(.badRequest, error.message, id: error.id))
        }
    }

    private func perform(_ actions: [SegmentMachine.Action]) {
        for action in actions {
            switch action {
            case .clearText: window.clear()
            case .focusWindow:
                window.focus { [unowned self] in perform(machine.focusResult($0, press: keys.press)) }
            case .restoreFocus: window.restoreFocus()
            case .startQuietTimer: startQuietTimer()
            case .send(let event): server.send(event)
            }
        }
        updateStatus()
    }

    private func startQuietTimer() {
        quietTimer?.invalidate()
        quietTimer = .scheduledTimer(withTimeInterval: Self.quietTime, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.perform(self.machine.quietTimerFired(press: self.keys.press))
            }
        }
    }

    private func updateStatus() {
        let text =
            switch machine.phase {
            case .idle: keys.accessibility ? "대기 중" : "손쉬운 사용 권한이 필요합니다"
            case .focusing: "입력창 준비 중"
            case .dictating: "받아쓰는 중"
            case .stopped: "정리된 글을 기다리는 중"
            case .cancelled: "취소됨 (들어오는 글은 버립니다)"
            case .unstopped: "받아쓰기를 멈추지 못했습니다. 다시 시도하는 중"
            }
        window.setStatus(keys.dryRun ? "\(text) · 연습 모드" : text)
    }

    private func quitOnSignals() {
        for number in [SIGTERM, SIGINT, SIGHUP] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler { MainActor.assumeIsolated { NSApp.terminate(nil) } }
            source.activate()
            signals.append(source)
        }
    }
}

/// 메뉴에 붙여넣기가 있어야 Cmd+V로 들어오는 글을 받을 수 있다.
func makeMenu() -> NSMenu {
    let app = NSMenu()
    app.addItem(withTitle: "종료", action: #selector(NSApplication.terminate), keyEquivalent: "q")
    let edit = NSMenu(title: "편집")
    edit.addItem(withTitle: "오려두기", action: #selector(NSText.cut), keyEquivalent: "x")
    edit.addItem(withTitle: "복사하기", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    edit.addItem(withTitle: "붙여넣기", action: #selector(NSText.paste), keyEquivalent: "v")
    edit.addItem(withTitle: "모두 선택", action: #selector(NSText.selectAll), keyEquivalent: "a")
    let menu = NSMenu()
    for submenu in [app, edit] {
        menu.addItem(withTitle: submenu.title, action: nil, keyEquivalent: "").submenu = submenu
    }
    return menu
}

let server: Server
let options: Options
do {
    let support = URL.applicationSupportDirectory.appending(path: "CellphoneAI/catcher.sock").path
    options = try Options(arguments: Array(CommandLine.arguments.dropFirst()), defaultSocketPath: support)
    server = try Server(path: options.socketPath)
} catch {
    FileHandle.standardError.write(Data("오류: \(error)\n".utf8))
    exit(1)
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
app.mainMenu = makeMenu()
let delegate = AppDelegate(server: server, keys: KeyPresser(shortcut: options.shortcut, dryRun: options.dryRun))
app.delegate = delegate
app.run()
