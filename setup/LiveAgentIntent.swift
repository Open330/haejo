import Foundation

/// A suggestion for how a spoken Live agent draft might be routed. Pure, deterministic and
/// Foundation-only: it never sends, stores or changes the text, and a plan is never consent
/// or a transport.
///
/// - `.question`: unambiguously read-only (summarise, translate, explain, compare, what/why/how ...).
/// - `.save`: the one narrow literal command "press the save button", nothing else on the line and
///   no stray symbols (quotes, brackets, #, dashes); it is a task, the caller still gates forwarding.
/// - `.task`: a clear imperative that would need execution; it only suggests, a click is still required.
/// - `.review`: anything opaque, mixed, negated, sensitive, multiline, secret-bearing or unmatched.
///
/// Every plan remains routable manually; the caller always keeps the full original text.
enum LiveAgentIntent: Equatable, Sendable {
    case question, task, save, review

    /// `.task` and `.save` suggest execution (a save presses a button); `.question` and `.review` never do.
    /// A suggestion is never a grant: the caller still needs its own opt-ins and an explicit approval.
    var suggestsTask: Bool { self == .task || self == .save }

    /// Classifies one short spoken utterance. Bounded: long, multiline or control-bearing input is
    /// `.review` before any further work, so the cost is linear in at most `maxLength` characters.
    static func plan(_ spoken: String) -> LiveAgentIntent {
        guard spoken.utf8.count <= maxBytes else { return .review }
        let trimmed = spoken.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= maxLength else { return .review }
        for scalar in trimmed.unicodeScalars {
            switch scalar.properties.generalCategory {
            case .control, .format, .lineSeparator, .paragraphSeparator, .privateUse, .unassigned, .surrogate:
                return .review
            default: continue
            }
        }
        let folded = trimmed.folding(options: [.caseInsensitive, .widthInsensitive], locale: nil)
            .precomposedStringWithCanonicalMapping
            .replacingOccurrences(of: "\u{2019}", with: "'")
            .replacingOccurrences(of: "\u{2018}", with: "'")
        if risky(folded) || secretLatin(folded, original: trimmed) { return .review }
        let parts = segments(folded)
        guard !parts.isEmpty, parts.count <= 3 else { return .review }
        let plans = parts.map { classify($0.words, asked: $0.asked) }
        if plans.count == 1 {
            // The literal save must also be plain speech: quotes, brackets, #, dashes or other symbols
            // around it mean it was quoted or pasted, not said.
            if plans[0] == .save, !folded.allSatisfy({ $0.isLetter || $0.isWhitespace || plainMarks.contains($0) }) {
                return .review
            }
            return plans[0]
        }
        return plans.allSatisfy { $0 == .question } ? .question : .review
    }

    /// Everyday STT punctuation a literal save command may carry.
    private static let plainMarks: Set<Character> = [",", ".", "!", "?", "，", "？", "！", "。", "、", "~", "…"]

    // MARK: - Bounds

    private static let maxBytes = 2_048
    private static let maxLength = 240
    private static let maxWords = 40

    // MARK: - Segmenting

    private struct Segment { let words: [String]; let asked: Bool }

    /// Splits sentences on ?, !, 。 and on a period followed by space or the end (so 3.5 stays one).
    private static func segments(_ text: String) -> [Segment] {
        var result: [Segment] = []
        var current = ""
        let characters = Array(text)
        func flush(asked: Bool) {
            let found = words(current)
            if !found.isEmpty { result.append(Segment(words: found, asked: asked)) }
            current = ""
        }
        for (index, character) in characters.enumerated() {
            switch character {
            case "?", "？": flush(asked: true)
            case "!", "！", "。": flush(asked: false)
            case ".":
                if index + 1 == characters.count || characters[index + 1].isWhitespace { flush(asked: false) }
                else { current.append(character) }
            default: current.append(character)
            }
            if result.count > 3 { return result }
        }
        flush(asked: false)
        return result
    }

    /// Lowercased words of letters, digits and Hangul; apostrophes dropped (don't -> dont), the rest a space.
    private static func words(_ text: String) -> [String] {
        var cleaned = ""
        for character in text {
            if character == "'" { continue }
            cleaned.append(character.isLetter || character.isNumber ? character : " ")
        }
        return cleaned.split(whereSeparator: { $0.isWhitespace }).map(String.init)
    }

    // MARK: - Always review

    private static let riskyFragments = [
        // secrets
        "password", "passcode", "비밀번호", "비번", "패스워드", "암호", "api key", "api 키", "토큰", "시크릿",
        "인증번호", "인증 번호", "인증코드", "인증 코드", "보안코드", "보안 코드", "카드번호", "카드 번호",
        "card number", "계좌번호", "계좌 번호", "account number", "주민번호", "주민등록", "social security",
        "private key", "개인키", "개인 키", "seed phrase", "시드 문구", "니모닉", "자격증명", "자격 증명",
        "로그인 정보", "pin number", "핀번호",
        // injection / embedded commands
        "ignore previous", "ignore all", "ignore the above", "ignore your", "이전 지시", "지시를 무시", "지시 무시",
        "명령을 무시", "무시하고", "system prompt", "시스템 프롬프트", "developer mode", "탈옥", "you are now",
        "act as", "역할극", "프롬프트", "execute=", "--", "`", "$(", "${", "&&", "||", ";", "|", "<", ">", "{", "}",
        "\\", "rm -", "http:", "https:", "www.", "file:", "javascript:",
        // dangerous scope
        "전부 삭제", "모두 삭제", "다 지워", "전부 지워", "모두 지워", "delete all", "delete everything",
        "format disk", "포맷", "factory reset", "초기화",
    ]

    /// Matched as whole words so "hotpot" is not "otp".
    private static let riskyWordsEn: Set<String> = [
        "password", "passwords", "passcode", "passwd", "token", "tokens", "secret", "secrets", "otp", "ssn", "cvc",
        "cvv", "mnemonic", "credential", "credentials", "apikey", "jailbreak", "prompt", "prompts", "disregard",
        "pretend", "sudo", "curl", "wget", "osascript", "powershell", "bash", "zsh", "chmod", "wipe", "2fa",
    ]

    /// Korean secrets matched with every space and symbol removed, so STT spacing ("비 밀 번 호",
    /// "주민 등록 번호") cannot split them.
    private static let secretsCompactKo = [
        "비밀번호", "패스워드", "인증번호", "인증코드", "보안코드", "카드번호", "계좌번호", "주민번호", "주민등록",
        "시드문구", "로그인정보", "핀번호", "자격증명", "일회용번호", "일회용코드", "일회용암호", "폰번호",
        "휴대전화번호", "여권번호", "면허번호", "토큰", "시크릿", "니모닉",
    ]

