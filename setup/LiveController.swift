import AppKit
import CoreGraphics

// Haejo Live panel: one pinned target window, press-and-hold speech or typed
// text, one confirmation card at a time, and a stop that is always there.
//
// The pure parts (target picking, won formatting, card validation and the
// LiveSession state machine) take no AppKit state, so tests drive them with
// stub channel/speech/overlay objects. LiveController is the AppKit shell.
//
// Nothing here reads screen pixels, window titles or Accessibility, posts
// events, watches keys outside Haejo or launches processes; LiveChannel owns
// the launcher.

// MARK: Palette (same values as setup/main.swift)

private func liveAdaptive(_ light: NSColor, _ dark: NSColor) -> NSColor {
    NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light }
}
private let liveCoral = NSColor(srgbRed: 250/255, green: 107/255, blue: 59/255, alpha: 1)
private let liveInk = NSColor(srgbRed: 27/255, green: 33/255, blue: 28/255, alpha: 1)
private let liveCanvas = liveAdaptive(NSColor(srgbRed: 246/255, green: 244/255, blue: 237/255, alpha: 1),
                                      NSColor(srgbRed: 0.09, green: 0.11, blue: 0.095, alpha: 1))
private let liveMuted = liveAdaptive(NSColor(srgbRed: 0.30, green: 0.33, blue: 0.31, alpha: 1),
                                     NSColor(srgbRed: 0.77, green: 0.80, blue: 0.78, alpha: 1))
private let liveSuccess = liveAdaptive(NSColor(srgbRed: 0.12, green: 0.40, blue: 0.23, alpha: 1),
                                       NSColor(srgbRed: 0.48, green: 0.86, blue: 0.60, alpha: 1))
private let liveWarning = liveAdaptive(NSColor(srgbRed: 0.62, green: 0.22, blue: 0.05, alpha: 1),
                                       NSColor(srgbRed: 1.0, green: 0.66, blue: 0.52, alpha: 1))
private let liveCardFill = liveAdaptive(NSColor(srgbRed: 1, green: 0.94, blue: 0.89, alpha: 1),
                                        NSColor(srgbRed: 0.25, green: 0.17, blue: 0.12, alpha: 1))
/// Coral as text: 5.8:1 on the light canvas, 8.1:1 on the dark one.
private let liveAccentText = liveAdaptive(NSColor(srgbRed: 168/255, green: 58/255, blue: 16/255, alpha: 1),
                                          NSColor(srgbRed: 1, green: 150/255, blue: 110/255, alpha: 1))
/// Coral as a control edge: at least 3:1 on canvas and card in both themes.
private let liveCoralLine = liveAdaptive(NSColor(srgbRed: 196/255, green: 74/255, blue: 30/255, alpha: 1), liveCoral)
/// Status chip tints, laid over the canvas.
private let liveChipNeutral = liveAdaptive(NSColor(white: 0, alpha: 0.06), NSColor(white: 1, alpha: 0.08))
private let liveChipAccent = liveAdaptive(liveCoral.withAlphaComponent(0.16), liveCoral.withAlphaComponent(0.22))
private let liveChipSuccess = liveAdaptive(NSColor(srgbRed: 0.12, green: 0.40, blue: 0.23, alpha: 0.12),
                                           NSColor(srgbRed: 0.48, green: 0.86, blue: 0.60, alpha: 0.16))
private let liveChipWarning = liveAdaptive(NSColor(srgbRed: 0.62, green: 0.22, blue: 0.05, alpha: 0.12),
                                           NSColor(srgbRed: 1.0, green: 0.66, blue: 0.52, alpha: 0.16))
/// A card button that is not armed yet: a pale coral well, full-contrast text.
private let liveLockFill = liveAdaptive(liveCoral.withAlphaComponent(0.14), liveCoral.withAlphaComponent(0.18))

// MARK: Target

/// One window of one app, fixed when the person opens or re-pins Live.
struct LiveTarget: Equatable {
    let bundle: String
    let pid: pid_t
    let windowID: CGWindowID
    let frame: CGRect       // Quartz global points, y down
    let name: String        // display only, never sent anywhere

    func sameWindow(as other: LiveTarget) -> Bool {
        bundle == other.bundle && pid == other.pid && windowID == other.windowID
    }
}

struct LiveFrontApp: Equatable {
    let pid: pid_t
    let bundle: String?
    let name: String?
    let regular: Bool
}

enum LiveTargetIssue: String, Error, Equatable {
    case noFrontApp, ownApp, notRegular, invalidBundle, noWindow, covered, tooSmall, invalidGeometry
    case changed, gone, spaceChanged, appChanged, expired
}

enum LiveTargetPicker {
    static let bundleLimit = 255
    static let nameLimit = 60
    static let minimumSize = CGSize(width: 160, height: 100)
    static let maximumCoordinate: CGFloat = 100_000

    /// Canonical ASCII bundle identifier: [A-Za-z0-9.-], bounded, no empty part.
    static func isCanonicalBundle(_ bundle: String) -> Bool {
        let bytes = Array(bundle.utf8)
        guard (1...bundleLimit).contains(bytes.count) else { return false }
        guard bytes.allSatisfy({ ($0 >= 0x30 && $0 <= 0x39) || ($0 >= 0x41 && $0 <= 0x5A) ||
                                 ($0 >= 0x61 && $0 <= 0x7A) || $0 == 0x2E || $0 == 0x2D }) else { return false }
        return bundle.split(separator: ".", omittingEmptySubsequences: false).allSatisfy { !$0.isEmpty }
    }

    /// The frontmost regular app's topmost visible normal-layer window, read
    /// from CGWindowList bounds only (front to back, no titles, no pixels).
    /// Fails closed when any other app's window is above it.
    static func pick(front: LiveFrontApp?, ownPID: pid_t, windows: [[String: Any]]) -> Result<LiveTarget, LiveTargetIssue> {
        guard let front, front.pid > 0 else { return .failure(.noFrontApp) }
        guard front.pid != ownPID else { return .failure(.ownApp) }
        guard front.regular else { return .failure(.notRegular) }
        guard let bundle = front.bundle, isCanonicalBundle(bundle) else { return .failure(.invalidBundle) }
        for row in windows {
            guard let pid = integer(row[kCGWindowOwnerPID as String]),
                  let layer = integer(row[kCGWindowLayer as String]) else { continue }
            if pid == Int(ownPID) || layer != 0 { continue }
            if let alpha = (row[kCGWindowAlpha as String] as? NSNumber)?.doubleValue, alpha < 0.01 { continue }
            if let onscreen = row[kCGWindowIsOnscreen as String] as? Bool, !onscreen { continue }
            let bounds = rect(row[kCGWindowBounds as String])
            let isFront = pid == Int(front.pid)
            guard let bounds else {
                if isFront { return .failure(.invalidGeometry) }
                continue
            }
            // Slivers from other apps (zero-size helpers) cannot cover anything.
            if !isFront && (bounds.width < 2 || bounds.height < 2) { continue }
            guard isFront else { return .failure(.covered) }
            guard let number = integer(row[kCGWindowNumber as String]), number > 0, number <= Int(UInt32.max) else {
                return .failure(.invalidGeometry)
            }
            guard bounds.width >= minimumSize.width, bounds.height >= minimumSize.height else {
                return .failure(.tooSmall)
            }
            return .success(LiveTarget(bundle: bundle, pid: front.pid, windowID: CGWindowID(number),
                                       frame: bounds, name: displayName(front.name, fallback: bundle)))
        }
        return .failure(.noWindow)
    }

    static func displayName(_ name: String?, fallback: String) -> String {
        let cleaned = LiveText.display(name ?? "", limit: nameLimit)
        return cleaned.isEmpty ? fallback : cleaned
    }

    private static func integer(_ value: Any?) -> Int? {
        guard let number = value as? NSNumber else { return nil }
        let double = number.doubleValue
        guard double.isFinite, double == double.rounded(), abs(double) < 1e15 else { return nil }
        return number.intValue
    }

    private static func rect(_ value: Any?) -> CGRect? {
        guard let dictionary = value as? NSDictionary,
              let rect = CGRect(dictionaryRepresentation: dictionary as CFDictionary) else { return nil }
        let values = [rect.origin.x, rect.origin.y, rect.width, rect.height]
        guard values.allSatisfy({ $0.isFinite && abs($0) <= maximumCoordinate }),
              rect.width > 0, rect.height > 0 else { return nil }
        return rect
    }
}

// MARK: Text and numbers

enum LiveText {
    /// The classifier's own bound (haejo/live_intent.py MAX_TEXT_CHARS), in
    /// Unicode scalars like Python's len(). Longer input is refused, never cut.
    static let inputLimit = 200

    enum Problem: Error, Equatable { case empty, tooLong, malformed }

    /// Control, format (bidi, zero-width), private-use or unassigned scalars
    /// make the whole text unusable as an instruction.
    static func isMalformed(_ text: String) -> Bool {
        text.unicodeScalars.contains { scalar in
            if scalar == "\t" || scalar == "\n" || scalar == "\r" { return false }
            if CharacterSet.controlCharacters.contains(scalar) { return true }
            switch scalar.properties.generalCategory {
            case .format, .privateUse, .surrogate, .unassigned, .lineSeparator, .paragraphSeparator: return true
            default: return false
            }
        }
    }

    /// One line for display: no control characters, collapsed spaces, bounded.
    static func display(_ text: String, limit: Int) -> String {
        var scalars = String.UnicodeScalarView()
        var lastSpace = true
        for scalar in text.unicodeScalars {
            let space = CharacterSet.whitespacesAndNewlines.contains(scalar)
            if space || CharacterSet.controlCharacters.contains(scalar) || scalar.properties.generalCategory == .format {
                if !lastSpace { scalars.append(" ") }
                lastSpace = true
            } else {
                scalars.append(scalar); lastSpace = false
            }
        }
        var result = String(scalars).trimmingCharacters(in: .whitespaces)
        if result.count > limit { result = String(result.prefix(max(0, limit - 1))) + "…" }
        return result
    }

    /// Text that may be sent as a final instruction. Only surrounding and
    /// repeated whitespace is normalised; anything else wrong refuses it.
    static func check(_ text: String) -> Result<String, Problem> {
        guard !isMalformed(text) else { return .failure(.malformed) }
        let cleaned = display(text, limit: Int.max)
        guard !cleaned.isEmpty else { return .failure(.empty) }
        guard cleaned.unicodeScalars.count <= inputLimit else { return .failure(.tooLong) }
        return .success(cleaned)
    }

    static func input(_ text: String) -> String? {
        if case .success(let clean) = check(text) { return clean }
        return nil
    }

    /// Longest final the agent panel may review instead (same scalar count),
    /// never sent to the runtime and never cut.
    static let reviewLimit = 2000

    /// A final past `inputLimit` that is otherwise clean, whole, up to
    /// `reviewLimit`; nil for anything else (malformed, empty, short or longer).
    static func reviewInput(_ text: String) -> String? {
        guard case .failure(.tooLong) = check(text) else { return nil }
        let cleaned = display(text, limit: Int.max)
        guard (inputLimit + 1...reviewLimit).contains(cleaned.unicodeScalars.count) else { return nil }
        return cleaned
    }

    /// Exactly haejo/live_intent.py's _STOP: whole utterances that mean "stop".
    static let stopWords: Set<String> = ["멈춰", "멈춰줘", "멈춰요", "멈춰주세요", "그만", "그만해", "그만해줘", "그만해요",
                                         "그만해주세요", "중지", "중지해", "중지해줘", "정지", "정지해", "정지해줘",
                                         "중단", "중단해", "중단해줘", "중단해주세요", "스톱", "stop", "잠깐멈춰"]

    /// A final that is nothing but one stop word. Stricter than the runtime's
    /// classifier on purpose: NFKC, spaces removed, only trailing "." or "!"
    /// dropped, ASCII lowercased. Anything else (a question, quotes, a second
    /// phrase, a negation) is false and goes to the runtime as before.
    static func isExactStop(_ text: String) -> Bool {
        guard case .success(let clean) = check(text) else { return false }
        var compact = String(String.UnicodeScalarView(clean.precomposedStringWithCompatibilityMapping.unicodeScalars
            .filter { !CharacterSet.whitespacesAndNewlines.contains($0) }
            .map { (0x41...0x5A).contains($0.value) ? Unicode.Scalar($0.value + 0x20)! : $0 }))
        while let last = compact.last, last == "." || last == "!" { compact.removeLast() }
        return stopWords.contains(compact)
    }
}

enum LiveFormat {
    /// "1,234,000" with fixed grouping, independent of the Mac's locale.
    static func grouped(_ value: Int) -> String {
        let digits = String(value.magnitude)
        var out = ""
        for (index, character) in digits.enumerated() {
            if index > 0 && (digits.count - index) % 3 == 0 { out.append(",") }
            out.append(character)
        }
        return (value < 0 ? "-" : "") + out
    }

    static func won(_ value: Int) -> String { grouped(value) + "원" }
}

// MARK: Card

/// The one confirmation a single final directive may offer. Every card names
/// its field (label), an optional row, and a positive planned amount; a
/// change also shows the current value. Anything less is refused.
struct LiveCard: Equatable {
    static let maximumAmount = 999_999_999_999   // 12 ASCII digits
    static let labelLimit = 120                  // live_runtime MAX_LABEL
    static let rowLimit = 10_000
    /// Submission exists only for the local expense fixture in Safari.
    static let submitBundle = "com.apple.Safari"
    static let reasons: [String: Set<String>] = [
        "set_amount": ["awaiting_confirmation"],
        "submit": ["awaiting_demo_submit"],
        "flow": ["awaiting_flow_confirmation"],
    ]

    /// What the card would change: a field's amount, or one vertical scroll.
    /// The two never share a value, so a scroll can never read as money.
    enum Payload: Equatable {
        case money(label: String, amount: Int, previous: Int?, row: Int?)
        case scroll(LiveScrollPlan)
    }

    static let scrollReason = "awaiting_scroll_confirmation"

    let token: String
    let kind: String
    let payload: Payload
    let shownAt: TimeInterval

    var label: String? { if case .money(let label, _, _, _) = payload { return label }; return nil }
    var amount: Int? { if case .money(_, let amount, _, _) = payload { return amount }; return nil }
    var previous: Int? { if case .money(_, _, let previous, _) = payload { return previous }; return nil }
    var row: Int? { if case .money(_, _, _, let row) = payload { return row }; return nil }
    var scroll: LiveScrollPlan? { if case .scroll(let plan) = payload { return plan }; return nil }

    static func isToken(_ token: String) -> Bool {
        token.utf8.count == 32 && token.utf8.allSatisfy { ($0 >= 0x30 && $0 <= 0x39) || ($0 >= 0x61 && $0 <= 0x66) }
    }

    init?(_ reply: LiveReply, now: TimeInterval, targetBundle: String) {
        guard reply.state == "confirm", let token = reply.token, Self.isToken(token) else { return nil }
        if reply.kind == "scroll" {
            // Exactly the scroll card's keys: a direction and two positions, the
            // window and the area. Nothing of a field, amount, row or badge.
            guard reply.reason == Self.scrollReason, reply.label == nil, reply.amount == nil, reply.previous == nil,
                  reply.row == nil, reply.number == nil, reply.reference == nil,
                  reply.windowFrame != nil, reply.targetFrame != nil,
                  let plan = LiveScrollPlan(direction: reply.direction, from: reply.scrollFrom, to: reply.scrollTo)
            else { return nil }
            self.token = token
            kind = "scroll"
            payload = .scroll(plan)
            shownAt = now
            return
        }
        // A money card never carries a move.
        guard reply.direction == nil, reply.scrollFrom == nil, reply.scrollTo == nil,
              let kind = reply.kind, let reasons = Self.reasons[kind], reasons.contains(reply.reason) else { return nil }
        guard let raw = reply.label, !LiveText.isMalformed(raw), raw.unicodeScalars.count <= Self.labelLimit else { return nil }
        let label = LiveText.display(raw, limit: Self.labelLimit)
        guard !label.isEmpty else { return nil }
        guard let amount = reply.amount, (1...Self.maximumAmount).contains(amount) else { return nil }
        if let previous = reply.previous, !(0...Self.maximumAmount).contains(previous) { return nil }
        if let row = reply.row, !(1...Self.rowLimit).contains(row) { return nil }
        switch kind {
        case "set_amount":
            guard reply.previous != amount else { return nil }
        case "flow":
            guard let previous = reply.previous, previous != amount else { return nil }
        case "submit":
            guard targetBundle == Self.submitBundle, reply.previous == nil || reply.previous == amount else { return nil }
        default:
            return nil
        }
        self.token = token
        self.kind = kind
        payload = .money(label: label, amount: amount, previous: kind == "submit" ? nil : reply.previous, row: reply.row)
        shownAt = now
    }

    var title: String {
        switch payload {
        case .scroll: return "스크롤 확인"
        case .money:
            switch kind {
            case "submit": return "제출 확인 · 로컬 테스트 페이지 전용"
            case "flow": return "저장된 Flow 실행 확인"
            default: return "금액 입력 확인"
            }
        }
    }

    var buttonTitle: String {
        switch payload {
        case .scroll: return "스크롤하기"
        case .money:
            switch kind {
            case "submit": return "제출하기"
            case "flow": return "Flow 실행"
            default: return "이 금액 입력"
            }
        }
    }

    var subject: String {
        switch payload {
        case .scroll(let plan): return "\(plan.words) · 이 창의 세로 스크롤 영역"
        case .money(let label, _, _, let row): return row.map { "\(label) · \($0)번째 줄" } ?? label
        }
    }

    var change: String {
        switch payload {
        case .scroll(let plan):
            return "현재 \(LiveScrollPlan.percent(plan.from))  →  변경 \(LiveScrollPlan.percent(plan.to))"
        case .money(_, let amount, let previous, _):
            if kind == "submit" { return "제출할 금액 \(LiveFormat.won(amount))" }
            let current = previous.map { LiveFormat.won($0) } ?? "빈 칸"
            return "현재 \(current)  →  변경 \(LiveFormat.won(amount))"
        }
    }

    /// What VoiceOver reads for the change, in words.
    var spokenChange: String {
        guard let plan = scroll else { return change }
        return "세로 스크롤 위치를 \(LiveScrollPlan.percent(plan.from))에서 \(LiveScrollPlan.percent(plan.to))로 옮깁니다"
    }

    /// How the card is approved and its whole lifetime (LiveSession.cardLifetime,
    /// tests keep them equal). The lock line under it counts the seconds left,
    /// so the note never claims a deadline of its own ("30초 뒤") that the
    /// countdown would contradict; it names the total, true at any moment.
    var note: String {
        switch payload {
        case .scroll:
            return "마우스로 직접 눌러야 한 번 실행돼요. 음성·키보드로는 실행되지 않아요. 승인 시간은 30초예요. "
                + "위치는 세로 스크롤 막대 기준이에요. 0%가 맨 위, 100%가 맨 아래예요."
        case .money:
            if kind == "submit" {
                return "이 Mac의 로컬 테스트 경비 페이지(127.0.0.1)에서만 제출해요. 제출 결과는 Haejo가 확인하지 않아요. "
                    + "마우스로 직접 눌러야 실행돼요. 승인 시간은 30초예요."
            }
            return "마우스로 직접 눌러야 한 번 실행돼요. 음성·키보드로는 실행되지 않아요. 승인 시간은 30초예요."
        }
    }

    /// From this many whole seconds left the card's line reads as a warning.
    static let urgentSeconds = 10

    /// The card's one-line lock and countdown, under the note. `remaining` is
    /// LiveSession.cardRemainingSeconds; display only, it never moves a deadline.
    static func lockLine(armed: Bool, remaining: Int?) -> String {
        guard armed else { return remaining.map { "잠시 잠겨 있어요 · \($0)초 남음" } ?? "잠시 잠겨 있어요" }
        return remaining.map { "\($0)초 남음 · 새로 말하거나 입력하면 이 카드는 취소돼요" } ?? "새로 말하거나 입력하면 이 카드는 취소돼요"
    }

    /// The armed countdown's last seconds; a locked or ended card never is.
    static func lockUrgent(armed: Bool, remaining: Int?) -> Bool {
        guard armed, let remaining else { return false }
        return remaining <= urgentSeconds
    }
}

// MARK: Scroll

/// One vertical scroll of the window's main area, in integer thousandths of
/// its bar: 0 is the top, 1000 the bottom, a small step is 100 (10%p, not a
/// page). Its own type: no field, label, amount or row.
struct LiveScrollPlan: Equatable {
    enum Direction: String, CaseIterable, Equatable { case top, bottom, up, down }
    static let step = 100
    static let maximum = 1000

    let direction: Direction
    let from: Int
    let to: Int

    /// The one position a direction leads to from `from`; nil when out of
    /// range or already there (an end stops without a card).
    static func target(_ direction: Direction, from: Int) -> Int? {
        guard (0...maximum).contains(from) else { return nil }
        let to: Int
        switch direction {
        case .top: to = 0
        case .bottom: to = maximum
        case .up: to = max(from - step, 0)
        case .down: to = min(from + step, maximum)
        }
        return to == from ? nil : to
    }

    /// A plan only when `to` is exactly what `direction` gives from `from`.
    init?(direction raw: String?, from: Int?, to: Int?) {
        guard let raw, let direction = Direction(rawValue: raw), let from, let to,
              let expected = Self.target(direction, from: from), expected == to else { return nil }
        self.direction = direction
        self.from = from
        self.to = to
    }

    /// "42%" or "42.5%": thousandths as a percentage, one decimal only when needed.
    static func percent(_ value: Int) -> String {
        let clamped = min(max(value, 0), maximum)
        return clamped % 10 == 0 ? "\(clamped / 10)%" : "\(clamped / 10).\(clamped % 10)%"
    }

    var words: String {
        switch direction {
        case .top: return "맨 위로"
        case .bottom: return "맨 아래로"
        case .up: return "위로 조금"
        case .down: return "아래로 조금"
        }
    }

    /// Up-going (top, up) or down-going (bottom, down).
    var goesUp: Bool { direction == .top || direction == .up }
    /// To an end (top, bottom) rather than a small step.
    var toEnd: Bool { direction == .top || direction == .bottom }
}

/// The exact scroll finals of haejo/live_intent.py (_SCROLL_KO, _SCROLL_EN),
/// matched no looser: the text may hold only Hangul syllables, ASCII letters,
/// spaces and one final period. Anything else is not a scroll here.
enum LiveScrollGrammar {
    static let endings = ["스크롤해줘", "스크롤해주세요"]
    static let korean: [String: LiveScrollPlan.Direction] = {
        var table: [String: LiveScrollPlan.Direction] = [:]
        for end in endings + ["가줘", "가주세요"] {
            table["맨위로" + end] = .top
            table["맨아래로" + end] = .bottom
        }
        for end in endings {
            for body in ["위로조금", "조금위로"] { table[body + end] = .up }
            for body in ["아래로조금", "조금아래로"] { table[body + end] = .down }
        }
        return table
    }()
    static let english: [String: LiveScrollPlan.Direction] = [
        "scroll to the top": .top, "scroll to the bottom": .bottom,
        "scroll up a little": .up, "scroll down a little": .down,
    ]

    static func direction(of text: String) -> LiveScrollPlan.Direction? {
        var raw = Array(text.precomposedStringWithCompatibilityMapping.trimmingCharacters(in: .whitespacesAndNewlines)
            .unicodeScalars)
        if raw.last == "." { raw.removeLast() }
        guard !raw.isEmpty, raw.allSatisfy({ (0xAC00...0xD7A3).contains($0.value) || $0 == " "
                                              || (0x41...0x5A).contains($0.value) || (0x61...0x7A).contains($0.value) })
        else { return nil }
        let lowered = String(String.UnicodeScalarView(raw.map {
            (0x41...0x5A).contains($0.value) ? Unicode.Scalar($0.value + 0x20)! : $0
        }))
        let spaced = lowered.split(separator: " ").joined(separator: " ")
        return korean[spaced.replacingOccurrences(of: " ", with: "")] ?? english[spaced]
    }

    /// Words a partial may carry that bear on a scroll: its way, its extent,
    /// or a size this grammar never takes (numbers, percents, pages, "much").
    enum Sign: Equatable { case up, down, end, step, size }
    static func signs(in text: String) -> Set<Sign> {
        let compact = LiveVoiceCheck.compact(text).lowercased()
        var out = Set<Sign>()
        if compact.contains("아래") || compact.contains("밑") || compact.contains("down") || compact.contains("bottom") {
            out.insert(.down)
        }
        if compact.contains("위") || compact.contains("up") || compact.contains("top") { out.insert(.up) }
        if compact.contains("맨") || compact.contains("top") || compact.contains("bottom") { out.insert(.end) }
        if compact.contains("조금") || compact.contains("little") { out.insert(.step) }
        if compact.unicodeScalars.contains(where: { $0.properties.numericType != nil })
            || ["%", "퍼센트", "프로", "페이지", "page", "percent", "많이", "칸", "번"].contains(where: compact.contains) {
            out.insert(.size)
        }
        return out
    }
}

/// What a preview or located reply says, for local display only.
struct LivePreview: Equatable {
    let label: String?
    let amount: Int?
    let previous: Int?
    let row: Int?

    init(_ reply: LiveReply) {
        let label = reply.label.flatMap { LiveText.isMalformed($0) ? nil : LiveText.display($0, limit: LiveCard.labelLimit) }
        self.label = label?.isEmpty == false ? label : nil
        amount = reply.amount.flatMap { (0...LiveCard.maximumAmount).contains($0) ? $0 : nil }
        previous = reply.previous.flatMap { (0...LiveCard.maximumAmount).contains($0) ? $0 : nil }
        row = reply.row.flatMap { (1...LiveCard.rowLimit).contains($0) ? $0 : nil }
    }

    var isEmpty: Bool { label == nil && amount == nil && row == nil }

    var summary: String {
        var parts: [String] = []
        if let label { parts.append(label) }
        if let row { parts.append("\(row)번째 줄") }
        if let amount {
            parts.append(previous.map { "\(LiveFormat.won($0)) → \(LiveFormat.won(amount))" } ?? LiveFormat.won(amount))
        }
        return parts.joined(separator: " · ")
    }
}

// MARK: Survey

/// One read-only screen survey answer, for display only: how many visible
/// controls of each role, which roles can be named by ordinal, and for a
/// marked answer the role and the numbers the runtime marked. No names,
/// values, identities or rects are kept; the next directive reads afresh.
struct LiveSurvey: Equatable {
    /// The fixed role order of the wire.
    static let roles = ["button", "link", "search", "text", "checkbox", "radio", "popup"]
    static let maxCount = 200
    static let maxMarks = 12
    static let minSide = 4

    let counts: [String: Int]
    let ordered: [String]
    let markKind: String?
    /// Numbers the runtime marked, ascending; gaps are members it could not target.
    let requested: [Int]

    /// Re-checks the closed survey shape the channel already enforced.
    init?(_ reply: LiveReply) {
        guard reply.state == "surveyed", reply.kind == "survey",
              reply.token == nil, reply.label == nil, reply.amount == nil, reply.previous == nil, reply.row == nil,
              reply.number == nil, reply.reference == nil, reply.targetFrame == nil, reply.direction == nil,
              reply.scrollFrom == nil, reply.scrollTo == nil,
              let window = reply.windowFrame, window.width > 0, window.height > 0,
              let counts = reply.surveyCounts, Set(counts.keys) == Set(Self.roles),
              counts.values.allSatisfy({ (0...Self.maxCount).contains($0) }),
              let ordered = reply.surveyOrdered, ordered == Self.roles.filter(ordered.contains),
              Set(ordered).count == ordered.count, ordered.allSatisfy({ (counts[$0] ?? 0) > 0 })
        else { return nil }
        let marked = reply.reason == "survey_marked"
        guard marked || reply.reason == "survey_counted" else { return nil }
        guard marked else {
            guard reply.markKind == nil, reply.marks == nil else { return nil }
            self.init(counts: counts, ordered: ordered, markKind: nil, requested: [])
            return
        }
        guard let kind = reply.markKind, ordered.contains(kind), let rows = reply.marks,
              let highest = counts[kind].map({ min(Self.maxMarks, $0) }), (1...highest).contains(rows.count)
        else { return nil }
        var numbers: [Int] = []
        var rects: [CGRect] = []
        for row in rows {
            guard row.count == 5, (1...highest).contains(row[0]), row[0] > (numbers.last ?? 0),
                  row[3] >= Self.minSide, row[4] >= Self.minSide else { return nil }
            let rect = CGRect(x: row[1], y: row[2], width: row[3], height: row[4])
            guard window.contains(rect), !rects.contains(where: { $0.intersects(rect) }) else { return nil }
            numbers.append(row[0])
            rects.append(rect)
        }
        self.init(counts: counts, ordered: ordered, markKind: kind, requested: numbers)
    }

    private init(counts: [String: Int], ordered: [String], markKind: String?, requested: [Int]) {
        self.counts = counts
        self.ordered = ordered
        self.markKind = markKind
        self.requested = requested
    }

    /// The words a person can say for a role (each parses in haejo/live_intent.py).
    static func noun(_ role: String) -> String {
        switch role {
        case "button": return "버튼"
        case "link": return "링크"
        case "search": return "검색창"
        case "text": return "입력칸"
        case "checkbox": return "체크박스"
        case "radio": return "라디오 버튼"
        default: return "팝업 버튼"
        }
    }

