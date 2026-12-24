// Headless checks for the local stop of an exact stop word (setup/LiveController.swift).
//
// Built two ways by tests/test_live_fast_stop.py:
//   default            LiveController.swift + stubs below for channel, speech and overlay.
//                      `--words` prints LiveText.stopWords, `--classify` answers isExactStop
//                      per stdin line, no argument runs the session checks.
//   -D FAST_STOP_WIRE  LiveController.swift + the REAL setup/LiveChannel.swift built with
//                      HAEJO_LIVE_CHANNEL_TESTING, whose child is a synthetic script from the
//                      test's temporary directory. Only speech and overlay are stubs.
// Nothing here creates a window, activates an app, reads the window server, opens the
// microphone or touches AX. No launcher, helper or Python runtime runs.
import AppKit
import CoreGraphics
import Foundation

enum LiveSpeechEvent: Equatable, Sendable {
    case preparing, listening, partial(String), final(String), unavailable(String)
}

@MainActor final class LiveSpeech {
    var log: [String] = []
    var receive: ((LiveSpeechEvent) -> Void)?
    init() {}
    func start(_ receive: @escaping (LiveSpeechEvent) -> Void) { log.append("start"); self.receive = receive; receive(.preparing) }
    func finish() { log.append("finish") }
    func cancel() { log.append("cancel") }
}

@MainActor final class LiveOverlay {
    var shown = 0
    var clears = 0
    private(set) var isShowing = false
    init() {}
    func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, number: Int? = nil,
              final: Bool = false) { shown += 1; isShowing = true }
    func clear() { clears += 1; isShowing = false }
}

nonisolated(unsafe) var failures = 0  // main-thread fixture
func check(_ condition: @autoclosure () -> Bool, _ name: String, line: Int = #line) {
    if !condition() { failures += 1; print("FAIL line \(line): \(name)") }
}

let token = String(repeating: "ab", count: 16)
let change = "3번째 줄 금액 15000원으로 바꿔 줘"

func reply(_ state: String, reason: String = "ok", kind: String? = nil, token: String? = nil, label: String? = nil,
           amount: Int? = nil, previous: Int? = nil, row: Int? = nil, frames: Bool = false) -> LiveReply {
    LiveReply(state: state, reason: reason, kind: kind, token: token, label: label, amount: amount, previous: previous,
              row: row, windowFrame: frames ? CGRect(x: 0, y: 0, width: 800, height: 600) : nil,
              targetFrame: frames ? CGRect(x: 10, y: 10, width: 100, height: 20) : nil, number: nil)
}

#if !FAST_STOP_WIRE

// MARK: - Session checks with a recording channel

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

/// Records every call. A begin stands for a new process; `replies` keeps each
/// directive's callback so a stale one can be fired late on purpose.
@MainActor final class LiveChannel {
    var log: [String] = []
    var replies: [(LiveReply) -> Void] = []
    init(root: URL) {}
    func begin(bundle: String, pid: pid_t, windowID: CGWindowID, onReply: @escaping (LiveReply) -> Void) {
        log.append("begin"); replies.append(onReply)
    }
    func partial(_ text: String) { log.append("partial \(text)") }
    func final(_ text: String) { log.append("final \(text)") }
    func confirm(token: String) { log.append("confirm") }
    func cancel() { log.append("cancel") }
    func reply(_ reply: LiveReply, from index: Int? = nil) { replies[index ?? replies.count - 1](reply) }
    var begins: Int { log.filter { $0 == "begin" }.count }
    var finals: [String] { log.filter { $0.hasPrefix("final ") } }
}

@MainActor final class Harness {
    let channel = LiveChannel(root: URL(fileURLWithPath: "/nonexistent"))
    let speech = LiveSpeech()
    let overlay = LiveOverlay()
    var now: TimeInterval = 1000
    var pending: [(at: TimeInterval, id: Int, action: @MainActor () -> Void)] = []
    var cancelled = Set<Int>()
    var counter = 0
    lazy var session: LiveSession = LiveSession(environment: .init(
        channel: channel, speech: speech, overlay: overlay,
        resolveTarget: { .success(LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 77,
                                             frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet")) },
        now: { [unowned self] in self.now },
        after: { [unowned self] delay, action in
            self.counter += 1
            let id = self.counter
            self.pending.append((self.now + delay, id, action))
            return { [unowned self] in self.cancelled.insert(id) }
        }))

    func advance(_ seconds: TimeInterval) {
        now += seconds
        while let index = pending.indices.filter({ pending[$0].at <= now }).min(by: { pending[$0].at < pending[$1].at }) {
            let item = pending.remove(at: index)
            if !cancelled.contains(item.id) { item.action() }
        }
    }

    /// A typed change whose final is out and unanswered: the slow final.
    func thinking() { session.pin(); session.submit(change) }

    /// A card on screen for the typed change.
    func card() {
        thinking()
        channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                            amount: 15000, previous: 12000, row: 3, frames: true))
    }