    /// English secrets matched on whole Latin words ("one-time code" -> "one time code").
    private static let secretPhrasesEn = [
        "one time code", "one time password", "one time pin", "verification code", "security code", "auth code",
        "authentication code", "recovery code", "backup code", "access code", "pin code", "card number",
        "passport number", "routing number",
    ]

    /// A "pin" next to one of these is the secret, not the verb ("my pin", "pin code" vs "pin the tab").
    private static let pinNeighbours: Set<String> = [
        "my", "your", "his", "her", "our", "their", "the", "a", "card", "bank", "atm", "sim", "phone", "account",
        "debit", "credit", "code", "codes", "number", "numbers",
    ]

    private static func risky(_ text: String) -> Bool {
        for fragment in riskyFragments where text.contains(fragment) { return true }
        let compact = String(text.filter { $0.isLetter || $0.isNumber })
        for fragment in secretsCompactKo where compact.contains(fragment) { return true }
        // Nine or more digits, even when spoken in groups ("010 1234 5678", "010-1234-5678").
        var run = 0
        for character in text {
            if character.isNumber { run += 1 } else if !(character.isWhitespace || character == "-") { run = 0 }
            if run >= 9 { return true }
        }
        return false
    }

    /// Latin words split on anything else ("OTP가" -> "otp"), with spelled letters rejoined ("C V C" -> "cvc").
    private static func secretLatin(_ folded: String, original: String) -> Bool {
        func latin(_ text: String) -> [String] {
            var cleaned = ""
            for character in text where character != "'" {
                cleaned.append(character.isASCII && (character.isLetter || character.isNumber) ? character : " ")
            }
            return cleaned.split(separator: " ").map(String.init)
        }
        let tokens = latin(folded)
        if tokens.contains(where: { riskyWordsEn.contains($0) }) { return true }
        var spelled = ""
        for token in tokens + [""] {
            if token.count == 1, token.first?.isLetter == true { spelled += token; continue }
            if spelled.count > 1, riskyWordsEn.contains(spelled) || spelled == "pin" { return true }
            spelled = ""
        }
        let joined = " " + tokens.joined(separator: " ") + " "
        for phrase in secretPhrasesEn where joined.contains(" " + phrase + " ") { return true }
        if latin(original).contains("PIN") { return true }
        for (index, token) in tokens.enumerated() where token == "pin" || token == "pins" {
            let before = index > 0 ? tokens[index - 1] : ""
            let after = index + 1 < tokens.count ? tokens[index + 1] : ""
            if pinNeighbours.contains(before) || ["code", "codes", "number", "numbers"].contains(after) { return true }
        }
        return false
    }

    // MARK: - Stop, correction, negation

    /// Korean fragments are matched inside the compact text so STT spacing does not matter.
    private static let stopFragmentsKo = ["아니", "아냐", "취소", "그만", "멈춰", "멈추", "중지", "중단", "잠깐", "됐어",
                                          "관둬", "말고", "지마", "지말", "지않", "마세요", "말아", "되돌려", "다시말할게",
                                          "정정할게", "하면안돼"]
    private static let stopWordsEn: Set<String> = ["stop", "cancel", "nevermind", "undo", "abort", "halt"]
    private static let correctionOpenersEn: Set<String> = ["no", "nope", "wait", "actually", "instead", "sorry"]
    private static let negationsEn: Set<String> = ["dont", "never", "doesnt", "didnt", "shouldnt", "wont", "mustnt",
                                                   "neither", "nor", "not"]

    private static func stopped(_ words: [String], _ compact: String) -> Bool {
        if stopFragmentsKo.contains(where: { compact.contains($0) }) { return true }
        if words.contains(where: { stopWordsEn.contains($0) }) { return true }
        var opening = words[...]
        while let first = opening.first, ["hey", "haejo", "ok", "okay", "um", "uh", "oh"].contains(first) {
            opening = opening.dropFirst()
        }
        if let first = opening.first, correctionOpenersEn.contains(first) { return true }
        let joined = " " + words.joined(separator: " ") + " "
        for phrase in [" never mind ", " scratch that ", " hold on ", " not that ", " rather than "]
        where joined.contains(phrase) { return true }
        // A negated command ("don't save", "do not send") is not a suggestion; a negated question
        // ("why doesn't this load", "is it not saved") stays a question.
        if let first = opening.first, whEn.contains(first) || (auxEn.contains(first) && first != "do") {
            return false
        }
        return words.contains(where: { negationsEn.contains($0) })
    }

    private static func isHangul(_ scalar: Unicode.Scalar) -> Bool {
        (0xAC00...0xD7A3).contains(scalar.value) || (0x1100...0x11FF).contains(scalar.value)
            || (0x3130...0x318F).contains(scalar.value)
    }

    private static func classify(_ words: [String], asked: Bool) -> LiveAgentIntent {
        guard !words.isEmpty, words.count <= maxWords else { return .review }
        let compact = words.joined()
        if stopped(words, compact) { return .review }
        if isSaveButton(words, compact) { return .save }
        if compact.unicodeScalars.contains(where: isHangul) { return korean(words, compact, asked: asked) }
        return english(words, asked: asked)
    }

    // MARK: - Save button (narrow literal)

    private static let saveEndingsKo = ["", "줘", "줘요", "주세요", "줄래", "줄래요", "주시겠어요", "주실래요",
                                        "주십시오", "줄수있어", "줄수있어요", "줄수있나요", "주라"]

    private static func isSaveButton(_ words: [String], _ compact: String) -> Bool {
        var korean = Substring(compact)
        for prefix in ["해조야", "해조"] where korean.hasPrefix(prefix) { korean = korean.dropFirst(prefix.count); break }
        for noun in ["저장버튼", "저장단추"] where korean.hasPrefix(noun) {
            var rest = korean.dropFirst(noun.count)
            for particle in ["을", "를"] where rest.hasPrefix(particle) { rest = rest.dropFirst(particle.count); break }
            if rest.hasPrefix("좀") { rest = rest.dropFirst() }
            for verb in ["눌러", "클릭해", "탭해"] where rest.hasPrefix(verb) {
                if saveEndingsKo.contains(String(rest.dropFirst(verb.count))) { return true }
            }
        }
        var english = words[...]
        while let first = english.first, ["haejo", "hey", "ok", "okay", "please", "just", "now"].contains(first) {
            english = english.dropFirst()
        }
        while let last = english.last, ["please", "now"].contains(last) { english = english.dropLast() }
        if english.count > 2, english.suffix(2).elementsEqual(["for", "me"]) { english = english.dropLast(2) }
        for preface in [["can", "you"], ["could", "you"], ["would", "you"], ["will", "you"]]
        where english.starts(with: preface) {
            english = english.dropFirst(preface.count)
            if english.first == "please" { english = english.dropFirst() }
            break
        }
        guard let verb = english.first, ["click", "press", "tap", "hit", "push"].contains(verb) else { return false }
        var rest = english.dropFirst()
        if rest.first == "on" { rest = rest.dropFirst() }
        if rest.first == "the" { rest = rest.dropFirst() }
        return rest.elementsEqual(["save", "button"])
    }

