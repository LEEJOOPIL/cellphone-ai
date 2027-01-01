/// "ctrl+opt+cmd+d" 형식의 단축키.
public struct Shortcut: Equatable, Sendable {
    public enum Modifier: String, CaseIterable, Sendable {
        case ctrl, opt, cmd, shift
    }

    public let modifiers: Set<Modifier>
    /// macOS 가상 키 코드. 글자 키는 US 자판 위치 기준이다.
    public let keyCode: UInt16

    public init(modifiers: Set<Modifier>, keyCode: UInt16) {
        self.modifiers = modifiers
        self.keyCode = keyCode
    }

    public init(parsing text: String) throws(StartupError) {
        var parts = text.lowercased().split(separator: "+", omittingEmptySubsequences: false).map(String.init)
        let key = parts.removeLast()
        guard let keyCode = Self.keyCodes[key] else {
            throw StartupError("단축키 '\(text)'에서 '\(key)' 키를 알 수 없습니다.")
        }
        var modifiers = Set<Modifier>()
        for part in parts {
            guard let modifier = Modifier(rawValue: part), modifiers.insert(modifier).inserted else {
                throw StartupError("단축키 '\(text)'의 '\(part)'이(가) 잘못됐습니다. ctrl, opt, cmd, shift를 한 번씩만 쓸 수 있습니다.")
            }
        }
        // 글자 키만 누르면 단축키가 아니라 입력창에 글자가 찍힌다.
        let isFunctionKey = key.count > 1 && key.hasPrefix("f")
        guard isFunctionKey || !modifiers.subtracting([.shift]).isEmpty else {
            throw StartupError("단축키 '\(text)'에는 ctrl, opt, cmd 중 하나가 필요합니다.")
        }
        self.init(modifiers: modifiers, keyCode: keyCode)
    }

    private static let keyCodes: [String: UInt16] = [
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11,
        "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32, "i": 34, "p": 35,
        "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
        "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
        "space": 49,
        "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
        "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
        "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
    ]
}