    /// "첫 번째" … "열 번째", then "11번째", as the locate grammar takes them.
    static func ordinal(_ n: Int) -> String {
        let words = ["첫", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열"]
        return (1...10).contains(n) ? "\(words[n - 1]) 번째" : "\(n)번째"
    }

    /// 은 after a closing consonant, else 는.
    static func topic(_ word: String) -> String {
        guard let last = word.unicodeScalars.last, (0xAC00...0xD7A3).contains(last.value) else { return "는" }
        return (last.value - 0xAC00) % 28 == 0 ? "는" : "은"
    }

    /// "1번, 5번": every number whole, never a range or a "1 · 5" that reads as a ratio.
    static func numbers(_ list: [Int]) -> String { list.map { "\($0)번" }.joined(separator: ", ") }

    /// Roles with at least one member, in the fixed order. Never a sum.
    var present: [String] { Self.roles.filter { (counts[$0] ?? 0) > 0 } }
    var isEmpty: Bool { present.isEmpty }
    /// Present roles that cannot be named by ordinal now.
    var unordered: [String] { present.filter { !ordered.contains($0) } }

    /// "5개", or "200개 이상" at the runtime's cap (live_screen counts min(n, 200)).
    func count(_ role: String) -> String {
        let n = counts[role] ?? 0
        return n >= Self.maxCount ? "\(n)개 이상" : "\(n)개"
    }

    /// "버튼 5개 · 링크 2개 · 검색창 1개", each role on its own; "" when none.
    var countLine: String {
        present.map { "\(Self.noun($0)) \(count($0))" }.joined(separator: " · ")
    }

    var spokenCounts: String {
        present.map { "\(Self.noun($0)) \(count($0))" }.joined(separator: ", ")
    }

    /// Members of the marked role numbered by the runtime but never drawn
    /// because they could not be targeted (the gaps below the highest number).
    var gaps: [Int] {
        guard let top = requested.last else { return [] }
        return (1...top).filter { !requested.contains($0) }
    }

    /// The marked role has more members than ever get a number.
    var beyondMarks: Bool { markKind.map { (counts[$0] ?? 0) > Self.maxMarks } ?? false }
}

// MARK: Voice check

/// Why a spoken directive's card was withheld. Deny only: passing this check
/// never authorizes anything; the card and its button still decide.
enum LiveVoiceDoubt: String, Equatable {
    case unfinished      // the final has no explicit request ending
    case lostWords       // a negation or correction heard while speaking is gone from the final
    case amountChanged   // a complete amount heard while speaking differs from the final's
    case submitUnclear   // no explicit, un-negated submit request
    case correctionUnclear  // a spoken amount correction without two clear amounts
    case amountUnclear   // a spoken amount without a clear leading number, or unreadable
    case rowChanged      // the named row changed while speaking, or differs from the card
    case rowUnclear      // a row was named in a form that cannot be read safely
    case directionChanged   // a scroll's way or extent heard while speaking differs from the final's
    case scrollUnclear      // a scroll heard with a number, percent, page or other size
}

/// Minimal facts of one voice press, in RAM only: which marker words the
/// recogniser's own partials contained, every distinct complete won amount
/// any partial showed (a later partial never erases an earlier one), and the
/// final text. Nothing else is kept.
struct LiveVoiceEvidence: Equatable {
    static let amountLimit = 8

    private(set) var markers: Set<String> = []
    private(set) var partialAmounts: [Int] = []
    /// More distinct amounts than `amountLimit`, or a digit amount too large to
    /// hold, were heard; the press fails closed.
    private(set) var overflowed = false
    /// An amount was heard whose extent or value cannot be read without a guess.
    private(set) var unclear = false
    /// The one row any partial named, and whether partials named different rows.
    private(set) var row: Int?
    private(set) var rowConflict = false
    /// A row-shaped designation outside the supported grammar was heard.
    private(set) var rowUnclear = false
    /// Scroll way, extent and size words any partial carried (never erased).
    private(set) var scrollSigns: Set<LiveScrollGrammar.Sign> = []
    private(set) var final: String?

    mutating func notePartial(_ text: String) {
        let compact = LiveVoiceCheck.compact(text).lowercased()
        markers.formUnion(LiveVoiceCheck.markers.filter { compact.contains($0) })
        scrollSigns.formUnion(LiveScrollGrammar.signs(in: text))
        let scan = LiveVoiceCheck.scan(text)
        if scan.oversized { overflowed = true }
        // A unit-initial amount ("십오만 삼천 원", "천 원") may have lost its
        // first syllable; once heard, a later clear caption cannot undo that.
        if scan.unclear || scan.bare { unclear = true }
        noteRows(text)
        for amount in scan.amounts where !partialAmounts.contains(amount) {
            guard partialAmounts.count < Self.amountLimit else { overflowed = true; break }
            partialAmounts.append(amount)
        }
    }

    mutating func noteFinal(_ text: String) { final = text }

    mutating func noteRows(_ text: String) {
        let scan = LiveVoiceCheck.rowScan(text)
        if scan.unclear { rowUnclear = true }
        for heard in scan.rows {
            if let row, row != heard { rowConflict = true } else { row = heard }
        }
    }
}

/// Small deterministic rules over LiveVoiceEvidence; not a parser.
enum LiveVoiceCheck {
    /// Negation fragments and stop words as haejo/live_intent.py's _NEGATION and
    /// _STOP know them (plus 취소), matched on compact lowercased text.
    static let negations = ["지마", "지말", "지않", "않아", "않게", "안해", "안돼", "안되", "안바", "안넣", "안눌", "안적",
                            "못해", "말아", "금지", "취소", "그만", "멈춰", "중지", "정지", "중단", "스톱", "stop"]
    static let corrections = ["아니", "말고"]
    static var markers: [String] { negations + corrections }
    static let changeEndings = ["바꿔줘", "바꿔주세요", "바꿔", "바꿔요", "입력해줘", "입력해주세요", "입력해", "넣어줘",
                                "넣어주세요", "수정해줘", "수정해주세요", "변경해줘", "변경해주세요", "고쳐줘", "고쳐주세요",
                                "해줘", "해주세요"]
    /// "…아니 5만 원. 제출하지 마": a change whose submit is explicitly refused.
    static let changeWithoutSubmit = ["제출하지마", "제출하지마세요", "제출은하지마", "제출은하지마세요"]
    static let submitEndings = ["제출해줘", "제출해주세요", "제출해", "제출해요"]
    static let flowEndings = ["실행해줘", "실행해주세요", "실행해", "돌려줘"]

    /// No spaces or trailing punctuation, for ending and marker checks only.
    static func compact(_ text: String) -> String {
        var out = String(text.unicodeScalars.filter { !CharacterSet.whitespacesAndNewlines.contains($0) }
            .map(Character.init))
        while let last = out.last, ".,!?~…。".contains(last) { out.removeLast() }
        return out
    }

    /// Complete won amounts, in text order: digit forms ("153,000원", "5만 원",
    /// "15만 3천 원") and spelled-out ones with a unit ("오만 원", "삼 천 원").
    /// Anything else yields nothing (no repair, no guess).
    static func amounts(in text: String) -> [Int] { scan(text).amounts }

    struct AmountScan: Equatable {
        var amounts: [Int] = []
        /// The digit forms alone; only these can carry a spoken correction.
        var digitAmounts: [Int] = []
        /// A run beyond `LiveCard.maximumAmount` or overflowing while scaling.
        var oversized = false
        /// A won amount whose extent or value cannot be read without a guess
        /// (mixed or glued runs, malformed spelled-out numbers).
        var unclear = false
        /// A spelled-out amount without a leading number ("만 원", "천원",
        /// "억 원", "십만 원"), whose first syllable may have been lost.
        var bare = false
    }