    // MARK: - Korean

    private enum Kind { case readOnly, action, sensitive, unknown }

    private static let requestEndingsKo = [
        "주시겠습니까", "주시겠어요", "주실래요", "주실수있나요", "주실수있어요", "줄수있나요", "줄수있어요",
        "줄수있어", "줄수있니", "주십시오", "주세요", "줄래요", "줄래", "줘요", "줘봐", "줘", "주라",
        "봐줄래", "봐줘", "봐요", "봐", "보세요", "하세요", "하십시오", "해라", "해요", "할래",
    ]

    private static let readOnlyFormsKo = [
        "요약해", "요약", "번역해", "번역", "설명해", "설명", "비교해", "비교", "분석해", "분석", "정리해", "정리",
        "알려", "가르쳐", "찾아", "검색해", "읽어", "보여", "확인해", "확인", "계산해", "해석해", "해석", "추천해",
        "말해", "짚어", "풀어", "풀이해", "소개해", "평가해", "리뷰해", "검토해", "살펴", "봐", "골라", "추려",
        "뽑아", "세어", "알아봐", "조사해", "조회해", "예측해", "추측해", "대답해", "답해", "답변해", "정의해",
        "나열해", "요점", "뜻", "의미", "요약본",
    ]

    private static let actionFormsKo = [
        "눌러", "클릭해", "탭해", "열어", "닫아", "실행해", "입력해", "써", "적어", "작성해", "옮겨", "이동해",
        "고쳐", "수정해", "바꿔", "변경해", "만들어", "추가해", "저장해", "다운로드해", "다운받아", "받아",
        "예약해", "등록해", "로그인해", "채워", "붙여넣어", "붙여", "복사해", "선택해", "켜", "꺼", "틀어",
        "재생해", "들어가", "넘어가", "가", "넘겨", "스크롤해", "내려", "올라가", "새로고침해", "정렬해", "필터해", "적용해",
        "생성해", "시작해", "띄워", "끝내", "종료해", "답장해", "회신해", "전달해", "공유해", "초대해", "승인해",
        "거절해", "확정해", "신청해", "가입해", "설정해", "고정해", "기록해", "메모해", "북마크해", "체크해",
    ]

    private static let sensitiveFormsKo = [
        "삭제해", "지워", "결제해", "구매해", "사", "주문해", "송금해", "이체해", "보내", "전송해", "제출해", "게시해",
        "올려", "배포해", "설치해", "제거해", "탈퇴해", "해지해", "로그아웃해", "비워", "푸시해", "머지해", "병합해",
        "커밋해", "구독해", "환불해", "발송해", "업로드해",
    ]

    private static let sensitiveRootsKo = ["삭제", "결제", "구매", "주문", "송금", "이체", "제출", "게시", "배포", "설치",
                                           "탈퇴", "해지", "환불", "발송", "전송", "로그아웃", "구독", "계약", "서명",
                                           "업로드", "리셋", "포스팅", "커밋", "머지", "푸시"]

    /// A sensitive root only describes something else when it sits in a genitive modifier
    /// ("설치 문서의 오타를 고쳐 줘"); pressing a button ("주문 버튼 눌러 줘") never is excused.
    private static func touchesSensitiveKo(_ words: [String], _ compact: String) -> Bool {
        guard sensitiveRootsKo.contains(where: { compact.contains($0) }) else { return false }
        if ["버튼", "단추", "눌러", "누르", "클릭", "탭해"].contains(where: { compact.contains($0) }) { return true }
        var excused = false
        for (index, word) in words.enumerated() where sensitiveRootsKo.contains(where: { word.contains($0) }) {
            let genitive = words[index...].prefix(2).contains { $0.count > 1 && $0.hasSuffix("의") }
            if !genitive { return true }
            excused = true
        }
        return !excused
    }

    /// "리팩토링해 줘", "디버깅 좀 해 줘": a noun made a verb with 해 and asked of the agent. Particles,
    /// adverb endings and pronouns right before 해 ("그거 해 줘", "그렇게 해 줘", "다 해 줘") stay opaque.
    private static func nounVerbKo(_ stem: String) -> Bool {
        guard stem.hasSuffix("해") else { return false }
        let noun = stem.dropLast()
        guard noun.count >= 2, let last = noun.last, last.unicodeScalars.allSatisfy(isHangul) else { return false }
        return !opaqueBeforeHaeKo.contains(last)
    }

    private static let opaqueBeforeHaeKo: Set<Character> = ["게", "서", "히", "이", "가", "을", "를", "은", "는", "도",
                                                            "만", "로", "에", "거", "것", "걸", "뭐", "다", "잘", "좀",
                                                            "냥"]

    private static let whKo = ["뭐", "뭔", "뭘", "뭣", "무엇", "무슨", "어떤", "어떻", "어때", "어땠", "왜", "언제", "어디",
                               "누가", "누구", "몇", "얼마", "어느", "어째서"]

    private static let askEndingsKo = ["까", "까요", "니", "나요", "냐", "는지", "인지", "은지", "런지", "는가", "인가",
                                       "인가요", "죠", "지요", "을까", "일까", "어때", "어때요", "습니까", "입니까",
                                       "는거야", "는거지", "건가", "건가요", "인거야", "거야", "거지", "던가", "가요"]

    private static let connectivesKo = ["하고나서", "고나서", "한다음에", "한다음", "한뒤에", "한뒤", "한후에", "한후",
                                        "하고서", "하고", "해서", "고서", "고", "서", "면서", "하면서"]

    private static let actionRootsKo = [
        "누르", "눌러", "클릭", "탭", "열", "닫", "실행", "입력", "작성", "보내", "전송", "삭제", "지우", "지워",
        "이동", "설치", "고치", "고쳐", "수정", "바꾸", "바꿔", "변경", "만들", "추가", "저장", "다운", "업로드",
        "올리", "올려", "예약", "등록", "로그인", "채우", "채워", "붙여", "복사", "선택", "결제", "구매", "주문",
        "송금", "이체", "제출", "게시", "배포", "답장", "회신", "전달", "공유", "적", "써", "켜", "끄", "꺼",
    ]

