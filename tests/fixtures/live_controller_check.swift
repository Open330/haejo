// Headless checks for setup/LiveController.swift. Compiled together with the
// real LiveController.swift; the channel, speech and overlay below are stubs
// with the shared contract's signatures. Nothing here creates a window, reads
// the window server, launches a process or touches the microphone.
import AppKit
import CoreGraphics

struct LiveReply: Equatable, Sendable {
    let state: String
    let reason: String
    let kind: String?
    let token: String?
    let label: String?
    let amount: Int?
    let previous: Int?
    let row: Int?
    let windowFrame: CGRect?
    let targetFrame: CGRect?
    let number: Int?
    var reference: String? = nil
    var direction: String? = nil
    var scrollFrom: Int? = nil
    var scrollTo: Int? = nil
    var surveyCounts: [String: Int]? = nil
    var surveyOrdered: [String]? = nil
    var markKind: String? = nil
    var marks: [[Int]]? = nil
}

enum LiveSpeechEvent: Equatable, Sendable {
    case preparing, listening, partial(String), final(String), unavailable(String)
}

@MainActor final class LiveChannel {
    var log: [String] = []
    var replies: [(LiveReply) -> Void] = []
    /// Replies delivered synchronously from inside begin / final / confirm, as a
    /// driver that fails at once may do. Each is used once.
    var replyInBegin: LiveReply?
    var replyInFinal: LiveReply?
    var replyInConfirm: LiveReply?
    init(root: URL) {}
    func begin(bundle: String, pid: pid_t, windowID: CGWindowID, onReply: @escaping (LiveReply) -> Void) {
        log.append("begin \(bundle) \(pid) \(windowID)"); replies.append(onReply)
        if let now = replyInBegin { replyInBegin = nil; onReply(now) }
    }
    func partial(_ text: String) { log.append("partial \(text)") }
    func final(_ text: String) {
        log.append("final \(text)")
        if let now = replyInFinal { replyInFinal = nil; replies.last?(now) }
    }
    func confirm(token: String) {
        log.append("confirm \(token)")
        if let now = replyInConfirm { replyInConfirm = nil; replies.last?(now) }
    }
    func cancel() { log.append("cancel") }
    func setLocateReference(_ value: String?) { log.append("reference \(value ?? "nil")") }
    func reply(_ reply: LiveReply, from index: Int? = nil) { replies[index ?? replies.count - 1](reply) }
}

@MainActor final class LiveSpeech {
    var log: [String] = []
    var receive: ((LiveSpeechEvent) -> Void)?
    /// Events delivered synchronously from inside start (after .preparing) or finish.
    var eventsInStart: [LiveSpeechEvent] = []
    var eventsInFinish: [LiveSpeechEvent] = []
    init() {}
    func start(_ receive: @escaping (LiveSpeechEvent) -> Void) {
        log.append("start"); self.receive = receive; receive(.preparing)
        let now = eventsInStart; eventsInStart = []
        now.forEach(receive)
    }
    func finish() {
        log.append("finish")
        let now = eventsInFinish; eventsInFinish = []
        now.forEach { receive?($0) }
    }
    func cancel() { log.append("cancel") }
}

/// Like the real overlay, `show` may refuse (covered, moved, off screen) and
/// a shown ring may end by itself; `isShowing` tells which.
@MainActor final class LiveOverlay {
    var shown: [(CGWindowID, pid_t, Int?)] = []
    /// The `final` flag of each show, in order.
    var finals: [Bool] = []
    var clears = 0
    /// Every following show is refused while true.
    var refuses = false
    private(set) var isShowing = false
    init() {}
    func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, number: Int? = nil,
              final: Bool = false) {
        shown.append((windowID, pid, number))
        finals.append(final)
        isShowing = !refuses
    }
    func clear() { clears += 1; isShowing = false }
    /// The ring ended on its own (deadline, window moved).
    func lapse() { isShowing = false }
}

var failures = 0
@MainActor func check(_ condition: Bool, _ name: String, line: Int = #line) {
    if !condition { failures += 1; print("FAIL line \(line): \(name)") }
}

func row(_ number: Int, pid: Int, layer: Int = 0, x: Double = 0, y: Double = 0, w: Double = 800, h: Double = 600,
         alpha: Double = 1) -> [String: Any] {
    [kCGWindowNumber as String: NSNumber(value: number), kCGWindowOwnerPID as String: NSNumber(value: pid),
     kCGWindowLayer as String: NSNumber(value: layer), kCGWindowAlpha as String: NSNumber(value: alpha),
     kCGWindowBounds as String: ["X": x, "Y": y, "Width": w, "Height": h] as NSDictionary]
}

let token = String(repeating: "ab", count: 16)
func reply(_ state: String, reason: String = "ok", kind: String? = nil, token: String? = nil, label: String? = nil,
           amount: Int? = nil, previous: Int? = nil, row: Int? = nil, frames: Bool = false, number: Int? = nil,
           reference: String? = nil) -> LiveReply {
    LiveReply(state: state, reason: reason, kind: kind, token: token, label: label, amount: amount, previous: previous,
              row: row, windowFrame: frames ? CGRect(x: 0, y: 0, width: 800, height: 600) : nil,
              targetFrame: frames ? CGRect(x: 10, y: 10, width: 100, height: 20) : nil, number: number,
              reference: reference)
}

let digest = String(repeating: "0123456789abcdef", count: 4)

/// Any other driver gets the protocol's silent default.
@MainActor final class BareChannel: LiveChannelDriving {
    func begin(bundle: String, pid: pid_t, windowID: CGWindowID, onReply: @escaping (LiveReply) -> Void) {}
    func partial(_ text: String) {}
    func final(_ text: String) {}
    func confirm(token: String) {}
    func cancel() {}
}