    static let hangulDigits: [Character: Int] = ["일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9]
    static let hangulSmall: [Character: Int] = ["십": 10, "백": 100, "천": 1_000]
    static let hangulBig: [Character: Int] = ["만": 10_000, "억": 100_000_000]
    private static func isUnit(_ c: Character) -> Bool { hangulSmall[c] != nil || hangulBig[c] != nil }
    private static func isNumeral(_ c: Character) -> Bool { hangulDigits[c] != nil || isUnit(c) }
    private static func isDigit(_ c: Character) -> Bool { c.isASCII && (c.isNumber || c == ",") }
    /// Characters that join digits into a range, sign, fraction or ratio ("1~5만", "-5", "1.5", "1/5").
    private static let joiners: Set<Character> = [".", "~", "-", "/", "+", "～", "−", "–", "—", "·"]

    /// "1,000" or "15,000,000": commas only between whole groups of three.
    private static func wellGrouped(_ raw: String) -> Bool {
        guard raw.contains(",") else { return true }
        let groups = raw.split(separator: ",", omittingEmptySubsequences: false)
        return (1...3).contains(groups[0].count) && groups.dropFirst().allSatisfy { $0.count == 3 }
    }

    /// Every won amount in `text`, with a broken run skipped whole so none of
    /// its tail can read as a smaller valid amount.
    static func scan(_ text: String) -> AmountScan {
        // Compatibility forms ("５０，０００원", U+3000 spaces) as the classifier sees them.
        let scalars = text.precomposedStringWithCompatibilityMapping.map { $0.isWhitespace ? " " : $0 }
        var out = AmountScan()
        // Other numerals (e.g. non-Latin digits) are not read, so they cannot pass either.
        if scalars.contains(where: { !$0.isASCII && $0.isNumber }) { out.unclear = true }
        var found: [(at: Int, value: Int, digits: Bool)] = []
        // Digit forms, read forwards.
        // One unit per digit group, strictly descending ("2천 5백", "15만 3천").
        let units: [Character: (Int, Int)] = ["억": (5, 100_000_000), "만": (4, 10_000), "천": (3, 1_000), "백": (2, 100),
                                              "십": (1, 10)]
        var covered = Set<Int>()   // 원 positions a digit form fully read
        var index = 0
        while index < scalars.count {
            guard scalars[index].isASCII, scalars[index].isNumber,
                  index == 0 || !(scalars[index - 1].isASCII && (scalars[index - 1].isNumber || scalars[index - 1] == ",")) else {
                index += 1; continue
            }
            var cursor = index
            var total = 0
            var lastRank = 6
            // A run continuing a sign, range or fraction ("-5만", "1~5만") is not read.
            var ok = index == 0 || !joiners.contains(scalars[index - 1])
            var sawUnitless = false
            while ok, cursor < scalars.count, scalars[cursor].isASCII, scalars[cursor].isNumber {
                var digits = "", raw = ""
                while cursor < scalars.count, (scalars[cursor].isASCII && scalars[cursor].isNumber) || scalars[cursor] == "," {
                    raw.append(scalars[cursor])
                    if scalars[cursor] != "," { digits.append(scalars[cursor]) }
                    cursor += 1
                }
                guard wellGrouped(raw) else { ok = false; break }
                while cursor < scalars.count, scalars[cursor] == " " { cursor += 1 }
                var rank = 0, scale = 1
                if cursor < scalars.count, let unit = units[scalars[cursor]] {
                    (rank, scale) = unit
                    cursor += 1
                    while cursor < scalars.count, scalars[cursor] == " " { cursor += 1 }
                }
                guard digits.count <= 12, let value = Int(digits) else { ok = false; out.oversized = true; break }
                guard rank < lastRank, !sawUnitless else { ok = false; break }
                if rank == 0 { sawUnitless = true }
                lastRank = rank
                let scaled = value.multipliedReportingOverflow(by: scale)
                let sum = total.addingReportingOverflow(scaled.partialValue)
                guard !scaled.overflow, !sum.overflow, sum.partialValue <= LiveCard.maximumAmount else {
                    ok = false; out.oversized = true; break
                }
                total = sum.partialValue
            }
            if ok, cursor < scalars.count, isNumeral(scalars[cursor]) {
                // "2백만", "1억 2천만", "5오": a run this reader does not take apart.
                ok = false; out.unclear = true
            }
            if ok, cursor < scalars.count, joiners.contains(scalars[cursor]) { ok = false }   // "1.5만", "1~5만"
            if !ok {
                // Skip the rest of this span (digits, commas, spaces, units, joiners);
                // if it ends in 원 the money was said but cannot be read.
                while cursor < scalars.count, (scalars[cursor].isASCII && scalars[cursor].isNumber) || scalars[cursor] == ","
                        || scalars[cursor] == " " || isNumeral(scalars[cursor]) || joiners.contains(scalars[cursor]) {
                    cursor += 1
                }
                if cursor < scalars.count, scalars[cursor] == "원" { out.unclear = true }
            } else if cursor < scalars.count, scalars[cursor] == "원" {
                // "오만 3천 원" or "오 5천 원": the digits continue a spelled-out number.
                var left = index - 1
                while left >= 0, scalars[left] == " " { left -= 1 }
                let spelled = left >= 0 && (isUnit(scalars[left])
                    || (hangulDigits[scalars[left]] != nil && (left == 0 || scalars[left - 1] == " ")))
                if total < 1 || spelled {                            // "0원" is no amount either
                    out.unclear = true
                } else {
                    found.append((index, total, true)); covered.insert(cursor)
                }
            }
            index = max(cursor, index + 1)
        }
        // Spelled-out forms, read backwards from each 원.
        for end in scalars.indices where scalars[end] == "원" {
            var i = end - 1
            while i >= 0, scalars[i] == " " { i -= 1 }
            // "영 원", "공 원" say zero; glued "공원", "영원" are words.
            if i >= 0, i < end - 1, scalars[i] == "영" || scalars[i] == "공", i == 0 || scalars[i - 1] == " " {
                out.unclear = true; continue
            }
            var run: [Character] = []
            var start = i + 1
            while i >= 0 {
                if isNumeral(scalars[i]) {
                    run.insert(scalars[i], at: 0); start = i; i -= 1
                } else if scalars[i] == " ", let right = run.first {
                    var k = i
                    while k >= 0, scalars[k] == " " { k -= 1 }
                    // Join across spaces only into a unit: "오 만", "삼만 오천".
                    guard k >= 0, isNumeral(scalars[k]), isUnit(right) || isUnit(scalars[k]) else { break }
                    i = k
                } else {
                    break
                }
            }
            guard !run.isEmpty else { continue }
            var neighbour = start - 1
            while neighbour >= 0, scalars[neighbour] == " " { neighbour -= 1 }
            if neighbour >= 0, isDigit(scalars[neighbour]) {
                // Units after digits belong to the digit form only if it read this 원;
                // anything else is mixed or unread, never dropped.
                if !covered.contains(end) || run.contains(where: { hangulDigits[$0] != nil }) { out.unclear = true }
                continue
            }
            let glued = start > 0 && scalars[start - 1] != " " && scalars[start - 1].isLetter
            if !run.contains(where: isUnit) {
                // A lone digit word ("삼 원", "오원") counts, for denial only; inside a
                // word ("회사원") it is not money; longer runs ("이사원") are unclear.
                if !glued {
                    if run.count == 1, let digit = hangulDigits[run[0]] { found.append((start, digit, false)) } else { out.unclear = true }
                }
                continue
            }
            if glued { out.unclear = true; continue }               // glued: "줄만 만원", "줄이 만원"
            guard run.count <= 30, let value = hangulValue(run) else { out.unclear = true; continue }
            if value > LiveCard.maximumAmount { out.oversized = true; continue }
            if isUnit(run[0]) { out.bare = true; continue }
            if value >= 1 { found.append((start, value, false)) }
        }
        found.sort { $0.at < $1.at }
        out.amounts = found.map(\.value)
        out.digitAmounts = found.filter(\.digits).map(\.value)
        return out
    }

    /// Value of a spelled-out number such as "오만삼천" (spaces removed), or nil
    /// when malformed (repeated digits, units out of order, inner bare 만/억).
    static func hangulValue(_ run: [Character]) -> Int? {
        var total = 0, section = 0
        var current: Int?
        var lastSmall = Int.max, lastBig = Int.max
        for (offset, c) in run.enumerated() {
            if let digit = hangulDigits[c] {
                guard current == nil else { return nil }
                current = digit
            } else if let unit = hangulSmall[c] {
                guard unit < lastSmall else { return nil }
                section += (current ?? 1) * unit
                current = nil; lastSmall = unit
            } else if let unit = hangulBig[c] {
                guard unit < lastBig else { return nil }
                let part = section + (current ?? 0)
                guard part > 0 || offset == 0 else { return nil }
                total += max(part, 1) * unit
                section = 0; current = nil; lastSmall = .max; lastBig = unit
            } else {
                return nil
            }
        }
        return total + section + (current ?? 0)
    }

    /// The corrected amount of "A 아니 B" / "A 말고 B": exactly one correction
    /// word, exactly one complete digit amount on each side, and they differ.
    /// Anything else (spelled-out, missing or repeated amounts) is nil.
    static func correctedAmount(_ text: String) -> Int? {
        let squeezed = compact(text)
        let hits = corrections.reduce(0) { $0 + squeezed.components(separatedBy: $1).count - 1 }
        guard hits == 1, let word = corrections.first(where: text.contains), let split = text.range(of: word) else {
            return nil
        }
        // Digits only on both sides; spelled-out amounts never carry a correction.
        let before = scan(String(text[..<split.lowerBound]))
        let after = scan(String(text[split.upperBound...]))
        guard before.amounts.count == 1, before.digitAmounts == before.amounts, after.amounts.count == 1,
              after.digitAmounts == after.amounts, !before.unclear, !after.unclear, !before.bare, !after.bare,
              before.amounts[0] != after.amounts[0] else { return nil }
        return after.amounts[0]
    }

    struct RowScan: Equatable {
        var rows: [Int] = []
        /// A complete row-shaped designation outside the supported grammar
        /// ("열두 번째 줄", "102행", "십이 번째 행"); never read as a row.
        var unclear = false
    }

    static let rowWords: [String: [String: Int]] = [
        "번째": ["첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10],
        "째": ["첫": 1, "둘": 2, "셋": 3, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10]]
    /// Syllables of Korean number words; one before a row word makes it a compound.
    static let rowNumerals = Set("영공일이삼사오육칠팔구십백천만억하나한둘두셋세넷네다섯여곱덟아홉열스물무서른마흔쉰예순흔든첫온")
    private static let rowSuffix = try? NSRegularExpression(pattern: "(번 *째|번|째) *(?:줄|행|항목)|행")

    /// Distinct explicit rows as haejo/live_intent.py's _ROW writes them
    /// ("두 번째 줄", "2번 줄", "셋째 행", "2행"), read from the whole word before
    /// the row suffix, never from a tail of it. Incomplete ones ("두", "두 번째") are not rows yet.
    static func rows(in text: String) -> [Int] { rowScan(text).rows }

    static func rowScan(_ text: String) -> RowScan {
        // Punctuation splits words here only, so "열, 두 번째" and "1,2번째" still see their first part.
        let normalized = String(text.precomposedStringWithCompatibilityMapping.map {
            $0.isWhitespace || $0.isPunctuation ? " " : $0
        })
        let source = normalized as NSString
        var out = RowScan()
        guard let rowSuffix else { out.unclear = normalized.contains("줄"); return out }
        for match in rowSuffix.matches(in: normalized, range: NSRange(location: 0, length: source.length)) {
            let marker = match.range(at: 1)
            let form = marker.location == NSNotFound ? "행" : source.substring(with: marker).filter { $0 != " " }
            let before = Array(source.substring(to: match.range.location))
            func word(endingAt limit: Int) -> (String, Int) {
                var end = limit
                while end > 0, before[end - 1] == " " { end -= 1 }
                var start = end
                while start > 0, before[start - 1] != " " { start -= 1 }
                return (String(before[start..<end]), start)
            }
            let (token, start) = word(endingAt: before.count)
            let previous = word(endingAt: start).0
            switch rowRead(token, form: form, previous: previous) {
            case .row(let row): if !out.rows.contains(row) { out.rows.append(row) }
            case .unclear: out.unclear = true
            case .none: break
            }
        }
        return out
    }

    private enum RowRead { case none, row(Int), unclear }

    private static func rowRead(_ token: String, form: String, previous: String) -> RowRead {
        // "스물 두 번째", "1 2번째": a number word or digits just before also belong to it.
        let numberBefore = (!previous.isEmpty && previous.allSatisfy { $0.isASCII && $0.isNumber })
            || (!previous.isEmpty && previous.allSatisfy(rowNumerals.contains) && !["이", "네", "예"].contains(previous))
        let digits = String(token.reversed().prefix { $0.isASCII && $0.isNumber }.reversed())
        if !digits.isEmpty {
            if let last = token.dropLast(digits.count).last, rowNumerals.contains(last) { return .unclear }
            guard !numberBefore, form != "째", digits.count <= 2, digits.first != "0", let value = Int(digits) else {
                return .unclear
            }
            return .row(value)
        }
        guard let last = token.last else { return .none }
        if form == "행" {   // only digits stand bare before 행; "실행", "여행" are words
            return token.count >= 2 && token.allSatisfy(rowNumerals.contains) ? .unclear : .none
        }
        let table = rowWords[form] ?? [:]
        for length in [2, 1] where token.count >= length {
            guard let value = table[String(token.suffix(length))] else { continue }
            let head = token.dropLast(length)
            if let end = head.last, rowNumerals.contains(end) { return .unclear }
            return head.isEmpty && numberBefore ? .unclear : .row(value)
        }
        return rowNumerals.contains(last) ? .unclear : .none
    }

    /// Deny only: every explicit row heard, in partials or the final, must be
    /// one and the same, and be the offered card's row. No row heard: nil.
    static func rowDoubt(_ evidence: LiveVoiceEvidence, row offered: Int?) -> LiveVoiceDoubt? {
        let finalScan = rowScan(evidence.final ?? "")
        if evidence.rowUnclear || finalScan.unclear { return .rowUnclear }
        let stated = finalScan.rows
        if evidence.rowConflict || stated.count > 1 { return .rowChanged }
        guard let named = evidence.row ?? stated.first else { return nil }
        return stated == [named] && offered == named ? nil : .rowChanged
    }

    /// nil when nothing is doubtful; otherwise the card must not be shown.
    /// `amount` is the card's planned amount (set_amount).
    static func doubt(_ evidence: LiveVoiceEvidence, kind: String, amount: Int? = nil) -> LiveVoiceDoubt? {
        guard let text = evidence.final else { return .unfinished }
        let final = compact(text)
        let lowered = final.lowercased()
        if kind == "submit" {
            if negations.contains(where: lowered.contains) { return .submitUnclear }
            if !submitEndings.contains(where: final.hasSuffix) { return .submitUnclear }
        }
        if evidence.markers.contains(where: { !lowered.contains($0) }) { return .lostWords }
        if evidence.overflowed { return .amountChanged }
        let finalScan = scan(text)
        if finalScan.oversized { return .amountChanged }
        let finalAmounts = finalScan.amounts
        if kind != "submit" {
            let endings = kind == "flow" ? flowEndings + changeEndings : changeEndings
            let refusesSubmit = changeWithoutSubmit.contains(where: final.hasSuffix) && !finalAmounts.isEmpty
            if !endings.contains(where: final.hasSuffix) && !refusesSubmit { return .unfinished }
            let corrected = corrections.contains(where: final.contains)
            if kind == "set_amount" {
                if corrected {
                    // A spoken correction only stands with both amounts clearly written.
                    guard let fixed = correctedAmount(text), fixed == amount else { return .correctionUnclear }
                } else if finalAmounts.isEmpty {
                    return .amountUnclear                           // no readable amount: no card
                } else if finalAmounts != [amount].compactMap({ $0 }) {
                    return .amountChanged                           // exactly one, the card's
                }
            }
        }
        // Submit and Flow: any amount stated in the final must be the card's.
        if kind != "set_amount", !finalAmounts.isEmpty {
            let stated = corrections.contains(where: final.contains) ? correctedAmount(text).map { [$0] } : finalAmounts
            if stated != [amount].compactMap({ $0 }) { return .amountChanged }
        }
        // Every kind: an amount that cannot be read as said, or a bare unit
        // whose number may have been dropped ("만원"), never stands.
        if evidence.unclear || finalScan.unclear || finalScan.bare { return .amountUnclear }
        // Every kind: a complete amount (digits or spelled out, with 원) heard
        // while speaking must be in the final exactly; only digits without 원 may still grow.
        if evidence.partialAmounts.contains(where: { !finalAmounts.contains($0) }) { return .amountChanged }
        return nil
    }

    /// Deny only, for a scroll card: the final must be an exact scroll of the
    /// offered direction, with nothing lost, no size and no other way or
    /// extent heard on the way there. Never consults amounts or rows.
    static func scrollDoubt(_ evidence: LiveVoiceEvidence, plan: LiveScrollPlan) -> LiveVoiceDoubt? {
        guard let text = evidence.final else { return .unfinished }
        let lowered = compact(text).lowercased()
        if evidence.markers.contains(where: { !lowered.contains($0) }) { return .lostWords }
        if negations.contains(where: lowered.contains) || corrections.contains(where: lowered.contains) {
            return .lostWords
        }
        guard let said = LiveScrollGrammar.direction(of: text) else { return .unfinished }
        if said != plan.direction { return .directionChanged }
        let heard = evidence.scrollSigns
        if heard.contains(.size) || evidence.overflowed || !evidence.partialAmounts.isEmpty || evidence.unclear {
            return .scrollUnclear
        }
        if heard.contains(plan.goesUp ? .down : .up) { return .directionChanged }
        if heard.contains(plan.toEnd ? .step : .end) { return .directionChanged }
        return nil
    }

    /// Deny only, for a survey answer: a negation or correction heard while
    /// speaking must still be in the final. Read-only, but never shown for
    /// words the person may have taken back.
    static func surveyDoubt(_ evidence: LiveVoiceEvidence) -> LiveVoiceDoubt? {
        guard let text = evidence.final else { return .unfinished }
        let lowered = compact(text).lowercased()
        return evidence.markers.contains(where: { !lowered.contains($0) }) ? .lostWords : nil
    }
}

// MARK: Notices

enum LiveNotice: Equatable {
    enum Tone { case neutral, success, warning }

    case ready, preparing, listening, finalizing, thinking, editing
    /// A ring the overlay actually shows; `followUp` only while an eligible
    /// locate digest is held for the next directive.
    case located(followUp: Bool)
    /// Found, but no ring could be shown safely (covered, moved, off screen or no place).
    case locateHidden
    /// A location question the runtime held, with its static reason code.
    case locateHeld(String)
    /// The held follow-up digest ran out without being used.
    case referenceExpired
    case confirm(String), working, verified, dispatched, unknown, held(String)
    case stopped, stoppedByRuntime, takeover, expired, timeout
    case tooLong, needText, malformedInput, protocolError
    case voiceDoubt(LiveVoiceDoubt)
    /// After the confirm button was pressed and the directive did not end in
    /// a matched readback: the input may already have happened.
    case uncertain
    /// A scroll whose new position the helper read back exactly.
    case scrollVerified(LiveScrollPlan)
    /// A pressed scroll that did not end in a matched readback: it may have moved.
    case scrollUnverified
    /// A read-only survey: counts by role.
    case surveyCounted(LiveSurvey)
    /// Marks for one role; `shown` are the numbers the overlay actually drew.
    case surveyMarked(LiveSurvey, shown: [Int])
    /// Those marks are gone (time up, or the person moved on): no claim they are still up.
    case surveyMarksEnded(LiveSurvey, shown: [Int])
    /// A survey the runtime refused, with its static reason code.
    case surveyHeld(String)
    case target(LiveTargetIssue), speech(String), error(String)
    /// A general request for the agent: nothing was done on screen, and the
    /// words may be reviewed in the agent panel. Never a refusal or a result.
    case agentReview

    static let noResend = "Haejo는 자동으로 다시 보내지 않아요."
    static let checkWindow = "이전 요청을 보낸 창을 먼저 확인해 주세요."
    static let repinHint = "작업할 창을 맨 앞에 두고 ‘대상 지정’을 눌러 주세요."
    /// A request the runtime could not read as one action: read-only examples
    /// in the grammar, nothing that changes a value.
    /// No blame on speech recognition: the words arrived, they just did not
    /// name one action Live can do.
    static let clarify = "어떤 작업인지 하나로 정하지 못해 아무것도 하지 않았어요. “저장 버튼 어디야?”처럼 화면에 보이는 이름으로 물어봐 주세요."
    /// Live is local only: a refused request went to no agent either.
    static let noAgent = "에이전트에게도 보내지 않았어요."
    /// Several items of one name, a field or a control: rows for a table,
    /// the survey's numbers for controls (the grammar has no "second 저장").
    static let ambiguousTarget = "같은 이름이 여러 개예요. 줄 번호를 말하거나 ‘버튼에 번호 붙여줘’로 번호를 먼저 붙여 보세요."

    var tone: Tone {
        switch self {
        case .surveyCounted(let survey): return survey.isEmpty ? .neutral : .success
        case .surveyMarked(_, let shown): return shown.isEmpty ? .warning : .success
        case .surveyMarksEnded: return .neutral
        case .verified, .located, .scrollVerified: return .success
        case .ready, .preparing, .listening, .finalizing, .thinking, .editing, .confirm, .working, .stopped, .needText,
             .referenceExpired, .held("already_at_top"), .held("already_at_bottom"), .agentReview:
            return .neutral
        default: return .warning
        }
    }

    var text: String {
        switch self {
        case .ready: return "버튼을 누른 채 말하거나, 아래에 적고 Return을 누르세요."
        case .preparing: return "마이크를 준비하고 있어요…"
        case .listening: return "듣고 있어요. 다 말했으면 버튼에서 손을 떼세요."
        case .finalizing: return "말을 마무리하고 있어요… 잠시만 기다려 주세요."
        case .thinking: return "화면을 확인하고 있어요…"
        case .editing: return "새로 입력하는 중이라 이전 요청을 취소했어요."
        case .located(let followUp):
            return followUp ? "찾은 위치를 표시했어요. 15초 안에 “아니, 오른쪽 거”처럼 말하면 옆 항목을 찾아요." : "찾은 위치를 표시했어요."
        case .locateHidden:
            return "찾았지만 창이 가려져 있거나 화면 밖이라 표시하지 못했어요. 대상 창을 맨 앞에 두고 다시 말해 주세요."
        case .locateHeld(let reason): return Self.locateText(reason)
        case .referenceExpired: return "옆 항목을 찾을 수 있는 15초가 지났어요. 찾을 항목 이름을 다시 말해 주세요."
        // Shown only for a card that is no longer on screen; the card itself says the rest.
        case .confirm(let kind):
            switch kind {
            case "submit": return "로컬 테스트 페이지에 제출할지 카드에서 정해 주세요."
            case "flow": return "저장된 Flow를 실행할지 카드에서 정해 주세요."
            case "scroll": return "스크롤 방향과 위치를 카드에서 보고 정해 주세요."
            default: return "입력할지 카드에서 정해 주세요."
            }
        case .working: return "승인한 요청을 한 번 보냈어요. 결과를 기다리고 있어요."
        case .verified: return "입력한 값을 화면에서 다시 읽어 확인했어요."
        case .dispatched: return "한 번 실행했지만 결과를 다시 읽지 못했어요. 이미 반영됐을 수 있어요. " + Self.noResend
        case .unknown: return "실행됐는지 알 수 없어요. 이미 반영됐을 수 있어요. " + Self.noResend
        case .uncertain:
            return "승인 버튼을 누른 뒤 결과를 다시 읽지 못했어요. 입력이나 스크롤이 이미 반영됐을 수도 있어요. " + Self.noResend
        case .scrollVerified(let plan):
            return "\(plan.words) 스크롤했어요. 위치를 다시 읽어 \(LiveScrollPlan.percent(plan.to))인 것을 확인했어요."
        case .scrollUnverified:
            return "스크롤 위치를 다시 읽지 못했어요. 이미 움직였을 수 있어요. " + Self.noResend
        case .surveyCounted(let survey): return Self.countedText(survey)
        case .surveyMarked(let survey, let shown): return Self.markedText(survey, shown: shown)
        case .surveyMarksEnded(let survey, let shown):
            let role = LiveSurvey.noun(survey.markKind ?? "button")
            let example = shown.first.map { " ‘\(LiveSurvey.ordinal($0)) \(role) 찾아줘’처럼 말하면 화면을 새로 읽어 찾아요." } ?? ""
            return "번호 표시가 끝났어요." + example
        case .surveyHeld(let reason): return Self.surveyHeldText(reason)
        case .held(let reason): return Self.reasonText(reason) ?? Self.clarify
        // Every stop without a pressed approval: a rule that is true whatever was
        // in flight (words may already have gone to the runtime, nothing ran).
        case .stopped: return "중단했어요. 승인 버튼을 누르지 않은 요청은 Haejo가 실행하지 않아요."
        case .stoppedByRuntime: return "Haejo 작업이 중단되어 요청을 취소했어요."
        case .takeover: return "직접 조작이 감지되어 요청을 취소했어요."
        case .expired: return "승인 시간이 지나 카드를 닫았어요. 실행하지 않았어요. 다시 말하거나 입력해 주세요."
        case .timeout: return "응답이 없어 요청을 취소했어요."
        case .tooLong: return "200자 안으로 짧게 말하거나 적어 주세요."
        case .needText: return "지시할 내용을 적어 주세요."
        case .malformedInput: return "보이지 않는 제어 문자가 섞여 있어 보내지 않았어요. 다시 적어 주세요."
        case .voiceDoubt(let doubt):
            let again = " 다시 말하거나 입력창에 적어 주세요."
            switch doubt {
            case .unfinished: return "말을 끝까지 듣지 못해 멈췄어요. ‘바꿔 줘’까지 말하거나 입력창에 적어 주세요."
            case .lostWords: return "처음에 들은 ‘하지 마’나 ‘아니’가 마지막 문장에서 빠져 멈췄어요." + again
            case .amountChanged: return "말하는 중에 들린 금액과 마지막 금액이 달라 멈췄어요." + again
            case .submitUnclear: return "제출 요청이 분명하지 않아 멈췄어요. ‘제출해 줘’까지 말하거나 입력창에 적어 주세요."
            case .rowChanged: return "말하는 중에 줄 번호가 달라져 멈췄어요." + again
            case .rowUnclear: return "줄 번호를 분명히 알아듣지 못해 멈췄어요. ‘2번째 줄’처럼 말하거나 입력창에 적어 주세요."
            case .amountUnclear:
                return "금액 앞의 숫자를 분명히 알아듣지 못해 멈췄어요. ‘5만 원’처럼 숫자까지 말하거나 입력창에 적어 주세요."
            case .correctionUnclear:
                return "고친 금액을 분명히 알아듣지 못해 멈췄어요. 고친 요청 전체를 다시 말하거나 입력창에 적어 주세요."
            case .directionChanged:
                return "말하는 중에 들린 스크롤 방향이나 정도가 마지막 문장과 달라 멈췄어요." + again
            case .scrollUnclear:
                return "스크롤은 ‘맨 위로’, ‘맨 아래로’, ‘위로 조금’, ‘아래로 조금’만 할 수 있어요. 숫자나 페이지 없이 다시 말해 주세요."
            }
        case .protocolError: return "예상하지 못한 응답이라 안전하게 중단했어요."
        case .target(let issue): return Self.targetText(issue)
        case .speech(let reason): return Self.speechText(reason)
        case .error(let reason): return Self.reasonText(reason) ?? "요청을 처리하지 못했어요. 다시 말하거나 입력해 주세요."
        case .agentReview: return "에이전트에게 맡길 요청이에요. 라이브는 화면에서 아무것도 하지 않았어요."
        }
    }

    static func targetText(_ issue: LiveTargetIssue) -> String {
        let reason: String
        switch issue {
        case .noFrontApp, .noWindow, .invalidGeometry: return repinHint
        case .ownApp: reason = "Haejo는 대상으로 지정할 수 없어요."
        case .notRegular, .invalidBundle: reason = "이 앱에서는 라이브를 쓸 수 없어요."
        case .covered: reason = "다른 앱의 창이 가리고 있어요."
        case .tooSmall: reason = "창이 너무 작아요. 먼저 창을 키워 주세요."
        case .changed: reason = "맨 앞 창이 바뀌었어요."
        case .gone: reason = "대상 앱이 종료됐어요."
        case .spaceChanged: reason = "데스크탑 공간이 바뀌었어요."
        case .appChanged: reason = "다른 앱으로 전환했어요."
        case .expired: reason = "한동안 사용하지 않아 대상을 해제했어요."
        }
        return reason + " " + repinHint
    }

    static func speechText(_ reason: String) -> String {
        // Every case says what happened and what to do next. Nothing here
        // opens Settings or starts listening again; the user presses again.
        switch reason {
        // microphone_denied has no retry wording: it also follows an unverified earlier result.
        case "microphone_denied":
            return "Haejo의 마이크 사용이 꺼져 있어요. 시스템 설정 > 개인정보 보호 및 보안 > 마이크에서 Haejo를 켜 주세요. 켜기 전에도 아래 입력창은 쓸 수 있어요."
        case "microphone_restricted":
            return "이 Mac의 관리 정책으로 마이크가 제한돼 있어 켤 수 없어요. 아래 입력창에 적어서 지시해 주세요."
        case "microphone_usage_description_missing":
            return "이 빌드에는 마이크 사용 설명이 없어 마이크를 쓸 수 없어요. 아래 입력창을 이용해 주세요."
        case "released_during_permission":
            return "마이크 허용 창이 떠 있는 동안 손을 떼서 이번 말은 듣지 않았어요. 허용했다면 다시 누른 채로 말해 주세요."
        case "permission_timeout":
            return "마이크 허용 창의 답을 기다리다 멈췄어요. 창에서 고른 뒤 다시 누른 채로 말해 주세요."
        case "prepare_timeout":
            return "받아쓰기 준비가 오래 걸려 멈췄어요. 아무것도 보내지 않았어요. 잠시 뒤 다시 누르거나 아래에 적어 주세요."
        case "released_early":
            return "듣기 준비가 끝나기 전에 손을 뗐어요. 듣기 시작한 뒤 말하고 손을 떼 주세요."
        case "microphone_unavailable":
            return "마이크 입력 장치를 쓸 수 없어요. 마이크 연결이나 입력 장치를 확인한 뒤 다시 누르거나 아래에 적어 주세요."
        case "audio_interrupted":
            return "듣는 중에 오디오 장치가 바뀌어 멈췄어요. 다시 누르거나 아래에 적어 주세요."
        case "no_audio_input":
            return "마이크에서 소리가 전혀 들어오지 않았어요. 입력 장치를 확인한 뒤 다시 누르거나 아래에 적어 주세요."
        case "silent_input":
            return "마이크 소리가 완전히 무음으로 들어왔어요. 마이크 음소거나 입력 음량을 확인한 뒤 다시 눌러 주세요."
        case "model_unavailable":
            return "이 Mac에 한국어 받아쓰기가 준비돼 있지 않아요. 아래 입력창에 적어 주세요."
        case "no_speech": return "말소리를 알아듣지 못했어요. 다시 눌러 말하거나 아래에 적어 주세요."
        case "unfinalized_speech":
            return "말을 끝까지 알아듣지 못해 아무것도 보내지 않았어요. 다시 눌러 말하거나 적어 주세요."
        case "timeout":
            return "말을 마무리하는 데 오래 걸려 아무것도 보내지 않았어요. 다시 눌러 말하거나 아래에 적어 주세요."
        case "too_long": return "너무 오래 눌러 멈췄어요. 아무것도 보내지 않았어요. 짧게 나눠 말해 주세요."
        case "overflow": return "받아쓴 말이 너무 길어 멈췄어요. 짧게 나눠 말해 주세요."
        case "analyzer_failed":
            return "받아쓰기 중에 문제가 생겨 아무것도 보내지 않았어요. 다시 누르거나 아래 입력창에 적어 주세요."
        default: return "받아쓰기를 하지 못했어요. 다시 누르거나 아래 입력창에 적어 주세요."
        }
    }

    /// Why a location question was held, as live_runtime's _LOCATE_REASONS and
    /// held locates name it. Short, about finding only; codes are never echoed.
    static func locateText(_ reason: String) -> String {
        switch reason {
        case "no_reference":
            return "무엇을 기준으로 찾을지 몰라요. 찾을 항목 이름을 말해 주세요. 예: “식비 금액 어디야?”"
        case "reference_stale": return "앞서 찾은 항목이 바뀌었어요. 기준이 될 항목 이름을 다시 말해 주세요."
        case "pointer_focus_conflict":
            return "마우스 포인터와 선택된 칸이 달라 어느 쪽인지 정하지 못했어요. 항목 이름을 말해 주세요."
        case "target_ambiguous": return ambiguousTarget
        case "rows_ambiguous", "identifier_ambiguous":
            return "같은 항목이 여러 개라 하나로 정하지 못했어요. 줄 번호를 함께 말해 주세요."
        case "row_out_of_range": return "그 줄을 찾지 못했어요. 줄 번호를 확인해 주세요."
        case "not_visible": return "항목이 화면 밖에 있어요. 스크롤해서 보이게 한 뒤 다시 말해 주세요."
        case "snapshot_incomplete", "incomplete_snapshot":
            return "창을 다 읽지 못했어요. “저장 어디야?”처럼 화면 이름 그대로 물어보세요."
        case "target_not_found", "not_found", "no_query":
            return "말한 항목을 이 창에서 찾지 못했어요. 화면에 보이는 이름 그대로 말해 주세요."
        default: return "위치를 찾지 못했어요. 찾을 항목 이름을 다시 말해 주세요."
        }
    }

    /// Static reason codes only, never echoed; unknown codes get the state's text.
    static func reasonText(_ reason: String) -> String? {
        switch reason {
        case "row_required":
            return "어느 줄인지 함께 끝까지 말해 주세요. 예: “3번째 줄 금액을 15,000원으로 바꿔 줘”"
        case "needs_clarification": return clarify
        case "rows_ambiguous", "identifier_ambiguous", "pair_invalid":
            return "해당하는 칸이 여러 개라 하나로 정할 수 없어요. 줄 번호를 함께 말해 주세요."
        case "target_ambiguous": return ambiguousTarget
        case "row_out_of_range": return "그 줄을 찾지 못했어요. 줄 번호를 확인해 주세요."
        case "not_found", "no_reference", "no_query", "target_not_found":
            return "말한 항목을 이 창에서 찾지 못했어요."
        case "not_visible": return "항목이 화면에 보이지 않아요. 보이게 한 뒤 다시 말해 주세요."
        case "not_amount_field", "target_not_eligible", "sensitive_target":
            return "이 칸은 라이브로 바꿀 수 없어요."
        case "malformed_amount", "amount_invalid", "unanchored_amount", "amount_missing":
            return "금액을 분명히 알아듣지 못했어요. 줄과 금액을 숫자로 적어 요청 전체를 입력창에 보내 주세요. "
                + "예: “3번째 줄 금액을 15,000원으로 바꿔 줘”"
        case "negated":
            return "하지 말라는 요청으로 알아듣고 아무것도 바꾸지 않았어요."
        case "incomplete_correction", "unsupported_correction":
            return "고친 내용을 정확히 알아듣지 못해 아무것도 바꾸지 않았어요. 고친 요청 전체를 한 번에 말해 주세요. 예: “3번째 줄 금액을 15,000원으로 바꿔 줘”"
        case "already_set": return "이미 그 금액이에요. 바꾸지 않았어요."
        case "amount_mismatch": return "화면의 금액이 말한 금액과 달라 멈췄어요. 다시 확인해 주세요."
        case "incomplete_snapshot", "malformed_snapshot", "snapshot_incomplete", "snapshot_malformed":
            return "창 내용을 모두 읽지 못해 아무것도 바꾸지 않았어요."
        case "target_changed", "window_scope_unavailable":
            return "대상 창이나 칸이 바뀌어 멈췄어요. 화면을 확인하고 다시 말해 주세요."
        // Understood but outside local Live: say so plainly, never "misheard".
        case "unsupported_intent":
            return "이 작업은 로컬 라이브에서 지원하지 않아 실행하지 않았어요. " + noAgent
        case "unknown_flow":
            return "말한 이름과 정확히 같은 저장된 Flow가 하나로 정해지지 않아 실행하지 않았어요. "
                + "저장한 Flow 이름을 그대로 말해 주세요. " + noAgent
        case "undo_unsupported": return "되돌리기는 로컬 라이브에서 지원하지 않아 실행하지 않았어요. " + noAgent
        case "flow_unsupported": return "이 Flow는 로컬 라이브에서 실행할 수 없어 실행하지 않았어요. " + noAgent
        case "live_unsupported": return "이 창은 로컬 라이브에서 지원하지 않아 아무것도 하지 않았어요. " + noAgent
        case "submit_forbidden", "conflicting_submit":
            return "제출은 확인 카드의 버튼으로만 할 수 있어요. 금액과 제출을 따로 말해 주세요."
        case "submit_not_supported":
            return "제출은 Safari의 로컬 테스트 경비 페이지에서만 할 수 있어요."
        case "negative_answer", "user_stop", "stop_heard": return "취소했어요."
        case "too_long", "input_too_long": return "200자 안으로 짧게 말하거나 적어 주세요."
        case "caption_artifact", "invalid_input": return "알아들은 문장이 불완전해요. 다시 말하거나 적어 주세요."
        case "stale_reply", "epoch_mismatch":
            return "이전 요청의 응답이 섞여 안전하게 중단했어요. 다시 말하거나 입력해 주세요."
        case "malformed_reply", "unexpected_reply", "reply_too_large", "too_many_replies", "second_final",
             "unexpected_final", "request_malformed", "request_unsupported", "request_too_large", "request_truncated":
            return "예상하지 못한 응답이라 안전하게 중단했어요."
        case "launcher_untrusted", "signing_unavailable", "live_launcher_required":
            return "설치된 Haejo 앱에서만 라이브를 쓸 수 있어요. Haejo를 다시 설치해 주세요."
        case "launch_failed", "helper_unavailable", "observe_failed", "release_failed", "channel_closed",
             "input_closed", "internal_error", "live_internal_error", "invalid_target", "epoch_unavailable":
            return "Haejo 라이브를 시작하지 못했어요. 잠시 뒤 다시 시도해 주세요."
        case "app_control_not_allowed":
            return "macOS가 이 앱의 조작을 아직 허용하지 않았어요. 묻는 창이 있으면 허용한 뒤 다시 말해 주세요. 없으면 시스템 설정에서 Haejo Helper에 이 앱을 추가하세요."
        case "reference_stale": return "앞서 찾은 항목이 바뀌어 옆 항목을 찾지 않았어요. 항목 이름을 다시 말해 주세요."
        case "flow_unavailable": return "저장된 Flow를 쓸 수 없어요. Flow 이름을 확인해 주세요."
        case "session_locked": return "다른 Haejo 작업이 진행 중이에요. 끝난 뒤 다시 시도해 주세요."
        case "policy_refused", "dispatch_refused": return "Haejo 안전 규칙에 따라 이 요청은 실행하지 않았어요."
        case "expired", "confirmation_expired": return "승인 시간이 지나 요청을 취소했어요."
        case "timeout": return "응답이 없어 요청을 취소했어요."
        case "token_invalid": return "확인 카드가 더 이상 유효하지 않아요. 다시 말해 주세요."
        default: return scrollReasonText(reason)
        }
    }

    /// Counts first, then how to go on; never a sum across roles.
    static func countedText(_ survey: LiveSurvey) -> String {
        guard !survey.isEmpty else {
            return "이 창에서 앱이 알려 준 버튼, 링크, 입력칸 같은 컨트롤을 찾지 못했어요. 항목 이름으로 물어봐 주세요."
        }
        var parts: [String] = []
        if let first = survey.ordered.first {
            parts.append("‘첫 번째 \(LiveSurvey.noun(first)) 찾아줘’처럼 말하면 화면을 새로 읽어 찾아요.")
        } else {
            parts.append("지금은 순서를 정할 수 있는 종류가 없어요. 항목 이름으로 물어보세요.")
        }
        let unordered = survey.unordered.map(LiveSurvey.noun)
        if let last = unordered.last, !survey.ordered.isEmpty {
            parts.append("\(unordered.joined(separator: ", "))\(LiveSurvey.topic(last)) 순서를 정할 수 없어 ‘몇 번째’로는 찾지 않아요.")
        }
        if (survey.counts["search"] ?? 0) > 0, (survey.counts["text"] ?? 0) > 0 {
            parts.append("입력칸 수에는 검색창도 들어 있어요.")
        }
        parts.append("앱이 알려 준 컨트롤만 셌어요.")
        return parts.joined(separator: " ")
    }

    /// What was drawn, what was left out and why, then the next step.
    static func markedText(_ survey: LiveSurvey, shown: [Int]) -> String {
        let role = LiveSurvey.noun(survey.markKind ?? "button")
        guard let first = shown.first else {
            return "번호를 하나도 표시하지 못했어요. 다른 창이나 Haejo 창이 가리고 있거나 대상 창이 움직였을 수 있어요. "
                + "대상 창을 맨 앞에 두고 다시 말해 주세요."
        }
        var parts = ["번호는 5초 동안 보여요. ‘\(LiveSurvey.ordinal(first)) \(role) 찾아줘’처럼 말하면 화면을 새로 읽어 찾아요."]
        let hidden = survey.requested.filter { !shown.contains($0) }
        if !hidden.isEmpty {
            parts.append("\(LiveSurvey.numbers(hidden))은 가려지거나 겹쳐서 표시하지 못했어요.")
        }
        if !survey.gaps.isEmpty {
            parts.append("\(LiveSurvey.numbers(survey.gaps))은 꺼져 있거나 이름이 없어 고를 수 없어요.")
        }
        if survey.beyondMarks { parts.append("13번째부터는 번호를 붙이지 않았어요.") }
        return parts.joined(separator: " ")
    }

    static func surveyHeldText(_ reason: String) -> String {
        switch reason {
        case "snapshot_incomplete", "incomplete_snapshot":
            return "창을 다 읽지 못해 세지 않았어요. 항목 이름으로 물어보세요. 예: ‘저장 버튼 어디야?’"
        case "survey_none":
            return "그 종류에는 번호를 붙일 수 있는 항목이 없어요. 가려졌거나 꺼져 있거나 이름이 없을 수 있어요. ‘이 화면에 뭐가 있어?’로 먼저 살펴보세요."
        case "survey_order_unclear":
            return "그 종류는 순서를 정할 수 없어요. 번호 대신 항목 이름으로 물어보세요. 예: ‘저장 버튼 어디야?’"
        default:
            return reasonText(reason) ?? "화면을 살펴보지 못했어요. 항목 이름으로 물어보세요. 예: ‘저장 버튼 어디야?’"
        }
    }

    /// Scroll refusals: what happened and what to do next. Static codes only.
    static func scrollReasonText(_ reason: String) -> String? {
        switch reason {
        case "number_without_role":
            return "번호만으로는 찾지 않아요. 앞서 보여 준 번호는 기억하지 않아요. ‘두 번째 버튼 찾아줘’처럼 종류와 함께 말해 주세요."
        case "scroll_unit_required":
            return "얼마나 스크롤할지 함께 말해 주세요. 예: ‘아래로 조금 스크롤해 줘’, ‘맨 위로 스크롤해 줘’"
        case "scroll_not_supported":
            return "이 앱이나 창에서는 라이브 스크롤을 쓸 수 없어요. 직접 스크롤해 주세요."
        case "scroll_area_none":
            return "세로 스크롤 영역을 찾지 못해 움직이지 않았어요. 스크롤 막대가 숨겨져 있어도 이럴 수 있어요. 마우스나 트랙패드로 직접 스크롤해 주세요."
        case "scroll_area_ambiguous", "scroll_area_nested":
            return "스크롤할 영역이 여러 개라 하나로 정하지 못했어요. 아무것도 움직이지 않았어요. 직접 스크롤해 주세요."
        case "scroll_area_covered":
            return "스크롤 영역 가운데가 다른 창이나 Haejo 패널에 가려져 있어 움직이지 않았어요. 가린 창을 치우거나 직접 스크롤해 주세요."
        case "scroll_area_not_front":
            return "대상 창이 맨 앞에 있지 않아요. 대상 창을 맨 앞에 두고 다시 말해 주세요."
        case "scroll_area_unreadable", "scroll_area_incomplete", "scroll_incomplete":
            return "스크롤 위치를 읽지 못해 움직이지 않았어요. 이 창에서는 계속 그럴 수 있으니 마우스나 트랙패드로 직접 스크롤해 주세요."
        case "already_at_top": return "이미 맨 위예요. 움직이지 않았어요."
        case "already_at_bottom": return "이미 맨 아래예요. 움직이지 않았어요."
        default: return nil
        }
    }
}

// MARK: Dependencies

@MainActor protocol LiveChannelDriving: AnyObject {
    func begin(bundle: String, pid: pid_t, windowID: CGWindowID, onReply: @escaping (LiveReply) -> Void)
    func partial(_ text: String)
    func final(_ text: String)
    func confirm(token: String)
    func cancel()
    /// Display-only locate hint for the current directive's text requests.
    func setLocateReference(_ value: String?)
}

extension LiveChannelDriving {
    /// Drivers without locate follow-ups attach nothing.
    func setLocateReference(_ value: String?) {}
}

@MainActor protocol LiveSpeechDriving: AnyObject {
    func start(_ receive: @escaping (LiveSpeechEvent) -> Void)
    func finish()
    func cancel()
}

@MainActor protocol LiveOverlayDriving: AnyObject {
    /// `final` is true for the directive's own answer (located or card), false for a preview.
    func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, number: Int?, final: Bool)
    func clear()
    /// Whether a ring is up right now. `show` refuses anything it cannot place
    /// unambiguously, so only this, read right after it, says a ring appeared.
    var isShowing: Bool { get }
    /// Read-only number badges for one survey answer, rows `[n, x, y, w, h]`.
    /// Returns the numbers actually drawn, [] if none; they go with clear().
    /// Same signature as LiveOverlay's own method, which is the witness.
    @discardableResult
    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int]
}

extension LiveOverlayDriving {
    /// Drivers that cannot draw marks draw none and say so.
    @discardableResult
    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int] { [] }
}

extension LiveChannel: LiveChannelDriving {}
extension LiveSpeech: LiveSpeechDriving {}
extension LiveOverlay: LiveOverlayDriving {}

// MARK: Timings

/// Monotonic durations of the latest request only, measured inside the
/// session from its own events. Kept in memory for the status tooltip; never
/// logged, stored or sent. The person's own waiting (card on screen before the
/// click) is not part of any span, and nothing here measures drawing or AX.
struct LiveTimings: Equatable {
    var pressed: TimeInterval?       // talk control pressed
    var listening: TimeInterval?     // microphone ready
    var firstCaption: TimeInterval?  // first non-empty caption
    var released: TimeInterval?      // talk control released
    var final: TimeInterval?         // final text handed to the channel
    var answer: TimeInterval?        // first decisive reply to the final
    var response: TimeInterval?      // first decisive reply or shown ring after release
    var click: TimeInterval?         // confirm button pressed
    var result: TimeInterval?        // reply to the confirmation
    /// The request ended (answered, refused, cancelled or timed out).
    var ended = false

    private static func span(_ from: TimeInterval?, _ to: TimeInterval?) -> TimeInterval? {
        guard let from, let to, to >= from, to - from < 3600 else { return nil }
        return to - from
    }

    var listenDelay: TimeInterval? { Self.span(pressed, listening) }
    var captionDelay: TimeInterval? { Self.span(listening, firstCaption) }
    var finalizeDelay: TimeInterval? { Self.span(released, final) }
    var responseDelay: TimeInterval? { Self.span(released, response) }
    var answerDelay: TimeInterval? { Self.span(final, answer) }
    var resultDelay: TimeInterval? { Self.span(click, result) }

    /// The microphone was ready, the press is over, and no caption ever came.
    var captionMissing: Bool { listening != nil && firstCaption == nil && (released != nil || ended) }
    /// A final was handed over and the request ended without any decisive reply.
    var answerMissing: Bool { final != nil && answer == nil && ended }

    static func seconds(_ value: TimeInterval) -> String { String(format: "%.2f초", value) }

    /// One line for the tooltip and accessibility help; nil until something was measured.
    var summary: String? {
        func part(_ name: String, _ value: TimeInterval?, missing: Bool = false) -> String? {
            if let value { return "\(name) \(Self.seconds(value))" }
            return missing ? "\(name) 없음" : nil
        }
        let parts = [part("누른 뒤 듣기 시작", listenDelay), part("첫 자막", captionDelay, missing: captionMissing),
                     part("손 뗀 뒤 문장 확정", finalizeDelay), part("손 뗀 뒤 첫 반응", responseDelay),
                     part("전달 후 응답", answerDelay, missing: answerMissing), part("확인 클릭 후 결과", resultDelay)]
            .compactMap { $0 }
        guard !parts.isEmpty else { return nil }
        return "최근 요청 처리 시간 · 기다린 시간 제외 · " + parts.joined(separator: " · ")
    }
}

// MARK: Session

/// One pinned target and at most one directive. Every directive gets a new
/// generation; replies and speech events from an older one are dropped.
/// Once the confirm button was pressed, every ending except a matched
/// readback reports uncertainty; nothing is ever re-sent.
@MainActor final class LiveSession {
    struct Environment {
        var channel: LiveChannelDriving
        var speech: LiveSpeechDriving
        var overlay: LiveOverlayDriving
        var resolveTarget: @MainActor () -> Result<LiveTarget, LiveTargetIssue>
        var now: @MainActor () -> TimeInterval
        /// Runs `action` once after `delay`; the returned closure cancels it.
        var after: @MainActor (TimeInterval, @escaping @MainActor () -> Void) -> @MainActor () -> Void
    }

    /// `finalizing`: the talk control was released and speech is being
    /// turned into its final text; late partials only update the caption.
    enum Phase: Equatable { case idle, preparing, listening, finalizing, thinking, confirming, working, finished }

    static let cardLifetime: TimeInterval = 30
    static let cardArmDelay: TimeInterval = 0.6
    static let replyDeadline: TimeInterval = 30
    static let resultDeadline: TimeInterval = 30
    static let targetIdleLimit: TimeInterval = 180
    /// A located item's digest may serve only the very next directive, in the
    /// same window, within this time, while focus stayed continuous.
    static let referenceLifetime: TimeInterval = 15
    /// Survey number badges are up at most this long (the overlay's own cap);
    /// after it the panel no longer says they are shown.
    static let marksLifetime: TimeInterval = 5

    /// Opaque passive digest of the last located item. RAM only, one use,
    /// never an approval; it only lets "오른쪽 거" name a neighbour.
    private struct LocateReference {
        let value: String
        let target: LiveTarget
        let at: TimeInterval
    }

    static func isReference(_ value: String) -> Bool {
        value.utf8.count == 64 && value.utf8.allSatisfy { ($0 >= 0x30 && $0 <= 0x39) || ($0 >= 0x61 && $0 <= 0x66) }
    }