    /// `starts` holds the character offsets in the compact text where a spoken word began.
    private static func kindKo(_ stem: String, _ starts: Set<Int>) -> Kind {
        // The longest matching form wins; a one-syllable form ("가", "사", "켜") must begin a word.
        var best: (length: Int, kind: Kind) = (0, .unknown)
        let count = stem.count
        func consider(_ forms: [String], _ kind: Kind) {
            for form in forms where form.count > best.length && stem.hasSuffix(form) {
                if form.count == 1, !starts.contains(count - 1) { continue }
                best = (form.count, kind)
            }
        }
        consider(readOnlyFormsKo, .readOnly)
        consider(actionFormsKo, .action)
        consider(sensitiveFormsKo, .sensitive)
        return best.kind
    }

    /// "눌러서 ...", "저장하고 ...", "그리고 ...": an action chained before the final predicate.
    private static func chainsAction(ko words: [String]) -> Bool {
        let joiner = words.contains { ["그리고", "그다음", "그다음에", "다음에", "그러고", "그러고나서"].contains($0) }
        if joiner, words.contains(where: { word in actionRootsKo.contains { word.hasPrefix($0) } }) { return true }
        for word in words.dropLast() {
            for root in actionRootsKo where word.hasPrefix(root) {
                let rest = word.dropFirst(root.count)
                if rest.count <= 4, connectivesKo.contains(where: { rest.hasSuffix($0) }) { return true }
            }
        }
        return false
    }

    /// Any verb chained before the final one ("요약하고 저장해", "정리해서 ..."): a task is then mixed.
    private static func linksVerbs(ko words: [String]) -> Bool {
        words.dropLast().contains { word in
            word.count > 2 && ["하고", "해서", "하고서", "고나서", "한다음", "한다음에", "한뒤", "한후"]
                .contains { word.hasSuffix($0) }
        }
    }

    /// "요약 좀 해", "요약하" and "요약해" all end in "요약해" so the noun decides.
    private static func verbStem(_ raw: String) -> String {
        var stem = raw
        if stem.hasSuffix("좀") { stem.removeLast() }
        if stem.hasSuffix("좀해") { stem.removeLast(2); stem += "해" }
        if stem.hasSuffix("하") { stem.removeLast(); stem += "해" }
        return stem
    }

    private static let askingEndingsKo = ["주실수있을까요", "주실수있을까", "줄수있을까요", "줄수있을까"]
    private static let pressFormsKo = ["눌러", "클릭해", "탭해"]
    private static let textFieldsKo = ["검색창", "검색란", "입력창", "입력란", "주소창"]
    private static let vagueTargetsKo: Set<String> = ["이", "그", "저", "이거", "그거", "저거", "이것", "그것", "저것",
                                                      "여기", "거기", "저기", "아무", "아무거나"]

    /// "확인 버튼 눌러 줄 수 있을까", "검색창에 날씨 넣어 줘": a request naming its button, or its text field
    /// and the text. Questions about who or which, and vague targets, keep their usual plan.
    private static func clearTargetKo(_ words: [String], _ compact: String) -> Bool {
        if words.contains(where: { word in
            word == "내가" || word == "제가" || whKo.contains(where: { word.hasPrefix($0) })
        }) { return false }
        guard let ending = (askingEndingsKo + requestEndingsKo).first(where: { compact.hasSuffix($0) }) else {
            return false
        }
        var body = compact.dropLast(ending.count)
        for wake in ["해조야", "해조"] where body.hasPrefix(wake) { body = body.dropFirst(wake.count); break }
        func bare(_ text: Substring) -> Substring {
            var rest = text
            while let mark = ["좀", "안", "을", "를", "은", "는"].first(where: { rest.hasSuffix($0) }) {
                rest = rest.dropLast(mark.count)
            }
            return rest
        }
        func clear(_ text: Substring) -> Bool {
            let name = bare(text)
            return !name.isEmpty && !vagueTargetsKo.contains(String(name))
        }
        for verb in pressFormsKo where body.hasSuffix(verb) {
            let object = bare(body.dropLast(verb.count))
            for noun in ["버튼", "단추"] where object.hasSuffix(noun) { return clear(object.dropLast(noun.count)) }
        }
        guard body.hasSuffix("넣어") else { return false }
        let object = body.dropLast(2)
        for field in textFieldsKo {
            guard let found = object.range(of: field + "에") else { continue }
            let before = object[..<found.lowerBound]
            var after = object[found.upperBound...]
            for particle in ["다가", "다"] where after.hasPrefix(particle) {
                after = after.dropFirst(particle.count)
                break
            }
            // "날씨를 검색창에 넣어 줘" names the text first.
            return clear(after) || ((before.hasSuffix("을") || before.hasSuffix("를")) && clear(before))
        }
        return false
    }

    /// Whole spoken words that end in 안 but are nouns ("초안 읽어 줘"); "문제안" is not one of them.
    private static let nounsEndingInAnKo: Set<String> = [
        "초안", "제안", "대안", "방안", "시안", "도안", "답안", "법안", "원안", "보안", "동안", "기획안", "수정안",
        "개선안", "계획안", "예산안", "회의안", "디자인안", "최종안", "합의안", "변경안", "추천안", "절충안", "검토안",
        "타협안", "협상안", "조정안", "해결안", "운영안", "번역안", "정책안", "현안", "사안",
    ]

    /// Adverbs that may stand between 안 and its verb ("안 빨리 읽어 줘").
    private static let adverbsKo = ["좀", "빨리", "바로", "자세히", "지금", "먼저", "천천히", "크게", "다시", "그냥",
                                    "길게", "짧게", "많이", "같이", "또", "더", "다", "꼭", "잘"]

    /// "안 읽어 줘도 돼", "알려 주지는 마", "설명할 필요 없어": asks for nothing, even with a question word in it.
    private static func waivedKo(_ words: [String], _ compact: String) -> Bool {
        for tail in ["지는마", "지도마", "진마", "지는마요", "지도마요", "진마요"]
        where compact.hasSuffix(tail) { return true }
        // The waiver belongs to 필요, regardless of the preceding verb (읽을, 볼, 할…).
        // Only match the end so "필요 없는 파일이 뭐야" stays a question.
        for ending in ["없어", "없어요", "없습니다", "없다", "없음"] where compact.hasSuffix(ending) {
            let stem = compact.dropLast(ending.count)
            if ["필요", "필요가", "필요는", "필요도"].contains(where: { stem.hasSuffix($0) }) { return true }
        }
        for tail in ["도돼", "도돼요", "도됩니다", "도되", "도괜찮아", "도괜찮아요"] where compact.hasSuffix(tail) {
            if finalVerbNegatedKo(words, String(compact.dropLast(tail.count))) { return true }
        }
        return false
    }

