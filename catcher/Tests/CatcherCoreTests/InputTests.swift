import Foundation
import Testing

@testable import CatcherCore

@Test func parsesShortcuts() throws {
    #expect(try Shortcut(parsing: "ctrl+opt+cmd+d") == Shortcut(modifiers: [.ctrl, .opt, .cmd], keyCode: 2))
    #expect(try Shortcut(parsing: "Shift+CMD+Space") == Shortcut(modifiers: [.shift, .cmd], keyCode: 49))
    #expect(try Shortcut(parsing: "f13") == Shortcut(modifiers: [], keyCode: 105))
}

@Test(arguments: ["", "d", "f", "shift+d", "cmd", "cmd+", "+d", "cmd+cmd+d", "cmd+d+e", "hyper+d", "cmd + d", "cmd+f21"])
func refusesInvalidShortcuts(text: String) {
    #expect(throws: StartupError.self) { try Shortcut(parsing: text) }
}

@Test func parsesOptions() throws {
    let defaults = try Options(arguments: [], defaultSocketPath: "/기본")
    #expect(defaults.socketPath == "/기본")
    #expect(defaults.shortcut == Shortcut(modifiers: [.ctrl, .opt, .cmd], keyCode: 2))
    #expect(!defaults.dryRun)

    let custom = try Options(
        arguments: ["--dry-run", "--socket", "/a", "--shortcut", "cmd+e"], defaultSocketPath: "/기본")
    #expect(custom.socketPath == "/a")
    #expect(custom.shortcut == Shortcut(modifiers: [.cmd], keyCode: 14))
    #expect(custom.dryRun)
}

@Test(arguments: [["--socket"], ["--shortcut", "d"], ["--unknown"], ["--socket", ""]])
func refusesInvalidOptions(arguments: [String]) {
    #expect(throws: StartupError.self) { try Options(arguments: arguments, defaultSocketPath: "/기본") }
}

@Test func parsesCommands() throws {
    #expect(try Command(line: Data(#"{"cmd":"ping"}"#.utf8)) == .ping)
    #expect(try Command(line: Data(#"{"cmd":"begin","id":"가"}"#.utf8)) == .begin(id: "가"))
    #expect(try Command(line: Data(#"{"id":"a","cmd":"end"}"#.utf8)) == .end(id: "a"))
    #expect(try Command(line: Data(#"{"cmd":"close","id":"a"}"#.utf8)) == .close(id: "a"))
    #expect(try Command(line: Data("{\"cmd\":\"cancel\",\"id\":\"a\"}\r".utf8)) == .cancel(id: "a"))
}

@Test(arguments: [
    "", "{", "[]", "null", #"{"cmd":1}"#, #"{"id":"a"}"#, #"{"cmd":"begin"}"#, #"{"cmd":"begin","id":""}"#,
    #"{"cmd":"begin","id":3}"#, #"{"cmd":"없음","id":"a"}"#, String(repeating: "[", count: 60_000),
])
func refusesMalformedCommands(text: String) {
    #expect(throws: Command.Invalid.self) { try Command(line: Data(text.utf8)) }
}

@Test func refusesInvalidUTF8() {
    #expect(throws: Command.Invalid.self) { try Command(line: Data([0xFF, 0xFE, 0x7B])) }
}

@Test func encodesEventsAsOneLine() {
    #expect(
        String(decoding: Event.text("a", "첫 줄\n둘째 \"줄\"").line(), as: UTF8.self)
            == #"{"event":"text","id":"a","text":"첫 줄\n둘째 \"줄\""}"# + "\n")
    #expect(
        String(decoding: Event.pong(accessibility: false, version: "1").line(), as: UTF8.self)
            == #"{"accessibility":false,"event":"pong","version":"1"}"# + "\n")
    #expect(
        String(decoding: Event.error(.wrongID, "m").line(), as: UTF8.self)
            == #"{"code":"wrong_id","event":"error","message":"m"}"# + "\n")
}

@Test func framesLinesAcrossChunks() {
    var framer = LineFramer()
    let bytes = Array("가나\n\n다\n라".utf8)
    let outputs = bytes.flatMap { framer.append(Data([$0])) }
    #expect(outputs == [.line(Data("가나".utf8)), .line(Data()), .line(Data("다".utf8))])
    #expect(framer.append(Data("마\n바\n".utf8)) == [.line(Data("라마".utf8)), .line(Data("바".utf8))])
}

@Test func limitsLineLength() {
    let longest = Data(repeating: 97, count: LineFramer.maxLineBytes)
    let newline = Data("\n".utf8)
    var framer = LineFramer()
    #expect(framer.append(longest + newline) == [.line(longest)])
    #expect(framer.append(longest + Data("a".utf8)) == [.tooLong])
    #expect(framer.append(longest) == [])
    #expect(framer.append(Data("끝\n다음\n".utf8)) == [.line(Data("다음".utf8))])
}