    private(set) var target: LiveTarget?
    private(set) var targetIssue: LiveTargetIssue?
    private(set) var phase = Phase.idle
    private(set) var caption = ""
    private(set) var notice: LiveNotice = .ready
    private(set) var card: LiveCard?
    private(set) var preview: LivePreview?
    private(set) var timings = LiveTimings()
    var onChange: (@MainActor () -> Void)?
    /// Quartz rect of the last final reply's place (located or card), kept
    /// while the target stays pinned so the panel can stay clear of it.
    private(set) var focus: CGRect? { didSet { if focus == nil { focusIsScroll = false } } }
    /// The focus is a scroll card's area: kept even when its ring is refused,
    /// and its centre square is what the panel must keep clear at least.
    private var focusIsScroll = false
    /// Quartz centre square (at most 48 pt) of a scroll focus; nil otherwise.
    var essential: CGRect? { focusIsScroll ? focus.flatMap(LivePanelPlacement.scrollCore) : nil }
    /// Called right before a final reply's ring is requested, so the panel
    /// can move off the place first (the overlay refuses covered places).
    var onFocus: (@MainActor () -> Void)?

    private let environment: Environment
    private var generation: UInt64 = 0
    private var begun = false
    private var finalSent = false
    private var cardOffered = false
    /// Kind of the card whose button was pressed in this directive.
    private var sentKind: String?
    /// The exact scroll the handed-over final asked for, read locally; nil
    /// for every other final. Only a scroll card of this direction may follow.
    private var localScroll: LiveScrollPlan.Direction?
    /// The scroll card whose button was pressed in this directive.
    private var sentScroll: LiveScrollPlan?
    /// Whether the handed-over final asked for numbers ("번호", "number"); a
    /// survey answer must match it. Nothing of the answer is kept beyond the notice.
    private var localMarksAsked = false
    /// One-shot end of the current survey marks; a new epoch voids any older one.
    private var cancelMarks: (@MainActor () -> Void)?
    private var marksEpoch: UInt64 = 0
    private var lastPartial = ""
    /// No more previews may paint this directive: the person released and the
    /// caption moved on from what was previewed, or the final is out.
    private var previewsClosed = false
    /// The notice of a pressed confirmation whose outcome nobody verified
    /// (uncertain, unknown or dispatched). Only this static notice outlives the
    /// directive, so close, re-pin and reopen never show "ready" over a
    /// possibly applied input. Cleared only by a Stop with nothing in flight
    /// or the next final handed over.
    private var unresolved: LiveNotice?
    /// Read-only: the earlier pressed confirmation's unverified outcome, so the
    /// panel can keep warning about it while a newer notice (an invalid
    /// directive, an early microphone failure, a takeover, editing) is shown.
    var unresolvedNotice: LiveNotice? { unresolved }
    private var reference: LocateReference?
    /// The exact final of this directive: recorded right before it is handed
    /// to the runtime (a synchronous reply may end the directive inside that
    /// call), or kept here whole when it is only for agent review. RAM only,
    /// never logged; gone with the directive.
    private var finalText: String?
    /// This directive's final came from the talk control: pressed, explicitly
    /// released while listening, then finalized (never an early final, typed
    /// words or a local long-text review). Provenance only, never consent.
    private var finalReleased = false
    /// The review id whose final was such released speech; nil otherwise.
    private var releasedReview: UInt64?

    /// A finished directive's final that the agent panel may review, the
    /// generation it finished in and the window it was said for. Never an
    /// approval: reviewing it only fills a draft.
    struct AgentReview: Equatable {
        let text: String
        let id: UInt64
        let target: LiveTarget
    }
    private var agentReview: AgentReview?
    /// Set by the controller while an agent panel can review: a clean final
    /// past the runtime's bound then ends locally for review instead of being
    /// refused, and a legacy "unsupported" hold reads as a neutral review.
    var offersAgentReview = false

    /// The endings an agent may review: the runtime's own review, a legacy
    /// hold as outside local Live, or a read-only location question that
    /// named nothing in the window. Nothing else (safety holds, ambiguity,
    /// partials, errors, unknown outcomes) ever qualifies.
    static func reviewable(_ notice: LiveNotice) -> Bool {
        notice == .agentReview || notice == .held("unsupported_intent") || readOnlyMiss(notice)
    }

    /// A location question (read-only) whose words matched no item: exactly
    /// these two codes. Never a generic held miss (it may have been a write),
    /// an ambiguous or partial match, a found item, a safety hold or a flow.
    static func readOnlyMiss(_ notice: LiveNotice) -> Bool {
        notice == .locateHeld("target_not_found") || notice == .locateHeld("not_found")
    }

    /// The review of the directive that just finished, while nothing moved on:
    /// same generation, nothing in flight or unverified, the same window still
    /// pinned and the shown words its own. Nil otherwise.
    var pendingReview: AgentReview? {
        guard let review = agentReview, review.id == generation, phase == .finished, !isBusy, unresolved == nil,
              targetIssue == nil, let target, target.sameWindow(as: review.target), caption == review.text,
              Self.reviewable(notice) else { return nil }
        return review
    }

    /// The pending review once more, with the pinned window re-read now (a
    /// changed window drops the target and yields nil). Begins, sends and
    /// confirms nothing; the review stays for the manual button.
    func takeReview(_ expected: AgentReview) -> AgentReview? {
        guard pendingReview == expected, let fresh = freshTarget(), fresh.sameWindow(as: expected.target),
              pendingReview == expected else { return nil }
        return AgentReview(text: expected.text, id: expected.id, target: fresh)
    }

    /// The pinned window re-read now, for words the person typed and handed
    /// to the agent panel by hand: the same window (bundle, pid, window id)
    /// while nothing is in flight, waiting or unverified; nil otherwise, also
    /// when the re-read fails or is ambiguous. Read only: the pin, notice and
    /// timers stay as they are; nothing begins, is sent or confirmed.
    func typedPinnedWindow() -> LiveTarget? {
        guard let pinned = target, targetIssue == nil, !isBusy, card == nil, unresolved == nil,
              case .success(let fresh) = environment.resolveTarget(), fresh.sameWindow(as: pinned) else { return nil }
        return fresh
    }

    /// The pending review `expected` is this directive's standalone pressed
    /// and released speech. Read only; false for typed, early, long or stale.
    func releasedSpeech(_ expected: AgentReview) -> Bool {
        guard let id = releasedReview, pendingReview == expected else { return false }
        return id == expected.id
    }

    /// Facts of the current voice press only; nil for typed directives.
    private var voice: LiveVoiceEvidence?
    private var cancelReference: (@MainActor () -> Void)?

    /// True while a locate digest is held for a follow-up.
    var holdsLocateReference: Bool { reference != nil }
    private var cancelDeadline: (@MainActor () -> Void)?
    private var cancelCard: (@MainActor () -> Void)?
    private var cancelArm: (@MainActor () -> Void)?
    private var cancelIdle: (@MainActor () -> Void)?
    private var cancelWait: (@MainActor () -> Void)?

    /// Seconds after the final was handed over (.thinking) or the confirm
    /// button was pressed (.working) that the phase chip may name once they
    /// have really passed. Display only: no deadline, idle limit or timing moves.
    static let waitMarks: [TimeInterval] = [2, 5, 10, 20]
    /// The latest mark the current wait has passed; nil on the fast path and
    /// as soon as that wait ends in any way.
    private(set) var waited: Int?

    init(environment: Environment) { self.environment = environment }

    /// A directive or card is in flight.
    var isBusy: Bool {
        begun || card != nil || [.preparing, .listening, .finalizing, .thinking, .confirming, .working].contains(phase)
    }

    private var listeningPhases: [Phase] { [.preparing, .listening, .finalizing] }

    var cardArmed: Bool {
        guard let card else { return false }
        return environment.now() - card.shownAt >= Self.cardArmDelay
    }

    /// Whole seconds left of the waiting card's own lifetime, rounded up from
    /// the session's monotonic clock; nil without a card awaiting its click or
    /// once its lifetime has passed. Display only: the expiry stays cancelCard's.
    var cardRemainingSeconds: Int? {
        guard phase == .confirming, let card else { return nil }
        let left = Self.cardLifetime - (environment.now() - card.shownAt)
        guard left > 0, left.isFinite else { return nil }
        return min(Int(Self.cardLifetime), Int(left.rounded(.up)))
    }

    /// Shortest wait between countdown ticks, so an early or drifting timer
    /// never turns into a tight loop.
    static let countdownMinimumTick: TimeInterval = 0.25

    /// One display tick, at the next whole-second change of the countdown,
    /// kept in cancelArm so every ending cancels it with the arm. Re-armed
    /// only by itself while the same card of the same generation still waits.
    /// It only re-renders: no deadline, readback or approval moves.
    private func scheduleCountdown(generation current: UInt64, token: String) {
        guard let card, let seconds = cardRemainingSeconds, seconds > 1 else { return }
        let left = Self.cardLifetime - (environment.now() - card.shownAt)
        let delay = max(Self.countdownMinimumTick, left - Double(seconds - 1) + 0.01)
        cancelArm = environment.after(delay) { [weak self] in
            guard let self, current == self.generation, self.phase == .confirming, self.card?.token == token else { return }
            self.scheduleCountdown(generation: current, token: token)
            self.changed()
        }
    }

    /// Identity of the one card awaiting its click: its directive's
    /// generation. A generation offers at most one card (cardOffered resets
    /// only with a new generation), so no two presentations share it. Never
    /// the token.
    var approvalID: UInt64? { phase == .confirming && card != nil ? generation : nil }

    // MARK: Person

    /// Pins the current frontmost window. Ends anything in flight first.
    func pin() {
        forgetReference()
        focus = nil
        settleAll()
        target = nil; caption = ""; timings = LiveTimings()
        switch environment.resolveTarget() {
        case .success(let fresh):
            target = fresh; targetIssue = nil
            notice = unresolved ?? .ready
            restartIdle()
        case .failure(let issue):
            targetIssue = issue
            notice = unresolved ?? .target(issue)
            stopIdle()
        }
        changed()
    }

    /// The home hand-off's pin. Ends anything in flight first, like pin().
    /// With `expected`, only that exact window (same bundle, pid and window
    /// id) is pinned; with nil, or any other front window, nothing is pinned
    /// and `issue` asks the person to choose a window and press 대상 지정.
    func pin(expecting expected: LiveTarget?, otherwise issue: LiveTargetIssue = .changed) {
        forgetReference()
        focus = nil
        settleAll()
        target = nil; caption = ""; timings = LiveTimings()
        if let expected, case .success(let fresh) = environment.resolveTarget(), fresh.sameWindow(as: expected) {
            target = fresh; targetIssue = nil
            notice = unresolved ?? .ready
            restartIdle()
        } else {
            targetIssue = issue
            notice = unresolved ?? .target(issue)
            stopIdle()
        }
        changed()
    }

    /// Mouse or key down on the talk control.
    func pressBegan() {
        // The old directive ends before the microphone starts.
        if settleAll() { notice = .uncertain; return changed() }
        guard freshTarget() != nil else { return changed() }
        caption = ""; lastPartial = ""
        timings = LiveTimings()
        timings.pressed = environment.now()
        voice = LiveVoiceEvidence()
        phase = .preparing; notice = .preparing
        let current = generation
        environment.speech.start { [weak self] event in self?.speech(event, current) }
        restartIdle()
        changed()
    }

    /// Talk control released: finalize what was heard.
    func pressEnded() {
        switch phase {
        case .listening:
            phase = .finalizing; notice = .finalizing
            timings.released = environment.now()
            environment.speech.finish()
            changed()
        case .preparing:
            environment.speech.finish()       // reports released_early
        case .finalizing:
            break
        default:
            // The directive already ended (e.g. an early error); make sure
            // no press is left recording. Cancel is idempotent and silent.
            environment.speech.cancel()
        }
    }

    /// Return in the text field.
    func submit(_ text: String) {
        // A typed stop word ends things here: no new directive, nothing sent.
        if LiveText.isExactStop(text) { return stopLocally() }
        if settleAll() { notice = .uncertain; return changed() }
        switch LiveText.check(text) {
        case .failure(let problem):
            if problem == .tooLong, let long = reviewableLong(text) {
                timings = LiveTimings()
                return reviewLocally(long)
            }
            notice = Self.notice(for: problem)
            return changed()
        case .success(let clean):
            caption = clean
            timings = LiveTimings()
            guard ensureBegun() else { return changed() }
            sendFinal(clean)
            restartIdle()
            changed()
        }
    }

    /// The person is typing: any older card or directive is void.
    func textEdited() {
        restartIdle()
        // A new command is being written: earlier survey numbers go now.
        if endMarks() { changed() }
        guard isBusy else { return }
        settle(.editing)
    }

    /// Only a pointer click on the card's own button reaches this with true.
    func confirm(byPointer: Bool) {
        guard byPointer, let current = card, phase == .confirming, sentKind == nil else { return }
        let age = environment.now() - current.shownAt
        guard age >= Self.cardArmDelay else { return }
        guard age < Self.cardLifetime else { return settle(.expired) }
        guard freshTarget() != nil else { return changed() }
        card = nil
        cancelCard?(); cancelCard = nil
        cancelArm?(); cancelArm = nil
        sentKind = current.kind
        sentScroll = current.scroll
        let clicked = environment.now()
        timings.click = clicked
        phase = .working; notice = .working
        let epoch = generation
        // Haejo's own ring and badges go before the token does, so the helper's
        // window check never meets them; the focus stays, so the panel keeps
        // clear of the place through the result.
        environment.overlay.clear()
        environment.channel.confirm(token: current.token)
        // A synchronous reply may already have ended it; its outcome stands, no deadline after it.
        if epoch == generation, phase == .working {
            armDeadline(Self.resultDeadline)
            armWait(since: clicked)
        }
        restartIdle()
        changed()
    }

    /// Stop button or Esc: nothing of this target's last request stays.
    func stop() {
        forgetReference()
        focus = nil
        caption = ""; timings = LiveTimings()
        settle(.stopped)
    }

    /// A spoken or typed final that is only a stop word. Ends everything in
    /// flight like Stop, before any new process and without sending the words.
    /// Not the Stop button's deliberate clear: an earlier unverified result
    /// keeps its warning, and a sent confirm reads as uncertain, never undone.
    private func stopLocally() {
        forgetReference()
        focus = nil
        caption = ""; timings = LiveTimings()
        let sent = settleAll()
        notice = sent ? .uncertain : unresolved ?? .stopped
        changed()
    }

    /// A press whose release can no longer arrive (the panel lost key, or a
    /// fresh space down shows the release was lost). Ends it like Stop and
    /// sends nothing, but it is not the person's clear: an earlier unverified
    /// result keeps its warning.
    func abandonPress() {
        forgetReference()
        focus = nil
        caption = ""; timings = LiveTimings()
        let sent = settleAll()
        notice = sent ? .uncertain : unresolved ?? .stopped
        changed()
    }

    /// Panel closed: nothing stays pinned.
    func close() {
        forgetReference()
        focus = nil
        settleAll()
        target = nil; targetIssue = nil; caption = ""; timings = LiveTimings()
        notice = unresolved ?? .ready
        stopIdle()
    }

    // MARK: World (each of these only ever cancels)

    /// A press, scroll or key in another app while something is in flight.
    func externalTakeover() {
        // Focus is no longer continuous: a held locate digest is gone too.
        let retracted = forgetReference()
        let unmarked = endMarks()
        guard isBusy else { return retracted || unmarked ? changed() : () }
        settle(.takeover)
    }

    /// Haejo's global stop (helper Esc or the menu's stop-all). Deny only.
    func runtimeStopAll() {
        let retracted = forgetReference()
        let unmarked = endMarks()
        guard isBusy else { return retracted || unmarked ? changed() : () }
        settle(.stoppedByRuntime)
    }

    func appActivated(pid: pid_t) {
        guard let target, pid != target.pid else { return }
        drop(.appChanged)
    }

    func appTerminated(pid: pid_t) {
        guard target?.pid == pid else { return }
        drop(.gone)
    }

    func spaceChanged() {
        guard target != nil || isBusy else { return }
        drop(.spaceChanged)
    }

    /// Sleep, lock or a user switch.
    func suspended() {
        guard target != nil || isBusy else { return }
        drop(.expired)
    }

    // MARK: Private

    private static func notice(for problem: LiveText.Problem) -> LiveNotice {
        switch problem {
        case .empty: return .needText
        case .tooLong: return .tooLong
        case .malformed: return .malformedInput
        }
    }

    private func changed() { onChange?() }

    /// Ends everything in flight. True when a confirm had been sent and no
    /// decisive reply arrived, i.e. the outcome is unknown.
    @discardableResult
    private func settleAll() -> Bool {
        let sent = sentKind != nil && phase == .working
        generation &+= 1
        environment.speech.cancel()
        environment.channel.cancel()
        environment.overlay.clear()
        cancelDeadline?(); cancelDeadline = nil
        cancelCard?(); cancelCard = nil
        cancelArm?(); cancelArm = nil
        stopWait()
        card = nil; preview = nil; voice = nil
        finalText = nil; agentReview = nil
        finalReleased = false; releasedReview = nil
        begun = false; finalSent = false; cardOffered = false; sentKind = nil; previewsClosed = false
        localScroll = nil; sentScroll = nil
        localMarksAsked = false
        cancelMarks?(); cancelMarks = nil; marksEpoch &+= 1
        phase = .idle
        endTimings()
        if sent { unresolved = .uncertain }
        return sent
    }

    /// Marks the measured request as over, so a missing caption or answer reads as missing.
    private func endTimings() {
        if timings.pressed != nil || timings.final != nil { timings.ended = true }
    }

    /// Cancel with `notice`, unless a sent confirm makes the outcome unknown.
    private func settle(_ notice: LiveNotice) {
        forgetReference()
        // Only a Stop while nothing at all is in flight (no press, final, card
        // or confirm) is the person's deliberate clear. A Stop that ends a newer
        // press still preparing, listening or finalizing only ends that press.
        let quiet = !isBusy
        let sent = settleAll()
        if !sent, notice == .stopped, quiet { unresolved = nil }
        if sent {
            self.notice = .uncertain
        } else if notice == .stopped, !quiet {
            self.notice = unresolved ?? .stopped
        } else {
            self.notice = notice
        }
        changed()
    }

    /// Ends a directive on its own reply without hiding a located highlight.
    private func finish(_ outcome: LiveNotice, keepHighlight: Bool) {
        let sent = sentKind
        generation &+= 1
        environment.speech.cancel()           // an early end must not leave the microphone on
        environment.channel.cancel()
        if !keepHighlight { environment.overlay.clear(); preview = nil }
        cancelDeadline?(); cancelDeadline = nil
        cancelCard?(); cancelCard = nil
        cancelArm?(); cancelArm = nil
        stopWait()
        card = nil; voice = nil
        finalText = nil; agentReview = nil
        finalReleased = false; releasedReview = nil
        begun = false; finalSent = false; cardOffered = false; sentKind = nil; previewsClosed = false
        let scrolled = sentScroll
        localScroll = nil; sentScroll = nil
        localMarksAsked = false
        cancelMarks?(); cancelMarks = nil; marksEpoch &+= 1
        phase = .finished
        endTimings()
        if sent != nil, ![.verified, .dispatched, .unknown].contains(outcome) {
            notice = .uncertain
        } else {
            notice = outcome
        }
        // A pressed scroll ends as its own exact readback or as unverified;
        // it never reads as a money result, and nothing else reads as a scroll.
        let matched = scrolled.map { outcome == .scrollVerified($0) } ?? false
        if scrolled != nil { notice = matched ? outcome : .scrollUnverified }
        // Only a matched readback settles a pressed confirmation.
        if sent != nil { unresolved = outcome == .verified || matched ? nil : notice }
    }

    private func drop(_ issue: LiveTargetIssue) {
        forgetReference()
        focus = nil
        settleAll()
        target = nil; targetIssue = issue
        notice = unresolved ?? .target(issue)
        stopIdle()
        changed()
    }

    /// The pinned window, re-read now. Any difference drops it.
    private func freshTarget() -> LiveTarget? {
        guard let pinned = target else {
            notice = .target(targetIssue ?? .noWindow)
            return nil
        }
        switch environment.resolveTarget() {
        case .success(let fresh) where fresh.sameWindow(as: pinned):
            target = fresh
            return fresh
        case .success:
            drop(.changed)
        case .failure(let issue):
            drop(issue == .ownApp || issue == .noFrontApp ? .appChanged : .changed)
        }
        return nil
    }

    private func ensureBegun() -> Bool {
        if begun { return true }
        guard let fresh = freshTarget() else { return false }
        begun = true
        let current = generation
        // One use: the next directive takes the digest or it is gone, even if it fails to begin.
        let held = reference
        forgetReference()
        environment.channel.begin(bundle: fresh.bundle, pid: fresh.pid, windowID: fresh.windowID) { [weak self] reply in
            self?.receive(reply, current)
        }
        // A synchronous reply (e.g. a launch failure) may already have ended this directive.
        guard current == generation, begun else { return false }
        if let held, held.target.sameWindow(as: fresh), environment.now() - held.at <= Self.referenceLifetime {
            environment.channel.setLocateReference(held.value)
        }
        return true
    }

    /// Drops the held digest. A notice still offering the follow-up stops
    /// offering it; true when that notice changed.
    @discardableResult
    private func forgetReference() -> Bool {
        reference = nil
        cancelReference?(); cancelReference = nil
        guard notice == .located(followUp: true) else { return false }
        notice = .located(followUp: false)
        return true
    }

    /// Holds a located reply's digest for the next directive; true only when
    /// one is actually held.
    private func remember(_ reply: LiveReply) -> Bool {
        forgetReference()
        guard reply.state == "located", reply.kind == "locate", let value = reply.reference,
              Self.isReference(value), let target else { return false }
        reference = LocateReference(value: value, target: target, at: environment.now())
        cancelReference = environment.after(Self.referenceLifetime) { [weak self] in
            guard let self, self.reference?.value == value else { return }
            // Expiry never extends anything; it only stops offering the follow-up.
            guard self.forgetReference(), !self.isBusy else { return }
            self.notice = .referenceExpired
            self.changed()
        }
        return true
    }

    /// True while survey numbers this session drew may still be up.
    var showsMarks: Bool { cancelMarks != nil }

    /// Ends survey numbers that may still be up: the overlay clears them, the
    /// panel no longer keeps off their area, and the notice stops saying they
    /// are shown. True when the notice or the panel's focus changed. While
    /// marks are up the focus is theirs: any later directive ends them first.
    @discardableResult
    private func endMarks() -> Bool {
        guard cancelMarks != nil else { return false }
        cancelMarks?(); cancelMarks = nil; marksEpoch &+= 1
        environment.overlay.clear()
        let moved = focus != nil
        focus = nil
        guard case .surveyMarked(let survey, let shown) = notice else { return moved }
        notice = .surveyMarksEnded(survey, shown: shown)
        return true
    }

    /// One read-only survey answer: numbers drawn if asked for, never a card,
    /// a target, a digest or anything kept for the next directive.
    private func survey(_ reply: LiveReply, _ current: UInt64) {
        guard finalSent, !cardOffered, sentKind == nil, phase == .thinking, localScroll == nil, let target,
              let windowFrame = reply.windowFrame, let found = LiveSurvey(reply),
              (found.markKind != nil) == localMarksAsked else { return settle(.protocolError) }
        if let voice, let doubt = LiveVoiceCheck.surveyDoubt(voice) { return settle(.voiceDoubt(doubt)) }
        guard let rows = reply.marks, found.markKind != nil else {
            environment.overlay.clear()
            focus = nil
            return finish(.surveyCounted(found), keepHighlight: false)
        }
        // The panel steps off the marked area first; the overlay leaves out what it covers.
        let area = rows.map { CGRect(x: $0[1], y: $0[2], width: $0[3], height: $0[4]) }.reduce(CGRect.null) { $0.union($1) }
        focus = area
        focusIsScroll = false
        onFocus?()
        guard current == generation else { focus = nil; return }
        let drawn = environment.overlay.showMarks(windowID: target.windowID, pid: target.pid, windowFrame: windowFrame,
                                                  marks: rows)
        // Only numbers that were asked for count, once each, ascending.
        let shown = found.requested.filter(drawn.contains)
        if shown.isEmpty { environment.overlay.clear(); focus = nil }
        finish(.surveyMarked(found, shown: shown), keepHighlight: !shown.isEmpty)
        guard !shown.isEmpty else { return }
        marksEpoch &+= 1
        let epoch = marksEpoch
        cancelMarks = environment.after(Self.marksLifetime) { [weak self] in
            guard let self, self.marksEpoch == epoch, self.cancelMarks != nil else { return }
            self.endMarks()
            self.changed()
        }
    }

    private func sendFinal(_ text: String) {
        guard !finalSent else { return settle(.protocolError) }
        finalSent = true
        localScroll = LiveScrollGrammar.direction(of: text)
        let lowered = text.lowercased()
        localMarksAsked = lowered.contains("번호") || lowered.contains("number")
        let handed = environment.now()
        timings.final = handed
        // A preview of other words than the final must not stand beside it;
        // the same words keep theirs. No later preview paints over the final's work.
        // A scroll is never answered by a place: its preview goes even for the
        // same words, so no Haejo ring or badge is up while its area is read.
        if text != lastPartial || localScroll != nil { withdrawPreview() }
        if localScroll != nil { environment.overlay.clear() }
        previewsClosed = true
        // A new instruction is the person moving on from an unverified one.
        unresolved = nil
        phase = .thinking; notice = .thinking
        let current = generation
        // Recorded before it goes out: a synchronous reply may end it in there.
        finalText = text
        environment.channel.final(text)
        // A synchronous reply may already have ended this directive or shown a
        // card with its own timers; no reply deadline after either.
        guard current == generation, phase == .thinking else { return }
        armDeadline(Self.replyDeadline)
        armWait(since: handed)
    }

    /// A clean final past the runtime's bound, kept whole, while an agent panel
    /// can review it and no earlier result is unverified; nil otherwise (then
    /// it is refused as too long, as before).
    private func reviewableLong(_ text: String) -> String? {
        guard offersAgentReview, unresolved == nil, target != nil else { return nil }
        return LiveText.reviewInput(text)
    }

    /// Ends the directive here on a long final for agent review. Nothing is
    /// handed to the runtime; the whole text is kept, never cut.
    private func reviewLocally(_ text: String) {
        forgetReference()
        caption = text
        guard freshTarget() != nil else { return changed() }
        finalText = text
        finalReleased = false             // a local long-text fallback is never released speech
        endForReview(.agentReview)
        restartIdle()
        changed()
    }

    /// Ends this directive with `outcome` and keeps its final for agent review
    /// only when it was this directive's whole final, no card was offered or
    /// pressed, and nothing taken back while speaking is missing from it.
    private func endForReview(_ outcome: LiveNotice) {
        let text = finalText
        var whole = sentKind == nil && !cardOffered
        if let voice, LiveVoiceCheck.surveyDoubt(voice) != nil { whole = false }
        let released = finalReleased && voice != nil
        finish(outcome, keepHighlight: false)
        guard whole, let text, let target, targetIssue == nil, unresolved == nil else { return }
        agentReview = AgentReview(text: text, id: generation, target: target)
        releasedReview = released ? generation : nil
        // A legacy hold reads as a neutral review while an agent panel can take it.
        if offersAgentReview, outcome == .held("unsupported_intent") { notice = .agentReview }
    }

    private func speech(_ event: LiveSpeechEvent, _ current: UInt64) {
        guard current == generation else { return }
        switch event {
        case .preparing:
            // Only confirms the press's own start; it never rewinds a later phase.
            guard phase == .preparing else { return }
            notice = .preparing
        case .listening:
            guard phase == .preparing || phase == .listening else { return }
            phase = .listening; notice = .listening
            if timings.listening == nil { timings.listening = environment.now() }
            guard ensureBegun() else { return changed() }
        case .partial(let text):
            // A preview only: shown, offered to the runtime as partial, never final.
            guard listeningPhases.contains(phase) else { return }
            caption = LiveText.display(text, limit: 2000)
            voice?.notePartial(caption)
            if timings.firstCaption == nil, timings.listening != nil, !caption.isEmpty {
                timings.firstCaption = environment.now()
            }
            let clean = LiveText.input(text)
            if phase == .finalizing {
                // Released: the caption and its evidence above still count, but no
                // new preview is asked for. One of other words is withdrawn.
                if clean != lastPartial { withdrawPreview() }
            } else {
                guard ensureBegun() else { return changed() }
                if let clean, clean != lastPartial {
                    lastPartial = clean
                    environment.channel.partial(clean)
                }
            }
        case .final(let text):
            guard listeningPhases.contains(phase) else { return }
            switch LiveText.check(text) {
            case .failure(let problem):
                if problem == .tooLong, let long = reviewableLong(text) {
                    voice?.noteFinal(long)
                    return reviewLocally(long)
                }
                caption = LiveText.display(text, limit: 2000)
                return settle(problem == .empty ? .speech("no_speech") : Self.notice(for: problem))
            case .success(let clean):
                // Only a whole stop word; partials and negations never stop here.
                if LiveText.isExactStop(clean) { return stopLocally() }
                caption = clean
                voice?.noteFinal(clean)
                // Released speech only: the press ended while listening, before this final.
                finalReleased = phase == .finalizing && timings.released != nil && voice != nil
                guard ensureBegun() else { return changed() }
                sendFinal(clean)
            }
        case .unavailable(let reason):
            // Once the final is out, the microphone's own end changes nothing.
            guard listeningPhases.contains(phase) else { return }
            notice = settleAll() ? .uncertain : .speech(reason)
        }
        restartIdle()
        changed()
    }