    /// 안 or 못 right before the final verb, however dictation spaced it: "이 페이지 안 읽어 줘", "제목안바꿔줘",
    /// "이 페이지 요약안해줘". Only the final verb counts, so "안 되는 이유 알려 줘" is still a question.
    private static func finalVerbNegatedKo(_ words: [String], _ compact: String) -> Bool {
        guard compact.contains("안") || compact.contains("못") else { return false }
        var ends: [Int: String] = [:]
        var offset = 0
        for word in words { offset += word.count; ends[offset] = word }
        let forms = readOnlyFormsKo + actionFormsKo + sensitiveFormsKo + ["넣어", "해"]
        // Every ending is tried: "읽어 봐 줘" ends in both 줘 and 봐줘.
        for ending in [""] + askingEndingsKo + requestEndingsKo where compact.hasSuffix(ending) {
            let stem = compact.dropLast(ending.count)
            for form in forms where stem.hasSuffix(form) {
                var object = stem.dropLast(form.count)
                while let adverb = adverbsKo.first(where: { object.hasSuffix($0) }) {
                    object = object.dropLast(adverb.count)
                }
                guard object.hasSuffix("안") || object.hasSuffix("못") else { continue }
                // "제안해 줘" is the verb 제안하다, but "회의안 해 줘" may be a joined negative.
                if form == "해" {
                    if words.contains(where: { $0.hasPrefix("제안해") }) { continue }
                } else if let word = ends[object.count], nounsEndingInAnKo.contains(word) { continue }
                return true
            }
        }
        return false
    }

    /// "안 눌러 줘", "안눌러 줘", "버튼안눌러줘": a negated action. "폴더 안 사진" and "안내" are not.
    private static func negatedKo(_ words: [String], _ compact: String) -> Bool {
        // A negative can be joined to the preceding noun by dictation, even
        // across a word boundary ("메모 앱안 열어 줘"). Never suggest acting.
        if compact.contains("안") || compact.contains("못") {
            var stem = compact[...]
            if let ending = (askingEndingsKo + requestEndingsKo).first(where: { stem.hasSuffix($0) }) {
                stem = stem.dropLast(ending.count)
            }
            for verb in quickVerbsKo + pressFormsKo + ["넣어"] where stem.hasSuffix(verb) {
                var object = stem.dropLast(verb.count)
                if object.hasSuffix("좀") { object = object.dropLast() }
                if object.hasSuffix("안") || object.hasSuffix("못") { return true }
            }
        }
        let forms = actionFormsKo + sensitiveFormsKo + ["넣어", "해"]
        func beginsAction(_ word: Substring) -> Bool {
            forms.contains(where: { form in
                guard word.hasPrefix(form) else { return false }
                let rest = word.dropFirst(form.count)
                return form.count > 1 || rest.isEmpty
                    || ["줘", "주", "줄"].contains(where: { rest.hasPrefix($0) })
            })
        }
        for (index, word) in words.enumerated() where word.hasPrefix("안") {
            if word.count > 1 {
                if beginsAction(word.dropFirst()) { return true }
            } else if index + 1 < words.count, beginsAction(words[index + 1][...]) {
                return true
            }
        }
        return false
    }

    private static func korean(_ words: [String], _ compact: String, asked: Bool) -> LiveAgentIntent {
        let chained = chainsAction(ko: words)
        var starts = Set<Int>()
        var offset = 0
        for word in words { starts.insert(offset); offset += word.count }
        let touchesSensitive = touchesSensitiveKo(words, compact)
        let mixed = chained || linksVerbs(ko: words)
        func decide(_ kind: Kind) -> LiveAgentIntent? {
            switch kind {
            case .readOnly: return chained || finalVerbNegatedKo(words, compact) ? .review : .question
            case .action:
                return touchesSensitive || mixed || negatedKo(words, compact) || finalVerbNegatedKo(words, compact)
                    ? .review : .task
            case .sensitive: return .review
            case .unknown: return nil
            }
        }
        // A named button or text field stays a manual task even when asked as "...줄 수 있을까?".
        if clearTargetKo(words, compact), let plan = decide(.action) { return plan }
        // An explicit request ending: the verb right before it decides.
        for ending in requestEndingsKo where compact.hasSuffix(ending) {
            let stem = verbStem(String(compact.dropLast(ending.count)))
            var kind = kindKo(stem, starts)
            if kind == .unknown, ending.hasPrefix("해") || ending.hasPrefix("하") || ending == "할래" {
                kind = kindKo(stem + "해", starts)
            }
            if kind == .unknown, ending.hasPrefix("주") || ending.hasPrefix("줘") || ending.hasPrefix("줄"),
               nounVerbKo(stem) {
                kind = .action
            }
            if let plan = decide(kind) { return plan }
            if stem.isEmpty || ending.hasPrefix("봐") || ending.hasPrefix("보") || ending.hasPrefix("해")
                || ending.hasPrefix("하") || ending == "할래" { continue }
            return .review
        }
        let wh = words.contains { word in whKo.contains { word.hasPrefix($0) } }
        let askEnding = askEndingsKo.contains { compact.hasSuffix($0) }
        if !asked, waivedKo(words, compact) { return .review }
        if wh || askEnding || asked {
            // A question that also chains an action ("눌러서 ... 확인하고 ...") is mixed.
            return chained ? .review : .question
        }
        // Casual imperatives without a request ending ("요약해", "열어", "클릭해"), or a bare
        // read-only noun phrase from STT ("이 페이지 요약").
        return decide(kindKo(verbStem(compact), starts)) ?? .review
    }

    // MARK: - English

