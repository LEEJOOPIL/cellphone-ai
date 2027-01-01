import Foundation

/// Unix 도메인 소켓을 열고 대기 상태로 만든다. 접속은 호출한 쪽에서 accept로 받는다.
public func openListener(path: String) throws(StartupError) -> Int32 {
    var address = sockaddr_un()
    address.sun_family = sa_family_t(AF_UNIX)
    let bytes = Array(path.utf8CString)
    guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else {
        throw StartupError("소켓 경로가 너무 깁니다.")
    }
    withUnsafeMutableBytes(of: &address.sun_path) { target in
        bytes.withUnsafeBytes { target.copyMemory(from: $0) }
    }

    let parent = URL(fileURLWithPath: path).deletingLastPathComponent().path
    if !FileManager.default.fileExists(atPath: parent) {
        do {
            try FileManager.default.createDirectory(
                atPath: parent, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        } catch {
            throw StartupError("소켓 폴더를 만들 수 없습니다: \(error.localizedDescription)")
        }
    }
    try removeStaleSocket(path: path, address: address)

    let descriptor = socket(AF_UNIX, SOCK_STREAM, 0)
    guard descriptor >= 0 else { throw posixError("소켓을 만들 수 없습니다") }
    // 만들어지는 순간부터 본인만 접근하도록 umask로 권한을 제한한다.
    let previousMask = umask(0o177)
    let bound = withAddress(address) { bind(descriptor, $0, $1) }
    let bindError = errno
    umask(previousMask)
    // 대기열이 가득 차면 macOS는 살아 있는 소켓에도 ECONNREFUSED를 돌려준다. 그러면 새로 켠 앱이
    // 남은 소켓으로 오해할 수 있으므로 대기열을 최대로 잡는다.
    guard bound == 0, listen(descriptor, SOMAXCONN) == 0 else {
        let error = posixError("소켓을 열 수 없습니다", code: bound == 0 ? errno : bindError)
        Darwin.close(descriptor)
        throw error
    }
    return descriptor
}

/// 비정상 종료로 남은 소켓만 지운다. 소켓이 아니거나 응답하는 앱이 있으면 건드리지 않는다.
private func removeStaleSocket(path: String, address: sockaddr_un) throws(StartupError) {
    var info = stat()
    guard lstat(path, &info) == 0 else {
        if errno == ENOENT { return }
        throw posixError("소켓 경로를 확인할 수 없습니다")
    }
    guard info.st_mode & S_IFMT == S_IFSOCK else {
        throw StartupError("소켓 경로에 소켓이 아닌 파일이 있습니다.")
    }
    let probe = socket(AF_UNIX, SOCK_STREAM, 0)
    guard probe >= 0 else { throw posixError("소켓을 만들 수 없습니다") }
    defer { Darwin.close(probe) }
    if withAddress(address, { connect(probe, $0, $1) }) == 0 {
        throw StartupError("이미 실행 중입니다.")
    }
    guard errno == ECONNREFUSED else {
        throw posixError("기존 소켓의 상태를 확인할 수 없습니다")
    }
    guard unlink(path) == 0 else { throw posixError("남아 있는 소켓을 지울 수 없습니다") }
}

private func withAddress<T>(_ address: sockaddr_un, _ body: (UnsafePointer<sockaddr>, socklen_t) -> T) -> T {
    withUnsafePointer(to: address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            body($0, socklen_t(MemoryLayout<sockaddr_un>.size))
        }
    }
}

private func posixError(_ message: String, code: Int32 = errno) -> StartupError {
    StartupError("\(message): \(String(cString: strerror(code)))")
}