    private func receive(_ reply: LiveReply, _ current: UInt64) {
        guard current == generation, begun else { return }
        restartIdle()
        if reply.state != "preview" {
            if sentKind != nil {
                if timings.result == nil { timings.result = environment.now() }
            } else if finalSent, timings.answer == nil {
                timings.answer = environment.now()
            }
            if sentKind == nil { noteResponse() }
        }
        // Survey fields ride only on the survey's own answer, and "survey" on no other state.
        let surveyFields = reply.surveyCounts != nil || reply.surveyOrdered != nil || reply.markKind != nil
            || reply.marks != nil
        if reply.state != "surveyed", surveyFields || (reply.kind == "survey" && !["held", "stopped", "error"].contains(reply.state)) {
            return settle(.protocolError)
        }
        switch reply.state {
        case "surveyed":
            survey(reply, current)
            return changed()
        case "preview":
            guard [.preparing, .listening, .finalizing, .thinking].contains(phase) else { return settle(.protocolError) }
            // An older partial's preview still in flight never repaints a
            // withdrawn place or the final's work.
            guard !previewsClosed else { return }
            // A preview without a place (no match, stop, correction) clears the old one.
            // Its text only stands beside a ring the overlay actually shows.
            let seen = LivePreview(reply)
            let shown = highlight(reply)
            if shown { noteResponse() }
            preview = shown && !seen.isEmpty ? seen : nil
        case "located":
            guard [.preparing, .listening, .finalizing, .thinking].contains(phase) else { return settle(.protocolError) }
            // A scroll final is never answered by a place.
            guard localScroll == nil else { return settle(.protocolError) }
            let seen = LivePreview(reply)
            let shown = highlight(reply, final: true)
            guard current == generation else { return }     // ended while the panel moved
            // Located always ends the directive, also before a final. Without a
            // shown ring nothing claims a place: no text, no focus, no digest.
            guard shown else {
                finish(.locateHidden, keepHighlight: false)
                break
            }
            finish(.located(followUp: false), keepHighlight: true)
            preview = seen.isEmpty ? nil : seen
            if remember(reply) { notice = .located(followUp: true) }
        case "confirm":
            guard finalSent, !cardOffered, phase == .thinking, let target,
                  let offered = LiveCard(reply, now: environment.now(), targetBundle: target.bundle) else {
                return settle(.protocolError)
            }
            // A scroll card answers only the same exact scroll final, and a
            // scroll final is answered by no other card.
            guard offered.scroll?.direction == localScroll else { return settle(.protocolError) }
            // Deny only, after the card itself is valid: spoken directives must
            // have reached the final intact. The caption stays for review.
            if let voice, let plan = offered.scroll {
                if let doubt = LiveVoiceCheck.scrollDoubt(voice, plan: plan) { return settle(.voiceDoubt(doubt)) }
            } else if let voice, let doubt = LiveVoiceCheck.doubt(voice, kind: offered.kind, amount: offered.amount)
                ?? LiveVoiceCheck.rowDoubt(voice, row: offered.row) {
                return settle(.voiceDoubt(doubt))
            }
            cardOffered = true
            card = offered
            preview = nil
            phase = .confirming; notice = .confirm(offered.kind)
            cancelDeadline?(); cancelDeadline = nil
            stopWait()
            // The card stands on its own; a refused ring only leaves no focus,
            // except a scroll area's: the panel keeps clear of it (at least its
            // centre square), never refusing the card for the panel crossing it.
            highlight(reply, final: true, scroll: offered.scroll != nil)
            guard current == generation else { return }     // ended while the panel moved
            let token = offered.token
            cancelCard = environment.after(Self.cardLifetime) { [weak self] in
                guard let self, current == self.generation, self.card?.token == token else { return }
                self.settle(.expired)
            }
            // Re-render once the button becomes clickable, then once per shown second.
            cancelArm = environment.after(Self.cardArmDelay) { [weak self] in
                guard let self, current == self.generation, self.card?.token == token else { return }
                self.scheduleCountdown(generation: current, token: token)
                self.changed()
            }
        case "held":
            // Held ends this directive at any point; the microphone closes with it.
            // A location question gets location help, never a write example.
            let heldNotice: LiveNotice = localScroll != nil ? .held(reply.reason)
                : reply.kind == "locate" ? .locateHeld(reply.reason)
                : reply.kind == "survey" ? .surveyHeld(reply.reason) : .held(reply.reason)
            // Only a hold of this directive's own handed-over final may be reviewed.
            guard finalSent, Self.reviewable(heldNotice) else {
                finish(heldNotice, keepHighlight: false)
                break
            }
            endForReview(heldNotice)
        case "review":
            // A general request for the agent: the runtime did nothing on screen.
            // Exactly the bare frame, only as the answer to this directive's own
            // final; anything riding along or any other moment is refused.
            let bare = LiveReply(state: "review", reason: "agent_review", kind: nil, token: nil, label: nil, amount: nil,
                                 previous: nil, row: nil, windowFrame: nil, targetFrame: nil, number: nil)
            guard reply == bare, finalSent, !cardOffered, sentKind == nil, phase == .thinking, finalText != nil else {
                return settle(.protocolError)
            }
            // Words taken back while speaking never go on, not even for review.
            if let voice, let doubt = LiveVoiceCheck.surveyDoubt(voice) { return settle(.voiceDoubt(doubt)) }
            endForReview(.agentReview)
        case "verified":
            // A pressed scroll is verified only by its own exact readback.
            if let plan = sentScroll {
                let exact = reply.kind == "scroll" && reply.reason == "scroll_matched"
                    && reply.direction == plan.direction.rawValue && reply.scrollFrom == plan.from
                    && reply.scrollTo == plan.to && reply.label == nil && reply.amount == nil
                    && reply.previous == nil && reply.row == nil && reply.number == nil && reply.reference == nil
                finish(exact ? .scrollVerified(plan) : .scrollUnverified, keepHighlight: false)
                break
            }
            // A scroll readback never verifies anything else.
            guard reply.kind != "scroll", reply.direction == nil, reply.scrollFrom == nil, reply.scrollTo == nil else {
                return sentKind == nil ? settle(.protocolError) : finish(.unknown, keepHighlight: false)
            }
            // Only a set_amount readback can be verified; submit receipts never are.
            guard sentKind == "set_amount" || sentKind == "flow" else {
                return sentKind == nil ? settle(.protocolError) : finish(.unknown, keepHighlight: false)
            }
            finish(.verified, keepHighlight: true)
            ringVerified(reply)
        case "dispatched":
            guard sentKind != nil else { return settle(.protocolError) }
            finish(.dispatched, keepHighlight: true)
        case "unknown":
            // Like dispatched and verified: an outcome only exists after the press.
            guard sentKind != nil else { return settle(.protocolError) }
            finish(.unknown, keepHighlight: false)
        case "stopped":
            // An unpressed card's lifetime ended in the runtime, which starts its
            // clock a little before this session does: the same natural expiry as
            // cancelCard's, whichever comes first. After a click it never is.
            if reply.reason == "confirmation_expired", phase == .confirming, card != nil, sentKind == nil {
                return settle(.expired)
            }
            // The person's own stop word reads as their stop; anything else stopped the runtime.
            finish(reply.reason == "user_stop" ? .stopped : .stoppedByRuntime, keepHighlight: false)
        case "error":
            finish(.error(reply.reason), keepHighlight: false)
        default:
            return settle(.protocolError)
        }
        changed()
    }

    /// Shows the reply's place, or clears any older ring when it has none.
    @discardableResult
    /// `scroll` marks a scroll card's area: the panel keeps clear of it (or of
    /// its centre square) even when its ring is refused, since the helper
    /// needs that square uncovered at the click.
    private func highlight(_ reply: LiveReply, final: Bool = false, scroll: Bool = false) -> Bool {
        guard let target, let windowFrame = reply.windowFrame, let targetFrame = reply.targetFrame else {
            environment.overlay.clear()
            if final { focus = nil }
            return false
        }
        if final {
            let epoch = generation
            focus = targetFrame
            focusIsScroll = scroll
            onFocus?()
            // Whatever ended this directive meanwhile already cleared its place.
            guard epoch == generation else { focus = nil; return false }
        }
        environment.overlay.show(windowID: target.windowID, pid: target.pid, windowFrame: windowFrame,
                                 targetFrame: targetFrame, number: Self.badge(number: reply.number, row: reply.row),
                                 final: final)
        // The overlay refuses covered, moved or off-screen places; only a ring
        // that is up counts, and the panel need not avoid one that is not.
        guard environment.overlay.isShowing else {
            if final && !scroll { focus = nil }
            return false
        }
        return true
    }

    /// After a matched readback, the place is ringed again only if the reply
    /// names it and the overlay still finds it uncovered now. The panel's
    /// focus is left as it was; nothing is claimed if no ring appears. No badge.
    private func ringVerified(_ reply: LiveReply) {
        guard let target, let windowFrame = reply.windowFrame, let targetFrame = reply.targetFrame else { return }
        environment.overlay.show(windowID: target.windowID, pid: target.pid, windowFrame: windowFrame,
                                 targetFrame: targetFrame, number: nil, final: true)
    }

    /// Clears this directive's preview ring and text, and accepts no later preview.
    private func withdrawPreview() {
        previewsClosed = true
        if preview != nil || environment.overlay.isShowing { environment.overlay.clear() }
        preview = nil
    }

    /// First decisive reply or shown ring after the talk control was released.
    private func noteResponse() {
        if timings.released != nil, timings.response == nil { timings.response = environment.now() }
    }

    /// The ring's badge: the reply's own number, else its 1-based row when it
    /// fits a badge. Display only; nothing is selected by it.
    static func badge(number: Int?, row: Int?) -> Int? {
        if let number { return number }
        guard let row, (1...99).contains(row) else { return nil }
        return row
    }

    private func armDeadline(_ delay: TimeInterval) {
        cancelDeadline?()
        let current = generation
        cancelDeadline = environment.after(delay) { [weak self] in
            guard let self, current == self.generation else { return }
            self.settle(.timeout)
        }
    }

    private func restartIdle() {
        cancelIdle?()
        guard target != nil else { cancelIdle = nil; return }
        cancelIdle = environment.after(Self.targetIdleLimit) { [weak self] in
            guard let self, self.target != nil else { return }
            // A confirmed action is waiting for its own deadline.
            if self.phase == .working { return self.restartIdle() }
            self.drop(.expired)
        }
    }

    private func stopIdle() {
        cancelIdle?(); cancelIdle = nil
    }

    /// One one-shot call per mark, only while the phase it was armed in
    /// lasts. A late call names the latest mark really passed, never more.
    private func armWait(since start: TimeInterval, from index: Int = 0) {
        cancelWait?(); cancelWait = nil
        guard index < Self.waitMarks.count else { return }
        let current = generation, waiting = phase
        cancelWait = environment.after(max(0, start + Self.waitMarks[index] - environment.now())) { [weak self] in
            guard let self, current == self.generation, self.phase == waiting else { return }
            // The real scheduler rounds its delay down to whole milliseconds.
            let elapsed = self.environment.now() - start + 0.001
            guard let reached = Self.waitMarks.lastIndex(where: { $0 <= elapsed }), reached >= index else {
                return self.armWait(since: start, from: index)
            }
            self.waited = Int(Self.waitMarks[reached])
            self.armWait(since: start, from: reached + 1)
            self.changed()
        }
    }

    private func stopWait() {
        cancelWait?(); cancelWait = nil
        waited = nil
    }
}

// MARK: Takeover

/// Whether an input event outside Haejo's panel counts as the person taking
/// over. Haejo's own windows and the helper's approval/indicator windows do
/// not; an owner that cannot be identified does (cancelling is the safe side).
enum LiveTakeover {
    static let exemptBundles: Set<String> = ["open330.haejo.helper", "open330.haejo.app", "open330.haejo.app.dev"]

    static func counts(ownerPID: pid_t?, ownerBundle: String?, ownPID: pid_t) -> Bool {
        if let ownerPID, ownerPID == ownPID { return false }
        if let ownerBundle, exemptBundles.contains(ownerBundle) { return false }
        return true
    }
}

// MARK: Placement

enum LivePanelPlacement {
    static let bottomMargin: CGFloat = 24
    static let sideMargin: CGFloat = 12

    /// Cocoa (y up) rect for a Quartz (y down) rect.
    static func cocoa(_ quartz: CGRect, primaryHeight: CGFloat) -> CGRect {
        CGRect(x: quartz.minX, y: primaryHeight - quartz.maxY, width: quartz.width, height: quartz.height)
    }

    /// Index of the screen showing most of the target, else the first one.
    static func screenIndex(for target: CGRect?, screens: [CGRect]) -> Int? {
        guard !screens.isEmpty else { return nil }
        guard let target else { return 0 }
        var best: (index: Int, area: CGFloat) = (0, 0)
        for (index, frame) in screens.enumerated() {
            let overlap = frame.intersection(target)
            let area = overlap.isNull ? 0 : overlap.width * overlap.height
            if area > best.area { best = (index, area) }
        }
        return best.index
    }

    /// Room kept around a ringed place (ring outset, badge and stroke).
    static let ringMargin: CGFloat = 14

    /// Bottom-centred unless that covers `avoid` (Cocoa rect of the ringed
    /// place); then top-centred, left or right of it, whichever fits first
    /// on the same visible frame. If none fits, bottom-centred as before.
    static func origin(size: CGSize, visible: CGRect, avoid: CGRect?) -> CGPoint {
        origin(size: size, visible: visible, avoid: avoid, essential: nil)
    }

    /// As above; when no place keeps clear of the whole of `avoid`, the same
    /// places in the same order are tried against `essential` alone (a
    /// scroll area's centre square, which the helper requires uncovered),
    /// then bottom-centred. Without `essential`, or when the whole place can
    /// be avoided, exactly the result above.
    static func origin(size: CGSize, visible: CGRect, avoid: CGRect?, essential: CGRect?) -> CGPoint {
        let bottom = origin(size: size, visible: visible)
        func away(from area: CGRect?) -> CGPoint? {
            guard let area, !area.isNull, !area.isEmpty else { return nil }
            let keepOut = area.insetBy(dx: -ringMargin, dy: -ringMargin)
            func clear(_ point: CGPoint) -> Bool {
                let frame = CGRect(origin: point, size: size)
                return visible.contains(frame) && !frame.intersects(keepOut)
            }
            let top = CGPoint(x: bottom.x, y: (visible.maxY - sideMargin - size.height).rounded())
            let left = CGPoint(x: (keepOut.minX - sideMargin - size.width).rounded(), y: bottom.y)
            let right = CGPoint(x: (keepOut.maxX + sideMargin).rounded(), y: bottom.y)
            return [bottom, top, left, right].first(where: clear)
        }
        return away(from: avoid) ?? away(from: essential) ?? bottom
    }

    /// The helper's scroll check area: the centred square of at most 48 pt
    /// (smaller for a smaller area). Same in Quartz and Cocoa coordinates.
    static let coreSide: CGFloat = 48
    static func scrollCore(of area: CGRect) -> CGRect? {
        guard !area.isNull, area.width.isFinite, area.height.isFinite, area.width > 0, area.height > 0 else { return nil }
        let side = min(coreSide, area.width, area.height)
        return CGRect(x: area.midX - side / 2, y: area.midY - side / 2, width: side, height: side)
    }

    /// Bottom-centred inside `visible`, clamped so the whole panel (and above
    /// all its top row with the close button) stays on screen.
    static func origin(size: CGSize, visible: CGRect) -> CGPoint {
        let minX = visible.minX + sideMargin
        let maxX = max(minX, visible.maxX - sideMargin - size.width)
        let x = min(max(visible.midX - size.width / 2, minX), maxX)
        let y = min(visible.minY + bottomMargin, max(visible.minY, visible.maxY - size.height))
        return CGPoint(x: x.rounded(), y: y.rounded())
    }
}

// MARK: AppKit pieces

/// A key-capable panel that never activates Haejo. It becomes key only when
/// the person clicks the text field (becomesKeyOnlyIfNeeded).
final class LivePanelWindow: NSPanel {
    var onEscape: (() -> Void)?
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    override func cancelOperation(_ sender: Any?) { onEscape?() }
}

final class LiveSurfaceView: NSView {
    override var wantsUpdateLayer: Bool { true }
    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        layer?.cornerRadius = 16
        layer?.borderWidth = 1
        layer?.masksToBounds = true
    }
    required init?(coder: NSCoder) { nil }
    override func updateLayer() {
        effectiveAppearance.performAsCurrentDrawingAppearance {
            layer?.backgroundColor = liveCanvas.cgColor
            layer?.borderColor = NSColor.separatorColor.cgColor
        }
    }
    override func viewDidChangeEffectiveAppearance() { super.viewDidChangeEffectiveAppearance(); needsDisplay = true }
}

final class LiveCardView: NSStackView {
    /// A step that cannot be taken back (submit) gets a heavier edge.
    var emphasis = false { didSet { needsDisplay = true } }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        layer?.borderWidth = emphasis ? 2 : 1
        effectiveAppearance.performAsCurrentDrawingAppearance {
            layer?.backgroundColor = liveCardFill.cgColor
            layer?.borderColor = (emphasis ? liveCoralLine : liveCoral.withAlphaComponent(0.55)).cgColor
        }
    }
    override func viewDidChangeEffectiveAppearance() { super.viewDidChangeEffectiveAppearance(); needsDisplay = true }
}

/// The status pill in the header: a symbol and words, never color alone.
final class LiveChipView: NSStackView {
    enum Tone { case neutral, accent, success, warning }
    var tone: Tone = .neutral { didSet { needsDisplay = true } }
    override var wantsUpdateLayer: Bool { true }
    var fill: NSColor {
        switch tone {
        case .neutral: return liveChipNeutral
        case .accent: return liveChipAccent
        case .success: return liveChipSuccess
        case .warning: return liveChipWarning
        }
    }
    var ink: NSColor {
        switch tone {
        case .neutral: return liveMuted
        case .accent: return liveAccentText
        case .success: return liveSuccess
        case .warning: return liveWarning
        }
    }
    override func updateLayer() {
        layer?.cornerRadius = bounds.height / 2
        effectiveAppearance.performAsCurrentDrawingAppearance { layer?.backgroundColor = fill.cgColor }
    }
    override func layout() { super.layout(); needsDisplay = true }
    override func viewDidChangeEffectiveAppearance() { super.viewDidChangeEffectiveAppearance(); needsDisplay = true }
}

/// Buttons in a panel of an inactive app take the first click.
final class LiveFirstMouseButton: NSButton {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// A pointer-only control. It is never first responder, has no key
/// equivalent and refuses Accessibility press, so keyboard, auto-repeat,
/// Voice Control and VoiceOver cannot trigger it.
class LivePointerControl: NSView {
    var title: String { didSet { needsDisplay = true; setAccessibilityLabel(title); invalidateIntrinsicContentSize() } }
    var symbolName: String?
    var isEnabled = true { didSet { needsDisplay = true; setAccessibilityEnabled(isEnabled) } }
    var isPressed = false { didSet { needsDisplay = true } }
    /// Filled coral marks the one primary action on screen; otherwise a coral edge.
    var filled = true { didSet { needsDisplay = true } }
    /// A secondary microphone while the previous result still needs checking.
    var subdued = false { didSet { needsDisplay = true } }
    var controlHeight: CGFloat = 30 { didSet { invalidateIntrinsicContentSize() } }
    var minimumWidth: CGFloat = 0 { didSet { invalidateIntrinsicContentSize() } }
    /// Shown instead of `symbolName` while not enabled: a locked, still readable button.
    var lockedSymbol: String? { didSet { needsDisplay = true } }

    init(title: String, symbol: String?) {
        self.title = title
        symbolName = symbol
        super.init(frame: .zero)
        setAccessibilityElement(true)
        setAccessibilityRole(.button)
        setAccessibilityLabel(title)
    }
    required init?(coder: NSCoder) { nil }

    override var acceptsFirstResponder: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override var mouseDownCanMoveWindow: Bool { false }
    override func performKeyEquivalent(with event: NSEvent) -> Bool { false }
    override func accessibilityPerformPress() -> Bool { false }

    private var font: NSFont { .systemFont(ofSize: NSFont.systemFontSize, weight: .semibold) }

    override var intrinsicContentSize: NSSize {
        let text = (title as NSString).size(withAttributes: [.font: font])
        let symbol = symbolName ?? lockedSymbol
        return NSSize(width: max(minimumWidth, ceil(text.width) + (symbol == nil ? 28 : 48)), height: controlHeight)
    }

    /// Fill, edge and text exactly as drawn in the current appearance.
    var palette: (fill: NSColor, edge: NSColor?, text: NSColor) {
        // Ink on coral keeps 5.6:1 contrast in both themes (see CoralButton).
        if isEnabled {
            if subdued { return (isPressed ? liveChipNeutral : .controlBackgroundColor, liveMuted, liveMuted) }
            if filled { return (isPressed ? (liveCoral.blended(withFraction: 0.15, of: .white) ?? liveCoral) : liveCoral, nil, liveInk) }
            return (isPressed ? liveChipAccent : .controlBackgroundColor, liveCoralLine, .labelColor)
        }
        if lockedSymbol != nil { return (liveLockFill, liveCoralLine, .labelColor) }
        return (liveChipNeutral, nil, liveMuted)
    }

    override func draw(_ dirtyRect: NSRect) {
        let path = NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: 8, yRadius: 8)
        let palette = self.palette
        palette.fill.setFill(); path.fill()
        if let edge = palette.edge { edge.setStroke(); path.lineWidth = 1; path.stroke() }
        let color = palette.text
        let attributes: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: color]
        let size = (title as NSString).size(withAttributes: attributes)
        var x = (bounds.width - size.width) / 2
        if let symbolName = isEnabled ? symbolName : (lockedSymbol ?? symbolName),
           let image = NSImage(systemSymbolName: symbolName, accessibilityDescription: nil)?
               .withSymbolConfiguration(.init(pointSize: 13, weight: .semibold).applying(.init(paletteColors: [color]))) {
            x += 10
            image.draw(in: NSRect(x: x - image.size.width - 6, y: (bounds.height - image.size.height) / 2,
                                  width: image.size.width, height: image.size.height))
        }
        (title as NSString).draw(at: NSPoint(x: x, y: (bounds.height - size.height) / 2), withAttributes: attributes)
    }
}

/// Hold to talk: down starts, up (anywhere) finishes. Disabling, hiding or
/// moving the control ends a held press silently, so a later up never
/// finishes it; the controller cancels the listening itself.
final class LiveHoldControl: LivePointerControl {
    var onPress: (() -> Void)?
    var onRelease: (() -> Void)?
    override var isEnabled: Bool { didSet { if !isEnabled { cancelPress() } } }
    /// Forgets the press without calling onRelease.
    func cancelPress() { isPressed = false }
    override func viewDidHide() { super.viewDidHide(); cancelPress() }
    override func viewWillMove(toWindow newWindow: NSWindow?) { super.viewWillMove(toWindow: newWindow); cancelPress() }
    override func mouseDown(with event: NSEvent) {
        // A quick second press counts too: it only listens, it never approves.
        guard isEnabled, !isPressed, !isHiddenOrHasHiddenAncestor else { return }
        isPressed = true
        onPress?()
    }
    override func mouseUp(with event: NSEvent) {
        guard isPressed else { return }
        isPressed = false
        onRelease?()
    }
}

/// Who posted a pointer event. Approval refuses events that this process or
/// a known Haejo app synthesized; hardware and other system events (source
/// 0) pass. Exact bundle IDs only, looked up for that one pid, nothing logged.
enum LiveEventSource {
    static let haejoBundles: Set<String> = ["open330.haejo.app", "open330.haejo.app.dev", "open330.haejo.helper",
                                            "open330.haejo"]

    static func isHaejo(sourcePID: Int64, ownPID: pid_t, bundle: (pid_t) -> String?) -> Bool {
        guard sourcePID > 0, sourcePID <= Int64(Int32.max) else { return false }
        let pid = pid_t(sourcePID)
        if pid == ownPID { return true }
        return bundle(pid).map(haejoBundles.contains) ?? false
    }

    @MainActor static func isHaejo(_ event: NSEvent) -> Bool {
        guard let source = event.cgEvent?.getIntegerValueField(.eventSourceUnixProcessID) else { return false }
        return isHaejo(sourcePID: source, ownPID: ProcessInfo.processInfo.processIdentifier,
                       bundle: { NSRunningApplication(processIdentifier: $0)?.bundleIdentifier })
    }
}

/// One deliberate click: press and release inside, single click only, on the
/// same armed card from down to up. Rebinding to another card (or to none),
/// any disable, hide or move to another window ends a press without a click.
final class LiveConfirmControl: LivePointerControl {
    var onClick: (() -> Void)?
    /// Replaceable only so tests can supply synthetic source facts.
    var isHaejoSourced: @MainActor (NSEvent) -> Bool = { LiveEventSource.isHaejo($0) }
    /// The armed card's session identity (LiveSession.approvalID); never its token.
    private(set) var boundKey: UInt64?
    private var downInside = false
    override var isEnabled: Bool { didSet { if !(isEnabled && oldValue) { cancelPress() } } }

    /// Arms for one card, or for none. A different card voids a press in progress.
    func bind(_ key: UInt64?) {
        guard key != boundKey else { return }
        boundKey = key
        cancelPress()
    }

    /// Forgets a press in progress; its up can no longer click.
    func cancelPress() { downInside = false; isPressed = false }
    override func viewDidHide() { super.viewDidHide(); cancelPress() }
    override func viewWillMove(toWindow newWindow: NSWindow?) { super.viewWillMove(toWindow: newWindow); cancelPress() }

    override func mouseDown(with event: NSEvent) {
        downInside = isEnabled && event.type == .leftMouseDown && event.clickCount == 1 && !isHiddenOrHasHiddenAncestor
            && bounds.contains(convert(event.locationInWindow, from: nil)) && !isHaejoSourced(event)
        isPressed = downInside
    }
    override func mouseDragged(with event: NSEvent) {
        guard downInside else { return }
        isPressed = bounds.contains(convert(event.locationInWindow, from: nil))
    }
    override func mouseUp(with event: NSEvent) {
        let inside = bounds.contains(convert(event.locationInWindow, from: nil))
        let fire = downInside && inside && isEnabled && !isHiddenOrHasHiddenAncestor && event.type == .leftMouseUp
            && !isHaejoSourced(event)
        downInside = false; isPressed = false
        if fire { onClick?() }
    }
}

@MainActor private func liveLabel(_ text: String, size: CGFloat, weight: NSFont.Weight = .regular,
                       color: NSColor = .labelColor, width: CGFloat? = nil) -> NSTextField {
    let field = NSTextField(wrappingLabelWithString: text)
    field.font = .systemFont(ofSize: size, weight: weight)
    field.textColor = color
    field.setContentCompressionResistancePriority(.required, for: .vertical)
    field.setContentHuggingPriority(.required, for: .vertical)
    if let width {
        field.preferredMaxLayoutWidth = width
        field.widthAnchor.constraint(equalToConstant: width).isActive = true
    }
    return field
}

// MARK: Controller

/// The Live panel. Created from the menu only; nothing runs until show().
@MainActor final class LiveController: NSObject, NSTextFieldDelegate {
    static let width: CGFloat = 560
    /// Side padding of the panel, and of the card inside it.
    private static let edge: CGFloat = 16
    private static let cardEdge: CGFloat = 14

    /// The launcher accepts Live only from the installed, team-signed app.
    /// Development builds (open330.haejo.app.dev) never offer it.
    nonisolated static let hostIdentifier = "open330.haejo.app"
    nonisolated static func isAvailable(bundleIdentifier: String?) -> Bool { bundleIdentifier == hostIdentifier }

    private let root: URL
    private var session: LiveSession?
    private var panel: LivePanelWindow?
    private var observers: [NSObjectProtocol] = []
    private var distributedObserver: NSObjectProtocol?
    private var globalInput: Any?
    private var localKeys: Any?
    /// The microphone press belongs to a space key held in the panel.
    private var keyTalking = false
    /// That space key is still down: its repeats and release are swallowed,
    /// also after the press itself was cancelled.
    private var spaceHeld = false
    /// Accessibility only: the last panel state VoiceOver was told about or
    /// passed over (one card, its one expiry warning, one notice), so a
    /// re-render or countdown tick never repeats it. Memory only, never logged.
    private var spokenState: String?
    /// Accessibility only: replaceable so tests record instead of speaking.
    private var announcementSink: (@MainActor (String, NSAccessibilityPriorityLevel) -> Void)?
    /// Accessibility only: keeps the safe buttons' Tab stops in step with the panel's key state.
    private var keyTraversalObservers: [NSObjectProtocol] = []
    /// The chip's and the notice's symbol images, each made on first use and
    /// kept by this controller only. Keys come from the fixed symbol names in
    /// chipStyle and render and a tone, never from a transcript, label or target.
    private var statusImages: [StatusSymbol: NSImage] = [:]

