import Foundation

/// `fill` carries (field, value); `pressAndCheck` carries (label, text expected after one click).
/// Anything not matched exactly returns nil.
enum DirectCommand: Equatable, Sendable {
    case stop, press(String), fill(String, String), pressAndCheck(String, String)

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

    /// Spoken without "버튼" or quotes, these words may be fillers, adverbs, positions, or consent
    /// whose effect the word does not name. The explicit forms still accept them as labels.
    private static let vagueWords: Set<String> = [
        "다시", "빨리", "얼른", "어서", "당장", "지금", "이제", "바로", "먼저", "계속", "그냥", "일단", "제발", "혹시", "직접", "같이", "살짝", "세게", "길게", "짧게", "빠르게", "가볍게",
        "그럼", "그러면", "그래", "그래서", "근데", "그런데", "그러니까", "아까", "방금", "나중", "나중에", "이것", "그것", "저것", "요거", "이걸", "그걸", "저걸", "요걸", "이건", "그건", "저건",
        "누가", "언제", "어떻게", "얼마나", "무엇", "내가", "네가", "니가", "제가", "하나", "모두", "전부", "둘다", "위", "아래", "위에", "아래에", "옆에", "가운데", "맨위", "맨아래", "마지막",
        "단추", "링크", "메뉴", "항목", "화면", "마우스", "it", "this", "that", "here", "there", "button", "link",
        "확인", "동의", "수락", "허용", "완료", "아니", "아니오", "아니요", "ok", "okay", "yes", "no", "confirm", "agree", "accept", "allow", "done",
    ]
    private static let vagueEndings = ["번", "번째", "쪽", "거", "것", "히", "하고", "말고", "면서", "하면", "되면", "니까", "해서", "러서", "에서", "지만", "는데", "지마", "으로", "라고", "부터", "까지", "거나", "든지"]
    /// Consequences beyond `requiresDocument`; "누르"/"눌러"/"클릭" mean a second instruction.
    private static let refusedShorthandParts = [
        "취소", "탈퇴", "해지", "초기화", "포맷", "지우", "지워", "제거", "로그아웃", "종료", "설치", "입금", "출금", "충전", "환불", "구독", "신청", "발송", "발행", "공유", "올리", "올려", "등록", "휴지통", "덮어",
        "cancel", "reset", "erase", "format", "clear", "logout", "signout", "uninstall", "install", "unsubscribe", "subscribe", "share", "post", "upload", "order", "trash", "discard", "overwrite", "deactivate", "누르", "눌러", "클릭",
    ]

    // A correction is a complete new request. Never execute a suffix of
    // a compound instruction or inherit the previous target/approval.
    static func request(_ input: String, enabled: Bool) -> DirectCommand? {
        guard enabled, input.utf8.count <= 512, input.unicodeScalars.allSatisfy(isSafe) else { return parse(input) }
        var text = trim(input)
        if text.hasPrefix("아니") {
            // Speech recognition may write the pause as a comma, a period, or only a space.
            let rest = text.dropFirst("아니".count)
            guard let mark = rest.first, mark.isWhitespace || ",，、.。".contains(mark) else { return parse(input) }
            text = trim(String(rest.dropFirst()))
            guard !text.hasPrefix("아니") else { return nil }
        }
        return parse(text, explicitFields: true) ?? shorthandPress(text) ?? pressThenCheck(text)
    }

    /// "Next 눌러": exactly one unquoted word, then a press verb. Everything else needs "버튼" or quotes.
    private static func shorthandPress(_ text: String) -> DirectCommand? {
        guard let (outer, quoted) = split(text), quoted.isEmpty,
              let verb = pressVerbs.first(where: { outer[0].hasSuffix(" " + $0) }) else { return nil }
        let word = dropObjectParticle(dropSoftener(trim(String(outer[0].dropLast(verb.count)))))
        guard !word.isEmpty, word.allSatisfy({ $0.isLetter || $0.isNumber }), isPlain(word) else { return nil }
        let key = word.precomposedStringWithCompatibilityMapping.lowercased()
        // One Hangul syllable is more often an adverb or filler ("꾹", "또", "네") than a label.
        guard key.count > 1 || !isHangul(key), !vagueWords.contains(key),
              !vagueEndings.contains(where: { key.hasSuffix($0) }),
              !refusedShorthandParts.contains(where: { key.contains($0) }),
              !isSensitive(word), !requiresDocument(word) else { return nil }
        return .press(word)
    }
    private static let consentParts = ["확인", "동의", "수락", "허용"]
    private static let consentWords: Set<String> = ["ok", "okay", "yes", "no", "confirm", "agree", "accept", "allow", "done", "완료", "예", "네"]
    private static let negativeParts = ["않", "없", "아니", "지마", "말고", "금지", "멈", "중지", "정지", "중단", "그만", "don't", "don’t", "안됨", "안돼", "cannot", "can't", "can’t"]
    private static let negativeWords: Set<String> = ["안", "못", "no", "not", "never", "dont", "without", "stop"]