    /// The card's button pressed; the result is awaited.
    func working() { card(); advance(1); session.confirm(byPointer: true) }

    /// The ready notice after a re-pin shows whether an unverified warning survived.
    func survivingWarning() -> LiveNotice { session.pin(); return session.notice }
}

let interceptedTexts = ["멈춰", "  멈춰  ", "멈춰.", "멈춰!", "멈춰!!", "그만해 줘", " 그만 해 주세요 ", "STOP", "Stop.",
                        "ＳＴＯＰ", "잠깐 멈춰", "멈춰".decomposedStringWithCanonicalMapping,
                        "중단해 줘", "정지", "스톱", "멈춰…", "멈춰！"]
let forwardedTexts = ["멈춰?", "\"멈춰\"", "‘그만’", "취소", "취소해", "멈추지 마", "그만하지 마", "중단하지 마",
                      "5만 원으로 바꿔 아니 멈춰", "멈춰 줘요", "그만 멈춰", "멈춰, 그리고 다시", "stop it", "멈춰~",
                      "stop?", "멈춰,", "멈춰。"]

@MainActor func sessionChecks() {
    // Exact words only, after LiveText.check.
    for text in interceptedTexts { check(LiveText.isExactStop(text), "intercepts \(text.debugDescription)") }
    for text in forwardedTexts { check(!LiveText.isExactStop(text), "forwards \(text.debugDescription)") }
    check(!LiveText.isExactStop("멈춰\u{200B}"), "malformed refused by check first")
    check(!LiveText.isExactStop(String(repeating: "멈춰", count: 101)), "too long refused by check first")
    check(!LiveText.isExactStop("") && !LiveText.isExactStop("  ") && !LiveText.isExactStop("..."), "empty")

    // (1) Nothing in flight: no process, nothing sent.
    do {
        let h = Harness(); h.session.pin()
        h.session.submit("멈춰")
        check(h.channel.begins == 0 && h.channel.finals.isEmpty, "idle stop starts nothing: \(h.channel.log)")
        check(h.session.notice == .stopped && !h.session.isBusy && h.session.caption.isEmpty, "idle stop notice")
    }

    // (2) Slow final, no reply ever (no handshake): local cancel at once, no second process.
    for word in ["멈춰", "그만해 줘", "STOP"] {
        let h = Harness(); h.thinking()
        check(h.session.phase == .thinking && h.channel.log == ["cancel", "cancel", "begin", "final \(change)"],
              "slow final in flight: \(h.channel.log)")
        h.session.submit(word)
        check(h.channel.log == ["cancel", "cancel", "begin", "final \(change)", "cancel"], "\(word): only a cancel: \(h.channel.log)")
        check(h.session.notice == .stopped && h.session.phase == .idle && !h.session.isBusy, "\(word): stopped locally")
        // The old directive's late answer (stale callback) changes nothing.
        h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                              amount: 15000, previous: 12000, row: 3, frames: true), from: 0)
        h.channel.reply(reply("held", reason: "target_not_found"), from: 0)
        check(h.session.card == nil && h.session.notice == .stopped && h.overlay.shown == 0, "\(word): stale reply dropped")
        // The deadline of the cancelled final never fires a timeout over it.
        h.advance(31)
        check(h.session.notice == .stopped, "\(word): no late timeout")
    }

    // (3) Voice: begun on listening, no partial answered yet; the stop word is never sent.
    do {
        let h = Harness(); h.session.pin(); h.session.pressBegan()
        h.speech.receive?(.listening)
        h.speech.receive?(.final("멈춰"))
        check(h.channel.begins == 1 && h.channel.finals.isEmpty && h.channel.log.last == "cancel",
              "voice stop sends no final: \(h.channel.log)")
        check(h.speech.log.contains("cancel") && h.session.notice == .stopped && !h.session.isBusy, "voice stop ends mic")
    }

    // (4) First stop after an active preview: the ring goes, the late preview is dropped.
    do {
        let h = Harness(); h.session.pin(); h.session.pressBegan()
        h.speech.receive?(.listening)
        h.speech.receive?(.partial("3번째 줄 금액"))
        h.channel.reply(reply("preview", reason: "target_preview", label: "금액", row: 3, frames: true))
        check(h.overlay.isShowing && h.session.preview != nil, "preview shown")
        h.session.pressEnded()
        h.speech.receive?(.final("멈춰."))
        check(!h.overlay.isShowing && h.session.preview == nil, "preview withdrawn")
        check(h.channel.finals.isEmpty && h.channel.log.last == "cancel", "no final after preview: \(h.channel.log)")
        let shown = h.overlay.shown
        h.channel.reply(reply("preview", reason: "target_preview", label: "금액", row: 3, frames: true), from: 0)
        check(h.overlay.shown == shown && !h.overlay.isShowing && h.session.notice == .stopped, "stale preview dropped")
    }

    // (5) A partial stop word never stops; only the final decides.
    do {
        let h = Harness(); h.session.pin(); h.session.pressBegan()
        h.speech.receive?(.listening)
        h.speech.receive?(.partial("멈춰"))
        check(h.session.phase == .listening && h.channel.log.last == "partial 멈춰", "partial stop word only previews")
    }

    // (6) Anything but an exact word goes to the runtime as before.
    for text in forwardedTexts {
        let h = Harness(); h.session.pin(); h.session.submit(text)
        check(h.channel.finals == ["final \(text)"] && h.session.phase == .thinking, "forwarded \(text.debugDescription)")
    }
    for text in ["5만 원으로 바꿔 아니 멈춰", "멈추지 마"] {
        let h = Harness(); h.session.pin(); h.session.pressBegan(); h.speech.receive?(.listening)
        h.speech.receive?(.final(text))
        check(h.channel.finals == ["final \(text)"], "voice forwards \(text)")
    }

    // (7) A card on screen: the stop word removes it and sends nothing.
    do {
        let h = Harness(); h.card()
        check(h.session.approvalID != nil, "card shown")
        h.session.submit("그만")
        check(h.session.card == nil && h.session.approvalID == nil && h.session.notice == .stopped, "card withdrawn")
        check(!h.channel.log.contains("confirm") && h.channel.begins == 1, "no confirm, no new process")
        h.advance(1); h.session.confirm(byPointer: true)
        check(!h.channel.log.contains("confirm"), "a late click confirms nothing")
    }

    // (8) Result awaited after the click: uncertain, never "stopped", and it stays.
    do {
        let h = Harness(); h.working()
        check(h.session.phase == .working, "working")
        h.session.submit("멈춰")
        check(h.session.notice == .uncertain && !h.session.isBusy, "post-confirm stop is uncertain")
        check(h.channel.begins == 1 && h.channel.finals.count == 1 && h.channel.log.last == "cancel", "nothing new sent")
        check(!LiveNotice.uncertain.text.contains("되돌렸") && LiveNotice.uncertain.text.contains("반영됐을 수도"),
              "never implies a rollback")
        h.channel.reply(reply("verified", reason: "value_matched", kind: "set_amount", amount: 15000), from: 0)
        check(h.session.notice == .uncertain, "a late verified is not believed")
        check(h.survivingWarning() == .uncertain, "warning survives re-pin")
        // A stop word does not bury it either.
        h.session.submit("멈춰")
        check(h.session.notice == .uncertain && h.survivingWarning() == .uncertain, "stop word keeps the warning")
        // Only the person's deliberate clear (Stop with nothing in flight) does.
        h.session.stop()
        check(h.session.notice == .stopped && h.survivingWarning() == .ready, "Stop button clears it")
    }

    // (8b) The Stop button while awaited ends the same way as the stop word in (8).
    do {
        let h = Harness(); h.working()
        h.session.stop()
        check(h.session.notice == .uncertain && h.channel.log.last == "cancel" && h.channel.begins == 1,
              "Stop while awaited is uncertain")
        check(h.survivingWarning() == .uncertain, "and its warning survives")
    }

    // (9) A runtime outcome left unverified (dispatched) is not buried by a stop word.
    do {
        let h = Harness(); h.working()
        h.channel.reply(reply("dispatched", reason: "readback_unavailable", kind: "set_amount"))
        check(h.session.notice == .dispatched, "dispatched")
        h.session.submit("그만해")
        check(h.session.notice == .dispatched && h.channel.begins == 1, "stop word keeps dispatched warning")
    }

    // (10) Labels: the person's stop from the runtime vs the runtime's own stop.
    do {
        let a = Harness(); a.session.pin(); a.session.submit("5만 원으로 바꿔 아니 멈춰")
        a.channel.reply(reply("stopped", reason: "user_stop"))
        check(a.session.notice == .stopped, "user_stop reads as the person's stop")
        for reason in ["input_closed", "deadline", "superseded", "confirmation_expired", "stop_heard"] {
            let b = Harness(); b.thinking(); b.channel.reply(reply("stopped", reason: reason))
            check(b.session.notice == .stoppedByRuntime, "\(reason) reads as runtime stop")
        }
        let c = Harness(); c.working(); c.channel.reply(reply("stopped", reason: "user_stop"))
        check(c.session.notice == .uncertain, "user_stop after a click stays uncertain")
    }

    // (11) Every in-flight phase ends the same way.
    for phase in ["preparing", "listening", "finalizing"] {
        let h = Harness(); h.session.pin(); h.session.pressBegan()
        if phase != "preparing" { h.speech.receive?(.listening) }
        if phase == "finalizing" { h.session.pressEnded() }
        h.speech.receive?(.final("멈춰"))
        check(h.channel.finals.isEmpty && h.session.notice == .stopped && !h.session.isBusy, "voice stop in \(phase)")
    }
}

