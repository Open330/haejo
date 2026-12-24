// Headless checks of the confirmation card's countdown in setup/LiveController.swift.
// tests/test_live_countdown.py compiles this after the channel, speech and overlay
// stubs of live_controller_check.swift and the real LiveController.swift. Time is
// a manual clock and every timer goes through the session's injected scheduler.
// Nothing here creates a window, reads the window server or touches the microphone.

var countdownFailures = 0
@MainActor func expect(_ condition: Bool, _ name: String, line: Int = #line) {
    if !condition { countdownFailures += 1; print("FAIL line \(line): \(name)") }
}

let cardToken = String(repeating: "cd", count: 16)

func countdownReply(_ state: String, reason: String = "ok", kind: String? = nil, token: String? = nil) -> LiveReply {
    LiveReply(state: state, reason: reason, kind: kind, token: token, label: kind == nil ? nil : "금액",
              amount: kind == nil ? nil : 15000, previous: kind == nil ? nil : 12000, row: kind == nil ? nil : 3,
              windowFrame: CGRect(x: 0, y: 0, width: 800, height: 600),
              targetFrame: CGRect(x: 10, y: 10, width: 100, height: 20), number: nil)
}

/// A manual clock and scheduler. `scale` makes timers fire early (< 1) or late
/// (> 1); `honoursCancel` false keeps cancelled display ticks (a second or less)
/// running, so their own generation and card guards are what stops them. Longer
/// timers (reply, lifetime, idle) are always cancelled as the real scheduler does.
@MainActor final class Clock {
    var now: TimeInterval = 1000.37
    var scale: TimeInterval = 1
    var honoursCancel = true
    var pending: [(at: TimeInterval, id: Int, delay: TimeInterval, action: @MainActor () -> Void)] = []
    var cancelled = Set<Int>()
    var requested: [TimeInterval] = []
    var counter = 0

    func after(_ delay: TimeInterval, _ action: @escaping @MainActor () -> Void) -> @MainActor () -> Void {
        counter += 1
        let id = counter
        requested.append(delay)
        pending.append((now + delay * scale, id, delay, action))
        return { [weak self] in self?.cancelled.insert(id) }
    }

    /// Runs every due action in time order, the clock standing at each one's time.
    func run(until end: TimeInterval) {
        while let index = pending.indices.filter({ pending[$0].at <= end }).min(by: { pending[$0].at < pending[$1].at }) {
            let item = pending.remove(at: index)
            now = max(now, item.at)
            if cancelled.contains(item.id) && (honoursCancel || item.delay > 1.02) { continue }
            item.action()
        }
        now = max(now, end)
    }

    func advance(_ seconds: TimeInterval) { run(until: now + seconds) }

    /// Live (uncancelled) display ticks still waiting: the arm or a countdown
    /// tick, the only timers of a second or less. Idle and reply timers are longer.
    var live: Int { pending.filter { !cancelled.contains($0.id) && $0.delay <= 1.02 }.count }
}

@MainActor final class Rig {
    let clock = Clock()
    let channel = LiveChannel(root: URL(fileURLWithPath: "/nonexistent"))
    let speech = LiveSpeech()
    let overlay = LiveOverlay()
    var shownAt: TimeInterval = 0
    /// Index in clock.requested of the first timer the card itself asked for.
    var cardTimers = 0
    /// (clock time, remaining seconds, armed) at every change the session reports.
    var seen: [(at: TimeInterval, remaining: Int?, armed: Bool)] = []
    lazy var session: LiveSession = {
        let session = LiveSession(environment: Rig.environment(clock: clock, channel: channel, speech: speech, overlay: overlay))
        session.onChange = { [unowned self] in
            self.seen.append((self.clock.now, self.session.cardRemainingSeconds, self.session.cardArmed))
        }
        return session
    }()

