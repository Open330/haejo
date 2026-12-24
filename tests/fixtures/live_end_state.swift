// Headless checks of how a card's natural expiry and the end of survey marks
// leave the panel (setup/LiveController.swift). Built by
// tests/test_live_end_state.py two ways:
//   default         after the channel, speech and overlay stubs of
//                   live_controller_check.swift (up to its run), with a manual
//                   clock and scheduler, so both orderings of the runtime's
//                   expiry and the session's own timer are driven exactly.
//   -D END_STATE_WIRE  the REAL setup/LiveChannel.swift (testing build) whose
//                   child is a synthetic script from the test's temporary
//                   directory; only speech and overlay are stubs here.
// Nothing here creates a window, activates an app, reads the window server,
// opens the microphone or touches AX. No launcher, helper or Python runtime runs.

#if !END_STATE_WIRE

nonisolated(unsafe) var endFailures = 0
@MainActor func expect(_ condition: Bool, _ name: String, line: Int = #line) {
    if !condition { endFailures += 1; print("FAIL line \(line): \(name)") }
}

/// What the stub overlay draws for a marks request: every row it was given.
extension LiveOverlay {
    @discardableResult
    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int] {
        marks.map { $0[0] }
    }
}

let endToken = String(repeating: "ef", count: 16)
let endWindow = CGRect(x: 0, y: 0, width: 800, height: 600)
let endPlace = CGRect(x: 10, y: 10, width: 100, height: 20)

func endReply(_ state: String, _ reason: String, kind: String? = nil, token: String? = nil,
              frames: Bool = false) -> LiveReply {
    let money = state == "confirm"
    return LiveReply(state: state, reason: reason, kind: kind, token: token, label: money ? "식비" : nil,
                     amount: money ? 15000 : nil, previous: money ? 12000 : nil, row: money ? 3 : nil,
                     windowFrame: frames || money ? endWindow : nil, targetFrame: frames || money ? endPlace : nil,
                     number: nil)
}

let markRows = [[1, 10, 10, 80, 24], [2, 600, 500, 80, 24]]
func marksReply() -> LiveReply {
    var made = LiveReply(state: "surveyed", reason: "survey_marked", kind: "survey", token: nil, label: nil, amount: nil,
                         previous: nil, row: nil, windowFrame: endWindow, targetFrame: nil, number: nil)
    made.surveyCounts = ["button": 2, "link": 0, "search": 0, "text": 0, "checkbox": 0, "radio": 0, "popup": 0]
    made.surveyOrdered = ["button"]
    made.markKind = "button"
    made.marks = markRows
    return made
}

/// A manual clock: every timer goes through here, cancelled ones never run.
@MainActor final class EndClock {
    var now: TimeInterval = 500.25
    var pending: [(at: TimeInterval, id: Int, action: @MainActor () -> Void)] = []
    var cancelled = Set<Int>()
    var counter = 0

    func after(_ delay: TimeInterval, _ action: @escaping @MainActor () -> Void) -> @MainActor () -> Void {
        counter += 1
        let id = counter
        pending.append((now + delay, id, action))
        return { [weak self] in self?.cancelled.insert(id) }
    }

    func run(until end: TimeInterval) {
        while let index = pending.indices.filter({ pending[$0].at <= end }).min(by: { pending[$0].at < pending[$1].at }) {
            let item = pending.remove(at: index)
            now = max(now, item.at)
            if cancelled.contains(item.id) { continue }
            item.action()
        }
        now = max(now, end)
    }

    func advance(_ seconds: TimeInterval) { run(until: now + seconds) }
}

@MainActor final class EndRig {
    let clock = EndClock()
    let channel = LiveChannel(root: URL(fileURLWithPath: "/nonexistent"))
    let speech = LiveSpeech()
    let overlay = LiveOverlay()
    var changes = 0
    var shownAt: TimeInterval = 0
    lazy var session: LiveSession = {
        let session = LiveSession(environment: .init(
            channel: channel, speech: speech, overlay: overlay,
            resolveTarget: { .success(LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 77,
                                                  frame: endWindow, name: "Sheet")) },
            now: { [unowned self] in self.clock.now },
            after: { [unowned self] delay, action in self.clock.after(delay, action) }))
        session.onChange = { [unowned self] in self.changes += 1 }
        return session
    }()

    /// Pinned, typed final handed over, card shown now.
    func card() {
        session.pin()
        session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        channel.reply(endReply("confirm", "awaiting_confirmation", kind: "set_amount", token: endToken))
        shownAt = clock.now
    }

    /// Pinned, marks asked for and drawn.
    func marks() {
        session.pin()
        session.submit("버튼에 번호 붙여줘")
        channel.reply(marksReply())
    }

    var confirms: Int { channel.log.filter { $0.hasPrefix("confirm") }.count }
}