    /// Below this width the header drops its wordmark and the repin title shortens.
    static let roomyWidth: CGFloat = 480
    /// The narrowest panel; small or zoomed screens get it instead of a cut-off one.
    static let compactWidth: CGFloat = 360
    /// Read-only questions the idle panel offers. A press only fills the field.
    /// Idle suggestions: read-only questions that work on any window.
    static let suggestions = ["이 화면에 뭐가 있어?", "버튼에 번호 붙여줘"]
    static let maxSuggestions = 2

    /// What the suggestion buttons offer now. After a survey answer, only
    /// questions about roles it found orderable (and numbers it really drew),
    /// each re-read when sent. Otherwise the idle questions. Fill only.
    static func suggestions(for session: LiveSession) -> [String] {
        switch session.notice {
        case .surveyCounted(let survey):
            guard let role = survey.ordered.first.map(LiveSurvey.noun) else { return [] }
            return ["첫 번째 \(role) 찾아줘", "\(role)에 번호 붙여줘"]
        case .surveyMarked(let survey, let shown), .surveyMarksEnded(let survey, let shown):
            guard let kind = survey.markKind else { return [] }
            let role = LiveSurvey.noun(kind)
            return shown.prefix(maxSuggestions).map { "\(LiveSurvey.ordinal($0)) \(role) 찾아줘" }
        default:
            return suggestions
        }
    }

    /// A survey answer is on the panel (its suggestions stand beside the transcript).
    private static func surveyShown(_ notice: LiveNotice) -> Bool {
        switch notice {
        case .surveyCounted, .surveyMarked, .surveyMarksEnded: return true
        default: return false
        }
    }

    /// The full width on a roomy screen, else what the visible frame leaves.
    static func panelWidth(visibleWidth: CGFloat) -> CGFloat {
        let room = (visibleWidth - 2 * LivePanelPlacement.sideMargin).rounded(.down)
        return room >= width ? width : max(compactWidth, room)
    }

    private(set) var panelWidth: CGFloat = LiveController.width
    /// Width constraints that follow the panel: the view and its inset from the panel width.
    private var widthRules: [(constraint: NSLayoutConstraint, inset: CGFloat, view: NSView)] = []

    private let wordmark = liveLabel("Haejo 라이브", size: 13, weight: .semibold)
    private let chipView = LiveChipView()
    private let chipIcon = NSImageView()
    private let phaseChip = liveLabel("", size: 11, weight: .semibold, color: liveMuted)
    private let appIcon = NSImageView()
    // Avoid re-querying Launch Services on each speech partial or countdown tick.
    private var iconOwner: (pid: pid_t, bundle: String)?
    private let targetLabel = liveLabel("", size: 12, weight: .semibold)
    private let repinButton = LiveFirstMouseButton(title: "대상 지정", target: nil, action: nil)
    private let closeButton = LiveFirstMouseButton(image: NSImage(systemSymbolName: "xmark", accessibilityDescription: "닫기") ?? NSImage(),
                                                  target: nil, action: nil)
    private let checkWindow = liveLabel(LiveNotice.checkWindow, size: 15, weight: .semibold)
    private let priorResult = liveLabel("", size: 12, color: liveWarning)
    private let caption = liveLabel("", size: 15, weight: .medium)
    private let suggestLead = liveLabel("이렇게 물어보세요", size: 12, color: liveMuted)
    private let suggestButtons = (0..<LiveController.maxSuggestions).map { _ in
        LiveFirstMouseButton(title: "", target: nil, action: nil)
    }
    /// Survey counts or the numbers drawn, first and largest; hidden otherwise.
    private let surveyLine = liveLabel("", size: 15, weight: .semibold)
    private let suggestRow = NSStackView()
    private let previewLine = liveLabel("", size: 12, color: liveMuted)
    private let cardView = LiveCardView()
    private let cardIcon = NSImageView()
    private let cardTitle = liveLabel("", size: 12, weight: .semibold, color: liveAccentText)
    private let cardSubject = liveLabel("", size: 13, weight: .medium)
    private let cardAmount = liveLabel("", size: 22, weight: .semibold)
    private let cardTarget = liveLabel("", size: 11, color: liveMuted)
    private let cardHint = liveLabel("", size: 11, color: liveMuted)
    private let cardLock = liveLabel("", size: 12, weight: .medium)
    private let cardCancel = LiveFirstMouseButton(title: "취소", target: nil, action: nil)
    private let confirmControl = LiveConfirmControl(title: "이 금액 입력", symbol: nil)
    private let noticeIcon = NSImageView()
    private let notice = liveLabel("", size: 12, color: liveMuted)
    private let field = NSTextField()
    private let holdControl = LiveHoldControl(title: "누르고 말하기", symbol: "mic.fill")
    private let stopButton = LiveFirstMouseButton(title: "중단", target: nil, action: nil)
    private let keyHint = liveLabel("", size: 11, color: liveMuted)
    /// Opens the agent panel for review with a draft; shown only when installed.
    private let agentButton = LiveFirstMouseButton(title: "에이전트…", target: nil, action: nil)
    /// Gap between the key hint and the agent button in the footer.
    private static let footerGap: CGFloat = 8
    /// Least slack a footnote keeps on its one line beside the agent button.
    private static let hintSlack: CGFloat = 8
    /// The agent button's fixed width: its longer title whole, measured once.
    private var agentWidth: CGFloat = 0
    /// The short title's own widths, with and without its symbol, measured
    /// once. Used only for a no-target hint that cannot fit beside `agentWidth`.
    private var agentShortWidth: CGFloat = 0
    private var agentBareWidth: CGFloat = 0
    private var agentWidthConstraint: NSLayoutConstraint?
    /// One-line widths of the fixed footer hints, each measured once. Keys are
    /// this file's own hint lines only, never a draft, caption or target.
    private var hintWidths: [String: CGFloat] = [:]
    private static let agentSymbol = NSImage(systemSymbolName: "text.bubble", accessibilityDescription: nil)
    private static let agentLongTitle = "에이전트로 보내기…"
    private static let agentShortTitle = "에이전트…"
    /// The footer was laid out with the button (the hook was installed before the panel).
    private var agentReserved = false

    /// Installed by the menu app: opens the agent panel with `draft` for
    /// review. It never sends; nil hides the agent button.
    var onAgentRequest: ((String) -> Void)?
    /// Installed by the menu app: the agent panel is recording or sending, so
    /// no press, directive or space talk starts here meanwhile.
    var isAgentBusy: (() -> Bool)?
    /// A press, directive or card of this panel is in flight.
    var isBusy: Bool { session?.isBusy == true || keyTalking || holdControl.isPressed }
    /// Installed by the menu app before show(): receives a finished final the
    /// agent panel may review, with the window it was said for, at most once
    /// per directive and only after the panel rendered that ending. It fills
    /// a draft for review only; nothing here sends or confirms. Nil keeps the
    /// manual agent button as the only way.
    var onAutomaticAgentReview: ((String, LiveTarget) -> Void)?
    /// True only while onAutomaticAgentReview runs for a final that was this
    /// directive's standalone pressed-and-released speech; false at every other
    /// moment (typed, early final, long-text fallback, manual button). It is
    /// provenance for the hook to read synchronously, never consent to send.
    private(set) var routingReleasedSpeech = false
    /// Runs a scheduled review after the current render (the field already
    /// cleared). The main actor's next turn by default; offscreen tests
    /// replace it to run the real callback at a moment of their choosing.
    var deferReview: (@escaping @MainActor @Sendable () -> Void) -> Void = { action in
        Task { @MainActor in action() }
    }
    /// The session review last scheduled: each finished directive goes at most once.
    private var routedReview: UInt64?
    /// Bumped by every show and close, so nothing scheduled before crosses them.
    private var routeEpoch: UInt64 = 0
    /// The session review whose final was taken as reviewable, so words the
    /// person typed afterwards void it for good.
    private var reviewSeen: UInt64?
    /// That final, kept only while it stands as reviewable outside local Live
    /// and the person typed nothing over it. Memory only, never logged.
    private var reviewedFinal: String?

    /// Installed by the menu app: a valid directive (a press that began
    /// listening, by pointer or space, or a typed final the session took)
    /// started for this exact pinned regular window, so a passive continuity
    /// check may begin. Called at most once per directive, never on show,
    /// pin or a refused press. It reads nothing and grants nothing here.
    var onBeginWindowCheck: ((LiveTarget) -> Void)?
    /// Installed by the menu app: the check begun above is over (stop,
    /// cancel, takeover, lost or changed window, sleep or lock, re-pin,
    /// failure, a local ending or close). Not called when an automatic agent
    /// review takes it over: onAutomaticAgentReview receives that window.
    var onEndWindowCheck: (() -> Void)?
    /// The window the current check was begun for; nil while none is running.
    private var windowCheck: LiveTarget?
    /// The review id scheduled for automatic routing and not yet routed; it
    /// keeps the check running across the deferred hand-over only.
    private var routePending: UInt64?

    init(root: URL) {
        self.root = root
        super.init()
    }