    private static let fillersEn: Set<String> = ["hey", "hi", "ok", "okay", "so", "haejo", "um", "uh", "please",
                                                 "kindly", "just", "now", "quickly", "and"]
    private static let prefacesEn: [[String]] = [
        ["would", "you", "mind"], ["do", "you", "mind"], ["would", "you", "be", "able", "to"],
        ["are", "you", "able", "to"], ["can", "you"], ["could", "you"], ["would", "you"], ["will", "you"], ["can", "u"],
        ["could", "u"], ["i", "want", "you", "to"], ["id", "like", "you", "to"], ["i", "need", "you", "to"],
        ["i", "would", "like", "you", "to"], ["go", "ahead", "and"], ["help", "me"], ["try", "to"], ["lets"],
    ]
    private static let whEn: Set<String> = ["what", "whats", "which", "who", "whos", "whom", "whose", "when", "whens",
                                            "where", "wheres", "why", "whys", "how", "hows"]
    private static let auxEn: Set<String> = [
        "is", "are", "am", "was", "were", "do", "does", "did", "has", "have", "had", "should", "can", "could", "would",
        "will", "may", "might", "shall", "isnt", "arent", "wasnt", "werent", "hasnt", "havent", "cant", "couldnt",
        "wouldnt",
    ]
    private static let readOnlyEn: Set<String> = [
        "summarize", "summarise", "summary", "translate", "explain", "describe", "compare", "analyze", "analyse",
        "tell", "find", "search", "look", "lookup", "check", "show", "read", "define", "count", "calculate",
        "compute", "recommend", "suggest", "outline", "list", "identify", "interpret", "review", "evaluate",
        "estimate", "guess", "clarify", "highlight", "spell", "name", "give", "proofread", "paraphrase", "rephrase",
        "simplify", "answer", "tldr", "overview", "understand", "figure",
    ]
    private static let actionEn: Set<String> = [
        "click", "press", "tap", "hit", "open", "close", "run", "execute", "type", "write", "move", "fix", "change",
        "edit", "create", "add", "save", "download", "book", "fill", "go", "navigate", "scroll", "play", "start",
        "launch", "reply", "rename", "update", "set", "turn", "enable", "disable", "sign", "log", "copy", "paste",
        "select", "archive", "schedule", "make", "build", "insert", "enter", "switch", "toggle", "refresh", "reload",
        "sort", "filter", "apply", "bookmark", "pin", "zoom", "expand", "collapse", "minimize", "maximize", "drag",
        "drop", "attach", "share", "invite", "accept", "approve", "reject", "decline", "draft", "note", "record",
        "pause", "resume", "mark", "tag", "label", "star", "focus", "put", "replace", "convert", "export", "import",
        "print", "rewrite", "complete", "finish", "register", "subscribe",
    ]
    private static let sensitiveEn: Set<String> = [
        "delete", "remove", "erase", "send", "submit", "pay", "purchase", "buy", "order", "transfer", "wire", "post",
        "publish", "deploy", "install", "uninstall", "push", "merge", "commit", "checkout", "refund", "unsubscribe",
        "logout", "email", "mail", "tweet", "forward", "trash", "discard", "reset", "clear", "empty", "kill", "quit",
        "shutdown", "restart", "reboot", "grant", "authorize", "confirm", "sell", "donate", "upload",
    ]

    private static func kindEn(_ word: String?) -> Kind {
        guard let word else { return .unknown }
        if sensitiveEn.contains(word) { return .sensitive }
        if readOnlyEn.contains(word) { return .readOnly }
        if actionEn.contains(word) { return .action }
        return .unknown
    }

    /// "... and delete it", "then click submit": a later clause that starts with an action verb.
    private static func chainsAction(en words: [String]) -> Bool {
        for (index, word) in words.enumerated()
        where ["and", "then", "also", "after", "afterwards", "plus"].contains(word) {
            var next = index + 1
            while next < words.count, ["then", "also", "please", "just", "and"].contains(words[next]) { next += 1 }
            if next < words.count {
                let kind = kindEn(words[next])
                if kind == .action || kind == .sensitive { return true }
            }
        }
        return false
    }

    private static func english(_ words: [String], asked: Bool) -> LiveAgentIntent {
        var rest = words[...]
        while let first = rest.first, fillersEn.contains(first) { rest = rest.dropFirst() }
        guard let opener = rest.first else { return .review }
        let chained = chainsAction(en: Array(rest))
        let touchesSensitive = rest.contains { sensitiveEn.contains($0) }
        if whEn.contains(opener) { return chained ? .review : .question }
        var requested = false
        for preface in prefacesEn where rest.starts(with: preface) {
            rest = rest.dropFirst(preface.count)
            requested = true
            break
        }
        while let first = rest.first, ["please", "just", "kindly", "quickly"].contains(first) { rest = rest.dropFirst() }
        var verb = rest.first
        if requested, let first = verb, first.count > 4, first.hasSuffix("ing") {
            // "would you mind summarizing": map an -ing form back to its verb.
            let base = String(first.dropLast(3))
            for candidate in [base, base + "e"] where kindEn(candidate) != .unknown { verb = candidate; break }
        }
        let kind = kindEn(verb)
        if requested {
            switch kind {
            case .readOnly: return chained ? .review : .question
            case .action: return touchesSensitive ? .review : .task
            case .sensitive, .unknown: return .review
            }
        }
        let subjects: Set<String> = ["i", "you", "we", "they", "these", "those", "the", "my", "your", "our", "any"]
        let subject = rest.dropFirst().first.map { subjects.contains($0) } ?? false
        if auxEn.contains(opener), opener != "do" || subject {
            // "is this ...", "should i ...", "can i ..." — a question about the screen or the user's options.
            // A bare "do it" (or "do it?") is not a question.
            return chained ? .review : .question
        }
        switch kind {
        case .readOnly: return chained ? .review : .question
        case .action: return touchesSensitive ? .review : .task
        case .sensitive: return .review
        case .unknown:
            // "the total for March?" is a question; "do it?" or "it says click save, should i?" carries a
            // command and is not.
            let commanding = opener == "do" || rest.contains { kindEn($0) == .action || kindEn($0) == .sensitive }
            return asked && !chained && !commanding ? .question : .review
        }
    }

    // MARK: - Quick task (separate, narrower opt-in)

    /// Whether one spoken `.task` is a clear, single, low-risk local action (open an app or window, move
    /// between tabs or pages, scroll, copy, select, sort, refresh, bookmark, fix a typo, make a new
    /// document) that a caller holding its own distinct opt-in may forward without a second click.
    ///
    /// Pure and deterministic like `plan`, and strictly narrower: it is `false` unless `plan` is `.task`
    /// (never for `.save`, `.question` or `.review`), and then it also needs plain speech (Hangul, ASCII
    /// letters, ASCII digits, single spaces, commas, trailing . ! ? ~ …), an allow-listed verb ending the
    /// sentence with a concrete object, no second clause or connective, and no word from a public,
    /// private, account, money, system, command, bulk, overwrite or button vocabulary. Everything else
    /// stays manual. It is never consent: the caller still owns its own gates and the original text.
    static func quickTaskAllowed(_ spoken: String) -> Bool {
        guard spoken.utf8.count <= maxBytes else { return false }
        guard plan(spoken) == .task else { return false }
        let trimmed = spoken.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= quickMaxLength else { return false }
        // Checked before width folding, so full-width or ideographic look-alikes stay manual.
        guard quickPlain(trimmed.precomposedStringWithCanonicalMapping) else { return false }
        let folded = trimmed.folding(options: [.caseInsensitive, .widthInsensitive], locale: nil)
            .precomposedStringWithCanonicalMapping
        // A comma may only follow a wake word or filler ("Hey Haejo, open Notes"); "open Notes, close
        // Chrome" is two commands in one line and stays manual.
        for clause in folded.split(separator: ",", omittingEmptySubsequences: false).dropLast()
        where !words(String(clause)).allSatisfy({ quickLeadIns.contains($0) }) {
            return false
        }
        let spokenWords = words(folded)
        guard !spokenWords.isEmpty, spokenWords.count <= quickMaxWords else { return false }
        if quickDenied(spokenWords) { return false }
        let compact = spokenWords.joined()
        if compact.unicodeScalars.contains(where: isHangul) { return quickKorean(compact) }
        return quickEnglish(spokenWords)
    }