@MainActor final class Harness {
    let channel = LiveChannel(root: URL(fileURLWithPath: "/nonexistent"))
    let speech = LiveSpeech()
    let overlay = LiveOverlay()
    var now: TimeInterval = 1000
    var pending: [(at: TimeInterval, id: Int, action: @MainActor () -> Void)] = []
    var cancelled = Set<Int>()
    var counter = 0
    var target: Result<LiveTarget, LiveTargetIssue> = .success(
        LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 77, frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet"))
    var changes = 0
    /// Simulates a late or lost timer: scheduled actions never run.
    var timersStalled = false
    lazy var session: LiveSession = {
        let session = LiveSession(environment: .init(
            channel: channel, speech: speech, overlay: overlay,
            resolveTarget: { [unowned self] in self.target },
            now: { [unowned self] in self.now },
            after: { [unowned self] delay, action in
                self.counter += 1
                let id = self.counter
                if !self.timersStalled { self.pending.append((self.now + delay, id, action)) }
                return { [unowned self] in self.cancelled.insert(id) }
            }))
        session.onChange = { [unowned self] in self.changes += 1 }
        return session
    }()

    func advance(_ seconds: TimeInterval) {
        now += seconds
        while let index = pending.indices.filter({ pending[$0].at <= now }).min(by: { pending[$0].at < pending[$1].at }) {
            let item = pending.remove(at: index)
            if !cancelled.contains(item.id) { item.action() }
        }
    }

    func use(bundle: String) {
        target = .success(LiveTarget(bundle: bundle, pid: 4242, windowID: 77, frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "App"))
    }

    /// Pinned, pressed, listening, final sent, card shown.
    nonisolated static let spoken = "3번째 줄 금액 15000원으로 바꿔 줘"

    func card(kind: String = "set_amount", reason: String = "awaiting_confirmation", label: String? = "금액",
              amount: Int? = 15000, previous: Int? = 12000, spoken: String = Harness.spoken) {
        session.pin()
        session.pressBegan()
        speech.receive?(.listening)
        speech.receive?(.partial("3번째 줄 금액"))
        speech.receive?(.final(spoken))
        channel.reply(reply("confirm", reason: reason, kind: kind, token: token, label: label, amount: amount,
                            previous: previous, row: 3, frames: true, number: 3))
    }

    /// A card whose button has been pressed.
    func sent(kind: String = "set_amount") {
        if kind == "submit" {
            use(bundle: "com.apple.Safari")
            card(kind: "submit", reason: "awaiting_demo_submit", previous: nil, spoken: "3번째 줄 금액 15000원 제출해 줘")
        } else {
            card()
        }
        advance(1)
        session.confirm(byPointer: true)
    }
}

@MainActor func run() {
    // Target picking.
    let front = LiveFrontApp(pid: 500, bundle: "com.example.Sheet", name: "Sheet\u{0007}  App", regular: true)
    let own: pid_t = 9
    let rows = [row(1, pid: 9, layer: 3), row(2, pid: 77, layer: 25), row(3, pid: 500), row(4, pid: 500)]
    if case .success(let picked) = LiveTargetPicker.pick(front: front, ownPID: own, windows: rows) {
        check(picked.windowID == 3 && picked.pid == 500 && picked.bundle == "com.example.Sheet", "topmost front window")
        check(picked.name == "Sheet App", "display name cleaned")
    } else { check(false, "pick succeeds") }
    check(LiveTargetPicker.pick(front: front, ownPID: own, windows: [row(8, pid: 600), row(3, pid: 500)]) == .failure(.covered), "covered")
    check(LiveTargetPicker.pick(front: front, ownPID: own, windows: [row(8, pid: 600, w: 0.5, h: 0.5), row(3, pid: 500)]).map(\.windowID) == .success(3), "sliver ignored")
    check(LiveTargetPicker.pick(front: front, ownPID: own, windows: [row(8, pid: 600, alpha: 0), row(3, pid: 500)]).map(\.windowID) == .success(3), "transparent ignored")
    check(LiveTargetPicker.pick(front: front, ownPID: own, windows: [row(3, pid: 500, w: 100, h: 50)]) == .failure(.tooSmall), "too small")
    check(LiveTargetPicker.pick(front: front, ownPID: own, windows: [row(3, pid: 500, x: .infinity)]) == .failure(.invalidGeometry), "bad geometry")
    check(LiveTargetPicker.pick(front: front, ownPID: own, windows: [row(0, pid: 500)]) == .failure(.invalidGeometry), "window zero")
    check(LiveTargetPicker.pick(front: front, ownPID: own, windows: []) == .failure(.noWindow), "no window")
    check(LiveTargetPicker.pick(front: nil, ownPID: own, windows: rows) == .failure(.noFrontApp), "no front")
    check(LiveTargetPicker.pick(front: LiveFrontApp(pid: 9, bundle: "open330.haejo.app", name: nil, regular: true), ownPID: own, windows: rows) == .failure(.ownApp), "own app")
    check(LiveTargetPicker.pick(front: LiveFrontApp(pid: 500, bundle: "com.x", name: nil, regular: false), ownPID: own, windows: rows) == .failure(.notRegular), "accessory app")
    for bad in ["", "com.ex ample", "com.예시", "com..x", ".com", "com/x", String(repeating: "a", count: 256), "com.x\n"] {
        check(!LiveTargetPicker.isCanonicalBundle(bad), "bundle rejected: \(bad.debugDescription)")
        check(LiveTargetPicker.pick(front: LiveFrontApp(pid: 500, bundle: bad, name: nil, regular: true), ownPID: own, windows: rows) == .failure(.invalidBundle), "bad bundle")
    }
    check(LiveTargetPicker.isCanonicalBundle("com.Apple-x.Numbers2"), "bundle accepted")

    // Numbers and text.
    check(LiveFormat.won(0) == "0원" && LiveFormat.won(999) == "999원" && LiveFormat.won(1000) == "1,000원", "won small")
    check(LiveFormat.won(1234567) == "1,234,567원" && LiveFormat.won(999_999_999_999) == "999,999,999,999원", "won grouping")
    check(LiveFormat.won(-15000) == "-15,000원" && LiveFormat.grouped(Int.min) == "-9,223,372,036,854,775,808", "won negative")
    check(LiveText.input("  a\n\tb  ") == "a b" && LiveText.input("   ") == nil, "input cleaned")
    check(LiveText.input(String(repeating: "가", count: 201)) == nil && LiveText.input(String(repeating: "가", count: 200)) != nil, "input bounded at 200")
    // Decomposed Hangul counts by scalars, like Python len().
    check(LiveText.input(String(repeating: "\u{1100}\u{1161}", count: 101)) == nil, "scalar count")
    check(LiveText.check(String(repeating: "a", count: 300)) == .failure(.tooLong), "long refused, never cut")
    for bad in ["a\u{202E}b", "금액\u{0000}", "a\u{200B}b", "x\u{E000}", "a\u{2028}b", "\u{001B}[0m"] {
        check(LiveText.check(bad) == .failure(.malformed), "malformed refused: \(bad.debugDescription)")
    }
    check(LiveText.display("a\u{202E}b", limit: 10) == "a b", "bidi control removed for display")
    check(LivePanelPlacement.origin(size: CGSize(width: 560, height: 200), visible: CGRect(x: 0, y: 40, width: 1440, height: 800)) == CGPoint(x: 440, y: 64), "bottom centred")
    check(LivePanelPlacement.origin(size: CGSize(width: 560, height: 200), visible: CGRect(x: 0, y: 0, width: 400, height: 800)).x == 12, "clamped")
    check(LivePanelPlacement.screenIndex(for: CGRect(x: 1500, y: 0, width: 300, height: 300), screens: [CGRect(x: 0, y: 0, width: 1440, height: 900), CGRect(x: 1440, y: 0, width: 1920, height: 1080)]) == 1, "target screen")
    check(LivePanelPlacement.cocoa(CGRect(x: 0, y: 0, width: 10, height: 10), primaryHeight: 900) == CGRect(x: 0, y: 890, width: 10, height: 10), "flip")

    // Card validation: label, positive amount and the kind's own reason, always.
    func card(_ kind: String, _ reason: String, label: String? = "식비 금액", amount: Int? = 15000, previous: Int? = 12000,
              token: String = token, state: String = "confirm", bundle: String = "com.example.Sheet") -> LiveCard? {
        LiveCard(reply(state, reason: reason, kind: kind, token: token, label: label, amount: amount, previous: previous),
                 now: 0, targetBundle: bundle)
    }
    check(card("set_amount", "awaiting_confirmation") != nil, "card ok")
    check(card("set_amount", "awaiting_confirmation", previous: nil)?.change == "현재 빈 칸  →  변경 15,000원", "empty field shown")
    check(card("set_amount", "awaiting_confirmation")?.change == "현재 12,000원  →  변경 15,000원", "current to planned")
    check(card("set_amount", "awaiting_demo_submit") == nil && card("set_amount", "ok") == nil, "reason bound to kind")
    check(card("set_amount", "awaiting_confirmation", token: token.uppercased()) == nil, "upper token")
    check(card("set_amount", "awaiting_confirmation", token: String(token.dropLast())) == nil, "short token")
    check(card("set_amount", "awaiting_confirmation", amount: nil) == nil, "amount required")
    check(card("set_amount", "awaiting_confirmation", amount: 0) == nil, "amount positive")
    check(card("set_amount", "awaiting_confirmation", amount: 1_000_000_000_000) == nil, "amount bound")
    check(card("set_amount", "awaiting_confirmation", previous: 15000) == nil, "no-op change refused")
    check(card("set_amount", "awaiting_confirmation", label: nil) == nil, "label required")
    check(card("set_amount", "awaiting_confirmation", label: "  ") == nil, "blank label refused")
    check(card("set_amount", "awaiting_confirmation", label: "금액\u{202E}") == nil, "malformed label refused")
    check(card("set_amount", "awaiting_confirmation", label: String(repeating: "가", count: 121)) == nil, "long label refused")
    check(card("set_amount", "awaiting_confirmation", label: String(repeating: "가", count: 120)) != nil, "120 label ok")
    check(card("locate", "awaiting_confirmation") == nil, "locate has no card")
    check(card("submit", "awaiting_demo_submit", state: "preview", bundle: "com.apple.Safari") == nil, "only confirm state")
    check(card("submit", "awaiting_demo_submit", previous: nil) == nil, "submit only in Safari")
    check(card("submit", "awaiting_confirmation", previous: nil, bundle: "com.apple.Safari") == nil, "submit reason")
    let submitCard = card("submit", "awaiting_demo_submit", previous: nil, bundle: "com.apple.Safari")
    check(submitCard?.title.contains("로컬 테스트") == true && submitCard?.note.contains("127.0.0.1") == true, "submit says local only")
    check(submitCard?.change == "제출할 금액 15,000원", "submit amount")
    check(card("submit", "awaiting_demo_submit", previous: 3, bundle: "com.apple.Safari") == nil, "submit pair mismatch")
    check(card("flow", "awaiting_flow_confirmation", label: "월말 정산 Flow · 식비 금액") != nil, "flow card")
    check(card("flow", "awaiting_flow_confirmation", previous: nil) == nil, "flow needs current value")
    check(card("flow", "awaiting_confirmation") == nil, "flow reason")
    check(card("flow", "awaiting_flow_confirmation")?.buttonTitle == "Flow 실행", "flow button")
    check(card("set_amount", "awaiting_confirmation")?.subject == "식비 금액", "subject without row")

    // Full happy path: speech, card, one confirm, verified.
    do {
        let h = Harness()
        h.card()
        check(h.channel.log == ["cancel", "cancel", "begin com.example.Sheet 4242 77", "partial 3번째 줄 금액", "final 3번째 줄 금액 15000원으로 바꿔 줘"], "channel order \(h.channel.log)")
        check(h.speech.log.first == "cancel" && h.speech.log.contains("start"), "speech cancelled before start")
        check(h.session.phase == .confirming && h.session.card?.amount == 15000 && h.session.card?.row == 3, "card shown")
        check(h.overlay.shown.last?.0 == 77 && h.overlay.shown.last?.1 == 4242 && h.overlay.shown.last?.2 == 3, "highlight target")
        check(!h.session.cardArmed, "not armed at once")
        h.session.confirm(byPointer: true)
        check(!h.channel.log.contains("confirm \(token)"), "too-early click ignored")
        h.advance(0.7)
        check(h.session.cardArmed, "armed later")
        h.session.confirm(byPointer: false)
        check(!h.channel.log.contains("confirm \(token)"), "non-pointer ignored")
        h.session.confirm(byPointer: true)
        h.session.confirm(byPointer: true)
        check(h.channel.log.filter { $0 == "confirm \(token)" }.count == 1, "confirm sent once")
        check(h.session.phase == .working && h.session.card == nil, "working")
        h.channel.reply(reply("verified"))
        check(h.session.phase == .finished && h.session.notice == .verified, "verified")
        let cancels = h.channel.log.filter { $0 == "cancel" }.count
        h.channel.reply(reply("error", reason: "late"))
        check(h.session.notice == .verified && h.channel.log.filter { $0 == "cancel" }.count == cancels, "late reply ignored")
    }

    // A new press invalidates the old card; the old directive's replies are ignored.
    do {
        let h = Harness()
        h.card()
        h.session.pressBegan()
        check(h.session.card == nil && h.session.phase == .preparing, "card gone on new press")
        check(h.overlay.clears >= 2, "highlight cleared")
        h.channel.reply(reply("verified"), from: 0)
        h.channel.reply(reply("confirm", kind: "set_amount", token: token, amount: 5), from: 0)
        check(h.session.phase == .preparing && h.session.card == nil, "old epoch ignored")
        h.speech.receive?(.listening)
        check(h.channel.log.filter { $0.hasPrefix("begin") }.count == 2, "fresh begin per directive")
        // The new directive is live; the old one's callback must still be dead.
        h.speech.receive?(.final("1번째 줄 금액 5원으로 바꿔 줘"))
        h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 5), from: 0)
        h.channel.reply(reply("error", reason: "late"), from: 0)
        check(h.session.phase == .thinking && h.session.card == nil && h.session.notice == .thinking, "old epoch ignored while new is live")
        h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 5,
                              row: 1), from: 1)
        check(h.session.card?.amount == 5, "new epoch accepted")
    }

    // Old speech events are ignored after stop.
    do {
        let h = Harness()
        h.session.pin()
        h.session.pressBegan()
        let old = h.speech.receive
        h.session.stop()
        old?(.listening); old?(.final("늦은 말"))
        check(!h.channel.log.contains { $0.hasPrefix("begin") || $0.hasPrefix("final") }, "stale speech dropped")
        check(h.session.notice == .stopped && h.session.target != nil, "stop keeps pinned window")
    }

    // Confirm is never offered for partials, twice, or after a stray state.
    do {
        let h = Harness()
        h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
        h.channel.reply(reply("confirm", kind: "set_amount", token: token, amount: 5))
        check(h.session.card == nil && h.session.notice == .protocolError, "no card before final")
        let g = Harness()
        g.card()
        g.advance(0.7)
        g.channel.reply(reply("confirm", kind: "set_amount", token: String(repeating: "cd", count: 16), amount: 6))
        check(g.session.card == nil && g.session.notice == .protocolError, "second card fails closed")
        g.session.confirm(byPointer: true)
        check(!g.channel.log.contains { $0.hasPrefix("confirm") }, "nothing confirmed after failure")
        let v = Harness()
        v.session.pin(); v.session.submit("금액 3000")
        v.channel.reply(reply("verified"))
        check(v.session.notice == .protocolError, "verified without confirm")
        let p = Harness()
        p.card()
        p.channel.reply(reply("preview", label: "x"))
        check(p.session.card == nil && p.session.notice == .protocolError, "preview after card")
        let u = Harness()
        u.session.pin(); u.session.submit("a")
        u.channel.reply(reply("mystery"))
        check(u.session.notice == .protocolError, "unknown state")
    }

    // Typed text: begin + final; typing again invalidates; Enter repeats begin new directives.
    do {
        let h = Harness()
        h.session.pin()
        h.session.submit("  3번째 줄  금액 2000원 ")
        check(h.channel.log.suffix(2) == ["begin com.example.Sheet 4242 77", "final 3번째 줄 금액 2000원"], "typed final")
        check(h.session.phase == .thinking, "thinking")
        h.session.textEdited()
        check(h.session.phase == .idle && h.session.notice == .editing && h.channel.log.last == "cancel", "edit cancels")
        let before = h.channel.log.count
        h.session.textEdited()
        check(h.channel.log.count == before, "edit while idle does nothing")
        h.session.submit("   ")
        check(h.session.notice == .needText && !h.channel.log.suffix(1).contains { $0.hasPrefix("final") }, "empty text")
        h.session.submit(String(repeating: "가", count: 600))
        check(h.session.notice == .tooLong, "too long text")
    }

    // Card expiry and reply deadline.
    do {
        let h = Harness()
        h.card()
        h.advance(29)
        check(h.session.card != nil, "card alive before expiry")
        h.advance(1.5)
        check(h.session.card == nil && h.session.notice == .expired && h.channel.log.last == "cancel", "card expired")
        let t = Harness()
        t.session.pin(); t.session.submit("금액 1000")
        t.advance(31)
        check(t.session.notice == .timeout && t.session.phase == .idle, "reply deadline")
        let w = Harness()
        w.card(); w.advance(1); w.session.confirm(byPointer: true)
        w.advance(31)
        check(w.session.notice == .uncertain, "result deadline keeps uncertainty")
    }

    // World changes: app switch, space change, termination, takeover, idle.
    do {
        let h = Harness()
        h.card()
        h.session.appActivated(pid: 4242)
        check(h.session.card != nil, "same app activation ignored")
        h.session.appActivated(pid: 1)
        check(h.session.target == nil && h.session.card == nil && h.session.notice == .target(.appChanged), "app switch clears")
        h.session.pressBegan()
        check(!h.speech.log.suffix(1).contains("start") && h.session.phase == .idle, "no target, no speech")

        let s = Harness(); s.card(); s.session.spaceChanged()
        check(s.session.target == nil && s.session.notice == .target(.spaceChanged), "space change clears")
        let q = Harness(); q.session.pin(); q.session.appTerminated(pid: 4242)
        check(q.session.target == nil && q.session.notice == .target(.gone), "termination clears")

        let k = Harness(); k.session.pin()
        let idleLog = k.channel.log.count
        k.session.externalTakeover()
        check(k.channel.log.count == idleLog && k.session.notice == .ready, "takeover while idle ignored")
        k.session.submit("금액 1000")
        k.session.externalTakeover()
        check(k.session.notice == .takeover && k.session.phase == .idle && k.channel.log.last == "cancel", "takeover cancels")

        let i = Harness(); i.session.pin()
        i.advance(181)
        check(i.session.target == nil && i.session.notice == .target(.expired), "idle expiry")
        let c = Harness(); c.card(); c.session.close()
        check(c.session.target == nil && c.session.card == nil && c.channel.log.last == "cancel", "close clears")
    }

    // The pinned window must still be the frontmost one.
    do {
        let h = Harness()
        h.session.pin()
        h.target = .success(LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 78, frame: .zero, name: "Sheet"))
        h.session.pressBegan()
        check(h.session.target == nil && h.session.notice == .target(.changed) && !h.speech.log.contains("start"), "window change fails closed")
        let g = Harness()
        g.session.pin()
        g.target = .failure(.covered)
        g.session.submit("금액 1000")
        check(g.session.target == nil && !g.channel.log.contains { $0.hasPrefix("begin") }, "covered at submit fails closed")
        let m = Harness()
        m.target = .failure(.ownApp)
        m.session.pin()
        check(m.session.target == nil && m.session.notice == .target(.ownApp), "own app guidance")
        let n = Harness()
        n.card(); n.advance(1)
        n.target = .success(LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 77, frame: CGRect(x: 5, y: 5, width: 800, height: 600), name: "Sheet"))
        n.session.confirm(byPointer: true)
        check(n.channel.log.last == "confirm \(token)", "moved same window still confirms")
        let o = Harness()
        o.card(); o.advance(1)
        o.target = .failure(.covered)
        o.session.confirm(byPointer: true)
        check(!o.channel.log.contains { $0.hasPrefix("confirm") } && o.session.card == nil, "covered at confirm fails closed")
    }

    // Speech failure leaves text available and launches nothing.
    do {
        let h = Harness()
        h.session.pin(); h.session.pressBegan()
        h.speech.receive?(.unavailable("microphone_denied"))
        check(!h.channel.log.contains { $0.hasPrefix("begin") } && h.session.phase == .idle, "no launch on mic failure")
        check(h.session.notice.text.contains("입력창"), "points to text input")
        h.session.submit("금액 1000")
        check(h.channel.log.contains("final 금액 1000"), "text still works")
        check(LiveNotice.speech("unexpected_code").text.contains("입력창"), "unknown speech reason")
        check(!LiveNotice.error("secret_label_like_text").text.contains("secret"), "reason never echoed")
    }

    // Located after final finishes; highlight stays; channel closed.
    do {
        let h = Harness()
        h.session.pin(); h.session.submit("식비 어디야")
        let clears = h.overlay.clears
        h.channel.reply(reply("located", label: "식비", row: 2, frames: true, number: 2))
        check(h.session.phase == .finished && h.session.notice == .located(followUp: false) && h.overlay.clears == clears
              && h.overlay.isShowing, "located keeps highlight; no digest, no follow-up offered")
        check(!h.session.notice.text.contains("15초"), "no follow-up advertised without a digest")
        check(h.session.preview?.summary == "식비 · 2번째 줄", "preview summary")
        check(h.channel.log.last == "cancel", "finished directive closed")
    }

    // After the button: every ending but a matched readback stays uncertain; no resend.
    do {
        for ending in ["stop", "takeover", "stopAll", "app", "space", "edit", "press", "submit", "pin", "close"] {
            let h = Harness()
            h.sent()
            check(h.session.phase == .working, "working before \(ending)")
            switch ending {
            case "stop": h.session.stop()
            case "takeover": h.session.externalTakeover()
            case "stopAll": h.session.runtimeStopAll()
            case "app": h.session.appActivated(pid: 1)
            case "space": h.session.spaceChanged()
            case "edit": h.session.textEdited()
            case "press": h.session.pressBegan()
            case "submit": h.session.submit("다시")
            case "pin": h.session.pin()
            default: h.session.close()
            }
            check(h.session.notice == .uncertain, "uncertain after \(ending)")
            if ending == "press" || ending == "submit" {
                check(!h.speech.log.suffix(1).contains("start") && h.channel.log.filter { $0.hasPrefix("begin") }.count == 1,
                      "no new directive in the same gesture as \(ending)")
            }
            // Closing, re-pinning or reopening never turns it into "ready"; late replies change nothing.
            for late in [reply("verified"), reply("dispatched")] { h.channel.reply(late, from: 0) }
            check(h.session.notice == .uncertain, "\(ending): late readback ignored")
            h.session.close()
            check(h.session.notice == .uncertain && h.session.target == nil, "\(ending): closed, still uncertain")
            h.session.pin()
            check(h.session.notice == .uncertain && h.session.caption.isEmpty && h.session.preview == nil
                  && h.session.card == nil && !h.session.holdsLocateReference && h.session.timings == LiveTimings(),
                  "\(ending): reopened with uncertainty only")
            check(h.channel.log.filter { $0.hasPrefix("confirm") }.count == 1
                  && h.channel.log.filter { $0.hasPrefix("final") }.count == 1, "never resent after \(ending)")
        }
        let replies: [(String, String)] = [("error", "target_changed"), ("stopped", "confirmation_expired"),
                                           ("held", "already_set"), ("error", "dispatch_refused"), ("preview", "x"),
                                           ("confirm", "awaiting_confirmation")]
        for (state, reason) in replies {
            let h = Harness(); h.sent()
            h.channel.reply(reply(state, reason: reason))
            check(h.session.notice == .uncertain, "uncertain after \(state)/\(reason)")
        }
        let d = Harness(); d.sent()
        d.channel.reply(reply("dispatched", reason: "readback_unavailable"))
        check(d.session.notice == .dispatched && d.session.notice.text.contains(LiveNotice.noResend), "dispatched says no resend")
        let u = Harness(); u.sent()
        u.channel.reply(reply("unknown", reason: "dispatch_unknown"))
        check(u.session.notice == .unknown && u.session.notice.text.contains(LiveNotice.noResend), "unknown says no resend")
        check(LiveNotice.uncertain.text.contains(LiveNotice.noResend) && !LiveNotice.uncertain.text.contains("않았"),
              "uncertain never says not sent")
        let s = Harness(); s.sent(kind: "submit")
        check(s.channel.log.last == "confirm \(token)", "submit confirmed by pointer")
        s.channel.reply(reply("verified", reason: "value_matched"))
        check(s.session.notice == .unknown, "submit is never verified")
        let s2 = Harness(); s2.sent(kind: "submit")
        s2.channel.reply(reply("dispatched", reason: "click_delivered_unverified"))
        check(s2.session.notice == .dispatched, "submit dispatched")
    }

    // Global stop is a deny signal only.
    do {
        let h = Harness()
        h.card()
        h.session.runtimeStopAll()
        check(h.session.card == nil && h.session.notice == .stoppedByRuntime && h.channel.log.last == "cancel", "stop-all removes card")
        h.advance(1)
        h.session.confirm(byPointer: true)
        check(!h.channel.log.contains { $0.hasPrefix("confirm") }, "nothing after stop-all")
        let i = Harness(); i.session.pin()
        let before = i.channel.log.count
        i.session.runtimeStopAll()
        check(i.channel.log.count == before && i.session.notice == .ready, "stop-all while idle does nothing")
    }

    // Input bounds for speech and text; partials never become finals.
    do {
        let h = Harness(); h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
        h.speech.receive?(.partial("금액\u{202E}"))
        h.speech.receive?(.partial(String(repeating: "가", count: 201)))
        check(!h.channel.log.contains { $0.hasPrefix("partial") }, "bad partials not sent")
        h.speech.receive?(.final(String(repeating: "가", count: 201)))
        check(!h.channel.log.contains { $0.hasPrefix("final") } && h.session.notice == .tooLong, "long final refused")
        let g = Harness(); g.session.pin(); g.session.pressBegan(); g.speech.receive?(.listening)
        g.speech.receive?(.partial("3번째 줄 금액 15000원"))
        g.speech.receive?(.unavailable("unfinalized_speech"))
        check(!g.channel.log.contains { $0.hasPrefix("final") } && g.session.phase == .idle, "partial never promoted")
        check(g.session.notice.text.contains("보내지 않았어요"), "unfinalized wording")
        let m = Harness(); m.session.pin(); m.session.submit("금액\u{0000}1000")
        check(m.session.notice == .malformedInput && !m.channel.log.contains { $0.hasPrefix("begin") }, "malformed text refused")
        m.session.submit(String(repeating: "1", count: 200))
        check(m.channel.log.contains { $0.hasPrefix("final") }, "200 accepted")
    }

    // Reason texts are static; unknown codes fall back.
    do {
        for code in ["stale_reply", "target_ambiguous", "launcher_untrusted", "channel_closed", "submit_not_supported",
                     "awaiting_demo_submit_unknown", "x"] {
            let text = LiveNotice.error(code).text
            check(!text.isEmpty && !text.contains(code), "static text for \(code)")
        }
        check(LiveNotice.error("stale_reply").text.contains("이전 요청"), "stale wording")
        check(LiveNotice.error("target_ambiguous").text.contains("여러 개"), "ambiguous wording")
    }

    // Takeover attribution, availability and placement.
    do {
        check(LiveTakeover.counts(ownerPID: 50, ownerBundle: "com.example.Sheet", ownPID: 9), "other app counts")
        check(!LiveTakeover.counts(ownerPID: 9, ownerBundle: nil, ownPID: 9), "own window exempt")
        check(!LiveTakeover.counts(ownerPID: 50, ownerBundle: "open330.haejo.helper", ownPID: 9), "helper approval exempt")
        check(LiveTakeover.counts(ownerPID: nil, ownerBundle: nil, ownPID: 9), "unknown owner counts")
        check(LiveController.isAvailable(bundleIdentifier: "open330.haejo.app"), "installed app")
        let others: [String?] = ["open330.haejo.app.dev", nil, "", "open330.haejo"]
        for other in others {
            check(!LiveController.isAvailable(bundleIdentifier: other), "not available: \(String(describing: other))")
        }
        let tall = LivePanelPlacement.origin(size: CGSize(width: 560, height: 700), visible: CGRect(x: 0, y: 0, width: 1440, height: 600))
        check(tall.y == 0, "tall panel keeps its top on screen")
        let short = LivePanelPlacement.origin(size: CGSize(width: 560, height: 200), visible: CGRect(x: 0, y: 100, width: 1440, height: 800))
        check(short.y == 124, "bottom margin")
    }

    // (1) An early end while listening closes the microphone and fences callbacks.
    do {
        let endings: [LiveReply] = [reply("error", reason: "launch_failed"), reply("stopped", reason: "user_stop"),
                                    reply("held", reason: "row_required"),
                                    reply("located", label: "식비", frames: true)]
        for ending in endings {
            let h = Harness(); h.session.pin(); h.session.pressBegan()
            let receive = h.speech.receive
            receive?(.listening); receive?(.partial("식비"))
            let cancels = h.speech.log.filter { $0 == "cancel" }.count
            h.channel.reply(ending)
            check(h.speech.log.filter { $0 == "cancel" }.count == cancels + 1, "mic cancelled on early \(ending.state)")
            check(h.session.phase == .finished && !h.session.isBusy, "ended on \(ending.state)")
            let ended = h.speech.log.filter { $0 == "cancel" }.count
            h.session.pressEnded()
            check(!h.speech.log.contains("finish") && h.speech.log.filter { $0 == "cancel" }.count == ended + 1,
                  "release after end cancels again, never finishes (\(ending.state))")
            receive?(.partial("늦은 자막")); receive?(.final("늦은 문장"))
            check(!h.channel.log.contains { $0.hasPrefix("final") } && h.session.caption != "늦은 문장", "late speech fenced (\(ending.state))")
        }
        // "unknown" before any press is no outcome: it still closes the microphone
        // and fences callbacks, but reads as a protocol error, never as unknown.
        let u = Harness(); u.session.pin(); u.session.pressBegan()
        let receive = u.speech.receive
        receive?(.listening); receive?(.partial("식비"))
        let cancels = u.speech.log.filter { $0 == "cancel" }.count
        u.channel.reply(reply("unknown"))
        check(u.speech.log.filter { $0 == "cancel" }.count == cancels + 1, "mic cancelled on early unknown")
        check(!u.session.isBusy && u.session.notice == .protocolError && u.session.unresolvedNotice == nil,
              "early unknown is a protocol error")
        let ended = u.speech.log.filter { $0 == "cancel" }.count
        u.session.pressEnded()
        check(!u.speech.log.contains("finish") && u.speech.log.filter { $0 == "cancel" }.count == ended + 1,
              "release after early unknown cancels again, never finishes")
        receive?(.partial("늦은 자막")); receive?(.final("늦은 문장"))
        check(!u.channel.log.contains { $0.hasPrefix("final") } && u.session.caption != "늦은 문장", "late speech fenced (unknown)")
    }

    // (2) A reply without a place clears the old ring and preview text.
    do {
        let h = Harness(); h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
        h.channel.reply(reply("preview", reason: "target_preview", label: "식비", row: 2, frames: true, number: 2))
        check(h.session.preview?.label == "식비" && h.overlay.shown.count == 1, "preview shown")
        let clears = h.overlay.clears
        h.channel.reply(reply("preview", reason: "target_preview", label: "교통비"))
        check(h.session.preview == nil && h.overlay.clears == clears + 1, "frameless preview clears ring and text")
        h.channel.reply(reply("preview", reason: "target_preview", label: "식비", frames: true))
        h.channel.reply(reply("held", reason: "rows_ambiguous"))
        check(h.session.preview == nil && h.overlay.clears >= clears + 2, "held leaves no preview")
        let e = Harness(); e.session.pin(); e.session.submit("식비 어디야")
        e.channel.reply(reply("preview", label: "식비", frames: true))
        e.channel.reply(reply("error", reason: "observe_failed"))
        check(e.session.preview == nil, "error leaves no preview")
        let l = Harness(); l.session.pin(); l.session.submit("식비 어디야")
        l.channel.reply(reply("preview", label: "교통비", frames: true))
        let before = l.overlay.clears
        l.channel.reply(reply("located", label: "식비"))
        check(l.session.preview == nil && l.overlay.clears > before && !l.overlay.isShowing, "frameless located clears old ring")
        check(l.session.notice == .locateHidden && l.session.notice.tone == .warning, "frameless located claims no highlight")
        let c = Harness(); c.session.pin(); c.session.submit("3번째 줄 금액 15000원")
        c.channel.reply(reply("preview", label: "교통비", frames: true))
        let cb = c.overlay.clears
        c.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 5))
        check(c.session.card != nil && c.overlay.clears == cb + 1 && c.session.preview == nil, "frameless card clears old ring")
    }

    // (3) Release shows a waiting state until the final arrives; late partials are safe.
    do {
        let h = Harness(); h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
        h.speech.receive?(.partial("3번째 줄"))
        h.session.pressEnded()
        check(h.session.phase == .finalizing && h.session.notice == .finalizing && h.session.isBusy, "finalizing after release")
        check(h.speech.log.filter { $0 == "finish" }.count == 1, "finish once")
        h.session.pressEnded()
        check(h.speech.log.filter { $0 == "finish" }.count == 1, "second release ignored")
        h.speech.receive?(.partial("3번째 줄 금액"))
        check(h.session.phase == .finalizing && h.session.caption == "3번째 줄 금액", "late partial only updates caption")
        h.speech.receive?(.final("3번째 줄 금액 15000원"))
        check(h.session.phase == .thinking && h.channel.log.last == "final 3번째 줄 금액 15000원", "final after finalizing")
        let p = Harness(); p.session.pin(); p.session.pressBegan()
        p.session.pressEnded()
        check(p.session.phase == .preparing && p.speech.log.last == "finish", "early release lets speech report released_early")
        p.speech.receive?(.unavailable("released_early"))
        check(p.session.phase == .idle && !p.session.isBusy, "released early ends")
        let s = Harness(); s.session.pin(); s.session.pressBegan(); s.speech.receive?(.listening); s.session.pressEnded()
        s.session.stop()
        check(s.session.phase == .idle && s.speech.log.last == "cancel", "stop while finalizing cancels mic")
        let u = Harness(); u.session.pin(); u.session.pressBegan(); u.speech.receive?(.listening); u.session.pressEnded()
        u.speech.receive?(.unavailable("timeout"))
        check(u.session.phase == .idle && !u.channel.log.contains { $0.hasPrefix("final") }, "finalize timeout sends nothing")
    }

    // (4) Latest-request durations: own events only, user wait excluded, cancellations fenced.
    do {
        let h = Harness(); h.session.pin(); h.session.pressBegan()
        h.advance(0.3); h.speech.receive?(.listening)
        h.advance(0.25); h.speech.receive?(.partial("3번째 줄"))
        h.advance(1); h.speech.receive?(.partial("3번째 줄 금액"))
        h.advance(1); h.session.pressEnded()
        h.advance(0.5); h.speech.receive?(.final(Harness.spoken))
        h.advance(0.75)
        h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 15000, previous: 1,
                              row: 3))
        h.advance(5)                       // the person reads the card
        h.session.confirm(byPointer: true)
        h.advance(1.25); h.channel.reply(reply("verified"))
        let t = h.session.timings
        check(LiveTimings.seconds(t.captionDelay ?? -1) == "0.25초", "first caption \(String(describing: t.captionDelay))")
        check(LiveTimings.seconds(t.finalizeDelay ?? -1) == "0.50초", "release to final")
        check(LiveTimings.seconds(t.answerDelay ?? -1) == "0.75초", "final to card")
        check(LiveTimings.seconds(t.resultDelay ?? -1) == "1.25초", "click to result")
        let summary = t.summary ?? ""
        check(summary.contains("0.25초") && summary.contains("1.25초") && !summary.contains("5.0"), "summary excludes user wait")
        h.advance(1); h.channel.reply(reply("error", reason: "late"))
        check(h.session.timings == t, "late reply after end not measured")

        let c = Harness(); c.session.pin(); c.session.submit("3번째 줄 금액 15000원")
        c.advance(2); c.session.stop()
        c.advance(1); c.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 5))
        check(c.session.timings.answer == nil && c.session.timings.summary == nil, "cancelled request has no answer span")
        c.session.pressBegan()
        check(c.session.timings == LiveTimings(pressed: c.now), "new request resets timings")

        let x = Harness(); x.session.pin(); x.session.submit("식비 어디야")
        x.advance(0.5); x.channel.reply(reply("preview", label: "식비", frames: true))
        x.advance(0.5); x.channel.reply(reply("located", label: "식비", frames: true))
        check(LiveTimings.seconds(x.session.timings.answerDelay ?? -1) == "1.00초" && x.session.timings.captionDelay == nil,
              "text request: preview is not the answer")
        check(LiveTimings().summary == nil, "nothing measured, no summary")
    }

    // Locate follow-up: a passive digest for the very next directive only.
    do {
        func located(_ h: Harness, reference: String? = digest, kind: String? = "locate") {
            h.session.pin(); h.session.submit("식비 금액 어디야?")
            h.channel.reply(reply("located", reason: "target_located", kind: kind, label: "식비", frames: true,
                                  reference: reference))
        }
        func references(_ h: Harness) -> [String] { h.channel.log.filter { $0.hasPrefix("reference") } }

        let h = Harness(); located(h)
        check(h.session.holdsLocateReference && h.session.phase == .finished, "digest held after locate")
        check(h.session.notice == .located(followUp: true) && h.session.notice.text.contains("15초"), "follow-up offered with a digest")
        check(references(h).isEmpty, "nothing attached to the locate itself")
        h.advance(3)
        h.session.textEdited()                              // typing the follow-up before Return
        check(h.session.holdsLocateReference, "idle typing keeps the digest")
        h.session.submit("아니, 오른쪽 거")
        let begins = h.channel.log.indices.filter { h.channel.log[$0].hasPrefix("begin") }
        let attached = h.channel.log.firstIndex(of: "reference \(digest)")
        let final = h.channel.log.firstIndex(of: "final 아니, 오른쪽 거")
        check(attached != nil && begins.count == 2 && attached! > begins[1] && final! > attached!, "attached after begin, before final")
        check(!h.session.holdsLocateReference, "one use")
        // A relative result carries no new digest: no step-through chain.
        h.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "교통비", frames: true))
        h.session.submit("그거 말고 옆에 거")
        check(references(h).count == 1, "no chain without a new digest")

        let s = Harness(); located(s)
        s.session.pressBegan(); s.speech.receive?(.listening)
        check(references(s) == ["reference \(digest)"], "speech directive gets it at begin")

        let late = Harness(); located(late); late.advance(15.5)
        check(!late.session.holdsLocateReference, "expired after 15s")
        late.session.submit("오른쪽 거")
        check(references(late).isEmpty, "expired digest not sent")
        let stalled = Harness(); stalled.timersStalled = true; located(stalled); stalled.advance(16)
        stalled.session.submit("오른쪽 거")
        check(references(stalled).isEmpty, "age checked at use even if the expiry timer is late")
        let edge = Harness(); located(edge); edge.advance(14.5); edge.session.submit("오른쪽 거")
        check(references(edge).count == 1, "within 15s sent")

        let invalidations: [(String, @MainActor (Harness) -> Void)] = [
            ("stop", { $0.session.stop() }), ("close", { $0.session.close() }), ("pin", { $0.session.pin() }),
            ("takeover", { $0.session.externalTakeover() }), ("stopAll", { $0.session.runtimeStopAll() }),
            ("space", { $0.session.spaceChanged() }), ("suspend", { $0.session.suspended() }),
            ("app", { $0.session.appActivated(pid: 1) }),
        ]
        for (name, invalidate) in invalidations {
            let x = Harness(); located(x)
            invalidate(x)
            check(!x.session.holdsLocateReference, "\(name) forgets digest")
            if name != "close" && name != "app" && name != "space" && name != "suspend" {
                x.session.submit("오른쪽 거")
                check(references(x).isEmpty, "\(name): not sent")
            }
        }
        let st = Harness(); located(st); st.session.stop()
        check(st.session.caption.isEmpty && st.session.preview == nil && st.session.timings == LiveTimings(), "stop keeps no text or hints")
        check(st.overlay.clears >= 1, "stop clears highlight")

        for (name, value, kind) in [("upper", digest.uppercased(), "locate"), ("short", String(digest.dropLast()), "locate"),
                                    ("kind", digest, "set_amount")] as [(String, String, String?)] {
            let x = Harness(); located(x, reference: value, kind: kind)
            check(!x.session.holdsLocateReference, "refused digest: \(name)")
        }
        let pv = Harness(); pv.session.pin(); pv.session.submit("식비 어디")
        pv.channel.reply(reply("preview", label: "식비", frames: true, reference: digest))
        pv.channel.reply(reply("error", reason: "observe_failed", reference: digest))
        check(!pv.session.holdsLocateReference, "only located replies are remembered")

        // Never with a card: a held digest is consumed at begin, the confirm carries only the token.
        let c = Harness(); located(c)
        c.session.submit("3번째 줄 금액 15000원")
        c.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 5))
        c.advance(1); c.session.confirm(byPointer: true)
        check(c.channel.log.last == "confirm \(token)" && references(c).count == 1, "confirm carries no digest")

        BareChannel().setLocateReference(digest)            // default is a silent no-op
    }

    // Voice check: deny only, before any spoken card is shown.
    do {
        check(LiveVoiceCheck.amounts(in: "153,000원") == [153_000], "digits with commas")
        check(LiveVoiceCheck.amounts(in: "15만 3천 원") == [153_000], "man cheon")
        check(LiveVoiceCheck.amounts(in: "금액을 5만 원으로") == [50_000], "man won")
        check(LiveVoiceCheck.amounts(in: "30,000원으로 바꿔") == [30_000], "particle after won")
        check(LiveVoiceCheck.amounts(in: "2번째 줄 금액") == [], "row number is no amount")
        check(LiveVoiceCheck.amounts(in: "삼만 원") == [30_000] && LiveVoiceCheck.amounts(in: "삼만") == [], "complete spelled-out amount read, incomplete ignored")
        check(LiveVoiceCheck.amounts(in: "3 30,000원") == [], "ambiguous run not repaired")
        check(LiveVoiceCheck.amounts(in: "15만") == [], "incomplete amount ignored")

        /// `amount` is the card's planned amount; by default the final's last
        /// written amount, i.e. a card consistent with what was said.
        func doubt(_ partials: [String], _ final: String?, kind: String = "set_amount", amount: Int? = nil) -> LiveVoiceDoubt? {
            var e = LiveVoiceEvidence()
            partials.forEach { e.notePartial($0) }
            if let final { e.noteFinal(final) }
            let planned = amount ?? final.flatMap { LiveVoiceCheck.amounts(in: $0).last }
            // As LiveSession: the offered card's amount for every kind.
            return LiveVoiceCheck.doubt(e, kind: kind, amount: planned)
        }
        // Reported synthetic cases.
        check(doubt(["두 번째 줄 금액을 삼만 원으로 바꾸"], "두 번째 줄 금액을 30,000원") == .unfinished, "lost negative tail holds")
        check(doubt(["두 번째 줄 금액을 삼만 원으로 바꾸지 마"], "두 번째 줄 금액을 30,000원으로 바꿔 줘") == .lostWords, "dropped negation holds")
        check(doubt(["두 번째 줄 금액을 153,000원"], "두 번째 줄 금액을 150,000원으로 바꿔 줘") == .amountChanged, "153,000 to 150,000 holds")
        // Valid speech passes.
        check(doubt(["두 번째 줄", "두 번째 줄 금액을 5만 원", "두 번째 줄 금액을 5만 원으로 바꿔"],
                    "두 번째 줄 금액을 5만 원으로 바꿔 줘") == nil, "clear example passes")
        // Digits without 원 are still being spoken and may grow.
        check(doubt(["금액 15", "금액 150", "금액 150,000원"], "금액 150,000원으로 바꿔 줘") == nil, "incomplete 15 to 150,000 passes")
        check(doubt(["금액 15만", "금액 15만 3천"], "금액 153,000원으로 바꿔 줘") == nil, "incomplete 15만 to 153,000 passes")
        // A complete won amount must reappear exactly.
        check(doubt(["금액 15", "금액 15원", "금액 150,000원"], "금액 150,000원으로 바꿔 줘") == .amountChanged, "complete 15원 then 150,000 holds")
        check(doubt(["금액 15원"], "금액 150,000원으로 바꿔 줘") == .amountChanged, "complete 15원 is no prefix")
        check(doubt(["금액 15만 원"], "금액 153,000원으로 바꿔 줘") == .amountChanged, "complete 15만 원 to 153,000 holds")
        check(doubt(["금액 1,000원"], "금액 10,000원으로 바꿔 줘") == .amountChanged, "1,000 to 10,000 holds")
        check(doubt(["금액 10,000원"], "금액 10,000원으로 바꿔 줘") == nil, "same complete amount passes")
        check(doubt(["금액 16원"], "금액 150,000원으로 바꿔 줘") == .amountChanged, "non-prefix short amount holds")
        check(doubt(["두 번째 줄 금액을 3만 원", "두 번째 줄 금액을 3만 원 아니 5만 원. 제출하지 마"],
                    "두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마") == nil, "intact correction without submit passes")
        check(doubt(["153,000원"], "153,000원 아니 150,000원으로 바꿔 줘") == nil, "explicit final correction speaks for itself")
        check(doubt([], "3번째 줄 금액 15000원으로 입력해 주세요.") == nil, "polite ending with punctuation")
        check(doubt([], "월말 정산 Flow 실행해 줘", kind: "flow") == nil, "flow ending")
        // Other holds.
        check(doubt([], "두 번째 줄 금액을 30,000원으로") == .unfinished, "truncated particle holds")
        check(doubt([], "두 번째 줄 금액 30,000원") == .unfinished, "bare amount holds")
        check(doubt([], "제출하지 마") == .unfinished, "refusal alone is no change")
        check(doubt(["3만 원 아니 5만 원"], "5만 원으로 바꿔 줘") == .lostWords, "dropped correction holds")
        check(doubt([], "식비 금액 5만 원 제출", kind: "submit") == .submitUnclear, "bare submit holds")
        check(doubt([], "제출하지 마", kind: "submit") == .submitUnclear, "refused submit never submits")
        check(doubt([], "식비 금액 제출하지 말고 제출해 줘", kind: "submit") == .submitUnclear, "negated submit holds")
        check(doubt([], "식비 금액 5만 원 제출해 줘", kind: "submit") == nil, "explicit submit passes")
        check(doubt([], nil) == .unfinished, "no final holds")

        // QA replay: "삼천 원… 아니 오천 원" heard as 천원/1000원; Python plans 1000.
        let qaPartials = ["두 번째 줄 3000원", "두 번째 줄 천원을 1000원", "두 번째 줄 3000 원을 입력해 주세요. 천원을 입력해 주세요"]
        let qaFinal = "두 번째 줄 천원을 입력해 주세요. 아니, 천원을 입력해 주세요."
        check(doubt(qaPartials, qaFinal, amount: 1000) != nil, "QA correction replay never offers 1000")
        check(doubt([], qaFinal, amount: 1000) == .correctionUnclear, "spelled-out correction holds")
        // The QA partials also hold a unit-initial "천원", which vetoes first.
        check(doubt(qaPartials, "두 번째 줄 1000원을 입력해 주세요.", amount: 1000) == .amountUnclear, "earlier 3000 and 천원 not erased")
        check(doubt(["두 번째 줄 3000원", "두 번째 줄 3000 원을 입력해 주세요. 1000원을"], "두 번째 줄 1000원을 입력해 주세요.", amount: 1000)
              == .amountChanged, "earlier 3000 not erased")
        check(doubt(["두 번째 줄 3000원", "두 번째 줄 1000원", "두 번째 줄 1000원"], "두 번째 줄 1000원을 입력해 주세요.", amount: 1000)
              == .amountChanged, "3000 then 1000 then 1000 holds")
        // Corrections need two distinct written amounts, the second being the card's.
        check(doubt([], "두 번째 줄 1000원을 입력해 주세요. 아니, 1000원을 입력해 주세요.", amount: 1000) == .correctionUnclear,
              "duplicate amount is no correction")
        check(doubt([], "두 번째 줄 금액 아니 1000원을 입력해 주세요", amount: 1000) == .correctionUnclear, "bare 아니 is no correction")
        check(doubt([], "두 번째 줄 3000원 말고 오천 원을 입력해 주세요", amount: 5000) == .correctionUnclear, "half-written correction holds")
        check(doubt([], "두 번째 줄 3000원 아니 5000원 아니 1000원을 입력해 주세요", amount: 1000) == .correctionUnclear,
              "two corrections hold")
        check(doubt([], "두 번째 줄 3000원을 입력해 주세요. 아니, 5000원을 입력해 주세요.", amount: 3000) == .correctionUnclear,
              "card keeping the replaced amount holds")
        check(doubt([], "두 번째 줄 3000원을 입력해 주세요. 아니, 5000원을 입력해 주세요.", amount: 5000) == nil,
              "written correction passes")
        check(doubt([], "두 번째 줄 3000원 말고 5000원을 입력해 주세요", amount: 5000) == nil, "말고 correction passes")
        check(doubt(["두 번째 줄 금액을 3만 원", "두 번째 줄 금액을 3만 원 아니 5만 원. 제출하지 마"],
                    "두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마", amount: 50_000) == nil, "intended correction passes")
        check(doubt(["두 번째 줄 금액을 3만 원 아니 7만 원"], "두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마", amount: 50_000)
              == .amountChanged, "correction still checks partial amounts")
        // Uncorrected: a written amount must be the card's.
        check(doubt([], "두 번째 줄 5000원을 입력해 주세요", amount: 1000) == .amountChanged, "written mismatch holds")
        check(doubt([], "두 번째 줄 3000원을 입력해 주세요 1000원을 입력해 주세요", amount: 1000) == .amountChanged,
              "two uncorrected amounts hold")
        check(doubt([], "두 번째 줄 오만 원을 입력해 주세요", amount: 50_000) == nil, "plain Hangul amount passes")
        check(doubt(["두 번째 줄 오만 원"], "두 번째 줄 오만 원을 입력해 주세요", amount: 50_000) == nil, "plain Hangul press passes")
        check(doubt(["금액 15", "금액 150,000원"], "금액 150,000원으로 바꿔 줘", amount: 150_000) == nil, "incomplete growth kept")
        check(doubt(["금액 15만 원", "금액 15만 3천 원"], "금액 153,000원으로 바꿔 줘", amount: 153_000) == .amountChanged,
              "complete 15만 원 growth holds")
        check(doubt(["두 번째 줄 1,000원"], "두 번째 줄 1,000원 아니 10,000원으로 바꿔 줘", amount: 10_000) == nil,
              "explicit written correction A to B passes")
        check(doubt(["두 번째 줄 1,000원"], "두 번째 줄 2,000원 아니 10,000원으로 바꿔 줘", amount: 10_000) == .amountChanged,
              "correction must contain the heard amount exactly")
        // Flow and submit keep their rules.
        check(doubt([], "월말 정산 아니 주간 정산 Flow 실행해 줘", kind: "flow") == nil, "flow correction unchanged")
        check(doubt([], "식비 금액 5만 원 제출해 줘", kind: "submit") == nil, "submit unchanged")
        // Heard amounts veto every kind when the final lost them.
        check(doubt(["두 번째 줄 금액 5만 원"], "두 번째 줄 제출해 줘", kind: "submit") == .amountChanged, "submit lost amount holds")
        check(doubt(["두 번째 줄 금액 5만 원"], "두 번째 줄 금액 5만 원 제출해 줘", kind: "submit") == nil, "submit kept amount passes")
        check(doubt(["월말 정산 3만 원"], "월말 정산 아니 주간 정산 Flow 실행해 줘", kind: "flow") == .amountChanged,
              "corrected flow lost amount holds")
        check(doubt(["정산 3만 원"], "정산 3만 원 아니 5만 원 Flow 실행해 줘", kind: "flow") == nil, "flow explicit A to B passes")
        check(doubt(["두 번째 줄 1,000원"], "두 번째 줄 2,000원 제출해 줘", kind: "submit") == .amountChanged, "submit changed amount holds")
        // Every supported stop or negation heard must survive into the final.
        for (heard, kind) in [("두 번째 줄 금액 중지해 줘", "set_amount"), ("금액 5만 원 중단", "set_amount"), ("정지", "set_amount"),
                              ("스톱", "flow"), ("STOP", "set_amount"), ("Stop", "submit"), ("입력하지 않아", "set_amount"),
                              ("넣지 않게", "set_amount"), ("입력 안 해", "set_amount"), ("안 되는데", "flow"),
                              ("안 바꿔", "set_amount"), ("제출 못 해", "submit"), ("하지 말아", "set_amount"), ("입력 금지", "set_amount")] {
            let final = kind == "submit" ? "식비 금액 5만 원 제출해 줘" : kind == "flow" ? "월말 정산 Flow 실행해 줘"
                : "두 번째 줄 금액을 5만 원으로 바꿔 줘"
            check(doubt([heard], final, kind: kind) == .lostWords, "lost \(heard) holds for \(kind)")
        }
        check(doubt(["두 번째 줄 금액을 stop"], "두 번째 줄 금액을 5만 원으로 바꿔 줘 STOP") == .unfinished, "kept English stop is no request")
        check(doubt(["Stop"], "식비 금액 5만 원 stop 제출해 줘", kind: "submit") == .submitUnclear, "submit with stop holds")
        check(doubt([], "식비 금액 5만 원 중단하고 제출해 줘", kind: "submit") == .submitUnclear, "submit with 중단 holds")
        // Ordinary words are not stop or negation markers.
        check(doubt(["두 번째 줄 금액을 5만 원"], "두 번째 줄 금액을 5만 원으로 바꿔 줘") == nil, "plain press passes")
        check(doubt(["두 번째 줄 오만 원 입력해"], "두 번째 줄 오만 원 입력해 주세요", amount: 50_000) == nil, "Hangul press passes")
        // Bounded evidence fails closed.
        var many = LiveVoiceEvidence()
        (1...LiveVoiceEvidence.amountLimit).forEach { many.notePartial("\($0)원") }
        check(!many.overflowed && many.partialAmounts.count == LiveVoiceEvidence.amountLimit, "limit holds all")
        many.notePartial("1원 2원")
        check(!many.overflowed, "repeats are not new evidence")
        many.notePartial("999원")
        many.noteFinal("금액 999원으로 바꿔 줘")
        check(many.overflowed && LiveVoiceCheck.doubt(many, kind: "set_amount", amount: 999) == .amountChanged, "overflow fails closed")
        // Numeric bounds: never trap, never read a tail, fail closed.
        check(LiveVoiceCheck.amounts(in: "999,999,999,999원") == [LiveCard.maximumAmount], "12-digit maximum")
        check(LiveVoiceCheck.scan("999,999,999,999원").oversized == false, "maximum is not oversized")
        check(LiveVoiceCheck.amounts(in: "9999억 9999만 9999원") == [999_999_999_999], "scaled maximum")
        check(LiveVoiceCheck.amounts(in: "1억 2만 원") == [100_020_000], "scaled amount")
        for huge in ["999999999999억 원", "999999999999억", "1,000,000,000,000원", "10000억 원", "9999억 9999만 10000원",
                     "9999억 99999만 원", "99999억 1만 원", "9223372036854775807원"] {
            let s = LiveVoiceCheck.scan(huge)
            check(s.oversized && s.amounts.isEmpty, "oversized \(huge)")
        }
        check(LiveVoiceCheck.amounts(in: "99999억 1만 원 그리고 5000원") == [5000], "broken run tail not read; later amount kept")
        var huge = LiveVoiceEvidence()
        huge.notePartial("두 번째 줄 999999999999억 원")
        huge.notePartial("두 번째 줄 5000원")
        huge.noteFinal("두 번째 줄 5000원을 입력해 주세요")
        check(huge.overflowed && LiveVoiceCheck.doubt(huge, kind: "set_amount", amount: 5000) == .amountChanged,
              "oversized partial withholds the card")
        check(doubt([], "두 번째 줄 99999억 1만 원을 입력해 주세요", amount: 10_000) == .amountChanged, "oversized final holds")
        check(doubt([], "두 번째 줄 1억 2만 원을 입력해 주세요", amount: 100_020_000) == nil, "scaled final passes")
        check(doubt([], "두 번째 줄 1억 2만 원을 입력해 주세요", amount: 20_000) == .amountChanged, "scaled wrong card holds")
        // Spelled-out won amounts (deny only).
        check(LiveVoiceCheck.amounts(in: "금액을 오만 원으로") == [50_000], "오만 원")
        check(LiveVoiceCheck.amounts(in: "금액을 오 만원으로") == [50_000], "spaced 오 만원")
        check(LiveVoiceCheck.amounts(in: "금액 삼 천 원") == [3_000] && LiveVoiceCheck.amounts(in: "삼천원") == [3_000], "삼 천 원")
        check(LiveVoiceCheck.amounts(in: "금액 삼만 오천 원") == [35_000], "삼만 오천 원")
        check(LiveVoiceCheck.amounts(in: "구천구백구십구억 구천구백구십구만 구천구백구십구 원") == [LiveCard.maximumAmount],
              "spelled-out maximum")
        check(LiveVoiceCheck.amounts(in: "금액이 오만 원") == [50_000], "subject particle is not a digit")
        let mixedOrder = LiveVoiceCheck.scan("3000원 아니 오천 원")
        check(mixedOrder.amounts == [3_000, 5_000] && mixedOrder.digitAmounts == [3_000], "text order, digit forms apart")
        check(LiveVoiceCheck.amounts(in: "15만 3천 원") == [153_000] && !LiveVoiceCheck.scan("15만 3천 원").unclear, "15만 3천 원 kept")
        for bare in ["만원", "금액을 만원으로", "천원", "억 원", "금액 백만 원", "금액 십만 원", "금액 만 오천 원"] {
            let s = LiveVoiceCheck.scan(bare)
            check(s.bare && s.amounts.isEmpty, "bare \(bare)")
        }
        for word in ["회사원 식비", "회원 명단", "원래 금액", "병원비"] {
            let s = LiveVoiceCheck.scan(word)
            check(s.amounts.isEmpty && !s.unclear && !s.bare && !s.oversized, "word \(word)")
        }
        for unclear in ["두 번째 줄만 만원을", "두 번째 줄이 만원", "오만 3천 원", "5만 오천 원", "3천 오백 원", "오오만 원", "만만 원",
                        "천천 원", "금액을오만원"] {
            let s = LiveVoiceCheck.scan(unclear)
            check(s.unclear && s.amounts.isEmpty, "unclear \(unclear)")
        }
        check(LiveVoiceCheck.scan(String(repeating: "구", count: 40) + "만 원").unclear, "long run unclear")
        check(LiveVoiceCheck.hangulValue(Array("오만삼천")) == 53_000 && LiveVoiceCheck.hangulValue(Array("만")) == 10_000
              && LiveVoiceCheck.hangulValue(Array("억만")) == nil && LiveVoiceCheck.hangulValue(Array("천만")) == 10_000_000,
              "hangul value")

        // The 48k/2048 failure: 오 만원 heard, 만원 final, card 10,000.
        let failed = ["두 번째 줄 금액을 오 만원으로", "두 번째 줄 금액을 오 만원으로 변", "두 번째 줄 금액을 만원으로 만원으로 변",
                      "두 번째 줄 금액을 만원으로 변경해"]
        let failedFinal = "두 번째 줄 금액을 만원으로 변경해 주세요"
        check(doubt(failed, failedFinal, amount: 10_000) == .amountUnclear, "failed run holds")
        check(doubt([], failedFinal, amount: 10_000) == .amountUnclear, "bare final holds without partials")
        check(doubt(failed, "두 번째 줄 금액을 1만 원으로 변경해 주세요", amount: 10_000) == .amountUnclear, "bare 만원 partial vetoes")
        check(doubt(["두 번째 줄 금액을 오 만원으로"], "두 번째 줄 금액을 1만 원으로 변경해 주세요", amount: 10_000) == .amountChanged,
              "earlier 50k vs 10k holds")
        check(doubt(failed, "두 번째 줄 금액을 오만 원으로 변경해 주세요", amount: 10_000) == .amountChanged, "spelled final vs 10k card holds")
        // Same value said differently passes.
        check(doubt(["두 번째 줄 금액을 오 만원으로"], "두 번째 줄 금액을 오만 원으로 변경해 주세요", amount: 50_000) == nil, "오 만원 to 오만 원")
        check(doubt(["두 번째 줄 금액을 오 만원으로"], "두 번째 줄 금액을 5만 원으로 변경해 주세요", amount: 50_000) == nil, "오 만원 to 5만 원")
        check(doubt(["두 번째 줄 삼 천원"], "두 번째 줄 3000원으로 바꿔 줘", amount: 3_000) == nil, "삼 천원 to 3000원")
        check(doubt(["두 번째 줄 삼 천원"], "두 번째 줄 3,000원으로 바꿔 줘", amount: 3_000) == nil, "삼 천원 to 3,000원")
        check(doubt(["두 번째 줄 삼 천원"], "두 번째 줄 4000원으로 바꿔 줘", amount: 4_000) == .amountChanged, "삼 천원 to 4000원 holds")
        check(doubt(["두 번째 줄 삼천 원"], "두 번째 줄 삼만 원으로 바꿔 줘", amount: 30_000) == .amountChanged, "삼천 to 삼만 holds")
        check(doubt([], "두 번째 줄 오만 원으로 바꿔 줘", amount: 10_000) == .amountChanged, "spelled mismatch holds")
        check(doubt(["두 번째 줄 오만 원 입력하지 마"], "두 번째 줄 오만 원 입력해 줘", amount: 50_000) == .lostWords, "negation kept")
        check(doubt(["두 번째 줄만 만원을"], "두 번째 줄 금액을 5만 원으로 바꿔 줘", amount: 50_000) == .amountUnclear, "줄만 만원 holds")
        check(doubt([], "두 번째 줄 오만 3천 원으로 바꿔 줘", amount: 3_000) == .amountUnclear, "mixed final holds, no suffix")
        // A lone digit before 원 may be a noun ("사원"); it is read for denial only.
        check(doubt(["사원 식비"], "사원 식비 5만 원으로 바꿔 줘", amount: 50_000) == .amountChanged, "사원 never authorizes")
        check(doubt(["회사원 식비"], "회사원 식비 5만 원으로 바꿔 줘", amount: 50_000) == nil, "glued 회사원 is a word")

        // Probe gaps: unit-initial partials veto even after a clear final.
        check(doubt(["두 번째 줄 십오만 삼천 원"], "두 번째 줄 15만 원을 입력해 주세요", amount: 150_000) == .amountUnclear, "십오만 삼천 holds")
        check(doubt(["두 번째 줄 천 원"], "두 번째 줄 5000원을 입력해 주세요", amount: 5_000) == .amountUnclear, "천 원 to 5000 holds")
        check(doubt(["두 번째 줄 백오십만 원"], "두 번째 줄 50만 원을 입력해 주세요", amount: 500_000) == .amountUnclear, "백오십만 holds")
        check(doubt(["두 번째 줄 십오만"], "두 번째 줄 15만 원을 입력해 주세요", amount: 150_000) == nil, "no-원 growth still passes")
        // Single Hangul digits.
        check(LiveVoiceCheck.amounts(in: "금액 삼원") == [3] && LiveVoiceCheck.amounts(in: "금액 삼 원으로") == [3], "lone digit read")
        check(LiveVoiceCheck.scan("금액 이사원").unclear, "two lone digits unclear")
        check(doubt(["두 번째 줄 삼원"], "두 번째 줄 오 원을 입력해 주세요", amount: 5) == .amountChanged, "삼원 to 오 원 holds")
        check(doubt(["두 번째 줄 삼 원"], "두 번째 줄 5원을 입력해 주세요", amount: 5) == .amountChanged, "삼 원 to 5원 holds")
        check(doubt([], "두 번째 줄 오 원을 입력해 주세요", amount: 3) == .amountChanged, "오 원 vs 3 holds")
        check(doubt(["두 번째 줄 오 원"], "두 번째 줄 5원을 입력해 주세요", amount: 5) == nil, "오 원 to 5원 passes")
        // Compatibility forms are read as the classifier reads them.
        check(LiveVoiceCheck.amounts(in: "５０，０００원") == [50_000] && LiveVoiceCheck.amounts(in: "５０,０００원") == [50_000]
              && LiveVoiceCheck.amounts(in: "5\u{3000}만\u{00A0}원") == [50_000], "fullwidth and spaces")
        check(doubt(["두 번째 줄 ５０，０００원"], "두 번째 줄 5000원을 입력해 주세요", amount: 5_000) == .amountChanged, "fullwidth 50,000 to 5000 holds")
        check(doubt(["두 번째 줄 ５０,０００원"], "두 번째 줄 50,000원을 입력해 주세요", amount: 50_000) == nil, "fullwidth equal passes")
        check(doubt([], "두 번째 줄 ５,０００원을 입력해 주세요", amount: 50_000) == .amountChanged, "fullwidth final mismatch holds")
        check(LiveVoiceCheck.scan("금액 ٥٠٠٠원").unclear, "other numerals unclear")
        // Spoken set_amount needs exactly one readable amount, the card's.
        check(doubt([], "두 번째 줄 금액을 바꿔 줘", amount: 50_000) == .amountUnclear, "missing amount holds")
        check(doubt([], "두 번째 줄 금액을 오십 마넌으로 바꿔 줘", amount: 50_000) == .amountUnclear, "unread amount holds")
        check(doubt([], "두 번째 줄 5만 원 5만 원으로 바꿔 줘", amount: 50_000) == .amountChanged, "two amounts hold")
        check(doubt([], "두 번째 줄 금액을 5만 원으로 바꿔 줘", amount: 50_000) == nil, "one equal amount passes")
        check(doubt([], "두 번째 줄 금액을 오만 원으로 바꿔 줘", amount: 50_000) == nil, "one equal spelled amount passes")
        check(doubt(["두 번째 줄 삼 천원"], "두 번째 줄 3000원으로 바꿔 줘", amount: 3_000) == nil, "삼 천원 to 3000원 passes")

        // Digit groups with 백/십, and runs the reader cannot take apart.
        check(LiveVoiceCheck.amounts(in: "금액을 1백 원") == [100] && LiveVoiceCheck.amounts(in: "2십 원") == [20], "1백, 2십")
        check(LiveVoiceCheck.amounts(in: "2천 5백 원") == [2_500] && LiveVoiceCheck.amounts(in: "15만 3천 원") == [153_000], "descending groups")
        for compound in ["2백만 원", "2천 5백만 원", "1억 2천만 원", "5천만 원", "3천만원", "5백 2천 원", "2십 3백 원"] {
            let s = LiveVoiceCheck.scan("금액 " + compound)
            check(s.unclear && s.amounts.isEmpty, "unread run \(compound)")
        }
        check(doubt(["두 번째 줄 금액을 1백 원"], "두 번째 줄 금액을 이백원으로 바꿔 주세요", amount: 200) == .amountChanged, "1백 to 이백 holds")
        check(doubt(["두 번째 줄 금액을 2백만 원"], "두 번째 줄 금액을 200만 원으로 바꿔 주세요", amount: 2_000_000) == .amountUnclear,
              "unread partial run holds")
        check(doubt([], "두 번째 줄 금액을 1억 2천만 원으로 바꿔 주세요", amount: 120_000_000) == .amountUnclear, "unread final run holds")
        check(doubt(["두 번째 줄 금액을 2천 5백 원"], "두 번째 줄 금액을 2,500원으로 바꿔 주세요", amount: 2_500) == nil, "2천 5백 to 2,500 passes")
        // Submit and Flow: a stated amount must be the card's, even with no partials.
        check(doubt([], "식비 금액 5만 원 제출해 줘", kind: "submit", amount: 30_000) == .amountChanged, "submit X != Y holds")
        check(doubt([], "식비 금액 오만 원 제출해 줘", kind: "submit", amount: 30_000) == .amountChanged, "submit spelled X != Y holds")
        check(doubt([], "식비 금액 5만 원 제출해 줘", kind: "submit", amount: 50_000) == nil, "submit equal amount passes")
        check(doubt([], "식비 금액 3만 원 5만 원 제출해 줘", kind: "submit", amount: 50_000) == .amountChanged, "submit two amounts hold")
        check(doubt([], "식비 제출해 줘", kind: "submit", amount: 30_000) == nil, "plain submit passes")
        check(doubt([], "월말 정산 5만 원 Flow 실행해 줘", kind: "flow", amount: 30_000) == .amountChanged, "flow X != Y holds")
        check(doubt([], "월말 정산 5만 원 Flow 실행해 줘", kind: "flow", amount: 50_000) == nil, "flow equal amount passes")
        check(doubt([], "정산 3만 원 아니 5만 원 Flow 실행해 줘", kind: "flow", amount: 30_000) == .amountChanged, "flow correction to other card holds")
        check(doubt([], "정산 3만 원 아니 오만 원 Flow 실행해 줘", kind: "flow", amount: 50_000) == .amountChanged, "flow spelled correction holds")
        check(doubt([], "월말 정산 Flow 실행해 줘", kind: "flow", amount: 30_000) == nil, "plain flow passes")
        check(doubt([], "두 번째 줄 금액을 5만 원으로 바꿔 줘", amount: 30_000) == .amountChanged, "set_amount X != Y holds")

        // Rows: one explicit row across partials, final and card, or no card.
        check(LiveVoiceCheck.rows(in: "두 번째 줄 금액") == [2] && LiveVoiceCheck.rows(in: "2번 줄") == [2]
              && LiveVoiceCheck.rows(in: "셋째 행") == [3] && LiveVoiceCheck.rows(in: "12행") == [12]
              && LiveVoiceCheck.rows(in: "열번째 항목") == [10] && LiveVoiceCheck.rows(in: "２번째\u{3000}줄") == [2]
              && LiveVoiceCheck.rows(in: "두 번 째 줄") == [2], "row forms")
        for none in ["두", "두 번째", "2번째", "금액 15만 원", "123번째 줄", "열두 번째 줄", "5만 원 2번", "두 번째 금액"] {
            check(LiveVoiceCheck.rows(in: none).isEmpty, "no row in \(none)")
        }
        check(LiveVoiceCheck.rows(in: "첫 번째 줄 아니 두 번째 줄") == [1, 2], "two rows")
        func rowDoubt(_ partials: [String], _ final: String, row: Int?) -> LiveVoiceDoubt? {
            var e = LiveVoiceEvidence()
            partials.forEach { e.notePartial($0) }
            e.noteFinal(final)
            return LiveVoiceCheck.rowDoubt(e, row: row)
        }
        let rowFinal = "두 번째 줄 금액을 5만 원으로 바꿔 주세요"
        check(rowDoubt(["첫 번째 줄 금액을", "두 번째 줄"], rowFinal, row: 2) == .rowChanged, "QA row drift holds")
        check(rowDoubt(["첫 번째 줄 금액을"], rowFinal, row: 2) == .rowChanged, "earlier row missing from final holds")
        check(rowDoubt(["첫 번째 줄", "두", "두 번째 줄"], rowFinal, row: 2) == .rowChanged, "earliest row still counts")
        check(rowDoubt([], rowFinal, row: 3) == .rowChanged, "card row mismatch holds")
        check(rowDoubt([], rowFinal, row: nil) == .rowChanged, "card without row holds")
        check(rowDoubt([], "첫 번째 줄 아니 두 번째 줄 금액을 5만 원으로 바꿔 주세요", row: 2) == .rowChanged, "row correction holds")
        check(rowDoubt(["두 번째 줄"], "금액을 5만 원으로 바꿔 주세요", row: 2) == .rowChanged, "row dropped from final holds")
        check(rowDoubt(["두", "두 번째", "두 번째 줄", "두 번째 줄 금액을 5만"], rowFinal, row: 2) == nil, "growth passes")
        check(rowDoubt(["2번째 줄 금액을"], rowFinal, row: 2) == nil, "same row reformatted passes")
        check(rowDoubt(["두 번째 줄"], "2행 금액을 5만 원으로 바꿔 주세요", row: 2) == nil, "2행 equals 두 번째 줄")
        check(rowDoubt(["금액을"], "식비 금액을 5만 원으로 바꿔 주세요", row: nil) == nil, "no row evidence: unchanged")
        check(rowDoubt(["금액을 15만"], "금액을 15만 원으로 바꿔 주세요", row: 7) == nil, "amount digits are no row")
        check(rowDoubt(["첫 번째 줄"], "두 번째 줄 제출해 줘", row: 2) == .rowChanged, "row submit drift holds")
        check(rowDoubt(["두 번째 줄"], "두 번째 줄 제출해 줘", row: 2) == nil, "row submit passes")
        var cleared = LiveVoiceEvidence(); cleared.notePartial("첫 번째 줄")
        check(cleared.row == 1 && !cleared.rowConflict, "single row kept")
        cleared.notePartial("두 번째 줄")
        check(cleared.rowConflict, "conflict kept after later partials")
        // Existing vetoes keep their priority.
        var both = LiveVoiceEvidence(); both.notePartial("첫 번째 줄 금액을 3만 원"); both.noteFinal(rowFinal)
        check(LiveVoiceCheck.doubt(both, kind: "set_amount", amount: 50_000) == .amountChanged
              && LiveVoiceCheck.rowDoubt(both, row: 2) == .rowChanged, "amount reason first, row second")
        check(LiveNotice.voiceDoubt(.rowChanged).text.contains("줄 번호"), "row notice")

        // Unsupported row-shaped words veto; no tail of them is read as a row.
        let unsupportedRows = ["열두 번째 줄", "스물두 번째 줄", "열두째 줄", "열둘째 줄", "스물둘째 항목", "십이 번째 행", "한두 번째 줄",
                               "백이 번째 줄", "102번째 줄", "０２번째 항목", "102행", "스물 두 번 째 줄", "열두 번 줄", "십이행",
                               "스무 번째 줄", "스무째 줄", "스무 두 번째 줄", "열, 두 번째 줄", "열,두 번째 줄", "1, 2번째 줄", "1,2번째 줄",
                               "십이,두 번째 줄", "열. 두 번째 줄", "１，２번째 줄"]
        for row in unsupportedRows {
            let s = LiveVoiceCheck.rowScan(row + " 금액 5만 원")
            check(s.unclear && s.rows.isEmpty, "unsupported row \(row)")
            check(rowDoubt([row + " 금액 5만 원", "두 번째 줄"], "두 번째 줄 금액 5만 원으로 바꿔 줘", row: 2) == .rowUnclear,
                  "unsupported row \(row) vetoes the press")
            check(rowDoubt([], row + " 금액 5만 원으로 바꿔 줘", row: 2) == .rowUnclear, "unsupported row \(row) in final")
        }
        for growth in ["두", "두 번째", "2번", "열", "열 번째", "실행해 줘", "여행 경비", "줄 금액"] {
            check(!LiveVoiceCheck.rowScan(growth).unclear && LiveVoiceCheck.rows(in: growth).isEmpty, "no row yet in \(growth)")
        }
        check(LiveVoiceCheck.rows(in: "열 번째 줄") == [10] && LiveVoiceCheck.rows(in: "다섯째 항목") == [5]
              && LiveVoiceCheck.rows(in: "금액을 두 번째 줄") == [2] && LiveVoiceCheck.rows(in: "99번째 줄") == [99]
              && LiveVoiceCheck.rows(in: "2 행") == [2], "supported rows")
        check(rowDoubt(["두"], "두 번째 줄 금액 5만 원으로 바꿔 줘", row: 2) == nil, "growth from 두 passes")
        check(LiveVoiceCheck.rows(in: "첫 번째 줄, 아니 두 번째 줄") == [1, 2] && !LiveVoiceCheck.rowScan("첫 번째 줄, 아니 두 번째 줄").unclear,
              "punctuated row correction still two rows")
        check(LiveVoiceCheck.rows(in: "네, 두 번째 줄.") == [2] && LiveVoiceCheck.rows(in: "금액은, 두 번째 줄") == [2], "punctuation before a row")
        check(rowDoubt(["두 번째"], "두 번째 줄, 금액을 5만 원으로 바꿔 줘.", row: 2) == nil, "punctuated row 2 passes")
        check(rowDoubt(["두 번째 줄"], "두 번째 줄 제출해 줘.", row: 2) == nil && rowDoubt([], "월말 정산, Flow 실행해 줘.", row: nil) == nil,
              "punctuated submit and Flow pass")
        check(rowDoubt([], "월말 정산 Flow 실행해 줘", row: nil) == nil, "실행 is no row")
        check(LiveNotice.voiceDoubt(.rowUnclear).text.contains("줄 번호"), "row unclear notice")

        // Broken won spans veto the press even after clear captions.
        let brokenWon = ["1 5,000원", "1 50,000원", "1 2 5,000원", "１　５，０００원", "15, 000원", "0원", "0 원", "영 원", "공 원",
                         "1.5만 원", "1,5만 원", "1~5만 원", "-5만 원", "1 / 5만 원", "1만~5만 원", "0.5만 원", "1.5천 원", "오 5천 원", "5 0원",
                         "1만 2 5,000원", "5,00,0원"]
        for broken in brokenWon {
            let s = LiveVoiceCheck.scan("두 번째 줄 " + broken)
            check(s.unclear, "broken \(broken) unclear")
            check(!s.amounts.contains(5_000) && !s.amounts.contains(50_000), "broken \(broken) yields no tail")
            for (clear, amount) in [("두 번째 줄 5,000원으로 바꿔 주세요", 5_000), ("두 번째 줄 50,000원으로 바꿔 주세요", 50_000)] {
                check(doubt(["두 번째 줄 " + broken, "두 번째 줄 5,000원", "두 번째 줄 50,000원"], clear, amount: amount) == .amountUnclear,
                      "broken \(broken) vetoes \(amount)")
            }
            check(doubt([], "두 번째 줄 " + broken + "으로 바꿔 주세요", amount: 5_000) == .amountUnclear, "broken \(broken) final holds")
        }
        for word in ["공원 입장료", "직원 식비", "영원히", "구성원"] {
            let s = LiveVoiceCheck.scan(word)
            check(!s.unclear && s.amounts.isEmpty, "word \(word)")
        }
        // Valid forms stay readable.
        check(LiveVoiceCheck.amounts(in: "3만 5천 원") == [35_000] && LiveVoiceCheck.amounts(in: "1,000,000원") == [1_000_000]
              && LiveVoiceCheck.amounts(in: "30000원, 아니 50000원") == [30_000, 50_000], "valid spans")
        check(doubt(["두 번째 줄 5", "두 번째 줄 5천"], "두 번째 줄 5,000원으로 바꿔 주세요", amount: 5_000) == nil, "no-원 growth passes")
        check(doubt([], "두 번째 줄 30000원, 아니 50000원으로 바꿔 주세요", amount: 50_000) == nil, "comma correction passes")
        // Corrections still need both amounts in digits.
        check(doubt([], "두 번째 줄 3만 원 아니 오만 원으로 바꿔 줘", amount: 50_000) == .correctionUnclear, "spelled second side holds")
        check(doubt([], "두 번째 줄 삼만 원 아니 5만 원으로 바꿔 줘", amount: 50_000) == .correctionUnclear, "spelled first side holds")
        check(doubt(["두 번째 줄 3만 원"], "두 번째 줄 3만 원 아니 5만 원으로 바꿔 줘", amount: 50_000) == nil, "digit correction passes")
        // Other spoken kinds.
        check(doubt(["식비 오만 원"], "식비 제출해 줘", kind: "submit") == .amountChanged, "submit lost spelled amount holds")
        check(doubt([], "식비 만원 제출해 줘", kind: "submit") == .amountUnclear, "submit bare amount holds")
        check(doubt(["정산 오만 원"], "정산 Flow 실행해 줘", kind: "flow") == .amountChanged, "flow lost spelled amount holds")
        check(doubt([], "월말 정산 Flow 실행해 줘", kind: "flow") == nil, "flow without amounts passes")
        check(LiveNotice.voiceDoubt(.amountUnclear).text.contains("입력창"), "amount unclear notice")
        check(LiveVoiceCheck.correctedAmount("3000원 아니 5000원") == 5000 && LiveVoiceCheck.correctedAmount("천원 아니 천원") == nil,
              "corrected amount")

        func spokenCard(_ partials: [String], _ final: String, kind: String = "set_amount",
                        reason: String = "awaiting_confirmation", bundle: String? = nil, amount: Int = 30_000) -> Harness {
            let h = Harness()
            if let bundle { h.use(bundle: bundle) }
            h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
            partials.forEach { h.speech.receive?(.partial($0)) }
            h.session.pressEnded()
            h.speech.receive?(.final(final))
            h.channel.reply(reply("confirm", reason: reason, kind: kind, token: token, label: "금액", amount: amount,
                                  previous: kind == "submit" ? nil : 1, row: 2, frames: true, number: 2))
            return h
        }
        let held = spokenCard(["두 번째 줄 금액을 삼만 원으로 바꾸"], "두 번째 줄 금액을 30,000원")
        check(held.session.card == nil && held.session.notice == .voiceDoubt(.unfinished), "truncated voice card withheld")
        check(held.channel.log.last == "cancel" && held.overlay.shown.isEmpty && !held.session.isBusy, "channel cancelled, no ring")
        check(held.session.caption == "두 번째 줄 금액을 30,000원", "caption kept for review")
        check(held.session.notice.text.contains("입력창"), "says how to retry")
        held.advance(40)
        check(held.session.notice == .voiceDoubt(.unfinished) && !held.channel.log.contains { $0.hasPrefix("confirm") }, "no timers left")

        let ok = spokenCard(["두 번째 줄 금액을 3만 원"], "두 번째 줄 금액을 3만 원으로 바꿔 줘")
        check(ok.session.card?.amount == 30_000, "valid voice shows the card")
        let typed = Harness(); typed.session.pin(); typed.session.submit("2번째 줄 금액 30000원")
        typed.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 30_000))
        check(typed.session.card != nil, "typed shorthand unchanged")
        typed.advance(1); typed.session.confirm(byPointer: true)
        check(typed.channel.log.last == "confirm \(token)", "typed approval unchanged")
        // Typed requests never carry voice evidence, whatever they contain.
        let typedSubmit = Harness(); typedSubmit.use(bundle: "com.apple.Safari"); typedSubmit.session.pin()
        typedSubmit.session.submit("식비 금액 제출")
        typedSubmit.channel.reply(reply("confirm", reason: "awaiting_demo_submit", kind: "submit", token: token, label: "식비",
                                        amount: 50_000))
        check(typedSubmit.session.card?.kind == "submit", "typed submit shorthand unchanged")

        // Real session with the offered card: the QA replay never reaches the button.
        let qa = spokenCard(qaPartials, qaFinal, amount: 1000)
        check(qa.session.card == nil && qa.channel.log.last == "cancel" && qa.overlay.shown.isEmpty, "QA replay card withheld")
        check(!qa.session.isBusy && qa.session.caption == qaFinal, "QA replay idle with caption kept")
        qa.advance(40)
        check(!qa.channel.log.contains { $0.hasPrefix("confirm") }, "QA replay never confirms")
        let fixed = spokenCard(["두 번째 줄 3000원", "두 번째 줄 3000원을 입력해 주세요. 아니, 5000원"],
                               "두 번째 줄 3000원을 입력해 주세요. 아니, 5000원을 입력해 주세요.", amount: 5000)
        check(fixed.session.card?.amount == 5000, "written correction offers its card")
        let swapped = spokenCard([], "두 번째 줄 3000원을 입력해 주세요. 아니, 5000원을 입력해 주세요.", amount: 3000)
        check(swapped.session.card == nil && swapped.session.notice == .voiceDoubt(.correctionUnclear), "card amount must be the correction")
        let hangul = spokenCard(["두 번째 줄 오만 원"], "두 번째 줄 오만 원을 입력해 주세요", amount: 50_000)
        check(hangul.session.card?.amount == 50_000, "Hangul request offers its card")
        let mismatch = spokenCard([], "두 번째 줄 5000원을 입력해 주세요", amount: 1000)
        check(mismatch.session.card == nil && mismatch.session.notice == .voiceDoubt(.amountChanged), "written mismatch withheld")
        check(LiveNotice.voiceDoubt(.correctionUnclear).text.contains("고친 요청 전체"), "correction notice")
        // Real session: the drifted row never arms a card or confirms.
        let drift = spokenCard(["첫 번째 줄 금액을", "두 번째 줄"], "두 번째 줄 금액을 3만 원으로 바꿔 주세요")
        check(drift.session.card == nil && drift.session.notice == .voiceDoubt(.rowChanged)
              && drift.channel.log.last == "cancel" && drift.overlay.shown.isEmpty, "row drift offers no card")
        drift.advance(40); drift.session.confirm(byPointer: true)
        check(!drift.channel.log.contains { $0.hasPrefix("confirm") }, "row drift never confirms")
        let submitDrift = spokenCard(["세 번째 줄"], "두 번째 줄 제출해 줘", kind: "submit", reason: "awaiting_demo_submit",
                                     bundle: "com.apple.Safari")
        check(submitDrift.session.card == nil && submitDrift.session.notice == .voiceDoubt(.rowChanged), "row submit drift withheld")
        let steady = spokenCard(["두", "두 번째 줄 금액을"], "두 번째 줄 금액을 3만 원으로 바꿔 주세요")
        check(steady.session.card?.row == 2 && steady.session.card?.amount == 30_000, "steady row offers its card")
        steady.advance(1); steady.session.confirm(byPointer: true)
        check(steady.channel.log.last == "confirm \(token)", "steady row confirms")
        // Submit: the lost 5만 원 is the earlier (amount) veto for the row case.
        for (partial, doubt, submitDoubt) in [("열두 번째 줄 금액 5만 원", LiveVoiceDoubt.rowUnclear, LiveVoiceDoubt.amountChanged),
                                              ("두 번째 줄 1 5,000원", .amountUnclear, .amountUnclear)] {
            let set = spokenCard([partial, "두 번째 줄"], "두 번째 줄 금액 5만 원으로 바꿔 줘", amount: 50_000)
            check(set.session.card == nil && set.session.notice == .voiceDoubt(doubt) && set.channel.log.last == "cancel",
                  "session \(partial) withheld")
            set.advance(40); set.session.confirm(byPointer: true)
            check(!set.channel.log.contains { $0.hasPrefix("confirm") }, "session \(partial) never confirms")
            let submit = spokenCard([partial, "두 번째 줄"], "두 번째 줄 제출해 줘", kind: "submit", reason: "awaiting_demo_submit",
                                    bundle: "com.apple.Safari", amount: 50_000)
            check(submit.session.card == nil && submit.session.notice == .voiceDoubt(submitDoubt), "session submit \(partial) withheld")
            let rowSubmit = spokenCard(["열두 번째 줄", "두 번째 줄"], "두 번째 줄 제출해 줘", kind: "submit", reason: "awaiting_demo_submit",
                                       bundle: "com.apple.Safari", amount: 50_000)
            check(rowSubmit.session.card == nil && rowSubmit.session.notice == .voiceDoubt(.rowUnclear), "session row submit withheld")
        }
        let giant = spokenCard(["두 번째 줄 999999999999억 원"], "두 번째 줄 오천 원을 입력해 주세요", amount: 5000)
        check(giant.session.card == nil && giant.session.notice == .voiceDoubt(.amountChanged), "oversized press offers no card")
        let failedCard = spokenCard(["두 번째 줄 금액을 오 만원으로", "두 번째 줄 금액을 만원으로 변경해"],
                                    "두 번째 줄 금액을 만원으로 변경해 주세요", amount: 10_000)
        check(failedCard.session.card == nil && failedCard.session.notice == .voiceDoubt(.amountUnclear)
              && failedCard.channel.log.last == "cancel" && failedCard.overlay.shown.isEmpty, "failed run offers no card")
        let spelled = spokenCard(["두 번째 줄 금액을 오 만원으로"], "두 번째 줄 금액을 오만 원으로 변경해 주세요", amount: 50_000)
        check(spelled.session.card?.amount == 50_000, "spelled request offers its card")
        let typedBare = Harness(); typedBare.session.pin(); typedBare.session.submit("2번째 줄 금액 만원")
        typedBare.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                                      amount: 10_000))
        check(typedBare.session.card?.amount == 10_000, "typed bare unit unchanged")

        let refuse = spokenCard([], "제출하지 마", kind: "submit", reason: "awaiting_demo_submit", bundle: "com.apple.Safari")
        check(refuse.session.card == nil && refuse.session.notice == .voiceDoubt(.submitUnclear), "standalone 제출하지 마 never offers")

        // Evidence belongs to one press: stop, a new press or typing clears it.
        let s = Harness(); s.session.pin(); s.session.pressBegan(); s.speech.receive?(.listening)
        s.speech.receive?(.partial("금액 바꾸지 마"))
        s.session.stop()
        s.session.submit("2번째 줄 금액 30000원")
        s.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 30_000))
        check(s.session.card != nil, "stop and typing clear voice evidence")
        let n = Harness(); n.session.pin(); n.session.pressBegan(); n.speech.receive?(.listening)
        n.speech.receive?(.partial("금액 153,000원 바꾸지 마"))
        n.session.pressBegan(); n.speech.receive?(.listening)
        n.speech.receive?(.partial("두 번째 줄 금액을 3만 원"))
        n.speech.receive?(.final("두 번째 줄 금액을 3만 원으로 바꿔 줘"))
        n.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액", amount: 30_000,
                              row: 2))
        check(n.session.card != nil, "new press starts fresh evidence")

        // Locate and stop are untouched by the check.
        let l = Harness(); l.session.pin(); l.session.pressBegan(); l.speech.receive?(.listening)
        l.speech.receive?(.final("식비 금액"))
        l.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true))
        check(l.session.notice == .located(followUp: false) && l.overlay.shown.count == 1 && l.overlay.isShowing,
              "voice locate unaffected")
        // A spoken final that is only a stop word ends here: nothing of it is
        // forwarded, the open directive is cancelled, and its late callback is void.
        let st = Harness(); st.session.pin(); st.session.pressBegan(); st.speech.receive?(.listening)
        let opened = st.channel.log
        st.speech.receive?(.final("그만"))
        check(st.channel.log == opened + ["cancel"], "voice stop forwards nothing: \(st.channel.log)")
        check(!st.channel.log.contains { $0.hasPrefix("final") || $0.hasPrefix("partial") || $0.hasPrefix("confirm") },
              "voice stop sends no final, partial or confirm")
        check(st.channel.log.filter { $0.hasPrefix("begin") }.count == 1, "voice stop starts no new process")
        check(st.session.notice == .stopped && st.session.phase == .idle && !st.session.isBusy
              && st.speech.log.last == "cancel", "voice stop handled locally")
        st.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                               amount: 15000, previous: 12000, row: 3, frames: true), from: 0)
        st.channel.reply(reply("stopped", reason: "stop_heard"), from: 0)
        st.advance(40); st.session.confirm(byPointer: true)
        check(st.session.notice == .stopped && st.session.card == nil && st.session.approvalID == nil
              && st.overlay.shown.isEmpty && !st.channel.log.contains { $0.hasPrefix("confirm") },
              "late callbacks after a voice stop change nothing")
        // The runtime's own stop of a forwarded request still reads as the runtime's.
        let rt = Harness(); rt.session.pin(); rt.session.pressBegan(); rt.speech.receive?(.listening)
        rt.speech.receive?(.final(Harness.spoken))
        check(rt.channel.log.contains("final \(Harness.spoken)") && rt.session.phase == .thinking, "request forwarded")
        rt.channel.reply(reply("stopped", reason: "deadline"))
        check(rt.session.notice == .stoppedByRuntime && !rt.session.isBusy && rt.session.card == nil
              && !rt.channel.log.contains { $0.hasPrefix("confirm") }, "runtime stop reads as the runtime's")
        check(LiveNotice.held("negated").text.contains("아무것도") && !LiveNotice.held("negated").text.contains("다시"),
              "negated is a no-action notice")
        check(LiveNotice.held("incomplete_correction").text.contains("고친 요청 전체"), "incomplete correction asks for all")
        check(LiveNotice.held("malformed_amount").text.contains("숫자로 적"), "malformed amount suggests digits")
        check(!LiveNotice.held("row_required").text.contains("“3번째 줄 금액 15,000원”")
              && LiveNotice.held("row_required").text.contains("바꿔 줘”"), "row example is complete")
        // Every complete example the panel offers passes the voice check as spoken.
        for example in ["3번째 줄 금액을 15,000원으로 바꿔 줘"] {
            check(doubt([], example, amount: 15_000) == nil, "example passes voice check")
        }
        check(LiveNotice.error("reference_stale").text.contains("옆 항목") && LiveNotice.error("flow_unavailable").text.contains("Flow"),
              "new reason texts")
    }

    // MARK: Ring badge from the row
    do {
        check(LiveSession.badge(number: nil, row: 3) == 3, "row 3 badges 3")
        check(LiveSession.badge(number: 7, row: 3) == 7, "explicit number wins")
        check(LiveSession.badge(number: nil, row: 1) == 1 && LiveSession.badge(number: nil, row: 99) == 99, "row bounds")
        check(LiveSession.badge(number: nil, row: 0) == nil && LiveSession.badge(number: nil, row: 100) == nil
              && LiveSession.badge(number: nil, row: -2) == nil && LiveSession.badge(number: nil, row: nil) == nil, "no badge outside 1...99")

        // Real session: rows without numbers, as the Python runtime sends them.
        let c = Harness()
        c.session.pin(); c.session.pressBegan(); c.speech.receive?(.listening)
        c.speech.receive?(.partial("3번째 줄"))
        c.channel.reply(reply("preview", kind: "set_amount", label: "금액", row: 3, frames: true))
        check(c.overlay.shown.last?.2 == 3, "preview ring badged from row")
        c.speech.receive?(.partial("3번째 줄 금액"))
        c.session.pressEnded()
        c.speech.receive?(.final(Harness.spoken))
        c.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                              amount: 15000, previous: 12000, row: 3, frames: true))
        check(c.overlay.shown.last?.2 == 3, "confirm ring badged from row")
        check(c.session.card?.label == "금액" && c.session.card?.amount == 15000, "card unchanged by row")
        c.advance(1); c.session.confirm(byPointer: true)
        check(c.channel.log.last == "confirm \(token)", "approval sends only the token")

        let l = Harness(); l.session.pin(); l.session.submit("식비 금액 어디야?")
        l.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", row: 120, frames: true))
        check(l.overlay.shown.count == 1 && l.overlay.shown.last?.2 == nil, "row 120 shows ring without badge")
        let e = Harness(); e.session.pin(); e.session.submit("식비 금액 어디야?")
        e.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", row: 4, frames: true, number: 9))
        check(e.overlay.shown.last?.2 == 9, "located keeps explicit number")
    }

    // MARK: Keeping the panel off the ringed place
    do {
        // Focus is published before the ring is drawn, so the panel moves first.
        let h = Harness()
        var ringsAtFocus: [Int] = []
        h.session.onFocus = { [unowned h] in ringsAtFocus.append(h.overlay.shown.count) }
        h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
        h.speech.receive?(.partial("3번째 줄"))
        h.channel.reply(reply("preview", kind: "set_amount", label: "금액", row: 3, frames: true))
        check(ringsAtFocus.isEmpty && h.session.focus == nil, "preview does not move the panel")
        h.speech.receive?(.partial("3번째 줄 금액"))
        h.session.pressEnded()
        h.speech.receive?(.final(Harness.spoken))
        h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                              amount: 15000, previous: 12000, row: 3, frames: true))
        check(ringsAtFocus == [1], "confirm focus precedes its ring")
        check(h.session.focus == CGRect(x: 10, y: 10, width: 100, height: 20), "focus is the target rect")
        check(h.session.card != nil && !h.session.cardArmed, "card not armed while the panel moves")
        h.session.stop()
        check(h.session.focus == nil, "stop clears focus")

        let l = Harness()
        var located: [Int] = []
        l.session.onFocus = { [unowned l] in located.append(l.overlay.shown.count) }
        l.session.pin(); l.session.submit("식비 금액 어디야?")
        l.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", row: 2, frames: true))
        check(located == [0] && l.overlay.shown.count == 1 && l.session.focus != nil, "located focus precedes its ring")
        l.session.pin()
        check(l.session.focus == nil, "repin clears focus")
        let f = Harness(); f.session.pin(); f.session.submit("식비 금액 어디야?")
        f.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비"))
        check(f.session.focus == nil && f.session.notice == .locateHidden, "frameless located sets no focus")
        let c = Harness(); c.session.pin(); c.session.submit("식비 금액 어디야?")
        c.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true))
        c.session.close()
        check(c.session.focus == nil, "close clears focus")
        let d = Harness(); d.session.pin(); d.session.submit("식비 금액 어디야?")
        d.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true))
        d.target = .failure(.gone)
        d.session.pressBegan()
        check(d.session.focus == nil, "lost target clears focus")

        // Geometry (Cocoa, y up). Panel 520x180 on a 1440x875 visible frame.
        let size = CGSize(width: 520, height: 180)
        let visible = CGRect(x: 0, y: 25, width: 1440, height: 875)
        let bottom = LivePanelPlacement.origin(size: size, visible: visible)
        func panel(_ point: CGPoint) -> CGRect { CGRect(origin: point, size: size) }
        func keepOut(_ r: CGRect) -> CGRect { r.insetBy(dx: -LivePanelPlacement.ringMargin, dy: -LivePanelPlacement.ringMargin) }
        check(LivePanelPlacement.origin(size: size, visible: visible, avoid: nil) == bottom, "no focus: bottom")
        let far = CGRect(x: 600, y: 700, width: 120, height: 22)
        check(LivePanelPlacement.origin(size: size, visible: visible, avoid: far) == bottom, "clear focus: bottom")
        // Just outside the ring margin above the panel stays; inside it moves.
        let edge = CGRect(x: 700, y: panel(bottom).maxY + LivePanelPlacement.ringMargin + 1, width: 100, height: 20)
        check(LivePanelPlacement.origin(size: size, visible: visible, avoid: edge) == bottom, "beyond margin: bottom")
        let near = CGRect(x: 700, y: panel(bottom).maxY + LivePanelPlacement.ringMargin - 4, width: 100, height: 20)
        let moved = LivePanelPlacement.origin(size: size, visible: visible, avoid: near)
        check(moved != bottom && moved.x == bottom.x && visible.contains(panel(moved))
              && !panel(moved).intersects(keepOut(near)), "inside margin: top-centred")
        let under = CGRect(x: 700, y: 100, width: 100, height: 20)
        let top = LivePanelPlacement.origin(size: size, visible: visible, avoid: under)
        check(top.x == bottom.x && panel(top).maxY == visible.maxY - LivePanelPlacement.sideMargin, "covered: top-centred")
        // A tall column covering both centres: side by side.
        let column = CGRect(x: 650, y: 40, width: 140, height: 840)
        let side = LivePanelPlacement.origin(size: size, visible: visible, avoid: column)
        check(side.y == bottom.y && visible.contains(panel(side)) && !panel(side).intersects(keepOut(column)), "column: side")
        check(panel(side).maxX <= keepOut(column).minX, "left side preferred")
        let leftColumn = CGRect(x: 300, y: 40, width: 140, height: 840)
        let right = LivePanelPlacement.origin(size: size, visible: visible, avoid: leftColumn)
        check(right.x >= keepOut(leftColumn).maxX && visible.contains(panel(right)), "no room left: right")
        // Nothing fits: unchanged bottom.
        let wide = CGRect(x: 20, y: 40, width: 1400, height: 840)
        check(LivePanelPlacement.origin(size: size, visible: visible, avoid: wide) == bottom, "nothing fits: bottom")
        // Second display: alternatives stay on it.
        let second = CGRect(x: 1440, y: -200, width: 1920, height: 1055)
        let b2 = LivePanelPlacement.origin(size: size, visible: second)
        let on2 = CGRect(x: b2.x + 100, y: b2.y + 20, width: 80, height: 20)
        let alt2 = LivePanelPlacement.origin(size: size, visible: second, avoid: on2)
        check(alt2 != b2 && second.contains(panel(alt2)) && !panel(alt2).intersects(keepOut(on2)), "same display")
        check(LivePanelPlacement.origin(size: size, visible: visible, avoid: .null) == bottom
              && LivePanelPlacement.origin(size: size, visible: visible, avoid: .zero) == bottom, "empty focus ignored")
        // Quartz target rect as sent, converted like the controller does.
        let quartz = CGRect(x: 700, y: 760, width: 100, height: 20)
        let cocoa = LivePanelPlacement.cocoa(quartz, primaryHeight: 900)
        check(cocoa == CGRect(x: 700, y: 120, width: 100, height: 20), "quartz to cocoa")
        check(LivePanelPlacement.origin(size: size, visible: visible, avoid: cocoa) != bottom, "converted focus avoided")
    }

    // MARK: Approval refuses Haejo-sourced pointer events
    do {
        let own: pid_t = 500
        let bundles: [pid_t: String] = [600: "open330.haejo.app", 601: "open330.haejo.app.dev", 602: "open330.haejo.helper",
                                        603: "open330.haejo", 700: "com.example.Sheet", 701: "open330.haejo.app.evil",
                                        702: "OPEN330.HAEJO.APP"]
        func haejo(_ pid: Int64) -> Bool { LiveEventSource.isHaejo(sourcePID: pid, ownPID: own, bundle: { bundles[$0] }) }
        check(!haejo(0), "system/hardware source passes")
        check(haejo(500), "own process refused")
        check(haejo(600) && haejo(601) && haejo(602) && haejo(603), "Haejo bundles refused")
        check(!haejo(700) && !haejo(701) && !haejo(702) && !haejo(999), "other or unknown sources pass")
        check(!haejo(-1) && !haejo(Int64(Int32.max) + 1), "out-of-range pid is no positive match")
        var looked: [pid_t] = []
        _ = LiveEventSource.isHaejo(sourcePID: 0, ownPID: own, bundle: { looked.append($0); return nil })
        _ = LiveEventSource.isHaejo(sourcePID: 500, ownPID: own, bundle: { looked.append($0); return nil })
        _ = LiveEventSource.isHaejo(sourcePID: 700, ownPID: own, bundle: { looked.append($0); return nil })
        check(looked == [700], "looks up only the one posting pid")

        // The control itself, with synthetic events that are never posted.
        func mouse(_ type: NSEvent.EventType, x: CGFloat = 20, clicks: Int = 1) -> NSEvent {
            NSEvent.mouseEvent(with: type, location: NSPoint(x: x, y: 10), modifierFlags: [], timestamp: 0, windowNumber: 0,
                               context: nil, eventNumber: 0, clickCount: clicks, pressure: 1)!
        }
        let control = LiveConfirmControl(title: "이 금액 입력", symbol: nil)
        control.frame = NSRect(x: 0, y: 0, width: 120, height: 30)
        var clicks = 0
        var sourced: [Bool] = []
        control.onClick = { clicks += 1 }
        control.isHaejoSourced = { _ in sourced.isEmpty ? false : sourced.removeFirst() }
        sourced = [false, false]
        control.mouseDown(with: mouse(.leftMouseDown)); control.mouseUp(with: mouse(.leftMouseUp))
        check(clicks == 1 && !control.isPressed, "system click approves")
        sourced = [true, false]
        control.mouseDown(with: mouse(.leftMouseDown))
        check(!control.isPressed, "Haejo down not pressed")
        control.mouseUp(with: mouse(.leftMouseUp))
        check(clicks == 1, "up after a refused down is stale")
        sourced = [false, true]
        control.mouseDown(with: mouse(.leftMouseDown))
        check(control.isPressed, "system down pressed")
        control.mouseUp(with: mouse(.leftMouseUp))
        check(clicks == 1 && !control.isPressed, "Haejo up refused and pressed state cleared")
        sourced = [false]
        control.mouseUp(with: mouse(.leftMouseUp))
        check(clicks == 1, "no gesture left after refused up")
        sourced = [false, false]
        control.mouseDown(with: mouse(.leftMouseDown)); control.mouseUp(with: mouse(.leftMouseUp))
        check(clicks == 2, "next system click works")
        // Hold control is untouched by the source check.
        let hold = LiveHoldControl(title: "누르고 말하기", symbol: nil)
        var held = 0
        hold.onPress = { held += 1 }; hold.onRelease = { held += 10 }
        hold.mouseDown(with: mouse(.leftMouseDown)); hold.mouseUp(with: mouse(.leftMouseUp))
        check(held == 11, "hold control unchanged")
    }

    // MARK: Only a ring the overlay actually shows counts
    do {
        func references(_ h: Harness) -> [String] { h.channel.log.filter { $0.hasPrefix("reference") } }
        func locate(_ h: Harness, frames: Bool = true, reference: String? = digest) {
            h.session.pin(); h.session.submit("식비 금액 어디야?")
            h.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", row: 2, frames: frames,
                                  reference: reference))
        }
        // Refused (covered, moved, off screen): no success, no text, no focus, no digest.
        let r = Harness(); r.overlay.refuses = true
        var focused = 0
        r.session.onFocus = { focused += 1 }
        locate(r)
        check(r.overlay.shown.count == 1 && !r.overlay.isShowing, "show was asked and refused")
        check(r.session.notice == .locateHidden && r.session.notice.tone == .warning, "refused ring is no success")
        check(r.session.notice.text.contains("표시하지 못했어요") && r.session.notice.text.contains("가려져")
              && !r.session.notice.text.contains("표시했어요") && !r.session.notice.text.contains("금액"),
              "says it could not highlight, with no write example")
        check(r.session.preview == nil && r.session.focus == nil && focused == 1, "no preview text, focus withdrawn")
        check(!r.session.holdsLocateReference && r.session.phase == .finished && !r.session.isBusy, "no digest from a hidden locate")
        r.session.submit("오른쪽 거")
        check(references(r).isEmpty, "hidden locate offers no follow-up")
        // A ring shown earlier, then a refused one: the old focus does not linger.
        let o = Harness(); locate(o)
        check(o.session.focus != nil && o.session.notice == .located(followUp: true), "visible locate with digest")
        o.overlay.refuses = true
        o.session.submit("교통비 금액 어디야?")
        o.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "교통비", frames: true, reference: digest))
        check(o.session.focus == nil && o.session.notice == .locateHidden && !o.session.holdsLocateReference, "stale focus cleared")
        // Frameless located with a digest: still nothing claimed.
        let f = Harness(); locate(f, frames: false)
        check(f.session.notice == .locateHidden && !f.session.holdsLocateReference && f.overlay.shown.isEmpty, "frameless: no digest")
        // Visible but no digest: success without the follow-up promise.
        let v = Harness(); locate(v, reference: nil)
        check(v.session.notice == .located(followUp: false) && v.session.notice.tone == .success
              && !v.session.notice.text.contains("15초") && v.session.preview?.summary == "식비 · 2번째 줄", "visible, no digest")
        // Voice locate while listening, refused: the microphone closes, nothing claimed.
        let s = Harness(); s.overlay.refuses = true
        s.session.pin(); s.session.pressBegan(); s.speech.receive?(.listening); s.speech.receive?(.partial("식비"))
        s.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true, reference: digest))
        check(s.session.notice == .locateHidden && s.speech.log.last == "cancel" && !s.session.holdsLocateReference, "voice hidden locate")
        // Partial previews: text only beside a shown ring.
        let p = Harness(); p.overlay.refuses = true
        p.session.pin(); p.session.pressBegan(); p.speech.receive?(.listening)
        p.channel.reply(reply("preview", reason: "target_preview", label: "식비", row: 2, frames: true))
        check(p.session.preview == nil && p.session.focus == nil, "refused preview shows no text")
        p.overlay.refuses = false
        p.channel.reply(reply("preview", reason: "target_preview", label: "식비", row: 2, frames: true))
        check(p.session.preview?.label == "식비", "shown preview keeps its text")
        p.overlay.refuses = true
        p.channel.reply(reply("preview", reason: "target_preview", label: "교통비", frames: true))
        check(p.session.preview == nil, "a later refused preview drops the old text")
        // A card stays exactly as before; a refused ring only leaves no focus.
        let c = Harness(); c.overlay.refuses = true
        c.card()
        check(c.session.card?.amount == 15000 && c.session.notice == .confirm("set_amount") && c.session.focus == nil,
              "card independent of the ring")
        c.advance(1); c.session.confirm(byPointer: true)
        check(c.channel.log.last == "confirm \(token)", "approval unchanged without a ring")
        c.channel.reply(reply("verified"))
        check(c.session.notice == .verified, "readback decides, not the ring")
    }

    // MARK: Follow-up expiry is said once and never extends anything
    do {
        func locate(_ h: Harness) {
            h.session.pin(); h.session.submit("식비 금액 어디야?")
            h.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true, reference: digest))
        }
        let h = Harness(); locate(h)
        let changes = h.changes, clears = h.overlay.clears
        h.advance(14.9)
        check(h.session.notice == .located(followUp: true) && h.changes == changes, "still offered before 15s")
        h.advance(0.2)
        check(h.session.notice == .referenceExpired && h.changes == changes + 1 && !h.session.holdsLocateReference,
              "expiry said once")
        check(h.session.notice.tone == .neutral && h.overlay.clears == clears && h.channel.log.last == "cancel", "expiry touches nothing else")
        h.advance(164.8)
        check(h.session.target != nil, "idle limit still counts from the last request")
        h.advance(0.2)
        check(h.session.notice == .target(.expired), "expiry did not extend the pinned target")
        // Retracted earlier (passive click elsewhere): the notice stops offering at once, no later refresh.
        let t = Harness(); locate(t)
        let before = t.changes
        t.session.externalTakeover()
        check(t.session.notice == .located(followUp: false) && t.changes == before + 1, "takeover retracts the offer")
        t.advance(16)
        check(t.session.notice == .located(followUp: false) && t.changes == before + 1, "no stale expiry refresh")
        let g = Harness(); locate(g)
        g.session.runtimeStopAll()
        check(g.session.notice == .located(followUp: false), "stop-all retracts the offer")
        // Replaced by newer state: the old timer leaves it alone.
        let n = Harness(); locate(n)
        n.session.textEdited()
        n.session.submit("3번째 줄 금액 15000원")
        n.advance(16)
        check(n.session.notice == .timeout || n.session.notice == .thinking, "no expiry notice over a newer request")
        check(n.session.notice != .referenceExpired, "expired notice never overwrites")
        let st = Harness(); locate(st); st.session.stop(); st.advance(16)
        check(st.session.notice == .stopped, "stop wins over expiry")
    }

    // MARK: Synchronous and late callbacks
    do {
        func live(_ h: Harness) -> [(at: TimeInterval, id: Int, action: @MainActor () -> Void)] {
            h.pending.filter { !h.cancelled.contains($0.id) }
        }
        // begin fails at once: no final, no digest, no deadline.
        let b = Harness(); b.session.pin()
        b.session.submit("식비 금액 어디야?")
        b.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true, reference: digest))
        b.channel.replyInBegin = reply("error", reason: "launch_failed")
        b.session.submit("오른쪽 거")
        check(!b.channel.log.contains("final 오른쪽 거") && b.channel.log.filter { $0.hasPrefix("reference") }.isEmpty,
              "nothing sent after a synchronous begin failure")
        check(b.session.notice == .error("launch_failed") && !b.session.isBusy && !b.session.holdsLocateReference, "begin failure shown")
        b.advance(31)
        check(b.session.notice == .error("launch_failed"), "no reply deadline after it")
        // Voice: begin fails at listening; later partials and the final go nowhere.
        let vb = Harness(); vb.session.pin(); vb.channel.replyInBegin = reply("error", reason: "launch_failed")
        vb.session.pressBegan(); vb.speech.receive?(.listening)
        vb.speech.receive?(.partial("3번째 줄")); vb.speech.receive?(.final(Harness.spoken))
        check(!vb.channel.log.contains { $0.hasPrefix("partial") || $0.hasPrefix("final") }, "no frames after voice begin failure")
        check(vb.session.notice == .error("launch_failed") && vb.speech.log.last == "cancel", "microphone closed")
        // final answered at once with an error: no timeout later.
        let fe = Harness(); fe.session.pin(); fe.channel.replyInFinal = reply("error", reason: "observe_failed")
        fe.session.submit("금액 1000")
        check(fe.session.notice == .error("observe_failed") && live(fe).allSatisfy { $0.at != fe.now + LiveSession.replyDeadline },
              "no deadline after a synchronous error")
        fe.advance(31)
        check(fe.session.notice == .error("observe_failed"), "error stands")
        check(LiveNotice.surveyHeldText("app_control_not_allowed").contains("허용하지 않았어요"), "refused app is named")
        // final answered at once with a card: only the card's own timers.
        let fc = Harness(); fc.session.pin()
        fc.channel.replyInFinal = reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                                        amount: 15000, previous: 1, row: 3, frames: true)
        fc.session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        check(fc.session.card != nil && fc.session.phase == .confirming, "synchronous card shown")
        check(live(fc).filter { $0.at == fc.now + 30 }.count == 1, "no reply deadline behind the card")
        fc.advance(30.5)
        check(fc.session.notice == .expired, "card expiry, not a timeout")
        // confirm answered at once: the outcome stands, no result deadline after it.
        let cv = Harness(); cv.card(); cv.advance(1)
        cv.channel.replyInConfirm = reply("verified", reason: "value_matched")
        cv.session.confirm(byPointer: true)
        check(cv.session.notice == .verified && !cv.session.isBusy, "synchronous readback")
        cv.advance(31)
        check(cv.session.notice == .verified, "no timeout over a verified result")
        let ce = Harness(); ce.card(); ce.advance(1)
        ce.channel.replyInConfirm = reply("error", reason: "dispatch_refused")
        ce.session.confirm(byPointer: true)
        check(ce.session.notice == .uncertain, "synchronous error after the click stays uncertain")
        ce.advance(31)
        check(ce.session.notice == .uncertain && ce.channel.log.filter { $0.hasPrefix("confirm") }.count == 1, "never resent")
        // Speech failing inside start: nothing launched.
        let ss = Harness(); ss.session.pin(); ss.speech.eventsInStart = [.unavailable("microphone_denied")]
        ss.session.pressBegan()
        check(ss.session.phase == .idle && ss.session.notice == .speech("microphone_denied")
              && !ss.channel.log.contains { $0.hasPrefix("begin") }, "synchronous mic failure")
        // A final inside finish is handled like a later one.
        let sf = Harness(); sf.session.pin(); sf.session.pressBegan(); sf.speech.receive?(.listening)
        sf.speech.receive?(.partial("3번째 줄 금액"))
        sf.speech.eventsInFinish = [.final(Harness.spoken)]
        sf.session.pressEnded()
        check(sf.session.phase == .thinking && sf.channel.log.last == "final \(Harness.spoken)", "synchronous final")
        // A late .preparing never rewinds.
        let lp = Harness(); lp.session.pin(); lp.session.pressBegan(); lp.speech.receive?(.listening)
        lp.session.pressEnded()
        lp.speech.receive?(.preparing)
        check(lp.session.phase == .finalizing && lp.session.notice == .finalizing, "late preparing while finalizing")
        lp.speech.receive?(.final(Harness.spoken))
        lp.speech.receive?(.preparing)
        check(lp.session.phase == .thinking && lp.session.notice == .thinking, "late preparing after final")
        lp.speech.receive?(.unavailable("audio_interrupted"))
        check(lp.session.phase == .thinking && lp.channel.log.last == "final \(Harness.spoken)", "late mic end after final ignored")
        // After the click: late speech events keep the outcome open and uncertain.
        let w = Harness(); w.sent()
        w.speech.receive?(.preparing); w.speech.receive?(.unavailable("audio_interrupted"))
        check(w.session.phase == .working && w.session.notice == .working, "late speech never ends a sent confirm")
        w.session.stop()
        check(w.session.notice == .uncertain, "uncertain after the click")
        // The panel moving re-enters and ends the directive: no ring, no digest, no timers.
        let rl = Harness(); rl.session.pin(); rl.session.submit("식비 금액 어디야?")
        rl.session.onFocus = { [unowned rl] in rl.session.textEdited() }
        rl.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true, reference: digest))
        check(rl.session.notice == .editing && rl.overlay.shown.isEmpty && !rl.session.holdsLocateReference
              && rl.session.focus == nil, "re-entered locate claims nothing")
        let rc = Harness(); rc.session.pin(); rc.session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        rc.session.onFocus = { [unowned rc] in rc.session.textEdited() }
        rc.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                               amount: 15000, previous: 1, row: 3, frames: true))
        check(rc.session.card == nil && rc.overlay.shown.isEmpty && live(rc).count == 1, "re-entered card arms nothing (idle only)")
        rc.advance(1); rc.session.confirm(byPointer: true)
        check(!rc.channel.log.contains { $0.hasPrefix("confirm") }, "nothing to confirm")
    }

    // MARK: Responsiveness timings
    do {
        // press → listening, release → first shown ring.
        let h = Harness(); h.session.pin()
        h.session.pressBegan()
        h.advance(0.3); h.speech.receive?(.listening)
        h.advance(0.2); h.speech.receive?(.partial("식비"))
        h.advance(1); h.session.pressEnded()
        h.advance(0.4); h.channel.reply(reply("preview", label: "식비", frames: true))
        h.advance(0.6); h.speech.receive?(.final("식비 금액 어디야?"))
        h.advance(0.5); h.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true))
        let t = h.session.timings
        check(LiveTimings.seconds(t.listenDelay ?? -1) == "0.30초", "press to listening")
        check(LiveTimings.seconds(t.responseDelay ?? -1) == "0.40초", "release to first shown ring")
        check(LiveTimings.seconds(t.answerDelay ?? -1) == "0.50초", "final to answer unchanged")
        let summary = t.summary ?? ""
        check(summary.contains("누른 뒤 듣기 시작 0.30초") && summary.contains("손 뗀 뒤 첫 반응 0.40초") && !summary.contains("없음"),
              "summary \(summary)")
        // A refused ring is no response; the decisive reply is.
        let r = Harness(); r.session.pin(); r.overlay.refuses = true
        r.session.pressBegan(); r.speech.receive?(.listening); r.speech.receive?(.partial("식비"))
        r.session.pressEnded()
        r.advance(0.4); r.channel.reply(reply("preview", label: "식비", frames: true))
        r.advance(0.6); r.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true))
        check(LiveTimings.seconds(r.session.timings.responseDelay ?? -1) == "1.00초", "refused preview not counted")
        // No caption at all vs no final answer.
        let q = Harness(); q.session.pin(); q.session.pressBegan(); q.speech.receive?(.listening)
        check(q.session.timings.summary?.contains("없음") != true, "nothing missing while still listening")
        q.session.pressEnded(); q.speech.receive?(.unavailable("no_speech"))
        let qs = q.session.timings.summary ?? ""
        check(q.session.timings.captionMissing && qs.contains("첫 자막 없음") && !qs.contains("응답 없음"), "no caption: \(qs)")
        let a = Harness(); a.session.pin(); a.session.submit("금액 1000")
        check(a.session.timings.summary?.contains("없음") != true, "nothing missing while waiting")
        a.advance(31)
        let asum = a.session.timings.summary ?? ""
        check(a.session.timings.answerMissing && asum.contains("전달 후 응답 없음") && !asum.contains("자막"), "no answer: \(asum)")
        // Fresh per request; an old directive's reply writes nothing into the new one.
        let s = Harness(); s.session.pin(); s.session.submit("금액 1000")
        s.session.pressBegan()
        let fresh = s.session.timings
        s.advance(1); s.channel.reply(reply("error", reason: "late"), from: 0)
        check(s.session.timings == fresh && fresh == LiveTimings(pressed: s.now - 1), "stale reply not measured")
        // After the click nothing counts as the release response.
        let k = Harness(); k.sent()
        let before = k.session.timings.response
        k.advance(2); k.channel.reply(reply("verified"))
        check(k.session.timings.response == before && k.session.timings.resultDelay == 2, "result is its own span")
    }

    // MARK: An unverified confirmation outlives close, re-pin and reopen
    do {
        func reopen(_ h: Harness) { h.session.close(); h.session.pin() }
        for (state, expected) in [("unknown", LiveNotice.unknown), ("dispatched", .dispatched), ("held", .uncertain),
                                  ("error", .uncertain), ("stopped", .uncertain)] {
            let h = Harness(); h.sent()
            h.channel.reply(reply(state, reason: "x"))
            check(h.session.notice == expected, "\(state) after the click")
            reopen(h)
            check(h.session.notice == expected && expected.text.contains(LiveNotice.noResend), "\(state) kept on reopen")
            h.advance(31)
            check(h.session.notice == expected, "\(state): no timer turns it into ready")
        }
        let s = Harness(); s.sent(kind: "submit"); s.channel.reply(reply("verified", reason: "value_matched"))
        reopen(s)
        check(s.session.notice == .unknown, "submit receipt stays unknown")
        // Matched readback: nothing to warn about.
        let v = Harness(); v.sent(); v.channel.reply(reply("verified")); reopen(v)
        check(v.session.notice == .ready, "verified reopens ready")
        // A card never pressed was never sent.
        let n = Harness(); n.card(); reopen(n)
        check(n.session.notice == .ready, "unpressed card reopens ready")
        // Target problems and passive endings keep it; the target issue is still recorded.
        let p = Harness(); p.sent(); p.channel.reply(reply("unknown"))
        p.target = .failure(.covered); p.session.pin()
        check(p.session.notice == .unknown && p.session.targetIssue == .covered, "failed re-pin keeps it")
        let a = Harness(); a.sent(); a.channel.reply(reply("unknown")); a.session.appActivated(pid: 1)
        check(a.session.notice == .unknown, "app switch keeps it")
        let i = Harness(); i.sent(); i.session.stop(); i.advance(181)
        check(i.session.notice == .uncertain && i.session.target == nil, "idle expiry keeps it")
        // A new press that never handed over a final has not moved on.
        let e = Harness(); e.sent(); e.session.stop()
        e.session.pressBegan(); e.speech.receive?(.listening); e.session.textEdited()
        check(e.session.notice == .editing, "editing shown while open")
        reopen(e)
        check(e.session.notice == .uncertain, "abandoned press keeps it")
        // Deliberate moves on: Stop with nothing in flight, or a new final handed over.
        let c = Harness(); c.sent(); c.session.stop()
        check(c.session.notice == .uncertain, "stop after the click is uncertain")
        c.session.stop()
        check(c.session.notice == .stopped, "second stop clears deliberately")
        reopen(c)
        check(c.session.notice == .ready, "cleared stays cleared")
        let f = Harness(); f.sent(); f.channel.reply(reply("unknown"))
        f.session.submit("식비 금액 어디야?")
        f.channel.reply(reply("held", reason: "target_not_found", kind: "locate"))
        reopen(f)
        check(f.session.notice == .ready, "a new final moved on")
        check(f.channel.log.filter { $0.hasPrefix("confirm") }.count == 1, "never resent")
        // Timings of the last request do not survive close or pin.
        let t = Harness(); t.session.pin(); t.session.submit("식비 금액 어디야?")
        t.advance(0.5); t.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true))
        check(t.session.timings.summary != nil, "measured")
        t.session.pin()
        check(t.session.timings == LiveTimings() && t.session.caption.isEmpty, "pin resets timings and caption")
        t.session.submit("식비 금액 어디야?"); t.advance(0.5); t.channel.reply(reply("held", reason: "not_visible", kind: "locate"))
        t.session.close()
        check(t.session.timings == LiveTimings() && t.session.notice == .ready, "close resets timings")
        // A press abandoned on its own (key loss, lost release) is not the person's Stop.
        for (state, expected) in [("unknown", LiveNotice.unknown), ("dispatched", .dispatched), ("stopped", .uncertain)] {
            let k = Harness(); k.sent(); k.channel.reply(reply(state, reason: "x"))
            let sentLog = k.channel.log.count
            k.session.pressBegan(); k.speech.receive?(.listening); k.speech.receive?(.partial("4번째 줄"))
            k.session.abandonPress()
            check(k.session.phase == .idle && k.speech.log.last == "cancel", "\(state): abandoned press ends the microphone")
            check(k.session.notice == expected, "\(state): abandoned press shows the earlier warning")
            k.speech.receive?(.final(Harness.spoken))
            check(k.channel.log.dropFirst(sentLog).allSatisfy { !$0.hasPrefix("final") && !$0.hasPrefix("confirm") },
                  "\(state): nothing sent by the abandoned press")
            reopen(k)
            check(k.session.notice == expected, "\(state): kept on reopen after an abandoned press")
            k.session.pin()
            check(k.session.notice == expected, "\(state): kept on retarget after an abandoned press")
            k.session.stop()
            check(k.session.notice == .stopped, "\(state): an explicit stop still clears")
            reopen(k)
            check(k.session.notice == .ready, "\(state): explicit clear stays cleared")
            check(k.channel.log.filter { $0.hasPrefix("confirm") }.count == 1, "\(state): never resent")
        }
        // Nothing unverified: an abandoned press reads as before.
        let q = Harness(); q.session.pin(); q.session.pressBegan(); q.speech.receive?(.listening)
        q.session.abandonPress()
        check(q.session.notice == .stopped && q.session.caption.isEmpty, "abandoned press without a warning")
        reopen(q)
        check(q.session.notice == .ready, "and reopens ready")
    }

    // MARK: A Stop that ends a newer press is not the deliberate clear
    do {
        func reopen(_ h: Harness) { h.session.close(); h.session.pin() }
        enum Stage: String, CaseIterable { case preparing, listening, finalizing }
        // How the earlier pressed confirmation ended, and the warning it leaves.
        let priors: [(String, LiveNotice)] = [("unknown", .unknown), ("dispatched", .dispatched),
                                              ("error", .uncertain), ("stop", .uncertain)]
        for (prior, expected) in priors {
            for stage in Stage.allCases {
                let name = "\(prior)/\(stage.rawValue)"
                let h = Harness(); h.sent()
                if prior == "stop" { h.session.stop() } else { h.channel.reply(reply(prior, reason: "x")) }
                check(h.session.notice == expected && h.session.unresolvedNotice == expected, "\(name): warning before the press")
                let confirms = h.channel.log.filter { $0.hasPrefix("confirm") }.count
                h.session.pressBegan()
                if stage != .preparing { h.speech.receive?(.listening); h.speech.receive?(.partial("4번째 줄")) }
                if stage == .finalizing { h.session.pressEnded() }
                let inPress: LiveSession.Phase = stage == .preparing ? .preparing
                    : stage == .listening ? .listening : .finalizing
                check(h.session.phase == inPress, "\(name): in the new press")
                h.session.stop()
                check(h.session.phase == .idle && !h.session.isBusy && h.speech.log.last == "cancel", "\(name): press ended")
                check(h.session.notice == expected && h.session.unresolvedNotice == expected,
                      "\(name): stop during a newer press keeps the earlier warning")
                // Firmware-like late replies of both the pressed directive and the
                // stopped press: every older generation is fenced.
                let lates = [reply("verified", reason: "value_matched", frames: true), reply("dispatched"),
                             reply("unknown", reason: "dispatch_unknown"), reply("stopped", reason: "user_stop"),
                             reply("error", reason: "x"), reply("held", reason: "x")]
                for index in h.channel.replies.indices { for late in lates { h.channel.reply(late, from: index) } }
                h.speech.receive?(.final(Harness.spoken))
                check(h.session.notice == expected && h.session.unresolvedNotice == expected && h.session.phase == .idle,
                      "\(name): late replies change nothing")
                check(h.channel.log.filter { $0.hasPrefix("final") }.count == 1, "\(name): nothing new handed over")
                reopen(h)
                check(h.session.notice == expected && h.session.unresolvedNotice == expected, "\(name): survives close/reopen")
                h.advance(181)
                check(h.session.notice == expected, "\(name): no timer clears it")
                // Only a quiet Stop is the deliberate clear.
                h.session.pin(); h.session.stop()
                check(h.session.notice == .stopped && h.session.unresolvedNotice == nil, "\(name): quiet stop clears")
                reopen(h)
                check(h.session.notice == .ready, "\(name): cleared stays cleared")
                check(h.channel.log.filter { $0.hasPrefix("confirm") }.count == confirms, "\(name): never resent")
            }
        }
        // Two Stops while pressing never add up to a clear; only the idle one does.
        let d = Harness(); d.sent(); d.channel.reply(reply("unknown"))
        d.session.pressBegan(); d.session.stop()
        d.session.pressBegan(); d.speech.receive?(.listening); d.session.stop()
        check(d.session.notice == .unknown && d.session.unresolvedNotice == .unknown, "repeated press stops keep it")
        d.session.stop()
        check(d.session.notice == .stopped && d.session.unresolvedNotice == nil, "then the idle stop clears")
        // A spoken stop word is not the deliberate clear either.
        let w = Harness(); w.sent(); w.channel.reply(reply("dispatched"))
        w.session.pressBegan(); w.speech.receive?(.listening); w.speech.receive?(.final("멈춰"))
        check(w.session.notice == .dispatched && w.session.unresolvedNotice == .dispatched, "stop word keeps it")
        // Without an earlier warning a Stop during a press still reads as stopped.
        let p = Harness(); p.session.pin(); p.session.pressBegan(); p.speech.receive?(.listening); p.session.stop()
        check(p.session.notice == .stopped && p.session.unresolvedNotice == nil, "plain press stop")
        // A later accepted distinct final supersedes normally.
        let f = Harness(); f.sent(); f.channel.reply(reply("unknown"))
        f.session.pressBegan(); f.session.stop()
        f.session.pressBegan(); f.speech.receive?(.listening); f.speech.receive?(.final("식비 금액 어디야?"))
        check(f.session.phase == .thinking && f.session.unresolvedNotice == nil, "accepted final moves on")
        f.channel.reply(reply("held", reason: "target_not_found", kind: "locate"))
        reopen(f)
        check(f.session.notice == .ready && f.session.unresolvedNotice == nil, "superseded stays superseded")
    }

    // MARK: The earlier warning stays readable under a newer notice
    do {
        func fresh(_ prior: String = "unknown") -> Harness {
            let h = Harness(); h.sent(); h.channel.reply(reply(prior, reason: "x")); return h
        }
        let empty = fresh(); empty.session.submit("   ")
        check(empty.session.notice == .needText && empty.session.unresolvedNotice == .unknown, "invalid typed directive")
        let long = fresh(); long.session.submit(String(repeating: "가", count: 5000))
        check(long.session.notice == .tooLong && long.session.unresolvedNotice == .unknown, "too long typed directive")
        let mic = fresh("dispatched"); mic.session.pressBegan(); mic.speech.receive?(.unavailable("mic_denied"))
        check(mic.session.notice == .speech("mic_denied") && mic.session.unresolvedNotice == .dispatched, "failed early mic")
        let none = fresh(); none.session.pressBegan(); none.speech.receive?(.listening); none.speech.receive?(.final(""))
        check(none.session.notice == .speech("no_speech") && none.session.unresolvedNotice == .unknown, "empty voice final")
        let take = fresh(); take.session.pressBegan(); take.speech.receive?(.listening); take.session.externalTakeover()
        check(take.session.notice == .takeover && take.session.unresolvedNotice == .unknown, "takeover")
        let edit = fresh(); edit.session.pressBegan(); edit.speech.receive?(.listening); edit.session.textEdited()
        check(edit.session.notice == .editing && edit.session.unresolvedNotice == .unknown, "editing")
        let rt = fresh(); rt.session.pressBegan(); rt.session.runtimeStopAll()
        check(rt.session.notice == .stoppedByRuntime && rt.session.unresolvedNotice == .unknown, "runtime stop-all")
        for h in [empty, long, mic, none, take, edit, rt] {
            h.session.close(); h.session.pin()
            check(h.session.unresolvedNotice != nil && h.session.notice == h.session.unresolvedNotice, "reopen shows it")
        }
        let v = Harness(); v.sent(); v.channel.reply(reply("verified"))
        check(v.session.unresolvedNotice == nil, "matched readback leaves nothing")
        let c = Harness(); c.card()
        check(c.session.unresolvedNotice == nil, "unpressed card leaves nothing")
    }

    // MARK: "unknown" is an outcome only after the press
    do {
        let t = Harness(); t.session.pin(); t.session.submit("식비 금액 어디야?")
        t.channel.reply(reply("unknown", reason: "dispatch_unknown"))
        check(t.session.notice == .protocolError && t.session.unresolvedNotice == nil && !t.session.isBusy,
              "unknown while thinking is a protocol error")
        t.session.close(); t.session.pin()
        check(t.session.notice == .ready, "and leaves no warning")
        let c = Harness(); c.card()
        c.channel.reply(reply("unknown", reason: "dispatch_unknown"))
        check(c.session.notice == .protocolError && c.session.card == nil && c.session.approvalID == nil
              && c.session.unresolvedNotice == nil, "unknown over an unpressed card is a protocol error")
        c.advance(1); c.session.confirm(byPointer: true)
        check(!c.channel.log.contains { $0.hasPrefix("confirm") }, "and the card cannot be pressed")
        let s = Harness(); s.session.pin(); s.channel.replyInFinal = reply("unknown", reason: "dispatch_unknown")
        s.session.submit("식비 금액 어디야?")
        check(s.session.notice == .protocolError && s.session.unresolvedNotice == nil, "synchronous unknown before press")
        s.advance(31); check(s.session.notice == .protocolError, "no deadline after it")
        // After the press it stays an outcome, synchronous or late, and a later
        // firmware-like reply never overwrites it.
        let a = Harness(); a.card(); a.advance(1)
        a.channel.replyInConfirm = reply("unknown", reason: "dispatch_unknown")
        a.session.confirm(byPointer: true)
        check(a.session.notice == .unknown && a.session.unresolvedNotice == .unknown, "synchronous unknown after press")
        let l = Harness(); l.sent(); l.advance(5)
        l.channel.reply(reply("unknown", reason: "dispatch_unknown"))
        check(l.session.notice == .unknown && l.session.unresolvedNotice == .unknown, "late unknown after press")
        l.channel.reply(reply("verified", reason: "value_matched", frames: true))
        l.channel.reply(reply("dispatched"))
        check(l.session.notice == .unknown && l.session.unresolvedNotice == .unknown, "nothing after it overwrites it")
        let x = Harness(); x.sent(); x.advance(31)
        check(x.session.notice == .uncertain, "deadline after the press stays uncertain")
        x.channel.reply(reply("unknown", reason: "dispatch_unknown"), from: 0)
        check(x.session.notice == .uncertain && x.session.unresolvedNotice == .uncertain, "reply after the deadline is fenced")
    }

    // MARK: Only the directive's own answer asks the overlay for a final ring
    do {
        let p = Harness(); p.session.pin(); p.session.pressBegan(); p.speech.receive?(.listening)
        p.speech.receive?(.partial("식비 금액 어디야"))
        p.channel.reply(reply("preview", reason: "target_preview", label: "식비", row: 2, frames: true))
        p.channel.reply(reply("preview", reason: "target_preview", label: "식비", row: 2, frames: true))
        p.speech.receive?(.final("식비 금액 어디야"))
        p.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", row: 2, frames: true))
        check(p.overlay.finals == [false, false, true] && p.session.notice == .located(followUp: false),
              "previews are not final, located is: \(p.overlay.finals)")
        let c = Harness(); c.card()
        check(c.overlay.finals.last == true && c.session.card != nil, "the card's ring is final")
    }

    // MARK: After release: captions and evidence only, no new preview
    do {
        func previewReply(_ label: String, row: Int = 2) -> LiveReply {
            reply("preview", reason: "target_preview", label: label, row: row, frames: true)
        }
        func partials(_ h: Harness) -> [String] { h.channel.log.filter { $0.hasPrefix("partial") } }
        // Same words after release: preview stays, nothing new dispatched.
        let h = Harness(); h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
        h.speech.receive?(.partial("식비 금액 어디야"))
        h.channel.reply(previewReply("식비"))
        h.session.pressEnded()
        h.speech.receive?(.partial("식비 금액 어디야"))
        check(partials(h).count == 1 && h.session.preview?.label == "식비" && h.overlay.isShowing, "same late caption keeps preview")
        h.speech.receive?(.final("식비 금액 어디야"))
        check(h.session.phase == .thinking && h.session.preview?.label == "식비" && h.overlay.isShowing,
              "identical final keeps the shown preview")
        let shown = h.overlay.shown.count
        h.channel.reply(previewReply("교통비", row: 5))
        check(h.overlay.shown.count == shown && h.session.preview?.label == "식비", "in-flight preview never repaints final work")
        h.speech.receive?(.final("다른 문장"))
        check(h.channel.log.filter { $0.hasPrefix("final") }.count == 1 && h.session.phase == .thinking, "one final only")
        h.channel.reply(reply("located", reason: "target_located", kind: "locate", label: "식비", frames: true))
        check(h.session.notice == .located(followUp: false), "final reply still decides")
        // Different late words: caption and evidence update, no dispatch, stale preview withdrawn.
        let d = Harness(); d.session.pin(); d.session.pressBegan(); d.speech.receive?(.listening)
        d.speech.receive?(.partial("3번째 줄"))
        d.channel.reply(previewReply("금액", row: 3))
        d.session.pressEnded()
        let clears = d.overlay.clears
        d.speech.receive?(.partial("3번째 줄 금액"))
        check(d.session.caption == "3번째 줄 금액" && partials(d) == ["partial 3번째 줄"], "late caption shown, not dispatched")
        check(d.session.preview == nil && !d.overlay.isShowing && d.overlay.clears == clears + 1, "stale preview withdrawn")
        d.channel.reply(previewReply("금액"))
        check(d.session.preview == nil && !d.overlay.isShowing, "late preview for old words cannot repaint")
        d.speech.receive?(.final("3번째 줄 금액 15000원으로 바꿔 줘"))
        check(d.channel.log.last == "final 3번째 줄 금액 15000원으로 바꿔 줘", "final still handed over")
        d.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                              amount: 15000, previous: 1, row: 3, frames: true))
        check(d.session.card != nil, "matching card still offered")
        // Changed final without a late caption: the preview of other words goes.
        let c = Harness(); c.session.pin(); c.session.pressBegan(); c.speech.receive?(.listening)
        c.speech.receive?(.partial("식비 금액"))
        c.channel.reply(previewReply("식비"))
        c.session.pressEnded()
        c.speech.receive?(.final("교통비 금액 어디야?"))
        check(c.session.preview == nil && !c.overlay.isShowing, "changed final clears the old preview")
        c.channel.reply(previewReply("식비"))
        check(c.session.preview == nil && !c.overlay.isShowing, "old preview stays gone")
        // Safety vetoes still see every late caption.
        let w = Harness(); w.session.pin(); w.session.pressBegan(); w.speech.receive?(.listening)
        w.speech.receive?(.partial("3번째 줄 금액"))
        w.session.pressEnded()
        w.speech.receive?(.partial("3번째 줄 금액 바꾸지 마"))
        w.speech.receive?(.final(Harness.spoken))
        w.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                              amount: 15000, previous: 1, row: 3))
        check(w.session.card == nil && w.session.notice == .voiceDoubt(.lostWords), "late negation still vetoes")
        let m = Harness(); m.session.pin(); m.session.pressBegan(); m.speech.receive?(.listening)
        m.speech.receive?(.partial("3번째 줄 금액"))
        m.session.pressEnded()
        m.speech.receive?(.partial("3번째 줄 금액 20000원"))
        m.speech.receive?(.final(Harness.spoken))
        m.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                              amount: 15000, previous: 1, row: 3))
        check(m.session.card == nil && m.session.notice == .voiceDoubt(.amountChanged), "late amount still vetoes")
        // Stop still ends a released press at once.
        let s = Harness(); s.session.pin(); s.session.pressBegan(); s.speech.receive?(.listening)
        s.speech.receive?(.partial("식비")); s.session.pressEnded(); s.speech.receive?(.partial("교통비"))
        s.session.stop()
        check(s.session.phase == .idle && s.speech.log.last == "cancel" && s.session.notice == .stopped, "stop while finalizing")
        // Before release, previews and dispatch work as before.
        let b = Harness(); b.session.pin(); b.session.pressBegan(); b.speech.receive?(.listening)
        b.speech.receive?(.partial("식비")); b.speech.receive?(.partial("교통비"))
        b.channel.reply(previewReply("교통비"))
        check(partials(b).count == 2 && b.session.preview?.label == "교통비", "listening previews unchanged")
    }

    // MARK: Held location questions get location help
    do {
        let expected: [(String, String)] = [("no_reference", "이름"), ("reference_stale", "앞서 찾은"),
                                            ("pointer_focus_conflict", "포인터"), ("target_ambiguous", "여러 개"),
                                            ("rows_ambiguous", "줄 번호"), ("row_out_of_range", "줄 번호"),
                                            ("not_visible", "스크롤"), ("snapshot_incomplete", "다 읽지"),
                                            ("target_not_found", "찾지 못했어요"), ("unheard_code_x", "위치")]
        for (reason, word) in expected {
            let h = Harness(); h.session.pin(); h.session.submit("식비 금액 어디야?")
            h.channel.reply(reply("held", reason: reason, kind: "locate"))
            let text = h.session.notice.text
            check(h.session.notice == .locateHeld(reason) && h.session.notice.tone == .warning, "\(reason) is a locate hold")
            check(text.contains(word) && !text.contains(reason), "\(reason) wording")
            check(!text.contains("15,000") && !text.contains("바꿔") && !text.contains("금액을"), "\(reason): no write example")
            check(text.count <= 60, "\(reason) is short (\(text.count))")
        }
        check(LiveNotice.locateHidden.text.count <= 60, "hidden locate is short")
        let w = Harness(); w.session.pin(); w.session.submit("3번째 줄 금액")
        w.channel.reply(reply("held", reason: "row_required", kind: "set_amount"))
        check(w.session.notice == .held("row_required") && w.session.notice.text.contains("바꿔 줘”"), "write holds unchanged")
    }

    // MARK: Slow waits name only elapsed marks really passed (fake clock, no sleeps)
    do {
        check(LiveSession.waitMarks == [2, 5, 10, 20] && LiveSession.waitMarks.allSatisfy { $0 < LiveSession.replyDeadline }
              && LiveSession.waitMarks.allSatisfy { $0 < LiveSession.resultDeadline }, "marks end before every deadline")
        // Slow thinking: each mark once, at its exact time, then the unchanged 30 s deadline.
        let t = Harness(); t.session.pin(); t.session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        let base = t.changes
        t.advance(1.75)
        check(t.session.waited == nil && t.changes == base, "early: nothing before 2 s")
        t.advance(0.25)
        check(t.session.waited == 2 && t.changes == base + 1 && t.session.phase == .thinking, "2 s mark")
        t.advance(2.75)
        check(t.session.waited == 2 && t.changes == base + 1, "no refresh between marks")
        t.advance(0.25)
        check(t.session.waited == 5 && t.changes == base + 2, "5 s mark")
        t.advance(5); check(t.session.waited == 10, "10 s mark")
        t.advance(10); check(t.session.waited == 20 && t.changes == base + 4, "20 s mark")
        t.advance(9.75)
        check(t.session.phase == .thinking && t.session.waited == 20 && t.changes == base + 4, "no mark after 20 s, deadline unmoved")
        t.advance(0.25)
        check(t.session.notice == .timeout && t.session.waited == nil, "reply deadline still at 30 s")
        check(t.session.timings.final != nil && t.session.timings.answerMissing, "timings untouched by marks")
        // Marks never keep a pinned target alive: the idle limit still counts from the final.
        t.advance(LiveSession.targetIdleLimit - 30.25)
        check(t.session.target != nil, "target kept until the idle limit")
        t.advance(0.5)
        check(t.session.notice == .target(.expired), "marks did not extend the idle limit")
        // Fast path: an answer before 2 s shows no elapsed text at all.
        let f = Harness(); f.card(); f.advance(1.5)
        check(f.session.waited == nil && f.session.phase == .confirming, "fast card: no mark")
        f.advance(20)
        check(f.session.waited == nil, "card wait has no marks")
        let fv = Harness(); fv.card(); fv.advance(1); fv.session.confirm(byPointer: true)
        fv.advance(1.9); fv.channel.reply(reply("verified"))
        let done = fv.changes
        fv.advance(40)
        check(fv.session.notice == .verified && fv.session.waited == nil && fv.changes == done, "fast readback: no mark, no refresh")
        // Slow working counts from the click, not from the final or the card.
        let w = Harness(); w.card(); w.advance(1); w.session.confirm(byPointer: true)
        w.advance(1.75); check(w.session.waited == nil, "working: nothing before 2 s after the click")
        w.advance(0.25); check(w.session.waited == 2 && w.session.phase == .working, "working 2 s mark")
        w.advance(3); check(w.session.waited == 5 && w.session.notice == .working, "working 5 s mark, notice unchanged")
        w.channel.reply(reply("verified"))
        check(w.session.notice == .verified && w.session.waited == nil, "result ends the marks")
        // A late scheduler names the latest mark passed, never one ahead of the clock.
        let l = Harness(); l.session.pin(); l.session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        l.advance(6.5)
        check(l.session.waited == 5, "late call shows 5 s at 6.5 s")
        l.advance(3.25); check(l.session.waited == 5, "still 5 s at 9.75 s")
        l.advance(0.25); check(l.session.waited == 10, "10 s on time after a late call")
        // A card, stop, close, takeover and a newer directive each end the marks at once.
        let c = Harness(); c.session.pin(); c.session.submit("3번째 줄 금액 15000원으로 바꿔 줘"); c.advance(2)
        c.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                              amount: 15000, previous: 1, row: 3, frames: true))
        check(c.session.phase == .confirming && c.session.waited == nil, "card ends thinking marks")
        c.advance(10); check(c.session.waited == nil, "no thinking mark over the card")
        let s = Harness(); s.sent(); s.advance(5)
        check(s.session.waited == 5, "working 5 s before stop")
        // The pending 10 s mark (click at 1001), kept to fire as if its cancel lost the race.
        let stale = s.pending.filter { $0.at == 1011 }
        check(stale.count == 1, "one pending mark at a time")
        let stopChanges = s.changes
        s.session.stop()
        check(s.session.notice == .uncertain && s.session.waited == nil, "stop ends marks, outcome uncertain")
        stale.forEach { $0.action() }
        s.advance(40)
        check(s.session.notice == .uncertain && s.session.waited == nil && s.changes == stopChanges + 1, "no stale mark after stop")
        let r = Harness(); r.sent(); r.advance(2)
        r.session.close(); r.session.pin()
        check(r.session.waited == nil && r.session.phase == .idle && r.session.notice == .uncertain, "reopen keeps uncertainty, no mark")
        r.advance(30); check(r.session.waited == nil && r.session.notice == .uncertain, "no mark after close")
        let x = Harness(); x.session.pin(); x.session.submit("3번째 줄 금액 15000원으로 바꿔 줘"); x.advance(2)
        x.session.externalTakeover()
        check(x.session.notice == .takeover && x.session.waited == nil, "takeover ends marks")
        let n = Harness(); n.session.pin(); n.session.submit("식비 금액 어디야?"); n.advance(4)
        n.session.textEdited(); n.session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        check(n.session.waited == nil, "newer directive starts without the old mark")
        n.advance(1.5); check(n.session.waited == nil, "old 5 s mark never lands on the newer directive")
        n.advance(0.5); check(n.session.waited == 2, "newer directive counts from its own final")
        // Synchronous answers: no mark is ever armed behind them.
        let se = Harness(); se.session.pin(); se.channel.replyInFinal = reply("error", reason: "observe_failed")
        se.session.submit("금액 1000")
        let seChanges = se.changes
        se.advance(25)
        check(se.session.waited == nil && se.changes == seChanges, "no mark after a synchronous error")
        let sv = Harness(); sv.card(); sv.advance(1)
        sv.channel.replyInConfirm = reply("verified", reason: "value_matched")
        sv.session.confirm(byPointer: true)
        let svChanges = sv.changes
        sv.advance(25)
        check(sv.session.notice == .verified && sv.session.waited == nil && sv.changes == svChanges, "no mark after a synchronous readback")
    }

    if failures == 0 { print("live-controller-pass") } else { print("\(failures) failures"); exit(1) }
}

MainActor.assumeIsolated { run() }