    static func environment(clock: Clock, channel: LiveChannel, speech: LiveSpeech, overlay: LiveOverlay) -> LiveSession.Environment {
        .init(channel: channel, speech: speech, overlay: overlay,
              resolveTarget: { .success(LiveTarget(bundle: "com.example.Sheet", pid: 4242, windowID: 77,
                                                    frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet")) },
              now: { [unowned clock] in clock.now },
              after: { [unowned clock] delay, action in clock.after(delay, action) })
    }

    /// Pinned, typed final handed over, card shown now.
    func card(token: String = cardToken) {
        session.pin()
        session.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        cardTimers = clock.requested.count
        channel.reply(countdownReply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token))
        shownAt = clock.now
        seen.removeAll()
    }

    var confirms: Int { channel.log.filter { $0.hasPrefix("confirm") }.count }
}

@MainActor func countdownRun() {
    // Copy and urgency: one short line, the old safety words kept.
    expect(LiveCard.lockLine(armed: false, remaining: 30) == "잠시 잠겨 있어요 · 30초 남음", "locked line")
    expect(LiveCard.lockLine(armed: true, remaining: 24) == "24초 남음 · 새로 말하거나 입력하면 이 카드는 취소돼요", "armed line")
    expect(LiveCard.lockLine(armed: true, remaining: nil) == "새로 말하거나 입력하면 이 카드는 취소돼요", "armed without a count")
    expect(LiveCard.lockLine(armed: false, remaining: nil) == "잠시 잠겨 있어요", "locked without a count")
    expect(LiveCard.lockUrgent(armed: true, remaining: 10) && LiveCard.lockUrgent(armed: true, remaining: 1), "last ten seconds urgent")
    expect(!LiveCard.lockUrgent(armed: true, remaining: 11) && !LiveCard.lockUrgent(armed: false, remaining: 5)
           && !LiveCard.lockUrgent(armed: true, remaining: nil), "not urgent otherwise")

    // Every line stays one line in the card at 360, 400 and 560 pt panels
    // (card text width = panel - 2 * (16 + 14)), so no tick moves the button.
    let font = NSFont.systemFont(ofSize: 12, weight: .medium)
    func height(_ text: String, _ width: CGFloat) -> CGFloat {
        let field = NSTextField(wrappingLabelWithString: text)
        field.font = font
        field.maximumNumberOfLines = 0
        return field.cell!.cellSize(forBounds: NSRect(x: 0, y: 0, width: width, height: 1000)).height
    }
    for panel in [CGFloat(360), 400, 560] {
        let width = panel - 60
        let single = height("가", width)
        var lines = [LiveCard.lockLine(armed: false, remaining: nil), LiveCard.lockLine(armed: true, remaining: nil)]
        for n in 1...30 { lines += [LiveCard.lockLine(armed: true, remaining: n), LiveCard.lockLine(armed: false, remaining: n)] }
        for line in lines { expect(height(line, width) == single, "one line at \(panel) pt: \(line)") }
    }

    // No card, no count, in every phase around it.
    do {
        let rig = Rig()
        expect(rig.session.cardRemainingSeconds == nil, "idle")
        rig.session.pin()
        rig.session.pressBegan()
        rig.speech.receive?(.listening)
        expect(rig.session.phase == .listening && rig.session.cardRemainingSeconds == nil, "listening")
        rig.speech.receive?(.final("3번째 줄 금액 15000원으로 바꿔 줘"))
        expect(rig.session.phase == .thinking && rig.session.cardRemainingSeconds == nil, "thinking")
        rig.channel.reply(countdownReply("held", reason: "not_found"))
        expect(rig.session.phase == .finished && rig.session.cardRemainingSeconds == nil, "finished")
    }

    // A full countdown: 30 while locked, one change per whole second, warning
    // from 10, the card's own expiry at 30 s unmoved, never a confirm.
    do {
        let rig = Rig()
        rig.card()
        expect(rig.session.phase == .confirming && rig.session.cardRemainingSeconds == 30 && !rig.session.cardArmed, "shown at 30")
        let id = rig.session.approvalID
        rig.clock.advance(0.59)
        expect(!rig.session.cardArmed && rig.seen.isEmpty, "no tick before arming")
        rig.clock.run(until: rig.shownAt + 0.6)
        expect(rig.session.cardArmed && rig.seen.count == 1 && rig.seen.last?.remaining == 30, "armed at 0.6, still 30")
        rig.clock.run(until: rig.shownAt + 29.99)
        let counts = rig.seen.dropFirst().map { $0.remaining ?? -1 }
        expect(counts == Array((1...29).reversed()), "29 down to 1, once each: \(counts)")
        for tick in rig.seen.dropFirst() {
            let boundary = rig.shownAt + 30 - Double(tick.remaining ?? 0)
            expect(tick.at >= boundary && tick.at <= boundary + 0.02, "tick on its second: \(tick.at - rig.shownAt)")
        }
        expect(rig.session.phase == .confirming && rig.session.cardRemainingSeconds == 1 && rig.session.approvalID == id,
               "right before expiry: still the same card, 1 left")
        rig.clock.run(until: rig.shownAt + 30)
        expect(rig.session.phase == .idle && rig.session.notice == .expired && rig.session.card == nil, "expired at 30 exactly")
        expect(rig.session.cardRemainingSeconds == nil && rig.clock.live == 0, "nothing left scheduled")
        let after = rig.seen.count
        rig.clock.advance(60)
        expect(rig.seen.count == after && rig.confirms == 0, "no later tick, never a confirm")
        // Ticks never ask for a longer lifetime than the card's own.
        let own = rig.clock.requested[rig.cardTimers...].filter { $0 != LiveSession.targetIdleLimit }
        expect(own.prefix(2) == [LiveSession.cardLifetime, LiveSession.cardArmDelay] && own.dropFirst(2).allSatisfy { $0 <= 1.02 },
               "the card's lifetime once, then ticks of a second at most: \(own)")
    }

    // Clicks around the lock and the expiry, with ticks running.
    do {
        let rig = Rig()
        rig.card()
        rig.clock.run(until: rig.shownAt + 0.59)
        rig.session.confirm(byPointer: true)
        expect(rig.confirms == 0 && rig.session.phase == .confirming, "locked click does nothing")
        rig.clock.run(until: rig.shownAt + 0.6)
        rig.session.confirm(byPointer: false)
        expect(rig.confirms == 0, "a non-pointer press never confirms")
        rig.session.confirm(byPointer: true)
        expect(rig.confirms == 1 && rig.session.phase == .working && rig.session.cardRemainingSeconds == nil, "click at 0.6 sends once")
        let after = rig.seen.count
        rig.clock.run(until: rig.shownAt + 29.9)
        expect(rig.seen.dropFirst(after).allSatisfy { $0.remaining == nil } && rig.clock.live == 0, "no countdown after the click")
        expect(rig.confirms == 1, "still one confirm")
    }
    do {
        // The click at the very end of the lifetime, the expiry timer stalled.
        let rig = Rig()
        rig.card()
        rig.clock.run(until: rig.shownAt + 29.99)
        rig.session.confirm(byPointer: true)
        expect(rig.confirms == 1, "click 10 ms before the end still counts")
        let late = Rig()
        late.card()
        late.clock.run(until: late.shownAt + 29.99)
        late.clock.pending.removeAll()           // the expiry timer is lost
        late.clock.now = late.shownAt + 30
        // At the boundary the count and the click agree: a count is shown only while a click still counts.
        let edge = late.session.cardRemainingSeconds
        late.session.confirm(byPointer: true)
        expect((edge == nil) == (late.confirms == 0), "count and click agree at 30 s: \(String(describing: edge))")
        let past = Rig()
        past.card()
        past.clock.run(until: past.shownAt + 29.99)
        past.clock.pending.removeAll()
        past.clock.now = past.shownAt + 30.001
        expect(past.session.cardRemainingSeconds == nil, "no count once the lifetime passed")
        past.session.confirm(byPointer: true)
        expect(past.confirms == 0 && past.session.notice == .expired, "a click after 30 s expires, never sends")
    }

    // Late timers: the count follows the clock, the expiry is not moved.
    do {
        let rig = Rig()
        rig.clock.scale = 1.7
        rig.card()
        rig.clock.run(until: rig.shownAt + 12.3)
        if let last = rig.seen.last {
            expect(last.remaining == Int((30 - (last.at - rig.shownAt)).rounded(.up)), "late tick shows the clock's count")
        }
        rig.clock.run(until: rig.shownAt + 51)  // lifetime timer itself fires at 30 * 1.7
        expect(rig.session.phase == .idle && rig.session.notice == .expired && rig.confirms == 0, "late expiry still expires")
        let late = rig.seen.filter { $0.at - rig.shownAt >= 30 && $0.remaining != nil }
        expect(late.isEmpty, "never a count past 30 s")
        expect(rig.clock.live == 0, "nothing left scheduled after a late expiry")
    }

    // Early timers: no tight loop, never a delay under the minimum tick.
    do {
        let rig = Rig()
        rig.clock.scale = 0.3
        rig.card()
        rig.clock.run(until: rig.shownAt + 9)
        let ticks = rig.clock.requested.dropFirst(rig.cardTimers + 2)    // after the lifetime and the arm
        expect(ticks.allSatisfy { $0 >= LiveSession.countdownMinimumTick }, "no zero-delay tick")
        expect(ticks.count <= Int(9 / (LiveSession.countdownMinimumTick * 0.3)) + 2, "bounded tick count: \(ticks.count)")
        let counts = rig.seen.compactMap(\.remaining)
        expect(zip(counts, counts.dropFirst()).allSatisfy { $0 >= $1 }, "count never goes up")
    }

    // Cancellation: every ending stops the count, also with cancels ignored.
    for ending in ["stop", "typing", "takeover", "runtime", "close", "app"] {
        for honour in [true, false] {
            let rig = Rig()
            rig.clock.honoursCancel = honour
            rig.card()
            rig.clock.run(until: rig.shownAt + 5.5)
            switch ending {
            case "stop": rig.session.stop()
            case "typing": rig.session.textEdited()
            case "takeover": rig.session.externalTakeover()
            case "runtime": rig.session.runtimeStopAll()
            case "close": rig.session.close()
            default: rig.session.appActivated(pid: 9999)
            }
            expect(rig.session.card == nil && rig.session.cardRemainingSeconds == nil, "\(ending) ends the card")
            let count = rig.seen.count
            rig.clock.advance(40)
            expect(rig.seen.count == count, "\(ending): no tick after the end (cancel honoured \(honour))")
            expect(rig.confirms == 0, "\(ending): nothing sent")
            if honour { expect(rig.clock.live == 0, "\(ending): nothing left scheduled") }
        }
    }

    // Old and new card: an old card's ticks never touch the new one.
    do {
        let rig = Rig()
        rig.clock.honoursCancel = false
        rig.card()
        rig.clock.run(until: rig.shownAt + 3.2)
        rig.session.stop()
        rig.clock.advance(0.3)
        rig.card(token: String(repeating: "ef", count: 16))
        let second = rig.shownAt
        let id = rig.session.approvalID
        rig.clock.run(until: second + 20.5)
        let counts = rig.seen.compactMap(\.remaining)
        expect(counts == [30] + Array((10...29).reversed()), "only the new card's count: \(counts)")
        expect(rig.session.approvalID == id && rig.session.cardRemainingSeconds == 10, "new card untouched")
        rig.clock.run(until: second + 30)
        expect(rig.session.notice == .expired && rig.confirms == 0,
               "new card expires on its own time: \(rig.session.phase) \(rig.session.notice)")
    }

    // A dropped session: pending ticks find nothing and do nothing.
    do {
        let clock = Clock()
        let channel = LiveChannel(root: URL(fileURLWithPath: "/nonexistent"))
        var session: LiveSession? = LiveSession(environment: Rig.environment(clock: clock, channel: channel,
                                                                              speech: LiveSpeech(), overlay: LiveOverlay()))
        session?.pin()
        session?.submit("3번째 줄 금액 15000원으로 바꿔 줘")
        channel.reply(countdownReply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: cardToken))
        clock.advance(2.5)
        weak let gone = session
        session = nil
        channel.replies.removeAll()
        expect(gone == nil, "session released with ticks pending")
        clock.advance(40)
        expect(channel.log.filter { $0.hasPrefix("confirm") }.isEmpty, "no confirm from a dropped session")
    }

    if countdownFailures == 0 { print("live-countdown-pass") } else { print("\(countdownFailures) failures"); exit(1) }
}

MainActor.assumeIsolated { countdownRun() }
