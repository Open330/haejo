import Foundation

/// `fill` carries (field, value). Anything not matched exactly returns nil.
enum DirectCommand: Equatable, Sendable {
    case stop, press(String), fill(String, String)

    private static let stops: Set<String> = [
        "멈춰", "멈춰줘", "멈춰요", "멈춰주세요", "그만", "그만해", "그만해줘", "그만해요",
        "그만해주세요", "중지", "중지해", "중지해줘", "정지", "정지해", "정지해줘",
        "중단", "중단해", "중단해줘", "중단해주세요", "스톱", "stop", "잠깐멈춰",
    ]
    private static let endings = [" 주세요", "주세요", " 줘요", "줘요", " 줘", "줘", ""]
    private static let pressVerbs = verbs(["눌러", "클릭해", "클릭 해"])
    private static let fillVerbs = verbs(["입력해", "입력 해", "써", "적어"])
    private static let refusedWords: Set<String> = [
        "안", "못", "절대", "및", "또는", "혹은", "대신", "버튼", "이", "그", "저", "이거", "그거", "저거",
        "아무", "모든", "여기", "거기", "저기", "어디", "뭐", "무슨", "어느", "어떤", "왜",
    ]
    /// Clause and list endings. Labels that need them can be quoted.
    private static let clauseEndings = ["고", "나", "과", "와", "랑", "면", "해서", "러서", "에서", "에", "을", "를", "지만", "는데", "지마"]
    private static let sensitiveParts = [
        "비밀번호", "비번", "암호", "패스워드", "패스코드", "핀번호", "인증", "보안코드", "카드번호", "주민", "계좌", "토큰", "시크릿", "api키",
        "2fa", "mfa", "recoverycode", "복구코드", "복구키", "securitykey", "인증번호", "password", "passwd", "passcode", "passphrase", "pincode", "pinnumber", "secret", "token", "apikey", "credential",
        "creditcard", "cardnumber", "securitycode", "verificationcode", "onetimecode", "socialsecurity", "accountnumber",
    ]
    private static let sensitiveWords: Set<String> = ["pin", "핀", "otp", "cvc", "cvv", "ssn", "pwd", "pw"]

    // A correction is a complete new request. Never execute a suffix of
    // a compound instruction or inherit the previous target/approval.
    static func request(_ input: String, enabled: Bool) -> DirectCommand? {
        guard enabled, input.hasPrefix("아니, ") else { return parse(input) }
        let replacement = String(input.dropFirst("아니, ".count))
        guard !replacement.hasPrefix("아니") else { return nil }
        if let command = parse(replacement) { return command }
        // Narrow shorthand for one unquoted label only.
        let words = replacement.split(separator: " ", omittingEmptySubsequences: false)
        guard words.count == 2, words[1] == "눌러", isPlain(String(words[0])),
              words[0].allSatisfy({ $0.isLetter || $0.isNumber }) else { return nil }
        return parse(String(words[0]) + " 버튼 눌러")
    }

    static func parse(_ input: String) -> DirectCommand? {
        guard input.utf8.count <= 512, input.unicodeScalars.allSatisfy(isSafe), let (outer, quoted) = split(input) else { return nil }
        switch quoted.count {
        case 0:
            if stops.contains(outer[0].precomposedStringWithCompatibilityMapping.lowercased().replacingOccurrences(of: " ", with: "")) { return .stop }
            guard let rest = strip(outer[0], pressVerbs),
                  let name = strip(dropSoftener(rest), ["버튼을", "버튼"]), isPlain(name) else { return nil }
            return .press(name)
        case 1:
            if ["click", "press", "tap", "click the", "press the", "tap the", "please click", "please press"].contains(outer[0].lowercased()) {
                return ["", "button", "please", "button please"].contains(outer[1].lowercased()) ? checkedPress(quoted[0]) : nil
            }
            if outer[0].isEmpty {
                guard let rest = strip(outer[1], pressVerbs),
                      ["", "을", "를", "버튼", "버튼을"].contains(dropSoftener(rest)) else { return nil }
                return checkedPress(quoted[0])
            }
            guard let place = strip(outer[0], ["에"]), isFillTail(outer[1]) else { return nil }
            let field = strip(place, [" 칸", " 입력란", " 필드"]) ?? place
            return isPlain(field) ? checkedFill(field, quoted[0]) : nil
        case 2:
            if outer[0].isEmpty {
                guard ["에", "칸에", "필드에", "입력란에"].contains(outer[1]), isFillTail(outer[2]) else { return nil }
                return checkedFill(quoted[0], quoted[1])
            }
            guard ["type", "enter", "write", "please type", "please enter", "please write"].contains(outer[0].lowercased()),
                  ["into", "in", "into the", "in the"].contains(outer[1].lowercased()),
                  ["", "field", "box", "please", "field please"].contains(outer[2].lowercased()) else { return nil }
            return checkedFill(quoted[1], quoted[0])
        default: return nil
        }
    }