@MainActor func expiryChecks() {
    // The lifetime and the lock are what they were.
    expect(LiveSession.cardLifetime == 30 && LiveSession.cardArmDelay == 0.6, "lifetime 30 s, lock 0.6 s")

    // The session's own timer first: the natural expiry it always was.
    let timer = EndRig(); timer.card()
    expect(timer.session.phase == .confirming && timer.session.card != nil, "card up")
    timer.clock.advance(LiveSession.cardLifetime - 0.01)
    expect(timer.session.card != nil, "still up just before its lifetime")
    timer.clock.advance(0.02)
    expect(timer.session.notice == .expired && timer.session.card == nil && !timer.session.isBusy, "own timer: expired")
    let timerFirst = timer.session.notice
    // The runtime's frame for it, late: ignored (the directive is over).
    if !timer.channel.replies.isEmpty { timer.channel.reply(endReply("stopped", "confirmation_expired")) }
    expect(timer.session.notice == timerFirst, "late runtime expiry changes nothing")

    // The runtime's expiry first, a few ms before the session's own timer:
    // the same natural expiry, and the session's timer no longer fires.
    for early in [0.0, 0.004, 0.5, 29.0] {
        let rig = EndRig(); rig.card()
        rig.clock.advance(early)
        rig.channel.reply(endReply("stopped", "confirmation_expired"))
        expect(rig.session.notice == .expired, "runtime first after \(early) s: expired, got \(rig.session.notice)")
        expect(rig.session.notice.text == timerFirst.text, "same words either way")
        expect(rig.session.card == nil && rig.session.phase == .idle && !rig.session.isBusy
               && rig.session.approvalID == nil, "card gone")
        expect(rig.session.notice != .uncertain && rig.confirms == 0, "nothing sent, nothing uncertain")
        let changes = rig.changes
        rig.clock.advance(LiveSession.cardLifetime + 1)
        expect(rig.session.notice == .expired && rig.changes == changes, "own timer cancelled, no second change")
        // A click after it is nothing: no card, no approval.
        rig.session.confirm(byPointer: true)
        expect(rig.confirms == 0 && rig.session.notice == .expired, "late click sends nothing")
    }

    // While the card is still locked (before 0.6 s) too: expiry, nothing armed.
    do {
        let rig = EndRig(); rig.card()
        rig.clock.advance(0.1)
        expect(!rig.session.cardArmed, "locked")
        rig.channel.reply(endReply("stopped", "confirmation_expired"))
        expect(rig.session.notice == .expired && !rig.session.cardArmed, "locked card expires the same")
    }

    // Other stops while the card is up keep their own meaning.
    for (reason, expected) in [("user_stop", LiveNotice.stopped), ("deadline", .stoppedByRuntime),
                               ("superseded", .stoppedByRuntime), ("input_closed", .stoppedByRuntime),
                               ("expired", .stoppedByRuntime), ("Confirmation_expired", .stoppedByRuntime)] {
        let rig = EndRig(); rig.card()
        rig.channel.reply(endReply("stopped", reason))
        expect(rig.session.notice == expected, "card + \(reason): \(rig.session.notice)")
    }
    // The channel's own expiry fault stays the error it was.
    do {
        let rig = EndRig(); rig.card()
        rig.channel.reply(endReply("error", "expired"))
        expect(rig.session.notice == .error("expired"), "channel fault unchanged: \(rig.session.notice)")
    }

    // Before any card the same reason is the runtime's stop, as before.
    do {
        let rig = EndRig(); rig.session.pin(); rig.session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        expect(rig.session.phase == .thinking, "thinking")
        rig.channel.reply(endReply("stopped", "confirmation_expired"))
        expect(rig.session.notice == .stoppedByRuntime, "thinking + confirmation_expired: runtime stop")
    }

    // After the click it may have been sent: uncertain, never "expired".
    for reason in ["confirmation_expired", "deadline", "user_stop"] {
        let rig = EndRig(); rig.card()
        rig.clock.advance(LiveSession.cardArmDelay + 0.1)
        rig.session.confirm(byPointer: true)
        expect(rig.session.phase == .working && rig.confirms == 1, "clicked")
        rig.channel.reply(endReply("stopped", reason))
        expect(rig.session.notice == .uncertain, "working + \(reason): uncertain, got \(rig.session.notice)")
        rig.clock.advance(LiveSession.cardLifetime + 1)
        expect(rig.session.notice == .uncertain, "nothing later rewrites it")
    }

    // A late runtime expiry from an older directive never touches the new one.
    do {
        let rig = EndRig(); rig.card()
        let old = rig.channel.replies.count - 1
        rig.session.submit("식비 금액 어디야?")
        expect(rig.session.phase == .thinking, "new directive")
        rig.channel.reply(endReply("stopped", "confirmation_expired"), from: old)
        expect(rig.session.phase == .thinking && rig.session.notice == .thinking, "stale expiry ignored")
        rig.channel.reply(endReply("confirm", "awaiting_confirmation", kind: "set_amount", token: endToken))
        expect(rig.session.phase == .confirming, "new card")
        rig.channel.reply(endReply("stopped", "confirmation_expired"), from: old)
        expect(rig.session.phase == .confirming && rig.session.card != nil, "stale expiry does not end the new card")
    }
}