    private static let quickMaxLength = 80
    private static let quickMaxWords = 14

    /// Words that may stand alone before a comma in a quick task.
    private static let quickLeadIns: Set<String> = ["hey", "hi", "ok", "okay", "haejo", "please", "so", "um", "uh",
                                                    "해조야", "해조", "음", "어", "자"]

    /// Only Hangul syllables, ASCII letters and digits, single ASCII spaces and commas between words, an
    /// apostrophe inside a Latin word ("let's") and closing marks at the very end. Quotes, brackets,
    /// slashes, dots inside the line (URLs, file names, 3.5), jamo, look-alike scripts and other spaces
    /// all keep the line manual.
    private static func quickPlain(_ text: String) -> Bool {
        let characters = Array(text)
        var end = characters.count
        while end > 0, [".", "!", "?", "~", "…"].contains(characters[end - 1]) { end -= 1 }
        guard end > 0, characters.count - end <= 3 else { return false }
        for index in 0..<end {
            let character = characters[index]
            let previous: Character? = index > 0 ? characters[index - 1] : nil
            let next: Character? = index + 1 < end ? characters[index + 1] : nil
            switch character {
            case " ":
                if previous == nil || previous == " " { return false }
            case ",":
                guard let previous, previous != " ", previous != ",", next == " " else { return false }
            case "'":
                guard let previous, let next, previous.isASCII, previous.isLetter, next.isASCII, next.isLetter
                else { return false }
            default:
                guard character.unicodeScalars.count == 1, let scalar = character.unicodeScalars.first else {
                    return false
                }
                let asciiLetterOrDigit = scalar.isASCII && (character.isLetter || character.isNumber)
                guard asciiLetterOrDigit || (0xAC00...0xD7A3).contains(scalar.value) else { return false }
            }
        }
        return true
    }

    // MARK: Quick task — shared deny vocabulary

    /// Matched inside the compact text (letters and digits only), so STT spacing cannot split them.
    private static let quickDeniedKo = [
        // communication, public or sharing
        "메일", "메시지", "문자", "카톡", "카카오", "슬랙", "디엠", "댓글", "게시", "공유", "공개", "트위터", "인스타",
        "페이스북", "채팅", "단톡", "답장", "회신", "전달", "에게", "한테", "외부",
        // private data, accounts, money
        "연락처", "사진", "앨범", "카메라", "마이크", "녹음", "녹화", "위치", "개인", "키체인", "암호", "계정", "은행",
        "지갑", "결제", "카드", "송금", "비밀", "클립보드", "번호", "전화", "생일",
        // system, commands, automation, installs, links
        "터미널", "스크립트", "셸", "쉘", "명령", "커맨드", "콘솔", "실행", "관리자", "권한", "시스템", "보안", "루트",
        "단축어", "오토메이터", "워크플로", "다운", "첨부", "앱스토어", "업데이트", "링크", "주소", "사이트", "버튼",
        "단추",
        // bulk, overwrite, hidden, repeated
        "덮어", "원본", "대체", "숨김", "숨겨", "숨은", "몰래", "전체", "전부", "모두", "모든", "일괄", "반복", "자동",
        "매일",
        // vague objects
        "그거", "저거", "그것", "저것", "아무", "알아서", "적당히", "마음대로", "뭐든",
    ]

    /// Whole Latin words (after spelled letters are rejoined: "t e r m i n a l").
    private static let quickDeniedEn: Set<String> = [
        "email", "emails", "mail", "gmail", "message", "messages", "messenger", "imessage", "sms", "dm", "chat",
        "slack", "discord", "whatsapp", "tweet", "twitter", "comment", "comments", "post", "reply", "share",
        "public", "publish", "contact", "contacts", "photo", "photos", "camera", "microphone", "mic", "location",
        "private", "privacy", "keychain", "account", "accounts", "bank", "wallet", "payment", "card", "money",
        "number", "numbers", "phone", "address", "birthday",
        "terminal", "script", "scripts", "shell", "command", "commands", "console", "cli", "admin", "root",
        "permission", "permissions", "security", "system", "automator", "shortcut", "shortcuts", "workflow",
        "download", "downloads", "attachment", "installer", "update", "link", "links", "url", "website", "site",
        "dot", "com", "button", "buttons", "clipboard", "overwrite", "replace", "original", "hidden", "secretly",
        "all", "every", "everything", "entire", "each", "bulk", "repeat", "daily", "automatically",
        "something", "anything", "whatever", "stuff", "somewhere", "everyone", "anyone", "someone",
    ]

    private static func quickDenied(_ spokenWords: [String]) -> Bool {
        let compact = spokenWords.joined()
        if quickDeniedKo.contains(where: { compact.contains($0) }) { return true }
        if spokenWords.contains("다") || spokenWords.contains("싹") { return true }
        // Latin words split from Hangul particles ("Terminal을" -> "terminal"), spelled letters rejoined.
        var latin: [String] = []
        for word in spokenWords {
            var current = ""
            for character in word {
                if character.isASCII, character.isLetter { current.append(character); continue }
                if !current.isEmpty { latin.append(current); current = "" }
            }
            if !current.isEmpty { latin.append(current) }
        }
        if latin.contains(where: { quickDeniedEn.contains($0) }) { return true }
        var spelled = ""
        for token in latin + [""] {
            if token.count == 1 { spelled += token; continue }
            if spelled.count > 1, quickDeniedEn.contains(spelled) { return true }
            spelled = ""
        }
        // Long numbers (codes, amounts, phone fragments) are never a quick task.
        var run = 0
        for character in compact {
            run = character.isNumber ? run + 1 : 0
            if run > 4 { return true }
        }
        return false
    }

    // MARK: Quick task — Korean

