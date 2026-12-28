// Offscreen checks of LiveController.routingReleasedSpeech: true only while
// onAutomaticAgentReview runs for this directive's standalone pressed and
// explicitly released speech; false for typed words, an early final, a
// release before listening, a local long-text fallback, the manual button,
// doubtful or stale finals, and never carried into the next directive.
// Test only.
//
// tests/test_live_controller.py builds this in a temporary folder:
//   * the part above "@@ main" is appended to a temporary copy of
//     setup/LiveController.swift (private handlers, no production hook);
//   * the part below is main.swift, placed after the stubs and Harness taken
//     from tests/fixtures/live_controller_check.swift (everything before its
//     `@MainActor func run()`).
//
// The panel is built but never ordered on screen; the activation policy is
// .prohibited; no event, monitor, microphone, network or real window is used.
// Every target, transcript and reply is synthetic.

// MARK: Companion (same file as LiveController)

extension LiveController {
    /// The real panel around an injected session. Never shown.
    func provMount(_ session: LiveSession) -> LivePanelWindow {
        self.session = session
        session.onChange = { [weak self] in self?.render() }
        let built = panel ?? makePanel()
        render()
        return built
    }
    func provReturn(_ text: String) -> Bool {
        field.stringValue = text
        return control(field, textView: NSTextView(), doCommandBy: #selector(NSResponder.insertNewline(_:)))
    }
    func provPressAgent() { agentPressed() }
    func provStop() { stopPressed() }
    func provRender() { render() }
}

// @@ main

/// What the hooks saw (with the flag as read inside them) and pending routes.
@MainActor final class ProvLog {
    var automatic: [(text: String, released: Bool)] = []
    var manual: [(text: String, released: Bool)] = []
    var pending: [@MainActor @Sendable () -> Void] = []
    var flags: [Bool] { automatic.map { $0.released } }
    func flush() {
        let now = pending
        pending = []
        for action in now { action() }
    }
}

@MainActor func provPanel() -> (Harness, LiveController, ProvLog) {
    let h = Harness()
    // A pid no process can have, so no real app's icon or state is read.
    h.target = .success(LiveTarget(bundle: "com.example.Sheet", pid: pid_t(Int32.max), windowID: 77,
                                   frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet"))
    let log = ProvLog()
    let c = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
    c.onAgentRequest = { [weak c] draft in
        log.manual.append((text: draft, released: c?.routingReleasedSpeech ?? true))
    }
    c.onAutomaticAgentReview = { [weak c] text, _ in
        log.automatic.append((text: text, released: c?.routingReleasedSpeech ?? false))
    }
    c.deferReview = { action in log.pending.append(action) }
    _ = c.provMount(h.session)
    h.session.pin()
    return (h, c, log)
}

let provGeneral = "내일 회의 일정 정리해서 팀에 공유할 메일 초안 써 줘"
let provFrame = reply("review", reason: "agent_review")

/// Pressed, listening, a partial, released, then the final after the release.
@MainActor func released(_ h: Harness, partial: String, final: String, inFinish: Bool = false) {
    h.session.pressBegan()
    h.speech.receive?(.listening)
    h.speech.receive?(.partial(partial))
    if inFinish {
        h.speech.eventsInFinish = [.final(final)]
        h.session.pressEnded()
    } else {
        h.session.pressEnded()
        h.speech.receive?(.final(final))
    }
}

/// Pressed and listening; the final arrives while still held (no release).
@MainActor func early(_ h: Harness, partial: String, final: String) {
    h.session.pressBegan()
    h.speech.receive?(.listening)
    h.speech.receive?(.partial(partial))
    h.speech.receive?(.final(final))
}

@MainActor func provenanceChecks() {
    // Released speech, final after the release: true inside the hook only.
    do {
        let (h, c, log) = provPanel()
        defer { c.close() }
        released(h, partial: "내일 회의", final: provGeneral)
        check(h.session.phase == .thinking && !c.routingReleasedSpeech, "released: final out, flag false before reply")
        h.channel.reply(provFrame)
        check(log.pending.count == 1 && !c.routingReleasedSpeech, "released: scheduled, flag still false")
        log.flush()
        check(log.automatic.count == 1 && log.automatic.first?.text == provGeneral, "released: routed once, whole")
        check(log.flags == [true], "released: flag true inside the hook")
        check(!c.routingReleasedSpeech, "released: flag false after the hook")
        // The manual button on the same held final never sees it.
        c.provPressAgent()
        check(log.manual.count == 1 && log.manual.first?.released == false, "manual button: flag false")
        // The next directive, typed, does not inherit it.
        h.channel.replyInFinal = provFrame
        check(c.provReturn("다음 주 출장 일정 정리해 줘"), "typed after released: Return handled")
        log.flush()
        check(log.flags == [true, false], "typed next directive: flag false (no leak)")
        // A final delivered from inside finish() itself still counts as released.
        released(h, partial: "이 페이지", final: "이 페이지를 요약해 줘", inFinish: true)
        h.channel.reply(provFrame)
        log.flush()
        check(log.flags == [true, false, true], "final inside finish(): released")
        check(h.channel.log.filter { $0.hasPrefix("confirm") }.isEmpty, "nothing confirmed")
    }
    // Early final while still held, then typed words: never released.
    do {
        let (h, c, log) = provPanel()
        defer { c.close() }
        early(h, partial: "내일 회의", final: provGeneral)
        h.session.pressEnded()                       // the late release after the final changes nothing
        h.channel.reply(provFrame)
        log.flush()
        check(log.texts() == [provGeneral] && log.flags == [false], "early final: routed for review, flag false")
        h.channel.replyInFinal = provFrame
        _ = c.provReturn(provGeneral)
        log.flush()
        check(log.flags == [false, false], "typed: flag false")
        check(!c.routingReleasedSpeech, "flag false outside any hook")
    }
    // Runtime holds that still offer review: the provenance is kept.
    do {
        let (h, c, log) = provPanel()
        defer { c.close() }
        released(h, partial: "결제", final: provGeneral)
        h.channel.reply(reply("held", reason: "unsupported_intent"))
        log.flush()
        check(log.flags == [true], "legacy hold after release: flag true")
        released(h, partial: "결제 내역", final: "결제 내역 버튼 어디야?")
        h.channel.reply(reply("held", reason: "target_not_found", kind: "locate"))
        log.flush()
        check(log.flags == [true, true], "read-only miss after release: flag true")
    }
    // Local long-text fallback of released speech: reviewed, never released provenance.
    do {
        let (h, c, log) = provPanel()
        defer { c.close() }
        let long = String(repeating: "나", count: 450)
        released(h, partial: "나나나", final: long)
        check(h.session.notice == .agentReview, "long spoken final reviewed locally")
        log.flush()
        check(log.texts() == [long] && log.flags == [false], "long fallback: flag false")
    }
    // Released before listening: no final, nothing routed.
    do {
        let (h, c, log) = provPanel()
        defer { c.close() }
        h.session.pressBegan()
        h.speech.eventsInFinish = [.unavailable("released_early")]
        h.session.pressEnded()
        c.provRender()
        log.flush()
        check(log.automatic.isEmpty && log.pending.isEmpty, "released early: nothing routed")
        // A typed request right after it is not released speech.
        h.channel.replyInFinal = provFrame
        _ = c.provReturn(provGeneral)
        log.flush()
        check(log.flags == [false], "typed after released early: flag false")
    }
    // Doubtful (words taken back) released speech never routes.
    do {
        let (h, c, log) = provPanel()
        defer { c.close() }
        released(h, partial: "메일 보내지 마", final: "메일 보내 줘")
        h.channel.reply(provFrame)
        log.flush()
        check(log.automatic.isEmpty && log.pending.isEmpty, "doubtful released speech: not routed")
        released(h, partial: "이 페이지를", final: "이 페이지를 요약해 줘")
        h.channel.reply(provFrame)
        log.flush()
        check(log.flags == [true], "clean released speech after doubt: flag true")
    }
    // Stale: a newer typed final or a stop before the route drops it; the flag never shows.
    do {
        let (h, c, log) = provPanel()
        defer { c.close() }
        released(h, partial: "내일", final: provGeneral)
        h.channel.reply(provFrame)
        check(log.pending.count == 1, "stale: scheduled")
        h.channel.replyInFinal = provFrame
        _ = c.provReturn("다른 요청 정리해 줘")       // supersedes; schedules its own route
        log.flush()
        check(log.texts() == ["다른 요청 정리해 줘"] && log.flags == [false], "superseded by typed: only typed routed, flag false")
        released(h, partial: "내일", final: provGeneral)
        h.channel.reply(provFrame)
        c.provStop()
        log.flush()
        check(log.automatic.count == 1 && !c.routingReleasedSpeech, "stopped before route: not routed, flag false")
        // Stop while finalizing: no final, nothing routed.
        h.session.pressBegan()
        h.speech.receive?(.listening)
        h.session.pressEnded()
        c.provStop()
        h.speech.receive?(.final(provGeneral))
        log.flush()
        check(log.automatic.count == 1 && log.pending.isEmpty, "stop while finalizing: nothing routed")
    }
    // Session level: the provenance is the current review's only.
    do {
        let h = Harness()
        h.session.offersAgentReview = true
        h.session.pin()
        released(h, partial: "내일", final: provGeneral)
        h.channel.reply(provFrame)
        guard let review = h.session.pendingReview else { return check(false, "session: review pending") }
        check(h.session.releasedSpeech(review), "session: released review")
        h.session.textEdited()
        h.session.submit("다른 요청 정리해 줘")
        h.channel.reply(provFrame)
        if let next = h.session.pendingReview {
            check(!h.session.releasedSpeech(next), "session: typed review not released")
        } else {
            check(false, "session: typed review pending")
        }
        check(!h.session.releasedSpeech(review), "session: old review no longer released")
    }
}

extension ProvLog {
    func texts() -> [String] { automatic.map { $0.text } }
}

@MainActor func provenanceRun() -> Int32 {
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)
    provenanceChecks()
    check(!app.windows.contains(where: \.isVisible), "no window became visible")
    check(app.activationPolicy() == .prohibited, "activation policy unchanged")
    if failures == 0 { print("live-provenance-pass") } else { print("\(failures) failures") }
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { provenanceRun() })