    /// `“Next” 눌러서 “2페이지” 확인해`: one click, then a look for literal text. Only `request` offers it,
    /// so it is off by default. Unlike a plain press, consequential labels are refused even when quoted.
    private static func pressThenCheck(_ text: String) -> DirectCommand? {
        guard let (outer, quoted) = split(text) else { return nil }
        let label: String, expected: String
        if quoted.isEmpty {
            // Speech may omit quotes. Only a single safe label and a numbered
            // page have unambiguous boundaries without explicit delimiters.
            let tokens = outer[0].split(separator: " ").map(String.init)
            guard tokens.count == 4, tokens[1] == "눌러서", tokens[3] == "확인해",
                  tokens[2].hasSuffix("페이지"),
                  case .press(let name) = shorthandPress(tokens[0] + " 눌러"),
                  name == tokens[0] else { return nil }
            let number = tokens[2].dropLast("페이지".count)
            guard (1...6).contains(number.count), number.first != "0",
                  number.allSatisfy({ $0.isASCII && $0.isNumber }) else { return nil }
            label = name
            expected = tokens[2]
        } else {
            guard outer == ["", "눌러서", "확인해"], quoted.count == 2 else { return nil }
            label = trim(quoted[0])
            expected = trim(quoted[1])
        }
        let labelKey = key(label), expectedKey = key(expected)
        guard isPlain(label), !labelKey.isEmpty, !expectedKey.isEmpty,
              // Text already on the button would pass the check without any change.
              !labelKey.contains(expectedKey),
              !consentParts.contains(where: { labelKey.contains($0) }), consentWords.isDisjoint(with: words(label)),
              !negativeParts.contains(where: { expected.lowercased().filter { !$0.isWhitespace }.contains($0) }),
              negativeWords.isDisjoint(with: words(expected)),
              permitsCheckedClick([label, expected]) else { return nil }
        return .pressAndCheck(label, expected)
    }
    private static func key(_ text: String) -> String {
        text.precomposedStringWithCompatibilityMapping.lowercased().filter { $0.isLetter || $0.isNumber }
    }
    private static func words(_ text: String) -> [String] {
        text.precomposedStringWithCompatibilityMapping.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init)
    }
    static func permitsCheckedClick(_ labels: [String]) -> Bool {
        labels.allSatisfy { !hasHidden($0) && !isSensitive($0) && !isConsequential($0) }
    }
    private static func isConsequential(_ text: String) -> Bool {
        requiresDocument(text) || refusedShorthandParts.contains(where: { key(text).contains($0) })
    }
    private static func hasHidden(_ text: String) -> Bool {
        text.unicodeScalars.contains {
            if $0.properties.isDefaultIgnorableCodePoint || $0.value == 0x2800 { return true }
            switch $0.properties.generalCategory {
            case .spaceSeparator: return $0 != " "
            case .control, .format, .lineSeparator, .paragraphSeparator, .privateUse, .unassigned: return true
            default: return false
            }
        }
    }
    private static func isHangul(_ text: String) -> Bool {
        text.precomposedStringWithCanonicalMapping.unicodeScalars.last.map { (0xAC00...0xD7A3).contains($0.value) } ?? false
    }
    /// Drops 을/를 only where it agrees with the syllable before it, so "바다마을" stays whole.
    private static func dropObjectParticle(_ word: String) -> String {
        guard let particle = word.last, particle == "을" || particle == "를" else { return word }
        let stem = String(word.dropLast())
        guard isHangul(stem), let last = stem.precomposedStringWithCanonicalMapping.unicodeScalars.last else { return stem }
        return ((last.value - 0xAC00) % 28 != 0) == (particle == "을") ? stem : word
    }

    static func parse(_ input: String) -> DirectCommand? {
        parse(input, explicitFields: false)
    }

    private static func parse(_ input: String, explicitFields: Bool) -> DirectCommand? {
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
            // Only a complete field label can disambiguate these words from
            // “not”. Keep compact negations (notNext, n o t) and clicks strict.
            let unambiguousField = explicitFields && ["note", "notice", "nothing"].contains(field.lowercased())
            guard unambiguousField || isPlain(field) else { return nil }
            return checkedFill(field, quoted[0])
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