    /// Opens the panel and pins the frontmost window. Never activates Haejo.
    /// Chosen again while the panel is open with a directive or card in
    /// flight, it only brings the panel forward: no re-pin, nothing ends.
    func show() {
        guard Self.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }
        if let panel, Self.keepsWork(visible: panel.isVisible, busy: session?.isBusy == true) {
            panel.orderFrontRegardless()
            return
        }
        routeEpoch &+= 1
        let session = self.session ?? makeSession()
        let panel = self.panel ?? makePanel()
        installWatchers()
        switch Self.pinRequest {
        case .front: session.pin()   // onChange lays out the hidden panel before it appears
        case .exact(let expected): session.pin(expecting: expected)
        case .prompt(let issue): session.pin(expecting: nil, otherwise: issue)
        }
        panel.orderFrontRegardless()
        render()        // announce a missing target or unresolved result once visible
    }

    /// How show() pins: the front window (menu and every ordinary show), only
    /// an exact expected window, or nothing with a "choose a window" prompt.
    /// Changed only by the home hand-off, for exactly one show, via pinning.
    enum PinRequest: Equatable { case front, exact(LiveTarget), prompt(LiveTargetIssue) }
    private static var pinRequest: PinRequest = .front
    /// Runs `body` (one show) with `request`, then restores the previous one.
    static func pinning(_ request: PinRequest, _ body: () -> Void) {
        let prior = pinRequest
        pinRequest = request
        defer { pinRequest = prior }
        body()
    }

    /// A menu reselect never re-pins or ends work in flight on an open panel.
    nonisolated static func keepsWork(visible: Bool, busy: Bool) -> Bool { visible && busy }

    /// A directive or card is in flight; the menu's stop is usable then.
    var isBusy: Bool { session?.isBusy == true }

    /// Stops everything, releases the target and hides the panel.
    func close() {
        removeWatchers()
        spokenState = nil
        keyTalking = false; spaceHeld = false
        holdControl.cancelPress()
        confirmControl.bind(nil); confirmControl.isEnabled = false
        reviewedFinal = nil
        routeEpoch &+= 1
        routePending = nil
        endWindowCheck()
        session?.close()
        iconOwner = nil
        clearDraft()
        panel?.orderOut(nil)
    }

    // MARK: Building

    private func makeSession() -> LiveSession {
        let session = LiveSession(environment: .init(
            channel: LiveChannel(root: root),
            speech: LiveSpeech(),
            overlay: LiveOverlay(),
            resolveTarget: { LiveController.currentTarget() },
            now: { ProcessInfo.processInfo.systemUptime },
            after: { delay, action in
                let task = Task { @MainActor in
                    try? await Task.sleep(for: .milliseconds(Int(delay * 1000)))
                    guard !Task.isCancelled else { return }
                    action()
                }
                return { task.cancel() }
            }))
        session.onChange = { [weak self] in self?.render() }
        session.onFocus = { [weak self] in self?.render() }
        self.session = session
        return session
    }

    /// Frontmost regular app and its topmost window, from bounds only.
    static func currentTarget() -> Result<LiveTarget, LiveTargetIssue> {
        let front = NSWorkspace.shared.frontmostApplication.map {
            LiveFrontApp(pid: $0.processIdentifier, bundle: $0.bundleIdentifier, name: $0.localizedName,
                         regular: $0.activationPolicy == .regular)
        }
        let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]] ?? []
        return LiveTargetPicker.pick(front: front, ownPID: getpid(), windows: rows)
    }

    private func makePanel() -> LivePanelWindow {
        let panel = LivePanelWindow(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: 220),
                                    styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false       // Haejo is never the active app here
        panel.isReleasedWhenClosed = false
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isMovableByWindowBackground = false   // stays bottom-aligned
        panel.animationBehavior = .utilityWindow
        panel.collectionBehavior = [.fullScreenAuxiliary, .ignoresCycle]
        panel.title = "Haejo 라이브"
        panel.setAccessibilityLabel("Haejo 라이브")
        panel.onEscape = { [weak self] in
            guard let self else { return }
            _ = self.handleEscape(NSApp.currentEvent, editor: self.field.currentEditor() as? NSTextView)
        }

        let surface = LiveSurfaceView()
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 10
        stack.edgeInsets = NSEdgeInsets(top: 12, left: Self.edge, bottom: 12, right: Self.edge)
        stack.translatesAutoresizingMaskIntoConstraints = false
        surface.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: surface.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: surface.trailingAnchor),
            stack.topAnchor.constraint(equalTo: surface.topAnchor),
            stack.bottomAnchor.constraint(equalTo: surface.bottomAnchor),
        ])
        fit(surface, inset: 0)

        // Header: mark, wordmark, status; then the pinned app and window, repin, close.
        let mark = NSImageView()
        mark.image = NSImage(systemSymbolName: "waveform", accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: 14, weight: .semibold).applying(.init(paletteColors: [liveCoral])))
        closeButton.target = self
        closeButton.action = #selector(closePressed)
        closeButton.isBordered = false
        closeButton.refusesFirstResponder = true
        closeButton.toolTip = "닫기"
        closeButton.setAccessibilityLabel("닫기")
        closeButton.setAccessibilityHelp("라이브를 닫고 대상을 해제합니다. 확인하지 못한 결과는 다시 열어도 표시합니다.")
        chipIcon.imageScaling = .scaleProportionallyDown
        chipView.setViews([chipIcon, phaseChip], in: .leading)
        chipView.spacing = 4
        chipView.alignment = .centerY
        chipView.wantsLayer = true
        chipView.edgeInsets = NSEdgeInsets(top: 3, left: 8, bottom: 3, right: 9)
        chipView.setAccessibilityElement(true)
        chipView.setAccessibilityRole(.staticText)
        // One-line labels inside rows size from their own text.
        for line in [wordmark, phaseChip, suggestLead, cardTitle] {
            line.maximumNumberOfLines = 1
            line.cell?.wraps = false
        }
        appIcon.imageScaling = .scaleProportionallyUpOrDown
        appIcon.widthAnchor.constraint(equalToConstant: 16).isActive = true
        appIcon.heightAnchor.constraint(equalToConstant: 16).isActive = true
        // The app and window number only; the bundle stays in the tooltip, for
        // VoiceOver, and in full on every confirmation card.
        targetLabel.maximumNumberOfLines = 1
        targetLabel.cell?.wraps = false
        targetLabel.cell?.lineBreakMode = .byTruncatingTail
        targetLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        targetLabel.widthAnchor.constraint(lessThanOrEqualToConstant: 150).isActive = true
        repinButton.target = self
        repinButton.action = #selector(repinPressed)
        repinButton.bezelStyle = .rounded
        repinButton.controlSize = .small
        repinButton.refusesFirstResponder = true
        let spacer = NSView()
        spacer.setContentHuggingPriority(.init(1), for: .horizontal)
        let header = NSStackView(views: [mark, wordmark, chipView, spacer, appIcon, targetLabel, repinButton, closeButton])
        header.spacing = 8
        header.alignment = .centerY
        header.setCustomSpacing(6, after: appIcon)
        header.setCustomSpacing(10, after: repinButton)
        fit(header, inset: 2 * Self.edge)

        fit(checkWindow, inset: 2 * Self.edge)
        checkWindow.isHidden = true
        fit(priorResult, inset: 2 * Self.edge)
        priorResult.isHidden = true
        caption.maximumNumberOfLines = 3
        caption.lineBreakMode = .byTruncatingHead
        caption.setAccessibilityLabel("받아쓴 내용")
        fit(caption, inset: 2 * Self.edge)
        previewLine.maximumNumberOfLines = 1
        fit(previewLine, inset: 2 * Self.edge)
        // Long role lists wrap whole; nothing is cut at either end.
        surveyLine.maximumNumberOfLines = 0
        surveyLine.lineBreakMode = .byWordWrapping
        fit(surveyLine, inset: 2 * Self.edge)
        surveyLine.isHidden = true

        // Idle suggestions: quiet, small, and they only fill the field.
        for button in suggestButtons {
            button.target = self
            button.action = #selector(suggestionPressed(_:))
            button.bezelStyle = .push
            button.controlSize = .small
            button.font = .systemFont(ofSize: 12)
            button.refusesFirstResponder = true
            button.toolTip = "입력창에 채우기만 해요. 입력창을 클릭한 뒤 Return을 눌러야 전달돼요"
            button.setAccessibilityHelp("입력창에 이 문장을 채웁니다. 보내지는 않습니다.")
        }
        suggestRow.setViews([suggestLead] + suggestButtons, in: .leading)
        suggestRow.spacing = 6
        suggestRow.alignment = .centerY
        suggestRow.setCustomSpacing(8, after: suggestLead)
        suggestRow.setHuggingPriority(.defaultHigh, for: .horizontal)

        // Confirmation card: what, where, current → new, then cancel beside the one action.
        cardView.orientation = .vertical
        cardView.alignment = .leading
        cardView.spacing = 6
        cardView.edgeInsets = NSEdgeInsets(top: 12, left: Self.cardEdge, bottom: 12, right: Self.cardEdge)
        cardView.wantsLayer = true
        cardView.layer?.cornerRadius = 12
        cardView.layer?.borderWidth = 1
        cardIcon.imageScaling = .scaleProportionallyDown
        let cardHead = NSStackView(views: [cardIcon, cardTitle])
        cardHead.spacing = 6
        cardHead.alignment = .centerY
        cardHead.setHuggingPriority(.defaultHigh, for: .horizontal)
        // Long Korean labels and twelve-digit amounts wrap instead of clipping.
        cardSubject.maximumNumberOfLines = 0
        cardAmount.font = .monospacedDigitSystemFont(ofSize: 22, weight: .semibold)
        cardAmount.maximumNumberOfLines = 0
        cardTarget.maximumNumberOfLines = 0
        cardHint.maximumNumberOfLines = 0
        cardLock.maximumNumberOfLines = 0
        for label in [cardSubject, cardAmount, cardTarget, cardHint, cardLock] { fit(label, inset: 2 * (Self.edge + Self.cardEdge)) }
        confirmControl.isEnabled = false       // armed only by render, for one card
        confirmControl.controlHeight = 32
        confirmControl.minimumWidth = 120
        confirmControl.lockedSymbol = "lock.fill"
        confirmControl.onClick = { [weak self] in self?.confirmClicked() }
        confirmControl.setAccessibilityHelp("마우스로 직접 눌러야 실행됩니다. 키보드나 음성으로는 실행되지 않습니다.")
        confirmControl.toolTip = "마우스로 한 번 눌러 확인합니다"
        cardCancel.target = self
        cardCancel.action = #selector(cardCancelPressed)
        cardCancel.bezelStyle = .rounded
        cardCancel.refusesFirstResponder = true
        cardCancel.setAccessibilityLabel("취소")
        cardCancel.setAccessibilityHelp("실행하지 않고 카드를 닫습니다. 패널에 키보드 초점이 있으면 Esc로도 취소할 수 있어요.")
        let cardActions = NSStackView(views: [NSView(), cardCancel, confirmControl])
        cardActions.alignment = .centerY
        cardActions.spacing = 16
        fit(cardActions, inset: 2 * (Self.edge + Self.cardEdge))
        cardView.setViews([cardHead, cardSubject, cardAmount, cardTarget, cardHint, cardLock, cardActions], in: .leading)
        cardView.setCustomSpacing(2, after: cardHead)
        cardView.setCustomSpacing(2, after: cardAmount)
        cardView.setCustomSpacing(10, after: cardHint)
        cardView.setCustomSpacing(8, after: cardLock)
        fit(cardView, inset: 2 * Self.edge)
        cardView.isHidden = true

        // Survey notices say what was left out and why; they wrap in full.
        notice.maximumNumberOfLines = 0
        noticeIcon.imageScaling = .scaleProportionallyDown
        noticeIcon.widthAnchor.constraint(equalToConstant: 14).isActive = true
        noticeIcon.heightAnchor.constraint(equalToConstant: 15).isActive = true
        fit(notice, inset: 2 * Self.edge + 20)
        let noticeRow = NSStackView(views: [noticeIcon, notice])
        noticeRow.spacing = 6
        noticeRow.alignment = .top

        // Input row: text, hold to talk, stop.
        field.font = .systemFont(ofSize: 13)
        field.bezelStyle = .roundedBezel
        field.lineBreakMode = .byTruncatingHead
        field.usesSingleLineMode = true
        field.delegate = self
        field.setAccessibilityLabel("지시 입력")
        // A pointer press takes over; a still-held space no longer finishes it.
        // Never while the agent panel records or sends: one microphone, one operation.
        holdControl.onPress = { [weak self] in
            guard let self, self.isAgentBusy?() != true else { return }
            self.keyTalking = false; self.session?.pressBegan()
            self.beginWindowCheckIfLive()
        }
        holdControl.onRelease = { [weak self] in self?.session?.pressEnded() }
        stopButton.target = self
        stopButton.action = #selector(stopButtonPressed)
        stopButton.bezelStyle = .rounded
        stopButton.refusesFirstResponder = true
        stopButton.imagePosition = .imageLeading
        let inputRow = NSStackView(views: [field, holdControl, stopButton])
        inputRow.spacing = 8
        inputRow.alignment = .centerY
        fit(inputRow, inset: 2 * Self.edge)
        field.setContentHuggingPriority(.defaultLow, for: .horizontal)
        field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        holdControl.setContentHuggingPriority(.required, for: .horizontal)
        // Footer: the key hint at the left, the agent button at the bottom right.
        // Without the menu app's hook the key hint sits in the stack as before,
        // with its old width, and the button is not laid out at all.
        let offersAgent = onAgentRequest != nil
        agentReserved = offersAgent
        agentButton.target = self
        agentButton.action = #selector(agentPressed)
        agentButton.bezelStyle = .rounded
        agentButton.controlSize = .small
        agentButton.font = .systemFont(ofSize: 11)
        agentButton.imagePosition = .imageLeading
        agentButton.image = Self.agentSymbol
        agentButton.refusesFirstResponder = true
        // One fixed width for both titles, so neither truncates and the hint
        // never moves when the title changes.
        agentButton.title = Self.agentLongTitle
        let heldWidth = agentButton.intrinsicContentSize.width
        agentButton.title = Self.agentShortTitle
        agentWidth = offersAgent ? ceil(max(heldWidth, agentButton.intrinsicContentSize.width)) : 0
        agentShortWidth = offersAgent ? min(agentWidth, ceil(agentButton.intrinsicContentSize.width)) : 0
        agentButton.image = nil
        agentBareWidth = offersAgent ? min(agentShortWidth, ceil(agentButton.intrinsicContentSize.width)) : 0
        agentButton.image = Self.agentSymbol
        fit(keyHint, inset: offersAgent ? 2 * Self.edge + agentWidth + Self.footerGap : 2 * Self.edge)
        agentButton.isHidden = !offersAgent
        let footer: NSView
        if offersAgent {
            // Every frame fixed by explicit constraints: no stack, no ambiguity.
            let row = NSView()
            row.translatesAutoresizingMaskIntoConstraints = false
            for view in [keyHint, agentButton] as [NSView] {
                view.translatesAutoresizingMaskIntoConstraints = false
                row.addSubview(view)
            }
            fit(row, inset: 2 * Self.edge)
            let snug = row.heightAnchor.constraint(equalToConstant: 0)
            snug.priority = .defaultLow
            let agentWide = agentButton.widthAnchor.constraint(equalToConstant: agentWidth)
            agentWidthConstraint = agentWide
            NSLayoutConstraint.activate([
                keyHint.leadingAnchor.constraint(equalTo: row.leadingAnchor),
                keyHint.centerYAnchor.constraint(equalTo: row.centerYAnchor),
                agentButton.trailingAnchor.constraint(equalTo: row.trailingAnchor),
                agentButton.centerYAnchor.constraint(equalTo: row.centerYAnchor),
                agentWide,
                row.heightAnchor.constraint(greaterThanOrEqualTo: keyHint.heightAnchor),
                row.heightAnchor.constraint(greaterThanOrEqualTo: agentButton.heightAnchor),
                snug,
            ])
            footer = row
        } else {
            footer = keyHint
        }

        updateKeyHint(panelKey: false)

        // Tab order: field, fill-only suggestions, cancel or stop/clear,
        // repin and close. Approve and talk are never key views. AppKit
        // skips hidden and disabled ones; the buttons take focus only while the
        // panel is already key, so a click on them never makes the panel key.
        // The agent button joins only when offered, so without the hook the
        // loop is exactly the old one.
        let agentStop: [NSView] = offersAgent ? [agentButton] : []
        let traversal: [NSView] = [field] + suggestButtons + [cardCancel, stopButton, repinButton, closeButton] + agentStop
        for (index, view) in traversal.enumerated() { view.nextKeyView = traversal[(index + 1) % traversal.count] }
        for (name, key) in [(NSWindow.didBecomeKeyNotification, true), (NSWindow.didResignKeyNotification, false)] {
            keyTraversalObservers.append(NotificationCenter.default.addObserver(forName: name, object: panel, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.syncKeyTraversal(panelKey: key) }
            })
        }

        // Suggestions sit right above the field they fill; the talk control never moves for them.
        stack.setViews([header, checkWindow, priorResult, caption, surveyLine, previewLine, cardView, noticeRow, suggestRow, inputRow, footer],
                       in: .leading)
        stack.setCustomSpacing(14, after: header)
        // The notice is hidden under a card: the card's button keeps 40 pt from talk.
        stack.setCustomSpacing(28, after: cardView)
        stack.setCustomSpacing(14, after: noticeRow)
        stack.setCustomSpacing(12, after: suggestRow)
        stack.setCustomSpacing(8, after: inputRow)
        panel.contentView = surface
        self.panel = panel
        return panel
    }

    // MARK: Rendering

    /// An abandoned or invalid follow-up can change the latest notice without
    /// settling the earlier action. Only the session owns that outcome.
    private static func asksResultCheck(_ session: LiveSession) -> Bool {
        !session.isBusy && session.unresolvedNotice != nil
    }

    /// Keep the current issue alongside a previous result. In particular,
    /// "이전 요청을 취소했어요" would imply the approved action was undone.
    private static func followUpIssue(_ session: LiveSession) -> String? {
        guard asksResultCheck(session), session.unresolvedNotice != session.notice else { return nil }
        switch session.notice {
        case .editing: return "새로 입력하기 시작해 듣고 있던 말은 보내지 않았어요."
        case .speech(let reason): return speechFollowUp(reason)
        case .malformedInput: return "보이지 않는 제어 문자가 섞여 새 요청은 보내지 않았어요."
        case .needText: return "새 입력이 비어 있어요."
        case .tooLong: return "새 입력이 200자를 넘었어요."
        case .takeover: return "직접 조작이 감지되어 새 요청을 중단했어요."
        case .stopped, .stoppedByRuntime: return "새 요청을 중단했어요."
        default: return "새 요청 · " + session.notice.text
        }
    }

    /// Every speech failure over an unverified earlier result: only the new
    /// request is named, device/settings advice stays, and nothing invites a
    /// retry ("다시"), says "nothing was sent" or implies the earlier action
    /// was undone. Idle speech notices keep their full text (speechText).
    static func speechFollowUp(_ reason: String) -> String {
        switch reason {
        case "microphone_denied": return "새 요청은 듣지 못했어요. " + LiveNotice.speechText(reason)
        case "microphone_restricted": return "관리 정책으로 마이크가 제한돼 새 요청은 듣지 못했어요."
        case "microphone_usage_description_missing": return "이 빌드에서는 마이크를 쓸 수 없어 새 요청은 듣지 못했어요."
        case "released_during_permission": return "마이크 허용 창이 떠 있는 동안 손을 떼 새 요청은 듣지 않았어요."
        case "permission_timeout": return "마이크 허용 창의 답을 기다리다 새 요청 듣기를 멈췄어요."
        case "prepare_timeout": return "받아쓰기 준비가 오래 걸려 새 요청은 보내지 않았어요."
        case "released_early": return "버튼을 일찍 놓아 새 요청은 보내지 않았어요."
        case "microphone_unavailable", "audio_interrupted": return "새 요청을 듣는 중에 마이크 입력이 끊겼어요."
        case "no_audio_input": return "마이크에서 소리가 들어오지 않아 새 요청은 보내지 않았어요. 입력 장치를 확인해 주세요."
        case "silent_input": return "마이크 소리가 무음으로 들어와 새 요청은 보내지 않았어요. 마이크 음소거나 입력 음량을 확인해 주세요."
        case "model_unavailable": return "이 Mac에 한국어 받아쓰기가 준비돼 있지 않아 새 요청은 듣지 못했어요."
        case "no_speech": return "말소리를 듣지 못해 새 요청은 보내지 않았어요."
        case "unfinalized_speech": return "말을 끝까지 알아듣지 못해 새 요청은 보내지 않았어요."
        case "timeout": return "말을 마무리하는 데 오래 걸려 새 요청은 보내지 않았어요."
        case "too_long": return "너무 오래 눌러 새 요청은 보내지 않았어요."
        case "overflow": return "받아쓴 말이 너무 길어 새 요청은 보내지 않았어요."
        case "analyzer_failed": return "받아쓰기 중에 문제가 생겨 새 요청은 보내지 않았어요."
        default: return "받아쓰기를 하지 못해 새 요청은 보내지 않았어요."
        }
    }

    private func render() {
        guard let session, let panel else { return }
        session.offersAgentReview = offersAgents
        let busy = session.isBusy
        let checkResult = Self.asksResultCheck(session)
        phaseChip.stringValue = {
            // Waiting for the person's approval and not knowing a result never share a word.
            if checkResult { return "결과 미확인" }
            switch session.phase {
            case .idle: return session.target == nil ? "대상 없음" : session.notice.tone == .warning ? "멈춤" : "대기"
            case .preparing: return "준비 중"
            case .listening: return "듣는 중"
            case .finalizing: return "문장 확정 중"
            // A slow wait names only the elapsed mark really passed; no estimate, no stage.
            case .thinking: return session.waited.map { "확인 중 · \($0)초 경과" } ?? "확인 중"
            case .confirming: return "승인 대기"
            case .working: return session.waited.map { "결과 대기 · \($0)초 경과" } ?? "결과 확인 중"
            case .finished:
                if case .located = session.notice { return "찾음" }
                // Up to LiveSession.marksLifetime; a fixed figure, never a countdown.
                if case .surveyMarked(_, let shown) = session.notice, !shown.isEmpty {
                    return "번호 표시 중 · \(Int(LiveSession.marksLifetime))초"
                }
                switch session.notice.tone {
                case .success: return "완료"
                case .warning: return "멈춤"
                case .neutral: return "끝남"
                }
            }
        }()
        let chip = Self.chipStyle(session, checkResult: checkResult)
        chipView.tone = chip.tone
        phaseChip.textColor = chipView.ink
        Self.show(statusImage(.chip(symbol: chip.symbol, tone: chip.tone)) {
            NSImage(systemSymbolName: chip.symbol, accessibilityDescription: nil)?
                .withSymbolConfiguration(.init(pointSize: 10, weight: .bold).applying(.init(paletteColors: [chipView.ink])))
        }, in: chipIcon)
        chipView.setAccessibilityLabel("상태 " + phaseChip.stringValue)

        if let target = session.target {
            if iconOwner?.pid != target.pid || iconOwner?.bundle != target.bundle {
                appIcon.image = NSRunningApplication(processIdentifier: target.pid)?.icon
                    ?? NSImage(systemSymbolName: "app.dashed", accessibilityDescription: nil)
                iconOwner = (target.pid, target.bundle)
            }
            appIcon.isHidden = false
            targetLabel.stringValue = "\(target.name) · 창 \(target.windowID)"
            targetLabel.isHidden = false
            targetLabel.toolTip = "\(target.bundle) · 창 번호 \(target.windowID)"
            targetLabel.setAccessibilityLabel("대상 \(target.name), \(target.bundle), 창 번호 \(target.windowID)")
        } else {
            // The notice line says why; the header only offers the way back.
            iconOwner = nil
            appIcon.isHidden = true
            targetLabel.isHidden = true
        }
        fitHeader()

        // No example invites a repeat over an unverified result; the window it
        // went to is not named, since the pinned target may be another one now.
        checkWindow.isHidden = !checkResult
        let followUpIssue = Self.followUpIssue(session)
        priorResult.stringValue = followUpIssue == nil ? "" : session.unresolvedNotice?.text ?? ""
        priorResult.isHidden = priorResult.stringValue.isEmpty
        caption.stringValue = session.caption.isEmpty ? "" : "“\(session.caption)”"
        caption.textColor = checkResult ? liveMuted : .labelColor
        caption.isHidden = caption.stringValue.isEmpty
        // Survey counts or drawn numbers, the answer itself, before anything else.
        let surveyText = Self.surveyHeadline(session.notice)
        surveyLine.stringValue = surveyText.shown
        surveyLine.setAccessibilityLabel(surveyText.spoken)
        surveyLine.isHidden = surveyText.shown.isEmpty
        // Read-only questions, only on a calm panel with a target and nothing to
        // check; after a survey answer, next questions it makes possible.
        let offered = Self.suggestions(for: session)
        let calm = !busy && !checkResult && session.target != nil && session.notice.tone != .warning
            && (caption.isHidden || Self.surveyShown(session.notice))
        for (index, button) in suggestButtons.enumerated() {
            button.title = index < offered.count ? offered[index] : ""
            button.isHidden = index >= offered.count
            button.setAccessibilityLabel(button.title)
        }
        suggestLead.stringValue = Self.surveyShown(session.notice) ? "다음에 말해 보세요" : "이렇게 물어보세요"
        suggestRow.isHidden = !(calm && !offered.isEmpty)
        fitSuggestions()
        let previewText = session.preview?.summary ?? ""
        previewLine.stringValue = previewText.isEmpty ? "" : "찾은 항목 · " + previewText
        previewLine.isHidden = previewText.isEmpty

        if let card = session.card {
            cardView.isHidden = false
            cardView.emphasis = card.kind == "submit"
            let icon = card.scroll.map { $0.toEnd ? ($0.goesUp ? "arrow.up.to.line" : "arrow.down.to.line")
                                                  : ($0.goesUp ? "arrow.up" : "arrow.down") }
                ?? (card.kind == "submit" ? "paperplane.fill" : "hand.tap.fill")
            cardIcon.image = NSImage(systemSymbolName: icon, accessibilityDescription: nil)?
                .withSymbolConfiguration(.init(pointSize: 11, weight: .semibold).applying(.init(paletteColors: [liveAccentText])))
            cardTitle.stringValue = card.title
            confirmControl.title = card.buttonTitle
            cardSubject.stringValue = card.subject
            cardAmount.attributedStringValue = Self.amountText(card)
            cardAmount.setAccessibilityLabel(card.spokenChange)
            // The approval names the whole target: app, bundle and window.
            cardTarget.stringValue = session.target.map { "대상 \($0.name) · \($0.bundle) · 창 번호 \($0.windowID)" } ?? ""
            cardTarget.isHidden = cardTarget.stringValue.isEmpty
            cardHint.stringValue = card.note
            // A press binds to this card's session identity; another card, or arming, voids it.
            let armed = session.cardArmed
            confirmControl.bind(armed ? session.approvalID : nil)
            confirmControl.isEnabled = armed
            // One line at every width, locked, counting or not: nothing jumps when it
            // arms or ticks. The last seconds take the warning ink, never motion.
            let remaining = session.cardRemainingSeconds
            cardLock.stringValue = LiveCard.lockLine(armed: armed, remaining: remaining)
            cardLock.textColor = LiveCard.lockUrgent(armed: armed, remaining: remaining) ? liveWarning
                : armed ? liveMuted : .labelColor
            confirmControl.setAccessibilityValue(armed ? nil : "잠김")
        } else {
            cardView.isHidden = true
            confirmControl.bind(nil)
            confirmControl.isEnabled = false
        }

        // Clearing a warning cannot make a missing target ready for input.
        if let issue = session.targetIssue, !checkResult {
            notice.stringValue = LiveNotice.targetText(issue)
        } else {
            notice.stringValue = followUpIssue ?? Self.noticeText(session)
        }
        let noticeSymbol: String
        switch session.notice.tone {
        case .neutral: notice.textColor = liveMuted; noticeSymbol = busy ? "ellipsis.circle" : "info.circle"
        case .success: notice.textColor = liveSuccess; noticeSymbol = "checkmark.circle"
        case .warning: notice.textColor = liveWarning; noticeSymbol = "exclamationmark.triangle"
        }
        Self.show(statusImage(.notice(symbol: noticeSymbol, tone: session.notice.tone)) {
            NSImage(systemSymbolName: noticeSymbol, accessibilityDescription: nil)?
                .withSymbolConfiguration(.init(pointSize: 11, weight: .semibold).applying(.init(paletteColors: [notice.textColor ?? liveMuted])))
        }, in: noticeIcon)
        // A card says what, where, how much and how to approve; no line under it repeats that.
        notice.superview?.isHidden = session.card != nil

        // While a sent approval waits for its readback no new directive starts here.
        field.isEnabled = session.target != nil
        holdControl.isEnabled = session.target != nil && session.phase != .working
        // One coral fill at a time: talk while calm or talking, the card's own
        // button while a card is up, nothing while a request is in flight.
        holdControl.subdued = checkResult
        holdControl.filled = holdControl.isEnabled && !checkResult && (!busy || session.phase == .preparing || session.phase == .listening)
        holdControl.symbolName = holdControl.isEnabled ? "mic.fill" : "mic.slash.fill"
        updatePlaceholder()
        switch session.phase {
        case .listening: holdControl.title = "떼면 전달"
        case .preparing: holdControl.title = "준비 중…"
        case .finalizing: holdControl.title = "정리 중…"
        // Talking again ends the card or the request first; the title says so.
        case .confirming, .thinking: holdControl.title = "새로 말하기"
        case .working: holdControl.title = "마이크 꺼짐"
        default: holdControl.title = session.target == nil ? "마이크 꺼짐" : checkResult ? "마이크" : "누르고 말하기"
        }
        updateInputHelp(session, checkResult: checkResult)
        // The press ended without its release (stop, stop-all, target lost,
        // takeover): a later release must not finish anything.
        if session.phase != .preparing && session.phase != .listening { holdControl.isPressed = false; keyTalking = false }
        updateKeyHint(panelKey: panel.isKeyWindow)
        // Latest request's own durations, on demand only (no layout change).
        let timing = session.timings.summary
        notice.toolTip = timing
        notice.setAccessibilityHelp(timing)
        stopButton.isEnabled = true
        // The single cancellation button is beside the pending action. Once
        // sent, only waiting for a result can be stopped.
        stopButton.isHidden = session.card != nil
        stopButton.title = session.phase == .working ? "확인 중단" : busy ? "중단" : "지우기"
        // VoiceOver names the button as it reads.
        stopButton.setAccessibilityLabel(stopButton.title)
        // Stop stands out while anything is in flight: a symbol and heavier words.
        stopButton.image = busy ? Self.stopSymbol : nil
        stopButton.font = .systemFont(ofSize: NSFont.systemFontSize, weight: busy ? .semibold : .regular)
        for button in suggestButtons { button.isEnabled = calm }
        renderAgent(session, busy: busy, checkResult: checkResult)
        place(panel, near: session.target)
        // Only schedules (deferReview runs the route after this render), so
        // the announcement below stays this render's final step.
        scheduleReview(session)
        syncWindowCheck()
        accessibilityRendered(session, panel: panel)
    }

    // MARK: Agent handoff (opens the agent panel for review; never sends)

    /// Either agent hook is installed: general requests can be reviewed there.
    private var offersAgents: Bool { onAgentRequest != nil || onAutomaticAgentReview != nil }

    /// Only the final the session itself recorded for its finished directive
    /// may be offered, taken once per directive, and only while it stands
    /// reviewable outside local Live. Words typed over it void it for good.
    private func renderAgent(_ session: LiveSession, busy: Bool, checkResult: Bool) {
        if let review = session.pendingReview, Self.heldOutsideLive(session) {
            if reviewSeen != review.id {
                reviewSeen = review.id
                reviewedFinal = review.text
            }
        } else {
            reviewedFinal = nil
        }
        agentButton.isHidden = onAgentRequest == nil || !agentReserved
        // Typed words go first (agentDraft): then the title promises no held final.
        let typed = session.target != nil && field.isEnabled ? field.stringValue : ""
        let held = heldFinal(session) != nil && typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let title = held ? Self.agentLongTitle : Self.agentShortTitle
        let retitled = agentButton.title != title
        agentButton.title = title
        agentButton.setAccessibilityLabel(agentButton.title)
        // The footer room depends on the title: refit the hint to the one shown.
        if retitled { updateKeyHint(panelKey: panel?.isKeyWindow == true) }
        let help = held ? "라이브가 화면에서 하지 않은 이 문장을 에이전트 창에 채워 검토합니다. 바로 보내지 않아요."
            : typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? "에이전트 창을 엽니다. 입력창에 적은 글이 있으면 채워 두고, 바로 보내지는 않아요."
            : Self.typedAgentHelp
        agentButton.toolTip = help
        agentButton.setAccessibilityHelp(help)
        agentButton.isEnabled = !busy && !checkResult && !keyTalking && !holdControl.isPressed
            && session.unresolvedNotice == nil
        // The notice names the button only while a press really hands the held
        // final over: shown, enabled, held title and the agent panel free.
        let offered = held && !agentButton.isHidden && agentButton.isEnabled && isAgentBusy?() != true
        // The automatic review takes the same final under the same rules.
        let routes = held && onAutomaticAgentReview != nil && agentButton.isEnabled && isAgentBusy?() != true
        // Idle with a target: say that general requests work too (static words).
        let ready = session.notice == .ready && offersAgents && !busy && !checkResult && session.target != nil
            && session.targetIssue == nil
        let base = session.notice.text
        if [base, Self.handoffNotice(base), Self.routeNotice(base), Self.agentReady].contains(notice.stringValue) {
            notice.stringValue = routes ? Self.routeNotice(base) : offered ? Self.handoffNotice(base)
                : ready ? Self.agentReady : base
        }
    }

    /// The held notice, unchanged, then where to review it. Static words only.
    private static func handoffNotice(_ base: String) -> String {
        base + " ‘" + agentLongTitle + "’에서 검토하세요."
    }

    /// The ending's notice, then that the agent panel opens with the words for
    /// review only. Static words only.
    private static func routeNotice(_ base: String) -> String {
        base + " 에이전트 창에 이 문장을 채워 열어요. 검토하고 직접 보내기 전에는 보내지 않아요."
    }

    /// The button's help while typed words would go: where they open, that
    /// nothing goes out by itself, and what Return does instead. Static words.
    static let typedAgentHelp = "적은 글을 에이전트 창에 채워 검토하게 엽니다. 대상 창이 그대로 맨 앞에 있고 글이 그 창을 "
        + "가리킬 때만 창 정보 두 줄이 붙어요. 직접 보내기 전에는 보내지 않아요. 라이브에게 맡기려면 Return을 누르세요."

    /// The idle line while an agent panel can take general requests.
    static let agentReady = "누른 채 말하거나 적고 Return을 누르세요. 화면 질문은 라이브가 바로 답하고, "
        + "그 밖의 일반 요청은 에이전트 창에 채워 검토할 수 있어요."

    /// The session holds a reviewable final for its finished directive (the
    /// runtime's review, a legacy hold as outside local Live, or a read-only
    /// location miss): nothing ran, nothing is waiting and no earlier result
    /// is unverified.
    private static func heldOutsideLive(_ session: LiveSession) -> Bool {
        session.pendingReview != nil && session.phase == .finished && !session.isBusy
            && session.target != nil && session.targetIssue == nil && session.unresolvedNotice == nil
    }

    /// The held final as the person reviewed it, or nil (a partial, another
    /// window's words, a safety hold or anything older never qualifies).
    private func heldFinal(_ session: LiveSession) -> String? {
        guard Self.heldOutsideLive(session), let review = session.pendingReview, let kept = reviewedFinal,
              !kept.isEmpty, kept == review.text, kept == session.caption else { return nil }
        return kept
    }

    /// Schedules the automatic review of the final this render shows: once
    /// per finished directive, only when the agent button would hand over
    /// exactly that final now, to run after this render.
    private func scheduleReview(_ session: LiveSession) {
        guard onAutomaticAgentReview != nil, let review = session.pendingReview, routedReview != review.id,
              let held = heldFinal(session), held == review.text, agentDraft(session) == held else { return }
        routedReview = review.id
        routePending = review.id
        let id = review.id, text = review.text, epoch = routeEpoch
        deferReview { [weak self] in self?.routeReview(id: id, text: text, epoch: epoch) }
    }

    /// Hands the reviewed final to the agent panel if nothing moved on since
    /// it was scheduled: no show or close, no new press, edit, input-method
    /// text, card, stop, repin, lost or changed window, unverified result or
    /// busy agent panel. Fills a draft only; never sends, confirms or talks.
    private func routeReview(id: UInt64, text: String, epoch: UInt64) {
        if routePending == id { routePending = nil }
        guard epoch == routeEpoch, let session, let hook = onAutomaticAgentReview,
              let review = session.pendingReview, review.id == id, review.text == text,
              !spaceHeld, session.card == nil, session.unresolvedNotice == nil,
              heldFinal(session) == text, agentDraft(session) == text,
              let taken = session.takeReview(review), taken.text == text else { return syncWindowCheck() }
        routingReleasedSpeech = session.releasedSpeech(review)
        defer { routingReleasedSpeech = false }
        // The hook takes the running check over with this window: no end here.
        // A check begun for another window still ends.
        if let checked = windowCheck, checked.sameWindow(as: taken.target) { windowCheck = nil } else { endWindowCheck() }
        hook(taken.text, taken.target)
    }

    // MARK: Window check (notifies the menu app only; reads and sends nothing)

    /// Begins the check for the pinned window when the press or typed final
    /// just handled really started a directive (listening, in flight, or
    /// ended for a review that is scheduled to route). A check still running
    /// from an earlier directive ends first, so each directive begins once.
    private func beginWindowCheckIfLive() {
        guard let session, let target = session.target, session.targetIssue == nil,
              session.isBusy || (routePending != nil && session.pendingReview?.id == routePending) else { return }
        endWindowCheck()
        windowCheck = target
        onBeginWindowCheck?(target)
    }

    /// Ends the check unless the directive it was begun for is still in
    /// flight in the same window, or its review still waits for routing.
    private func syncWindowCheck() {
        guard let checked = windowCheck else { return }
        if let session, let target = session.target, session.targetIssue == nil, target.sameWindow(as: checked),
           session.isBusy || (routePending != nil && session.pendingReview?.id == routePending) { return }
        endWindowCheck()
    }

    private func endWindowCheck() {
        guard windowCheck != nil else { return }
        windowCheck = nil
        onEndWindowCheck?()
    }

    /// What the agent button hands over now: committed typed words for the
    /// pinned window first, else the held final, else an empty draft. Nil
    /// while anything is in flight, a card or unverified result stands, or
    /// the agent panel is busy.
    private func agentDraft(_ session: LiveSession) -> String? {
        guard !isBusy, !Self.asksResultCheck(session), session.unresolvedNotice == nil,
              isAgentBusy?() != true else { return nil }
        if let editor = field.currentEditor() as? NSTextView, editor.hasMarkedText() { return nil }
        let typed = session.target != nil && field.isEnabled ? field.stringValue : ""
        if !typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return typed }
        return heldFinal(session) ?? ""
    }

    /// What a menu switch to the agent panel takes along, under the same
    /// rules as the button; nil when nothing may go.
    func agentHandoff() -> String? {
        guard let session else { return nil }
        return agentDraft(session)
    }

    /// Whether this panel, open on screen, holds something a manual switch to
    /// the agent panel (menu, home) would lose by closing it: anything the
    /// hand-off refuses (input still composing, a card, an unverified result,
    /// work in flight), or words in the field the hand-off would not carry
    /// (the pin lost, the field disabled). `replacing` is a home draft that
    /// takes the agent panel instead of Live's words, so any words or held
    /// final count. A hidden or closed panel never holds anything. Read only.
    func holdsForAgentSwitch(replacing: Bool) -> Bool {
        guard panelShown, let session else { return false }
        return Self.keepsForAgentSwitch(handoff: agentDraft(session), field: field.stringValue, replacing: replacing)
    }

    /// The one rule for holdsForAgentSwitch, from what the hand-off would take
    /// (nil: nothing may go) and the words in the field now.
    nonisolated static func keepsForAgentSwitch(handoff: String?, field: String, replacing: Bool) -> Bool {
        guard let handoff else { return true }
        let typed = !field.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        if replacing { return typed || !handoff.isEmpty }
        return typed && handoff != field
    }

    /// Said on the panel when a manual switch to the agent panel kept it.
    static let agentSwitchKept = "라이브 창에 적은 글이나 확인할 결과가 남아 있어 에이전트 창을 열지 않았어요. "
        + "입력을 마치거나 글을 지운 뒤 다시 여세요."

    /// A manual switch to the agent panel (menu) asked before Live would
    /// close: false when this panel is hidden, closed or holds nothing the
    /// switch would lose, so the switch goes on as before. Otherwise the panel
    /// stays exactly as it is (words, composition, card, result, pin) and only
    /// comes forward without activating Haejo: no re-pin, no show, nothing
    /// cleared, ended, sent or confirmed. The notice says why until the next render.
    func keepForAgentSwitch() -> Bool {
        guard holdsForAgentSwitch(replacing: false) else { return false }
        if !isBusy { notice.stringValue = Self.agentSwitchKept }
        // Offscreen checks stand in for the panel on screen and order nothing.
        if shownForChecks == nil { panel?.orderFrontRegardless() }
        return true
    }

    /// Words typed in the field for the exact pinned window, handed to the
    /// agent panel by the person's own press of the agent button (or the menu
    /// taking the same words through agentHandoff): the pinned window re-read
    /// now, so the panel can review them as Live's own request with that
    /// window. Only while the panel is open and fully idle (no press, space
    /// talk, directive, card, unverified result, scheduled route, composing
    /// input or busy agent panel), never for a held final or released speech,
    /// and only when `handed` is exactly the committed field text. A changed,
    /// lost or ambiguous window yields nil: the words then go as a plain draft.
    /// The one side effect on success: a window check still marked from an
    /// earlier directive ends, so no older tab proof is carried into the
    /// review. Nothing is submitted, begun, sent or confirmed here.
    func takeTypedAgentRequest(_ handed: String, menu: Bool) -> LiveTarget? {
        guard menu || pressingAgent, !routingReleasedSpeech, let session, panelShown, !isBusy, !spaceHeld,
              !keyTalking, !holdControl.isPressed, routePending == nil, session.card == nil,
              !Self.asksResultCheck(session), session.unresolvedNotice == nil, session.target != nil,
              session.targetIssue == nil, field.isEnabled, isAgentBusy?() != true else { return nil }
        if let editor = field.currentEditor() as? NSTextView, editor.hasMarkedText() { return nil }
        let typed = field.stringValue
        guard !typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, typed == handed,
              agentDraft(session) == typed, let fresh = session.typedPinnedWindow() else { return nil }
        endWindowCheck()
        return fresh
    }

    /// True only while the agent button's own press hands its draft over.
    private var pressingAgent = false
    /// Offscreen tests (same file) stand in for the panel being on screen.
    private var shownForChecks: Bool?
    private var panelShown: Bool { shownForChecks ?? (panel?.isVisible == true) }

    @objc private func agentPressed() {
        if let event = NSApp.currentEvent, Self.isKeyRepeat(event) { return }
        guard let session, let request = onAgentRequest, agentButton.isEnabled,
              !agentButton.isHiddenOrHasHiddenAncestor, let draft = agentDraft(session) else { return }
        pressingAgent = true
        defer { pressingAgent = false }
        request(draft)
    }

    /// The field changed outside a render (typing, a filled suggestion, a
    /// clear). Words of the person's own replace a held final for good, so
    /// clearing them later never brings that refused sentence back unseen;
    /// the title and help follow what a press would hand over now.
    private func draftChanged() {
        guard let session else { return }
        if !field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { reviewedFinal = nil }
        renderAgent(session, busy: session.isBusy, checkResult: Self.asksResultCheck(session))
    }

    // MARK: Accessibility (keyboard stops and VoiceOver announcements only)

    /// Keeps Tab stops in step and says each new state at most once.
    private func accessibilityRendered(_ session: LiveSession, panel: LivePanelWindow) {
        syncKeyTraversal(panelKey: panel.isKeyWindow)
        noteAccessibilityState(Self.accessibilityState(session, checkResult: Self.asksResultCheck(session)),
                               visible: panel.isVisible)
    }

    /// Only buttons that fill the field or take authority away join the Tab
    /// order, and only while the panel is key already.
    private func syncKeyTraversal(panelKey: Bool) {
        let agentStop: [LiveFirstMouseButton] = agentReserved ? [agentButton] : []
        for button in suggestButtons + [cardCancel, stopButton, repinButton, closeButton] + agentStop where button.refusesFirstResponder == panelKey {
            button.refusesFirstResponder = !panelKey
        }
    }

    @objc private func stopButtonPressed() { handleStopButton(NSApp.currentEvent) }

    /// The second click of a stop gesture must never clear the warning
    /// that appeared under the pointer on the first click. Always allow a
    /// pointer to stop active work, even during a multi-click.
    private func handleStopButton(_ event: NSEvent?) {
        if let event {
            if Self.isKeyRepeat(event) { return }
            if event.type == .leftMouseUp || event.type == .leftMouseDown {
                if event.clickCount > 1, session?.isBusy != true { return }
            }
        }
        stopPressed()
    }

    private static func isKeyRepeat(_ event: NSEvent) -> Bool {
        (event.type == .keyDown || event.type == .keyUp) && event.isARepeat
    }

    /// What VoiceOver hears about the panel now. `key` names this exact state
    /// (one card, its one expiry warning, one notice); `speech` is set only for
    /// states worth saying. Static words only, never a transcript, label,
    /// amount, bundle or window number. Listening, progress and the waiting
    /// seconds stay silent; the countdown speaks once at the urgent mark.
    private static func accessibilityState(_ session: LiveSession, checkResult: Bool)
        -> (key: String, speech: (text: String, priority: NSAccessibilityPriorityLevel)?) {
        if let id = session.approvalID, let card = session.card {
            if let left = session.cardRemainingSeconds, left <= LiveCard.urgentSeconds {
                return ("expiry-\(id)", ("확인 카드가 \(left)초 뒤 취소돼요.", .high))
            }
            // Said once per card: the whole lifetime, and the seconds really left
            // when the panel is first heard after the card appeared. Never ticks.
            let total = Int(LiveSession.cardLifetime)
            let late = session.cardRemainingSeconds.map { $0 < total ? " 지금 \($0)초 남았어요." : "" } ?? ""
            return ("card-\(id)", ("확인 카드가 나왔어요. \(card.title). 실행 버튼은 마우스로만 누를 수 있어요. "
                                   + "승인 시간은 \(total)초이고, 지나면 취소돼요." + late, .high))
        }
        let key = "notice-\(checkResult ? "check" : "plain")-\(String(describing: session.notice))"
        if checkResult {
            let issue = followUpIssue(session).map { " " + $0 } ?? ""
            return (key, ("결과를 확인하지 못했어요. 이미 반영됐을 수 있어요. " + LiveNotice.checkWindow + " " + LiveNotice.noResend + issue, .high))
        }
        if let issue = session.targetIssue { return (key, (LiveNotice.targetText(issue), .high)) }
        switch session.notice {
        case .ready, .preparing, .listening, .finalizing, .thinking, .working, .confirm:
            return (key, nil)
        case .surveyCounted:
            return (key, (surveyHeadline(session.notice).spoken, .medium))
        case .surveyMarked(_, let shown) where !shown.isEmpty:
            return (key, (surveyHeadline(session.notice).spoken + ". \(Int(LiveSession.marksLifetime))초 동안 보여 줘요.", .medium))
        case .surveyMarksEnded:
            return (key, ("번호 표시가 끝났어요.", .low))
        default:
            return (key, (noticeText(session), session.notice.tone == .warning ? .high : .medium))
        }
    }

    /// The notice's words, with the bound that really refused a long final:
    /// while an agent panel could review it (offer on, a target, nothing
    /// unverified) only finals past 2,000자 are refused; otherwise 200자.
    static func noticeText(_ session: LiveSession) -> String {
        if session.notice == .tooLong, session.offersAgentReview, session.target != nil,
           session.unresolvedNotice == nil {
            return Self.agentTooLong
        }
        return session.notice.text
    }

    static let agentTooLong = "2,000자 안으로 짧게 말하거나 적어 주세요. 200자가 넘는 일반 요청은 에이전트 창에서 검토해요."

    /// One announcement per new state, only from the visible panel. A hidden
    /// panel says nothing; once shown, only the state current then is said.
    private func noteAccessibilityState(_ state: (key: String, speech: (text: String, priority: NSAccessibilityPriorityLevel)?),
                                        visible: Bool) {
        guard visible, state.key != spokenState else { return }
        spokenState = state.key
        guard let speech = state.speech else { return }
        if let announcementSink { announcementSink(speech.text, speech.priority); return }
        guard let panel, panel.isVisible else { return }
        NSAccessibility.post(element: panel, notification: .announcementRequested,
                             userInfo: [.announcement: speech.text, .priority: speech.priority.rawValue])
    }

    /// Which status image: its role, SF Symbol name and tone. The image's
    /// colour follows the tone alone, so one key always draws the same.
    private enum StatusSymbol: Hashable {
        case chip(symbol: String, tone: LiveChipView.Tone)
        case notice(symbol: String, tone: LiveNotice.Tone)
    }

    /// Far above the fixed set render can ask for; a guard that is never reached in use.
    private static let statusImageLimit = 32

    /// The kept image for `key`, or a new one from `make`. Only an image that
    /// loaded is kept. Its palette colours are dynamic, so a kept image follows
    /// light and dark exactly like a new one.
    private func statusImage(_ key: StatusSymbol, make: () -> NSImage?) -> NSImage? {
        if let kept = statusImages[key] { return kept }
        guard let made = make() else { return nil }
        if statusImages.count >= Self.statusImageLimit { statusImages.removeAll() }
        statusImages[key] = made
        return made
    }

    /// Sets `image` unless the view already shows that very instance; setting
    /// it again would only mark the view for layout and drawing once more.
    private static func show(_ image: NSImage?, in view: NSImageView) {
        if view.image !== image { view.image = image }
    }

    /// The stop symbol with a little room before the word.
    private static let stopSymbol: NSImage? = {
        guard let symbol = NSImage(systemSymbolName: "stop.fill", accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: 10, weight: .bold).applying(.init(paletteColors: [liveAccentText])))
        else { return nil }
        return NSImage(size: NSSize(width: symbol.size.width + 4, height: symbol.size.height), flipped: false) { rect in
            symbol.draw(in: NSRect(x: 0, y: 0, width: symbol.size.width, height: rect.height))
            return true
        }
    }()

    /// Status chip tint and symbol; the words come from the phase above.
    private static func chipStyle(_ session: LiveSession, checkResult: Bool) -> (tone: LiveChipView.Tone, symbol: String) {
        if checkResult { return (.warning, "questionmark.circle") }
        switch session.phase {
        case .idle:
            if session.target == nil || session.notice.tone == .warning { return (.warning, "exclamationmark.triangle") }
            return (.neutral, "circle.fill")
        case .preparing, .listening: return (.accent, "mic.fill")
        case .finalizing: return (.neutral, "text.bubble.fill")
        case .thinking: return (.neutral, "magnifyingglass")
        case .confirming: return (.accent, "hand.tap.fill")
        case .working: return (.neutral, "arrow.triangle.2.circlepath")
        case .finished:
            if case .located = session.notice { return (.success, "scope") }
            if case .surveyMarked(_, let shown) = session.notice, !shown.isEmpty { return (.success, "number.circle") }
            if case .surveyCounted(let survey) = session.notice, !survey.isEmpty { return (.success, "list.bullet") }
            switch session.notice.tone {
            case .success: return (.success, "checkmark.circle")
            case .warning: return (.warning, "exclamationmark.triangle")
            case .neutral: return (.neutral, "circle.fill")
            }
        }
    }

    /// "현재 18,000원 → 변경 50,000원" with the new amount first to the eye.
    /// Same words as LiveCard.change, so nothing required is lost.
    private static func amountText(_ card: LiveCard) -> NSAttributedString {
        let tag: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 12, weight: .medium),
                                                  .foregroundColor: liveMuted]
        let old: [NSAttributedString.Key: Any] = [.font: NSFont.monospacedDigitSystemFont(ofSize: 15, weight: .regular),
                                                  .foregroundColor: liveMuted]
        let new: [NSAttributedString.Key: Any] = [.font: NSFont.monospacedDigitSystemFont(ofSize: 22, weight: .bold),
                                                  .foregroundColor: NSColor.labelColor]
        let text = NSMutableAttributedString()
        func add(_ string: String, _ style: [NSAttributedString.Key: Any]) { text.append(NSAttributedString(string: string, attributes: style)) }
        switch card.payload {
        case .scroll(let plan):
            add("현재 ", tag); add(LiveScrollPlan.percent(plan.from), old)
            add("  →  ", old)
            add("변경 ", tag); add(LiveScrollPlan.percent(plan.to), new)
        case .money(_, let amount, let previous, _):
            if card.kind == "submit" {
                add("제출할 금액 ", tag); add(LiveFormat.won(amount), new)
            } else {
                add("현재 ", tag); add(previous.map { LiveFormat.won($0) } ?? "빈 칸", old)
                add("  →  ", old)
                add("변경 ", tag); add(LiveFormat.won(amount), new)
            }
        }
        return text
    }

    /// Disabled controls and their help always lead back to the same next step.
    private func updateInputHelp(_ session: LiveSession, checkResult: Bool) {
        let pinHelp = session.target == nil ? LiveNotice.repinHint
            : "맨 앞의 창을 새 대상으로 지정합니다. 진행 중인 요청은 멈추지만 이미 보낸 요청은 되돌릴 수 없어요."
        repinButton.toolTip = pinHelp
        repinButton.setAccessibilityHelp(pinHelp)
        let typing: String
        let talk: String
        if session.target == nil {
            typing = (checkResult ? LiveNotice.checkWindow + " " : "") + LiveNotice.repinHint
            talk = typing
        } else if session.phase == .working {
            typing = "결과를 기다리는 동안 새 요청은 보내지 않아요. ‘멈춰’를 입력하면 결과 확인만 중단합니다."
            talk = "결과를 기다리는 동안 마이크를 쓸 수 없어요."
        } else {
            let lead = checkResult ? LiveNotice.checkWindow + " " : ""
            // With an agent panel, general requests (also past 200자, up to 2,000자) open there for review.
            let reach = offersAgents
                ? "적고 Return을 누르면 전달합니다. 화면 질문은 라이브가 답하고, 그 밖의 일반 요청은 에이전트 창에 채워 검토해요. "
                : "200자까지 적고 Return을 누르면 전달합니다. "
            typing = lead + reach + "확인 카드의 실행 버튼은 마우스로만 누를 수 있어요."
            talk = lead + (session.isBusy && session.phase != .listening && session.phase != .preparing
                ? "누르면 지금 요청이나 카드는 취소되고 새로 들어요." : "마우스로 누르고 있는 동안 듣고, 떼면 전달합니다.")
        }
        field.toolTip = typing
        field.setAccessibilityHelp(typing)
        holdControl.toolTip = talk
        holdControl.setAccessibilityHelp(talk)
    }

    /// Esc and space-to-talk reach Haejo only while its panel is key. Name
    /// only the visible button and never offer talk over a disabled microphone.
    private func updateKeyHint(panelKey: Bool) {
        let esc = panelKey ? " · Esc" : ""
        let escHelp = " 패널에 키보드 초점이 있으면 Esc로도 할 수 있어요."
        cardCancel.toolTip = "실행하지 않고 카드를 닫습니다" + esc
        // Beside the agent button a line that does not fit whole falls back to
        // the first shorter one that does, same stop word and Esc. Without the
        // hook the full line always stays.
        var shorter: [String] = []
        // Only the no-target line may borrow room from a short-titled button.
        var widen = false
        defer { fitKeyHint(shorter, widen: widen) }
        let help: String
        if session?.phase == .working {
            keyHint.stringValue = "확인 중단" + (panelKey ? " 또는 Esc" : " 버튼") + " · 이미 보낸 요청은 되돌릴 수 없어요."
            shorter = panelKey ? ["확인 중단 또는 Esc · 보낸 요청은 그대로", "확인 중단 또는 Esc"]
                : ["확인 중단 버튼 · 보낸 요청은 그대로", "확인 중단 버튼으로 멈춰요"]
            help = "결과 확인만 중단합니다. 이미 보낸 요청은 되돌리지 않아요."
        } else if session?.phase == .confirming {
            keyHint.stringValue = panelKey ? "취소 또는 Esc로 카드를 닫으면 실행하지 않아요" : "취소를 누르면 실행하지 않고 카드를 닫아요"
            shorter = panelKey ? ["취소 또는 Esc로 닫으면 실행 안 해요", "취소 또는 Esc로 닫아요"]
                : ["취소하면 실행하지 않고 닫아요", "취소하면 실행 안 해요"]
            return
        } else if session.map(Self.asksResultCheck) == true {
            keyHint.stringValue = "결과를 먼저 확인하세요 · " + (panelKey ? "지우기나 Esc로" : "지우기로") + " 안내와 입력만 지워요"
            shorter = panelKey ? ["지우기나 Esc로 안내와 입력만 지워요", "지우기·Esc로 안내와 입력만"]
                : ["지우기로 안내와 입력만 지워요", "지우기: 안내와 입력만"]
            help = "결과 안내와 입력만 지웁니다. 요청을 다시 보내거나 되돌리지 않아요."
        } else if session?.target == nil {
            keyHint.stringValue = panelKey ? "‘대상 지정’ 후 입력 가능 · 지우기나 Esc로 입력만 지워요"
                : "‘대상 지정’을 누르면 입력과 마이크를 쓸 수 있어요"
            shorter = panelKey ? ["‘대상 지정’ 후 입력 · 지우기나 Esc로 비워요", "‘대상 지정’ 먼저 · 지우기·Esc"]
                : ["‘대상 지정’을 누르면 입력할 수 있어요", "‘대상 지정’을 눌러 시작해요"]
            widen = true
            help = "패널에 남은 입력을 지웁니다. 대상은 지정되지 않아요."
        } else {
            let ending = session?.isBusy == true
                ? (panelKey ? "Esc로 중단" : "중단 버튼으로 멈춰요")
                : (panelKey ? "지우기나 Esc로 비워요" : "지우기로 패널을 비워요")
            // Text waits in the field but the target app still has the
            // keyboard: Return would go there, so ask for the click first.
            let unsent = session?.isBusy != true && !field.stringValue.isEmpty
            let lead = panelKey ? "빈 입력창에서 스페이스를 길게 눌러 말해요"
                : unsent ? "입력창 클릭 후 Return을 눌러야 전달돼요"
                : "입력창 클릭 후 스페이스를 길게 눌러 말해요"
            keyHint.stringValue = lead + " · " + ending
            let brief = panelKey ? "빈 입력창에서 스페이스로 말해요" : "입력창 클릭 후 스페이스로 말해요"
            let stop = session?.isBusy == true ? (panelKey ? "Esc로 중단" : "중단 버튼")
                : (panelKey ? "지우기·Esc" : "지우기")
            // Idle and not key: keep the exact clear phrase before the generic one.
            let idleClear = session?.isBusy != true && !panelKey ? ["스페이스 길게 · " + ending] : []
            shorter = [brief + " · " + ending] + idleClear + ["스페이스로 말하기 · " + stop, ending]
            help = session?.isBusy == true ? "진행 중인 요청을 멈춥니다." : "표시된 내용과 입력을 지웁니다. 이미 보낸 요청은 되돌리지 않아요."
        }
        stopButton.toolTip = help + esc
        stopButton.setAccessibilityHelp(help + escHelp)
    }

    /// Beside the agent button only: keeps the set line when it fits one line
    /// with slack, else the first of `shorter` that does, else the last.
    /// With `widen` and the short title, a full line that does not fit beside
    /// the fixed-width button may take the short title's own width, then that
    /// title without its symbol; every other state keeps the fixed width.
    private func fitKeyHint(_ shorter: [String], widen: Bool = false) {
        guard agentReserved, !shorter.isEmpty else { return }
        func fits(_ line: String, button: CGFloat) -> Bool {
            let room = panelWidth - 2 * Self.edge - button - Self.footerGap - Self.hintSlack
            return hintWidth(line) <= room
        }
        var button = agentWidth
        var symbol = true
        if widen, agentButton.title == Self.agentShortTitle, !fits(keyHint.stringValue, button: agentWidth) {
            if fits(keyHint.stringValue, button: agentShortWidth) {
                button = agentShortWidth
            } else if fits(keyHint.stringValue, button: agentBareWidth) {
                button = agentBareWidth
                symbol = false
            }
        }
        setAgentFooter(width: button, symbol: symbol)
        let room = keyHint.preferredMaxLayoutWidth - Self.hintSlack
        for line in [keyHint.stringValue] + shorter {
            if hintWidth(line) <= room {
                if keyHint.stringValue != line { keyHint.stringValue = line }
                return
            }
        }
        keyHint.stringValue = shorter[shorter.count - 1]
    }

    /// The width of one fixed hint line, unwrapped, in the hint's own font
    /// (set once). The panel and button widths are never part of it.
    private func hintWidth(_ line: String) -> CGFloat {
        if let known = hintWidths[line] { return known }
        guard let cell = keyHint.cell?.copy() as? NSCell else { return .infinity }
        cell.stringValue = line
        let width = cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: 10_000, height: 10_000)).width
        hintWidths[line] = width
        return width
    }

    /// Sets the agent button's width and symbol and the hint's width beside
    /// it, from the same fixed measurements; no-op when nothing changes.
    private func setAgentFooter(width: CGFloat, symbol: Bool) {
        let image = symbol ? Self.agentSymbol : nil
        if agentButton.image !== image { agentButton.image = image }
        if let constraint = agentWidthConstraint, constraint.constant != width { constraint.constant = width }
        let inset = 2 * Self.edge + width + Self.footerGap
        if let index = widthRules.firstIndex(where: { $0.view === keyHint }), widthRules[index].inset != inset {
            widthRules[index].inset = inset
            widthRules[index].constraint.constant = panelWidth - inset
        }
        if keyHint.preferredMaxLayoutWidth != panelWidth - inset { keyHint.preferredMaxLayoutWidth = panelWidth - inset }
    }

    private func place(_ panel: NSPanel, near target: LiveTarget?) {
        guard let content = panel.contentView else { return }
        content.layoutSubtreeIfNeeded()
        var size = CGSize(width: panelWidth, height: max(120, content.fittingSize.height))
        let screens = NSScreen.screens
        guard let primary = screens.first else { return }
        // Never move under a finger: while talking or pressing the card's
        // button only the size follows, from the same bottom-left corner.
        if panel.isVisible, holdControl.isPressed || keyTalking || confirmControl.isPressed {
            panel.setFrame(NSRect(origin: panel.frame.origin, size: size), display: true)
            return
        }
        let targetFrame = target.map { LivePanelPlacement.cocoa($0.frame, primaryHeight: primary.frame.height) }
        let index = LivePanelPlacement.screenIndex(for: targetFrame, screens: screens.map(\.frame)) ?? 0
        // A narrow or zoomed screen gets a narrower panel, never one cut off at its edges.
        if applyWidth(Self.panelWidth(visibleWidth: screens[index].visibleFrame.width)) {
            render()
            return
        }
        size.width = panelWidth
        let avoid = session?.focus.map { LivePanelPlacement.cocoa($0, primaryHeight: primary.frame.height) }
        // A scroll area too large to avoid whole: keep off its centre square at least.
        let essential = session?.essential.map { LivePanelPlacement.cocoa($0, primaryHeight: primary.frame.height) }
        let origin = LivePanelPlacement.origin(size: size, visible: screens[index].visibleFrame, avoid: avoid,
                                               essential: essential)
        panel.setFrame(NSRect(origin: origin, size: size), display: true)
    }

    /// A width constraint that follows the panel width minus `inset`.
    private func fit(_ view: NSView, inset: CGFloat) {
        let constraint = view.widthAnchor.constraint(equalToConstant: panelWidth - inset)
        constraint.isActive = true
        (view as? NSTextField)?.preferredMaxLayoutWidth = panelWidth - inset
        widthRules.append((constraint, inset, view))
    }

    /// Sets the panel width; true when it changed (the caller renders again).
    @discardableResult private func applyWidth(_ width: CGFloat) -> Bool {
        guard width != panelWidth else { return false }
        panelWidth = width
        for rule in widthRules {
            rule.constraint.constant = width - rule.inset
            (rule.view as? NSTextField)?.preferredMaxLayoutWidth = width - rule.inset
        }
        fitHeader()
        updatePlaceholder()
        updateKeyHint(panelKey: panel?.isKeyWindow == true)
        if let session {
            let offered = Self.suggestions(for: session)
            for (index, button) in suggestButtons.enumerated() { button.isHidden = index >= offered.count }
            suggestLead.isHidden = false
            fitSuggestions()
        }
        return true
    }

    /// Shown only in an empty field; a draft or input-method text stays as it
    /// is. A compact field gets shorter words, read whole, never its tail only,
    /// down to the 360 pt panel. The example is read-only and in the grammar.
    private func updatePlaceholder() {
        guard let session else { return }
        let compact = panelWidth < Self.roomyWidth
        let placeholder = session.target == nil ? "대상 지정 필요"
            : session.phase == .working ? "결과 대기 중"
            : Self.asksResultCheck(session) ? "이전 창 확인"
            : compact ? "예: 저장 버튼 어디야?" : "예: 두 번째 버튼 어디야?"
        if field.placeholderString != placeholder { field.placeholderString = placeholder }
    }

    /// The suggestion row never runs past the panel: the lead goes first, then
    /// trailing suggestions, so every shown one is whole.
    private func fitSuggestions() {
        let room = panelWidth - 2 * Self.edge
        let offered = suggestButtons.filter { !$0.title.isEmpty }
        func width(lead: Bool, count: Int) -> CGFloat {
            let buttons = offered.prefix(count).map { $0.fittingSize.width }
            let gaps = CGFloat(max(0, count - 1)) * suggestRow.spacing
            return buttons.reduce(0, +) + gaps + (lead ? suggestLead.fittingSize.width + 8 : 0)
        }
        var count = offered.count
        var lead = true
        if width(lead: true, count: count) > room { lead = false }
        while count > 1, width(lead: lead, count: count) > room { count -= 1 }
        suggestLead.isHidden = !lead
        for (index, button) in offered.enumerated() where index >= count { button.isHidden = true }
    }

    /// The survey answer's first line: counts by role, or the numbers drawn.
    /// Empty when there is nothing to say there (the notice explains).
    private static func surveyHeadline(_ notice: LiveNotice) -> (shown: String, spoken: String) {
        switch notice {
        case .surveyCounted(let survey):
            guard !survey.isEmpty else { return ("찾을 수 있는 컨트롤이 없어요", "찾을 수 있는 컨트롤이 없어요") }
            return (survey.countLine, "찾을 수 있는 컨트롤, " + survey.spokenCounts)
        case .surveyMarked(let survey, let shown) where !shown.isEmpty:
            let role = LiveSurvey.noun(survey.markKind ?? "button")
            return ("번호를 붙인 \(role) \(LiveSurvey.numbers(shown))",
                    "\(role)에 표시한 번호, \(shown.map(String.init).joined(separator: ", "))")
        default:
            return ("", "")
        }
    }

    /// Below this width the header names the app only; its window number stays
    /// in the tooltip, for VoiceOver and on every card.
    static let narrowWidth: CGFloat = 400

    /// A narrow header keeps the mark, status, app and window, and shortens the rest.
    private func fitHeader() {
        let roomy = panelWidth >= Self.roomyWidth
        // Leave the status and app name room at the first wide layout too.
        wordmark.isHidden = !roomy || (panelWidth < Self.width && session?.waited != nil)
        repinButton.title = session?.target == nil ? "대상 지정" : roomy ? "대상 다시 지정" : "다시 지정"
        repinButton.setAccessibilityLabel(repinButton.title)
        let needsTarget = session?.target == nil && session.map(Self.asksResultCheck) != true
        repinButton.font = .systemFont(ofSize: needsTarget ? 12 : 11, weight: needsTarget ? .semibold : .regular)
        repinButton.contentTintColor = needsTarget ? liveAccentText : nil
        repinButton.imagePosition = needsTarget ? .imageLeading : .noImage
        repinButton.image = needsTarget ? NSImage(systemSymbolName: "scope", accessibilityDescription: nil) : nil
        if let target = session?.target {
            targetLabel.stringValue = panelWidth < Self.narrowWidth ? target.name : "\(target.name) · 창 \(target.windowID)"
        }
    }

    // MARK: Actions

    @objc private func closePressed() {
        if let event = NSApp.currentEvent, Self.isKeyRepeat(event) { return }
        close()
    }
    @objc private func repinPressed() {
        if let event = NSApp.currentEvent, Self.isKeyRepeat(event) { return }
        session?.pin()
    }
    /// Ignore a stale cancel gesture after the action has already ended.
    @objc private func cardCancelPressed() {
        guard session?.card != nil else { return }
        stopButtonPressed()
    }
    /// Fills the field with a suggested question. Never sends: Return does that.
    @objc private func suggestionPressed(_ sender: NSButton) {
        guard let session, !session.isBusy, session.target != nil, !Self.asksResultCheck(session),
              sender.isEnabled, !sender.isHiddenOrHasHiddenAncestor, Self.suggestions(for: session).contains(sender.title) else { return }
        clearDraft()
        field.stringValue = sender.title
        updateKeyHint(panelKey: panel?.isKeyWindow == true)
        draftChanged()
    }
    @objc private func stopPressed() {
        keyTalking = false
        clearDraft()
        session?.stop()
    }

    /// Empties Haejo's own input field, including an open editor and any
    /// uncommitted input-method text in it. Sends nothing.
    private func clearDraft() {
        if let editor = field.currentEditor() as? NSTextView {
            if editor.hasMarkedText() { editor.unmarkText() }
            editor.string = ""
        }
        field.stringValue = ""
        draftChanged()
    }

    private func confirmClicked() {
        // Must be a real left click delivered to this panel right now.
        guard let event = NSApp.currentEvent, event.type == .leftMouseUp, event.window === panel else { return }
        // ...on the very card the control was armed for from down to up.
        guard let current = session?.approvalID, confirmControl.boundKey == current else { return }
        session?.confirm(byPointer: true)
    }

    /// A sent approval is waiting for its readback. New directives, talk and
    /// draft edits wait too; stop, Esc, repin, close and takeover still end it.
    private var awaitingResult: Bool { session?.phase == .working }

    // MARK: Text field

    func controlTextDidChange(_ notification: Notification) {
        // Typing a draft never abandons a readback; the draft stays unsent.
        // The agent title follows every edit, with or without a phase change.
        defer { draftChanged() }
        guard !awaitingResult else { return }
        session?.textEdited()
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        switch selector {
        case #selector(NSResponder.insertNewline(_:)):
            if textView.hasMarkedText() { return false }          // let the input method commit first
            if NSApp.currentEvent?.isARepeat == true { return true } // held Return sends once
            // A whole stop word acts in every phase, a waited result included:
            // the session ends locally (uncertain after a click, nothing undone).
            if LiveText.isExactStop(field.stringValue) {
                let word = field.stringValue
                clearDraft()
                session?.submit(word)
                return true
            }
            if awaitingResult { return true }                     // kept in the field, never queued
            guard session?.target != nil, isAgentBusy?() != true else { return true }
            let text = field.stringValue
            field.stringValue = ""
            session?.submit(text)
            beginWindowCheckIfLive()
            return true
        case #selector(NSResponder.cancelOperation(_:)):
            return handleEscape(NSApp.currentEvent, editor: textView)
        default:
            return false
        }
    }

    // MARK: Watching

    private func installWatchers() {
        guard observers.isEmpty else { return }
        let workspace = NSWorkspace.shared.notificationCenter
        // Only the app's pid (Sendable) crosses into the main actor.
        func watch(_ center: NotificationCenter, _ name: Notification.Name, _ body: @escaping @MainActor (pid_t?) -> Void) {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { note in
                let pid = (note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication)?.processIdentifier
                MainActor.assumeIsolated { body(pid) }
            })
        }
        watch(workspace, NSWorkspace.didActivateApplicationNotification) { [weak self] pid in
            guard let pid else { return }
            self?.session?.appActivated(pid: pid)
        }
        watch(workspace, NSWorkspace.didTerminateApplicationNotification) { [weak self] pid in
            guard let pid else { return }
            self?.session?.appTerminated(pid: pid)
        }
        watch(workspace, NSWorkspace.activeSpaceDidChangeNotification) { [weak self] _ in self?.session?.spaceChanged() }
        for name in [NSWorkspace.willSleepNotification, NSWorkspace.screensDidSleepNotification,
                     NSWorkspace.sessionDidResignActiveNotification] {
            watch(workspace, name) { [weak self] _ in self?.session?.suspended() }
        }
        watch(NotificationCenter.default, NSApplication.didChangeScreenParametersNotification) { [weak self] _ in
            self?.render()
        }
        // The panel's own key state: a space held for talk loses its release
        // when the panel stops being key, so that press is cancelled.
        if let panel {
            for (name, key) in [(NSWindow.didBecomeKeyNotification, true), (NSWindow.didResignKeyNotification, false)] {
                observers.append(NotificationCenter.default.addObserver(forName: name, object: panel, queue: .main) { [weak self] _ in
                    MainActor.assumeIsolated { self?.panelKeyChanged(key) }
                })
            }
        }
        // Haejo's global stop (helper Esc, menu stop-all) only ever cancels.
        distributedObserver = DistributedNotificationCenter.default().addObserver(
            forName: HaejoRuntimeStatus.stopAll, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.session?.runtimeStopAll() }
            }
        // Direct takeover elsewhere. Pointer presses and scrolls need no
        // permission; key presses are watched only where listen access was
        // already granted (preflight never prompts). Only the event type is
        // read, never which key or character. Haejo's own panel events and
        // the helper's approval and indicator windows are not takeover.
        var mask: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .otherMouseDown, .scrollWheel]
        if CGPreflightListenEventAccess() { mask.insert(.keyDown) }
        globalInput = NSEvent.addGlobalMonitorForEvents(matching: mask) { [weak self] event in
            let pointer = event.type != .keyDown
            MainActor.assumeIsolated { self?.otherAppInput(pointer: pointer) }
        }
        // Keys typed into Haejo's own panel only: Esc and space-to-talk.
        localKeys = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .keyUp]) { [weak self] event in
            let swallow = MainActor.assumeIsolated { self?.swallowKey(event) ?? false }
            return swallow ? nil : event
        }
    }

    private func removeWatchers() {
        for observer in observers {
            NSWorkspace.shared.notificationCenter.removeObserver(observer)
            NotificationCenter.default.removeObserver(observer)
        }
        observers.removeAll()
        if let distributedObserver { DistributedNotificationCenter.default().removeObserver(distributedObserver) }
        if let globalInput { NSEvent.removeMonitor(globalInput) }
        if let localKeys { NSEvent.removeMonitor(localKeys) }
        distributedObserver = nil; globalInput = nil; localKeys = nil
    }

    private func otherAppInput(pointer: Bool) {
        guard let session, session.isBusy || session.holdsLocateReference || session.showsMarks else { return }
        let ownerPID: pid_t?
        if pointer {
            let number = NSWindow.windowNumber(at: NSEvent.mouseLocation, belowWindowWithWindowNumber: 0)
            let rows = number > 0
                ? CGWindowListCopyWindowInfo([.optionIncludingWindow], CGWindowID(number)) as? [[String: Any]]
                : nil
            ownerPID = (rows?.first?[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value
        } else {
            ownerPID = NSWorkspace.shared.frontmostApplication?.processIdentifier
        }
        let bundle = ownerPID.flatMap { NSRunningApplication(processIdentifier: $0)?.bundleIdentifier }
        guard LiveTakeover.counts(ownerPID: ownerPID, ownerBundle: bundle, ownPID: getpid()) else { return }
        session.externalTakeover()
    }

    private static let escapeKey: UInt16 = 53
    private static let spaceKey: UInt16 = 49

    /// Let the input method cancel its own composition. An Esc held across
    /// a transition (including a new result warning) is consumed only once.
    private func handleEscape(_ event: NSEvent?, editor: NSTextView?) -> Bool {
        if editor?.hasMarkedText() == true { return false }
        if let event, Self.isKeyRepeat(event) { return true }
        stopPressed()
        return true
    }

    /// True when the key was Haejo's own Esc or space-to-talk.
    private func swallowKey(_ event: NSEvent) -> Bool {
        guard let panel, event.window === panel else { return false }
        if event.type == .keyDown && event.keyCode == Self.escapeKey {
            return handleEscape(event, editor: panel.firstResponder as? NSTextView)
        }
        guard event.keyCode == Self.spaceKey else { return false }
        if spaceHeld, let swallowed = heldSpace(up: event.type == .keyUp, repeated: event.isARepeat) { return swallowed }
        guard event.type == .keyDown, !event.isARepeat,
              event.modifierFlags.intersection([.command, .option, .control, .shift]).isEmpty,
              panel.isKeyWindow, let editor = panel.firstResponder as? NSTextView,
              (editor.delegate as AnyObject?) === field, field.stringValue.isEmpty, !editor.hasMarkedText(),
              session?.target != nil else { return false }
        beginSpaceTalk()
        return true
    }

    /// Starts talk for a plain space in the empty field. While a readback is
    /// awaited the space is only swallowed (with its repeats and release).
    private func beginSpaceTalk() {
        spaceHeld = true
        guard !awaitingResult else { return }
        guard session?.target != nil, isAgentBusy?() != true else { return }
        keyTalking = true
        session?.pressBegan()
        beginWindowCheckIfLive()
    }

    /// The held talk space's own key event: swallowed (true), or nil when a
    /// fresh down shows its release was lost and the down may start anew.
    private func heldSpace(up: Bool, repeated: Bool) -> Bool? {
        if up {
            spaceHeld = false
            // Normal release; nothing to finish once the press was cancelled.
            if keyTalking { keyTalking = false; session?.pressEnded() }
            return true
        }
        if repeated { return true }                       // swallow repeats while held
        // That press is cancelled, never finished, before this down counts.
        spaceHeld = false
        if keyTalking { keyTalking = false; cancelListening() }
        return nil
    }

    /// The panel became or stopped being key. A space held for talk will not
    /// send its release here any more: that press is cancelled, not finished.
    private func panelKeyChanged(_ key: Bool) {
        if !key {
            spaceHeld = false
            if keyTalking { keyTalking = false; cancelListening() }
        }
        updateKeyHint(panelKey: key)
    }

    /// Ends a press whose release cannot arrive: the microphone closes and
    /// nothing heard is sent. Only a press still preparing or listening. Not
    /// the person's Stop, so an earlier unverified result stays flagged.
    private func cancelListening() {
        guard let session, session.phase == .preparing || session.phase == .listening else { return }
        session.abandonPress()
    }
}
