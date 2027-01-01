import CatcherCore
import Foundation

/// 클라이언트를 한 번에 하나만 받아 줄 단위로 주고받는다. 모든 처리는 메인 스레드에서 한다.
final class Server {
    var onOutput: (LineFramer.Output) -> Void = { _ in }
    var onDisconnect: () -> Void = {}

    private let path: String
    private let listener: Int32
    private var acceptSource: DispatchSourceRead?
    private var readSource: DispatchSourceRead?
    private var client: Int32?
    private var framer = LineFramer()

    init(path: String) throws(StartupError) {
        self.path = path
        listener = try openListener(path: path)
    }

    func start() {
        // 끊긴 상대에게 써도 앱이 종료되지 않게 한다. SO_NOSIGPIPE는 상대가 이미 끊었으면 설정되지 않는다.
        signal(SIGPIPE, SIG_IGN)
        acceptSource = watch(listener) { [weak self] in self?.accept() }
    }

    func stop() {
        acceptSource?.cancel()
        unlink(path)
    }

    func send(_ event: Event) {
        if let client { write(event, to: client) }
    }

    private func watch(_ descriptor: Int32, _ handler: @escaping () -> Void) -> DispatchSourceRead {
        let source = DispatchSource.makeReadSource(fileDescriptor: descriptor, queue: .main)
        source.setEventHandler { MainActor.assumeIsolated(handler) }
        source.setCancelHandler { close(descriptor) }
        source.activate()
        return source
    }

    private func accept() {
        let descriptor = Darwin.accept(listener, nil, nil)
        guard descriptor >= 0 else { return }
        // 읽지 않는 상대를 오래 기다리지 않는다.
        var timeout = timeval(tv_sec: 1, tv_usec: 0)
        setsockopt(descriptor, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))

        guard client == nil else {
            write(.error(.busy, "다른 클라이언트가 연결돼 있습니다."), to: descriptor)
            close(descriptor)
            return
        }
        client = descriptor
        framer = LineFramer()
        readSource = watch(descriptor) { [weak self] in self?.read() }
    }

    private func read() {
        guard let client else { return }
        var bytes = [UInt8](repeating: 0, count: 64 * 1024)
        let count = Darwin.read(client, &bytes, bytes.count)
        if count < 0 && errno == EINTR { return }
        guard count > 0 else {
            self.client = nil
            readSource?.cancel()
            readSource = nil
            onDisconnect()
            return
        }
        for output in framer.append(Data(bytes[..<count])) { onOutput(output) }
    }

    private func write(_ event: Event, to descriptor: Int32) {
        // 조금씩만 읽는 상대 때문에 앱이 오래 멈추지 않도록 이벤트 하나에 쓰는 전체 시간을 제한한다.
        let deadline = ContinuousClock.now + .seconds(1)
        var rest = event.line()[...]
        while !rest.isEmpty {
            // 한 번에 다 쓰면 상대가 조금 읽을 때마다 SO_SNDTIMEO가 다시 시작되므로 나눠 쓴다.
            let count = rest.withUnsafeBytes { Darwin.write(descriptor, $0.baseAddress, min($0.count, 4096)) }
            if count > 0 && (count == rest.count || .now < deadline) {
                rest = rest.dropFirst(count)
            } else if count >= 0 || errno != EINTR {
                // 연결을 끊으면 read()가 이를 감지해 구간을 정리한다.
                shutdown(descriptor, SHUT_RDWR)
                return
            }
        }
    }
}