@MainActor func main() {
    let args = CommandLine.arguments
    if args.count > 1 && args[1] == "--words" {
        for word in LiveText.stopWords.sorted() { print(word) }
        return
    }
    if args.count > 1 && args[1] == "--classify" {
        while let line = readLine(strippingNewline: true) {
            guard let data = Data(base64Encoded: line), let text = String(data: data, encoding: .utf8) else {
                print("bad"); continue
            }
            print(LiveText.isExactStop(text) ? "1" : "0")
        }
        return
    }
    sessionChecks()
    print(failures == 0 ? "live-fast-stop-pass" : "live-fast-stop-fail \(failures)")
    exit(failures == 0 ? 0 : 1)
}

MainActor.assumeIsolated { main() }

#else

// MARK: - The real channel and a synthetic, never-answering child

let directory = CommandLine.arguments[1]
let markers = directory + "/markers"

func files(_ prefix: String) -> [String] {
    ((try? FileManager.default.contentsOfDirectory(atPath: markers)) ?? []).filter { $0.hasPrefix(prefix) }
}

func framesSeen() -> [String] {
    files("frame-").sorted().compactMap { try? String(contentsOfFile: markers + "/" + $0, encoding: .utf8) }
}

@MainActor func spin(_ seconds: Double, until done: () -> Bool = { false }) {
    let end = Date().addingTimeInterval(seconds)
    while Date() < end && !done() { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.005)) }
}

