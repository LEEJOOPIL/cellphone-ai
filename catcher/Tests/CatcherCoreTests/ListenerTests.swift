import Foundation
import Testing

@testable import CatcherCore

/// umask는 프로세스 전체에 적용되므로 차례로 실행한다.
@Suite(.serialized) final class ListenerTests {
    private let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    private var path: String { directory.appending(path: "s").path }

    deinit {
        try? FileManager.default.removeItem(at: directory)
    }

    private func mode(_ path: String) throws -> Int? {
        try FileManager.default.attributesOfItem(atPath: path)[.posixPermissions] as? Int
    }

    private func createDirectory() throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }

    @Test func createsPrivateFolderAndSocket() throws {
        let listener = try openListener(path: path)
        defer { close(listener) }
        #expect(try mode(directory.path) == 0o700)
        #expect(try mode(path) == 0o600)
    }

    @Test func refusesWhenAnotherInstanceIsLive() throws {
        let listener = try openListener(path: path)
        defer { close(listener) }
        #expect(throws: StartupError("이미 실행 중입니다.")) { try openListener(path: path) }
        #expect(FileManager.default.fileExists(atPath: path))
    }

    @Test func replacesAStaleSocket() throws {
        close(try openListener(path: path))
        #expect(FileManager.default.fileExists(atPath: path))
        close(try openListener(path: path))
    }

    @Test func keepsAFileThatIsNotASocket() throws {
        try createDirectory()
        try Data("내용".utf8).write(to: URL(fileURLWithPath: path))
        #expect(throws: StartupError.self) { try openListener(path: path) }
        #expect(FileManager.default.contents(atPath: path) == Data("내용".utf8))
    }

    @Test func keepsASymbolicLinkEvenToAStaleSocket() throws {
        let target = directory.appending(path: "t").path
        close(try openListener(path: target))
        try FileManager.default.createSymbolicLink(atPath: path, withDestinationPath: target)
        #expect(throws: StartupError.self) { try openListener(path: path) }
        #expect(FileManager.default.fileExists(atPath: target))
    }

    @Test func refusesAFolderWithoutPermission() throws {
        try createDirectory()
        chmod(directory.path, 0o500)
        defer { chmod(directory.path, 0o700) }
        #expect(throws: StartupError.self) { try openListener(path: path) }
    }

    @Test func refusesATooLongPath() {
        #expect(throws: StartupError.self) { try openListener(path: "/" + String(repeating: "a", count: 104)) }
    }
}