    private static func verbs(_ stems: [String]) -> [String] { stems.flatMap { stem in endings.map { stem + $0 } } }
    private static func trim(_ text: String) -> String { text.trimmingCharacters(in: .whitespaces) }
    private static func strip(_ text: String, _ suffixes: [String]) -> String? {
        suffixes.first(where: { text.hasSuffix($0) }).map { trim(String(text.dropLast($0.count))) }
    }
    private static func dropSoftener(_ text: String) -> String { text == "좀" ? "" : strip(text, [" 좀"]) ?? text }
    private static func isFillTail(_ text: String) -> Bool {
        strip(text, fillVerbs).map { ["", "을", "를", "라고", "이라고"].contains(dropSoftener($0)) } ?? false
    }
    private static func checkedPress(_ raw: String) -> DirectCommand? { trim(raw).isEmpty ? nil : .press(trim(raw)) }
    private static func checkedFill(_ raw: String, _ value: String) -> DirectCommand? {
        let field = trim(raw)
        guard !field.isEmpty, !value.isEmpty, !isSensitive(field),
              !field.unicodeScalars.contains(where: { $0.properties.isDefaultIgnorableCodePoint }) else { return nil }
        return .fill(field, value)
    }
    private static func isWordScalar(_ s: Unicode.Scalar) -> Bool { s.properties.isAlphabetic || s.properties.numericType != nil }
    static func isSensitive(_ field: String) -> Bool {
        let words = field.precomposedStringWithCompatibilityMapping.lowercased().unicodeScalars
            .split(whereSeparator: { !isWordScalar($0) }).map { String($0) }
        let latin = field.precomposedStringWithCompatibilityMapping.lowercased()
            .split(whereSeparator: { !$0.isASCII || !$0.isLetter }).map(String.init)
        if latin.contains(where: sensitiveWords.contains) { return true }
        let joined = words.joined()
        return words.contains(where: sensitiveWords.contains) || sensitiveWords.contains(joined)
            || sensitiveParts.contains(where: { joined.contains($0) })
    }
    private static func isPlain(_ name: String) -> Bool {
        let compact = name.lowercased().filter { !$0.isWhitespace }
        guard !["안", "못", "말", "않", "금지", "중지", "정지", "스톱", "멈", "중단", "그만", "아니", "하지", "지마", "대신", "빼고", "제외", "취소하고", "다음에", "그리고", "stop", "not", "never", "dont"].contains(where: { compact.contains($0) }) else { return false }
        let words = name.split(separator: " ").map(String.init)
        return (1...4).contains(words.count) && !words.contains(where: refusedWords.contains)
            && !words.contains(where: { $0.hasSuffix("하고") || $0.hasSuffix("말고") })
            && !words.dropLast().contains(where: { word in clauseEndings.contains(where: { word.hasSuffix($0) }) })
            && name.unicodeScalars.allSatisfy { (isWordScalar($0) && !$0.properties.isDefaultIgnorableCodePoint) || " -_/&+".unicodeScalars.contains($0) }
    }
    private static func isSafe(_ s: Unicode.Scalar) -> Bool {
        switch s.properties.generalCategory {
        case .control, .lineSeparator, .paragraphSeparator: return false
        case .format: return s.value == 0x200C || s.value == 0x200D // joiners in emoji and scripts
        default: return true
        }
    }
    /// Splits into n quoted values and the n + 1 pieces around them; nil when quotes are unbalanced or nested.
    private static func split(_ input: String) -> (outer: [String], quoted: [String])? {
        var outer = [""], quoted: [String] = [], closing: Character?
        for c in input {
            if let end = closing {
                if c == end { closing = nil; outer.append("") } else { quoted[quoted.count - 1].append(c) }
            } else if c == "\"" || c == "“" { closing = c == "“" ? "”" : "\""; quoted.append("") } else { outer[outer.count - 1].append(c) }
        }
        guard closing == nil, !(outer + quoted).contains(where: { $0.unicodeScalars.contains(where: { "\"“”".unicodeScalars.contains($0) }) }) else { return nil }
        outer = outer.map { $0.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
        if let last = outer.last?.last, ".!。".contains(last) { outer[outer.count - 1] = trim(String(outer[outer.count - 1].dropLast())) }
        return (outer, quoted)
    }
}

extension DirectCommand {
    // Extra context check only. No label, including an unknown synonym,
    // is exempt from the normal confirmation.
    static func requiresDocument(_ name: String) -> Bool {
        let key = name.precomposedStringWithCompatibilityMapping.lowercased().filter { $0.isLetter || $0.isNumber }
        return ["전송", "제출", "보내", "결제", "송금", "삭제", "구매", "주문", "이체", "비우기",
                "send", "submit", "pay", "buy", "delete", "remove", "purchase", "transfer", "checkout", "placeorder", "게시", "승인", "publish", "approve"]
            .contains(where: { key.contains($0) })
    }
}