func trust(resolveDelay: UInt32 = 0) -> LiveChannelTrust {
    let path = LiveChannelLaunch.realPath(directory + "/slow_child") ?? "/nonexistent"
    return LiveChannelTrust(resolve: { usleep(resolveDelay); return .success(path) },
                            verify: { pid, _ in LiveChannelLaunch.executablePath(pid) != nil })
}

@MainActor final class Wire {
    let channel: LiveChannel
    let speech = LiveSpeech()
    let overlay = LiveOverlay()
    lazy var session: LiveSession = LiveSession(environment: .init(
        channel: channel, speech: speech, overlay: overlay,
        resolveTarget: { .success(LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 77,
                                             frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet")) },
        now: { ProcessInfo.processInfo.systemUptime },
        after: { delay, action in
            var live = true
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { MainActor.assumeIsolated { if live { action() } } }
            return { live = false }
        }))
    init(resolveDelay: UInt32 = 0) {
        channel = LiveChannel(testingTrust: trust(resolveDelay: resolveDelay),
                              timing: LiveChannelTiming(entry: 20, result: 20, card: 20, total: 40, closeGrace: 0.2,
                                                        killGrace: 0.5))
    }
}

func reset() {
    for name in files("") { try? FileManager.default.removeItem(atPath: markers + "/" + name) }
}

func ms(_ seconds: Double) -> String { String(format: "%.1f", seconds * 1000) }

@MainActor func wireChecks() {
    // (A) Typed: a slow final the child reads and never answers, then the stop word.
    for round in 0..<5 {
        reset()
        let w = Wire(); w.session.pin(); w.session.submit(change)
        spin(5) { framesSeen().count == 1 }
        check(framesSeen() == ["final"], "round \(round): the child holds the final: \(framesSeen())")
        let pid = w.channel.testingChildPID
        let start = ProcessInfo.processInfo.systemUptime
        w.session.submit("멈춰")
        let local = ProcessInfo.processInfo.systemUptime - start
        check(w.session.notice == .stopped && !w.session.isBusy, "round \(round): stopped in the same call")
        check(w.channel.testingChildPID == nil && w.channel.testingOutboxCount == 0, "round \(round): channel idle")
        spin(4) { LiveChannelChild.unreaped.isEmpty }
        let reaped = ProcessInfo.processInfo.systemUptime - start
        check(LiveChannelChild.unreaped.isEmpty, "round \(round): child reaped")
        spin(0.3)
        check(files("start-").count == 1, "round \(round): no second process: \(files("start-"))")
        check(framesSeen() == ["final"], "round \(round): the stop word never reached the child: \(framesSeen())")
        check(pid != nil && !files("end-\(pid!)").isEmpty, "round \(round): the child saw its end")
        print("metric typed_slow_final local_ms=\(ms(local)) reaped_ms=\(ms(reaped))")
    }

    // (B) No handshake: the launcher is still being checked when the stop word comes.
    for round in 0..<3 {
        reset()
        let w = Wire(resolveDelay: 400_000); w.session.pin(); w.session.submit(change)
        check(w.channel.testingChildPID == nil, "round \(round): not launched yet")
        let start = ProcessInfo.processInfo.systemUptime
        w.session.submit("그만")
        let local = ProcessInfo.processInfo.systemUptime - start
        check(w.session.notice == .stopped && !w.session.isBusy, "round \(round): stopped before launch")
        spin(1.2)
        check(files("start-").isEmpty && framesSeen().isEmpty, "round \(round): nothing ever started: \(files(""))")
        check(LiveChannelChild.unreaped.isEmpty, "round \(round): nothing to reap")
        print("metric no_handshake local_ms=\(ms(local))")
    }

    // (C) Voice: a partial is with the child, the final is the stop word.
    for round in 0..<3 {
        reset()
        let w = Wire(); w.session.pin(); w.session.pressBegan()
        w.speech.receive?(.listening)
        w.speech.receive?(.partial("3번째 줄 금액"))
        spin(5) { framesSeen().count == 1 }
        check(framesSeen() == ["partial"], "round \(round): the child holds the partial: \(framesSeen())")
        w.session.pressEnded()
        let start = ProcessInfo.processInfo.systemUptime
        w.speech.receive?(.final("멈춰"))
        let local = ProcessInfo.processInfo.systemUptime - start
        check(w.session.notice == .stopped && !w.session.isBusy, "round \(round): voice stopped")
        spin(4) { LiveChannelChild.unreaped.isEmpty }
        let reaped = ProcessInfo.processInfo.systemUptime - start
        spin(0.3)
        check(LiveChannelChild.unreaped.isEmpty && files("start-").count == 1, "round \(round): one child, reaped")
        check(framesSeen() == ["partial"], "round \(round): no final frame: \(framesSeen())")
        print("metric voice_after_partial local_ms=\(ms(local)) reaped_ms=\(ms(reaped))")
    }

    // (D) Control: a non-stop text after a slow final is a new directive (a second process).
    do {
        reset()
        let w = Wire(); w.session.pin(); w.session.submit(change)
        spin(5) { framesSeen().count == 1 }
        w.session.submit("식비 금액 어디야?")
        spin(5) { files("start-").count == 2 && framesSeen().count == 2 }
        check(files("start-").count == 2 && framesSeen() == ["final", "final"], "replacement starts anew: \(files(""))")
        w.session.stop()
        spin(4) { LiveChannelChild.unreaped.isEmpty }
        check(LiveChannelChild.unreaped.isEmpty, "control reaped")
    }
}

MainActor.assumeIsolated {
    wireChecks()
    print(failures == 0 ? "live-fast-stop-wire-pass" : "live-fast-stop-wire-fail \(failures)")
    exit(failures == 0 ? 0 : 1)
}

#endif