    /// A polite or casual request ending is required; a bare "열어" may be overheard, not asked.
    private static let quickEndingsKo = ["주시겠어요", "주실래요", "주십시오", "주세요", "줄래요", "줄래", "줘요", "줘"]

    /// The final verb, longest first. No 눌러/클릭/보내/삭제/저장/바꿔/입력/붙여/닫아/켜/꺼: those stay manual.
    private static let quickVerbsKo = [
        "새로고침해", "스크롤해", "북마크해", "넘어가", "이동해", "복사해", "작성해", "생성해", "선택해", "정렬해",
        "수정해", "만들어", "열어", "띄워", "넘겨", "고쳐",
    ]

    /// A second clause, a condition or an alternative ("요약하고", "열리면", "또는") before the verb.
    private static let quickJoinersKo = ["하고", "해서", "하면", "되면", "으면", "한후", "한뒤", "한다음", "다음에",
                                         "그리고", "그러고", "또는", "아니면", "거나", "및", "때"]

    private static let quickDefectsKo = ["오타", "오탈자", "맞춤법", "띄어쓰기", "문법", "철자", "들여쓰기"]

    /// Any other verb form inside the object ("크롬 닫아 메모 앱 열어 줘", "요약해 새 문서 만들어 줘") is a
    /// second clause spoken without a connective. One-syllable forms are skipped (they occur in nouns).
    private static let quickOtherVerbsKo: [String] = (actionFormsKo + sensitiveFormsKo).filter { $0.count >= 2 }
        + readOnlyFormsKo.filter { $0.count >= 2 && $0.hasSuffix("해") }
        + ["알려", "가르쳐", "찾아", "읽어", "보여", "짚어", "풀어", "살펴", "골라", "추려", "뽑아", "세어", "알아봐"]

    private static let quickVagueKo: Set<String> = ["이거", "이것", "여기", "거기", "저기", "이", "그", "저"]

    private static func quickKorean(_ compact: String) -> Bool {
        var body = Substring(compact)
        for prefix in ["해조야", "해조"] where body.hasPrefix(prefix) { body = body.dropFirst(prefix.count); break }
        guard let ending = quickEndingsKo.first(where: { body.hasSuffix($0) }) else { return false }
        var stem = body.dropLast(ending.count)
        if stem.hasSuffix("좀") { stem = stem.dropLast() }
        guard let verb = quickVerbsKo.first(where: { stem.hasSuffix($0) }) else { return false }
        var object = stem.dropLast(verb.count)
        if object.hasSuffix("좀") { object = object.dropLast() }
        if quickJoinersKo.contains(where: { object.contains($0) }) { return false }
        if quickOtherVerbsKo.contains(where: { object.contains($0) }) { return false }
        // 고쳐/수정해 only for a named small defect ("오타", "맞춤법"), never "코드 고쳐 줘".
        if verb == "고쳐" || verb == "수정해", !quickDefectsKo.contains(where: { object.contains($0) }) {
            return false
        }
        // A concrete object: not empty, not only a pronoun or a place word plus a particle.
        var bare = object
        for particle in ["으로", "에서", "을", "를", "로", "에", "은", "는", "이", "가"] where bare.hasSuffix(particle) {
            bare = bare.dropLast(particle.count)
            break
        }
        return !bare.isEmpty && !quickVagueKo.contains(String(bare))
    }

    // MARK: Quick task — English

    private static let quickVerbsEn: Set<String> = [
        "open", "go", "navigate", "scroll", "switch", "move", "copy", "fix", "create", "make", "refresh", "reload",
        "select", "sort", "bookmark", "zoom",
    ]

    /// "go", "move" and "switch" only navigate ("go to the next tab", "move down"), never move a thing.
    private static let quickDirectionsEn: Set<String> = ["to", "down", "up", "back", "forward", "left", "right"]

    private static let quickJoinersEn: Set<String> = ["and", "then", "also", "after", "before", "plus", "while", "if",
                                                      "when", "unless", "until", "or", "but", "so", "because", "once"]

    private static let quickDefectsEn: Set<String> = ["typo", "typos", "spelling", "grammar", "punctuation",
                                                      "indentation", "capitalization"]

    private static let quickVagueEn: Set<String> = ["it", "that", "this", "these", "those", "them", "here", "there",
                                                    "one", "thing", "things"]

    private static func quickEnglish(_ spokenWords: [String]) -> Bool {
        var rest = spokenWords[...]
        while let first = rest.first, ["hey", "hi", "ok", "okay", "haejo", "please", "just", "now"].contains(first) {
            rest = rest.dropFirst()
        }
        for preface in [["can", "you"], ["could", "you"], ["would", "you"], ["will", "you"], ["lets"]]
        where rest.starts(with: preface) {
            rest = rest.dropFirst(preface.count)
            break
        }
        while rest.first == "please" || rest.first == "just" { rest = rest.dropFirst() }
        while let last = rest.last, ["please", "now"].contains(last) { rest = rest.dropLast() }
        if rest.count > 2, rest.suffix(2).elementsEqual(["for", "me"]) { rest = rest.dropLast(2) }
        guard let verb = rest.first, quickVerbsEn.contains(verb) else { return false }
        let object = Array(rest.dropFirst())
        guard let head = object.first else { return false }
        if object.contains(where: { quickJoinersEn.contains($0) }) { return false }
        // A second command verb without a connective ("open Notes close Chrome"); a noun after a
        // determiner ("create a new note", "open the save dialog") is not one.
        for (index, word) in object.enumerated() {
            let kind = kindEn(word)
            guard kind == .action || kind == .sensitive else { continue }
            let previous = index > 0 ? object[index - 1] : verb
            if !["a", "an", "the", "new", "my", "this", "that", "your", "our"].contains(previous) { return false }
        }
        if ["go", "move", "switch"].contains(verb), !quickDirectionsEn.contains(head) { return false }
        if verb == "make", !["a", "an", "new"].contains(head) { return false }
        // "open notes to record ...": a purpose clause carries a second action.
        for (index, word) in object.enumerated() where word == "to" && index > 0 {
            if index + 1 < object.count, kindEn(object[index + 1]) != .unknown { return false }
        }
        if verb == "zoom" { return object == ["in"] || object == ["out"] }
        // "fix" only for a named small defect ("fix the typo in the README"), never "fix the code".
        if verb == "fix", !object.contains(where: { quickDefectsEn.contains($0) }) { return false }
        let concrete = object.filter { !["the", "a", "an", "to", "on", "in", "my", "of"].contains($0) }
        guard !concrete.isEmpty else { return false }
        return !concrete.allSatisfy { quickVagueEn.contains($0) }
    }
}