@MainActor func marksChecks() {
    // Drawn marks keep the panel off their area while they are up.
    let m = EndRig(); m.marks()
    expect(m.session.showsMarks && m.session.focus != nil, "marks up, panel keeps off them")

    // Their 5 s end lets the panel come back, with a change to re-place it.
    let timed = EndRig(); timed.marks()
    timed.clock.advance(LiveSession.marksLifetime - 0.1)
    expect(timed.session.focus != nil, "still kept before 5 s")
    let before = timed.changes
    timed.clock.advance(0.2)
    expect(!timed.session.showsMarks && timed.session.focus == nil && timed.session.essential == nil, "5 s end clears focus")
    expect(timed.changes > before, "the panel is told")

    // Every ending that goes through the marks' own end.
    let endings: [(String, @MainActor (EndRig) -> Void)] = [
        ("typing", { $0.session.textEdited() }), ("takeover", { $0.session.externalTakeover() }),
        ("stop-all", { $0.session.runtimeStopAll() }), ("stop", { $0.session.stop() }),
    ]
    for (name, end) in endings {
        let rig = EndRig(); rig.marks()
        let before = rig.changes
        end(rig)
        expect(!rig.session.showsMarks && rig.session.focus == nil, "\(name) clears focus")
        expect(rig.changes > before, "\(name) re-places the panel")
        let after = rig.changes
        rig.clock.advance(LiveSession.marksLifetime + 1)
        expect(rig.session.focus == nil && rig.changes == after, "\(name): nothing later")
    }

    // A fresh located place after marks keeps its own focus when the old
    // marks' end would have come.
    do {
        let rig = EndRig(); rig.marks()
        rig.clock.advance(1)
        rig.session.submit("식비 금액 어디야?")
        rig.channel.reply(endReply("located", "located", kind: "locate", frames: true))
        expect(rig.session.focus == endPlace, "located focus")
        rig.clock.advance(LiveSession.marksLifetime + 1)
        expect(rig.session.focus == endPlace, "old marks' end leaves the new place alone")
        rig.session.textEdited()
        expect(rig.session.focus == endPlace, "typing with no marks up leaves it too")
    }

    // A card after marks keeps its focus through the old marks' end, and its expiry is its own.
    do {
        let rig = EndRig(); rig.marks()
        rig.clock.advance(2)
        rig.session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        rig.channel.reply(endReply("confirm", "awaiting_confirmation", kind: "set_amount", token: endToken))
        expect(rig.session.focus == endPlace && rig.session.card != nil, "card focus")
        rig.clock.advance(LiveSession.marksLifetime)
        expect(rig.session.focus == endPlace && rig.session.card != nil, "card untouched by old marks' end")
    }

    // Marks shown again: the newer ones keep the panel off theirs until their own end.
    do {
        let rig = EndRig(); rig.marks()
        rig.clock.advance(3)
        rig.marks()
        rig.clock.advance(3)
        expect(rig.session.showsMarks && rig.session.focus != nil, "newer marks kept past the older end")
        rig.clock.advance(2.5)
        expect(!rig.session.showsMarks && rig.session.focus == nil, "then cleared at their own end")
    }
}

MainActor.assumeIsolated {
    expiryChecks()
    marksChecks()
    print(endFailures == 0 ? "live-end-state-pass" : "live-end-state-fail \(endFailures)")
    exit(endFailures == 0 ? 0 : 1)
}

#else

// MARK: - The real channel: a synthetic child shows a card, then expires it.

import AppKit
import CoreGraphics
import Foundation

enum LiveSpeechEvent: Equatable, Sendable {
    case preparing, listening, partial(String), final(String), unavailable(String)
}

@MainActor final class LiveSpeech {
    var receive: ((LiveSpeechEvent) -> Void)?
    init() {}
    func start(_ receive: @escaping (LiveSpeechEvent) -> Void) { self.receive = receive; receive(.preparing) }
    func finish() {}
    func cancel() {}
}

@MainActor final class LiveOverlay {
    private(set) var isShowing = false
    init() {}
    func show(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, targetFrame: CGRect, number: Int? = nil,
              final: Bool = false) { isShowing = true }
    func clear() { isShowing = false }
}

nonisolated(unsafe) var wireFailures = 0  // main-thread fixture
func check(_ condition: @autoclosure () -> Bool, _ name: String, line: Int = #line) {
    if !condition() { wireFailures += 1; print("FAIL line \(line): \(name)") }
}

let directory = CommandLine.arguments[1]

@MainActor func spin(_ seconds: Double, until done: () -> Bool = { false }) {
    let end = Date().addingTimeInterval(seconds)
    while Date() < end && !done() { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.005)) }
}

@MainActor func wire(child: String) -> (LiveSession, LiveChannel) {
    let path = LiveChannelLaunch.realPath(directory + "/" + child) ?? "/nonexistent"
    let trust = LiveChannelTrust(resolve: { .success(path) },
                                 verify: { pid, _ in LiveChannelLaunch.executablePath(pid) != nil })
    // The channel's own card limit is far off, so only the child's frame can end the card.
    let channel = LiveChannel(testingTrust: trust,
                              timing: LiveChannelTiming(entry: 20, result: 20, card: 20, total: 40, closeGrace: 0.2,
                                                        killGrace: 0.5))
    let session = LiveSession(environment: .init(
        channel: channel, speech: LiveSpeech(), overlay: LiveOverlay(),
        resolveTarget: { .success(LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 77,
                                             frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet")) },
        now: { ProcessInfo.processInfo.systemUptime },
        after: { delay, action in
            var live = true
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { MainActor.assumeIsolated { if live { action() } } }
            return { live = false }
        }))
    return (session, channel)
}

@MainActor func wireChecks() {
    for (child, reason, expected) in [("expiring_child", "confirmation_expired", LiveNotice.expired),
                                      ("deadline_child", "deadline", LiveNotice.stoppedByRuntime)] {
        let (session, channel) = wire(child: child)
        session.pin()
        session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        spin(10) { session.phase == .confirming }
        check(session.phase == .confirming && session.card != nil, "\(reason): card over the real channel")
        spin(10) { session.phase != .confirming }
        check(session.notice == expected, "\(reason): \(session.notice)")
        check(!session.isBusy && session.card == nil, "\(reason): ended")
        spin(4) { LiveChannelChild.unreaped.isEmpty }
        check(LiveChannelChild.unreaped.isEmpty && channel.testingChildPID == nil, "\(reason): child reaped")
    }
}

MainActor.assumeIsolated {
    wireChecks()
    print(wireFailures == 0 ? "live-end-state-wire-pass" : "live-end-state-wire-fail \(wireFailures)")
    exit(wireFailures == 0 ? 0 : 1)
}

#endif
