// Offscreen checks of the automatic agent review route of the Live panel:
// which finished finals reach LiveController.onAutomaticAgentReview, exactly
// once, after the render, with the window they were said for, and everything
// that keeps them from it. Test only.
//
// tests/test_live_agent_entry.py builds this in a temporary folder:
//   * the part above "@@ main" is appended to a temporary copy of
//     setup/LiveController.swift, so it reaches the controller's private
//     handlers without any production hook;
//   * the part below is main.swift, placed after the stubs and Harness taken
//     from tests/fixtures/live_controller_check.swift (everything before its
//     `@MainActor func run()`).
//
// The panel is built but never ordered on screen. The app's activation policy
// is .prohibited; no event is posted, no monitor is installed, no target or
// window list is read, no microphone is opened and no agent panel exists: the
// hooks only record. deferReview is replaced so each scheduled route runs
// when the check says so. Every target, transcript and reply is synthetic.

// MARK: Companion (same file as LiveController)

extension LiveController {
    /// The real panel around an injected session. Never shown.
    func routeMount(_ session: LiveSession) -> LivePanelWindow {
        self.session = session
        session.onChange = { [weak self] in self?.render() }
        let built = panel ?? makePanel()
        render()
        return built
    }

    var routeShownNotice: String { notice.stringValue }
    var routeAgentTitle: String { agentButton.title }
    var routeTypingHelp: String { field.toolTip ?? "" }
    var routeDraft: String { field.stringValue }
    /// A keystroke's effect on the field: new text, then the delegate call.
    func routeType(_ text: String) {
        field.stringValue = text
        controlTextDidChange(Notification(name: NSControl.textDidChangeNotification, object: field))
    }
    /// Return as the field editor reports it (no marked text).
    func routeReturn(_ text: String) -> Bool {
        field.stringValue = text
        return control(field, textView: NSTextView(), doCommandBy: #selector(NSResponder.insertNewline(_:)))
    }
    func routePressAgent() { agentPressed() }
    func routeStop() { stopPressed() }
    func routeRepin() { repinPressed() }
    func routeRender() { render() }
    var routeAgentHelp: String { agentButton.toolTip ?? "" }
    /// Stands in for the panel being on screen; nothing is ordered front.
    func routeShown(_ shown: Bool?) { shownForChecks = shown }
    /// A window check still marked from an earlier directive.
    func routeMarkCheck(_ target: LiveTarget) { windowCheck = target }
    var routeChecking: Bool { windowCheck != nil }
    func routeReleased(_ on: Bool) { routingReleasedSpeech = on }
    /// Committed words plus input-method text still composing in the field's
    /// editor; false when no editor could be made offscreen.
    func routeCompose(_ panel: LivePanelWindow, committed: String, marked: String) -> Bool {
        field.stringValue = committed
        guard panel.makeFirstResponder(field), let editor = field.currentEditor() as? NSTextView else { return false }
        editor.moveToEndOfDocument(nil)
        editor.setMarkedText(marked, selectedRange: NSRange(location: marked.utf16.count, length: 0),
                             replacementRange: NSRange(location: NSNotFound, length: 0))
        return editor.hasMarkedText()
    }
    func routeCommit() {
        if let editor = field.currentEditor() as? NSTextView { editor.unmarkText() }
    }
    /// Input-method text is still composing in the field's editor.
    var routeComposing: Bool { (field.currentEditor() as? NSTextView)?.hasMarkedText() == true }
    var routeFieldEnabled: Bool { field.isEnabled }
    /// Bumped by every show and close: unchanged means neither ran.
    var routeShowEpoch: UInt64 { routeEpoch }
}

// @@ main

// MARK: Helpers

/// What the hooks saw and the routes waiting to run. Records only.
@MainActor final class RouteLog {
    var automatic: [(text: String, target: LiveTarget)] = []
    var manual: [String] = []
    var pending: [@MainActor @Sendable () -> Void] = []
    var texts: [String] { automatic.map { $0.text } }
    /// Runs every scheduled route now, as the main actor's next turn would.
    func flush() {
        let now = pending
        pending = []
        for action in now { action() }
    }
}

@MainActor func routeWindow(_ id: CGWindowID = 77) -> Result<LiveTarget, LiveTargetIssue> {
    // A pid no process can have, so no real app's icon or state is read.
    .success(LiveTarget(bundle: "com.example.Sheet", pid: pid_t(Int32.max), windowID: id,
                        frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet"))
}

/// A pinned panel with the hooks the menu app would install before show().
@MainActor func routed(automatic: Bool = true, manual: Bool = true) -> (Harness, LiveController, RouteLog) {
    let h = Harness()
    h.target = routeWindow()
    let log = RouteLog()
    let c = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
    if manual { c.onAgentRequest = { draft in log.manual.append(draft) } }
    if automatic { c.onAutomaticAgentReview = { text, target in log.automatic.append((text: text, target: target)) } }
    c.deferReview = { action in log.pending.append(action) }
    _ = c.routeMount(h.session)
    h.session.pin()
    return (h, c, log)
}

@MainActor func sentFinals(_ h: Harness) -> [String] {
    h.channel.log.filter { $0.hasPrefix("final ") }.map { String($0.dropFirst(6)) }
}
@MainActor func sentConfirms(_ h: Harness) -> Int { h.channel.log.filter { $0.hasPrefix("confirm") }.count }
@MainActor func begins(_ h: Harness) -> Int { h.channel.log.filter { $0.hasPrefix("begin") }.count }

let general = "내일 회의 일정 정리해서 팀에 공유할 메일 초안 써 줘"
let agentFrame = reply("review", reason: "agent_review")

/// The controller saw the session's latest change: its notice line shows the
/// session's current words. Without this a check that nothing was routed
/// would also pass for a controller that was never alive (session.onChange
/// holds it weakly, so every case keeps `c` until its own close()).
@MainActor func rendered(_ h: Harness, _ c: LiveController) -> Bool {
    c.routeShownNotice.contains(h.session.notice.text) || c.routeShownNotice == LiveController.noticeText(h.session)
}

/// Pressed, listening, one partial, then the final; nothing else.
@MainActor func speak(_ h: Harness, partial: String, final: String) {
    h.session.pressBegan()
    h.speech.receive?(.listening)
    h.speech.receive?(.partial(partial))
    h.speech.receive?(.final(final))
}

// MARK: Routed

@MainActor func routedChecks() {
    // Typed, the runtime answering inside final() itself.
    do {
        let (h, c, log) = routed()
        check(h.session.offersAgentReview, "hooks offer review to the session")
        check(c.routeShownNotice == LiveController.agentReady, "idle line says general requests work: \(c.routeShownNotice)")
        check(c.routeTypingHelp.contains("일반 요청"), "typing help names general requests")
        h.channel.replyInFinal = agentFrame
        check(c.routeReturn(general), "Return handled")
        check(sentFinals(h) == [general], "the final went out once, whole")
        check(c.routeDraft.isEmpty, "field cleared before the route")
        check(h.session.phase == .finished && h.session.notice == .agentReview && !h.session.isBusy,
              "neutral review ending")
        check(h.session.notice.tone == .neutral, "review is no refusal")
        check(log.automatic.isEmpty && log.pending.count == 1, "scheduled once, never called inside the reply or render")
        check(c.routeShownNotice.hasPrefix(LiveNotice.agentReview.text) && c.routeShownNotice.contains("에이전트 창"),
              "notice says where it opens: \(c.routeShownNotice)")
        log.flush()
        check(log.automatic.count == 1 && log.automatic.first?.text == general, "the exact final reached the hook")
        check(log.automatic.first?.target.windowID == 77 && log.automatic.first?.target.bundle == "com.example.Sheet",
              "with its own window")
        c.routeRender(); c.routeRender()
        check(log.pending.isEmpty && log.automatic.count == 1, "never twice for one directive")
        check(log.manual.isEmpty && sentConfirms(h) == 0, "nothing confirmed, manual hook untouched")
        // The manual button still hands over the same final afterwards.
        c.routePressAgent()
        check(log.manual == [general], "manual button keeps working")
        // A second directive is routed on its own.
        check(c.routeReturn("다음 주 출장 일정 정리해 줘"), "second Return")
        h.channel.reply(agentFrame)
        log.flush()
        check(log.texts == [general, "다음 주 출장 일정 정리해 줘"], "each directive once")
        c.close()
    }
    // Spoken: the final, never a partial.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        speak(h, partial: "내일 회의", final: general)
        check(log.automatic.isEmpty && log.pending.isEmpty, "nothing scheduled before the reply")
        h.channel.reply(agentFrame)
        check(log.pending.count == 1, "spoken review scheduled once")
        log.flush()
        check(log.texts == [general], "spoken final routed, not the partial")
        check(log.automatic.first?.target.windowID == 77, "spoken final with its own window")
    }
    // Ordinary spoken and typed requests the runtime hands to the agent are
    // never refused: through the real field and the real speech path.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        let phrases = [("저장 버튼 눌러 줘", "저장 버튼"), ("이 페이지를 요약해 줘", "이 페이지를")]
        for (phrase, partial) in phrases {
            let typedBefore = log.automatic.count
            h.channel.replyInFinal = agentFrame
            check(c.routeReturn(phrase), "\(phrase): Return handled")
            check(sentFinals(h).last == phrase && c.routeDraft.isEmpty, "\(phrase): typed final sent whole")
            check(h.session.notice == .agentReview && h.session.notice.tone == .neutral,
                  "\(phrase): typed ends in a neutral review, no refusal")
            check(log.pending.count == 1 && log.automatic.count == typedBefore,
                  "\(phrase): typed scheduled once, not called inside the reply")
            log.flush()
            check(log.texts.last == phrase && log.automatic.last?.target.windowID == 77, "\(phrase): typed routed")
            let before = log.automatic.count
            speak(h, partial: partial, final: phrase)
            check(sentFinals(h).last == phrase, "\(phrase): spoken final sent whole")
            h.channel.reply(agentFrame)
            check(h.session.notice == .agentReview && h.session.notice.tone == .neutral,
                  "\(phrase): spoken ends in a neutral review, no refusal")
            log.flush()
            check(log.automatic.count == before + 1 && log.texts.last == phrase, "\(phrase): spoken routed, not the partial")
        }
        check(log.texts == ["저장 버튼 눌러 줘", "저장 버튼 눌러 줘", "이 페이지를 요약해 줘", "이 페이지를 요약해 줘"],
              "each request once, exactly as said or typed")
        check(log.manual.isEmpty && sentConfirms(h) == 0, "nothing confirmed, nothing run")
    }
    // Legacy hold as outside local Live, and a read-only location miss.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        _ = c.routeReturn(general)
        h.channel.reply(reply("held", reason: "unsupported_intent"))
        check(h.session.notice == .agentReview, "legacy hold reads as a neutral review")
        log.flush()
        check(log.texts == [general], "legacy hold routed")
        _ = c.routeReturn("결제 내역 버튼 어디야?")
        h.channel.reply(reply("held", reason: "target_not_found", kind: "locate"))
        check(h.session.notice == .locateHeld("target_not_found"), "the miss keeps its own words")
        log.flush()
        check(log.texts == [general, "결제 내역 버튼 어디야?"], "read-only miss routed")
    }
    // Past the runtime's bound: kept whole, never sent, never cut.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        let long = String(repeating: "회의록을 요약하고 결정 사항을 정리해 줘 ", count: 20).trimmingCharacters(in: .whitespaces)
        check(long.unicodeScalars.count > LiveText.inputLimit, "fixture is long")
        check(c.routeTypingHelp.contains("일반 요청") && !c.routeTypingHelp.contains("200자까지"),
              "typing help promises no 200자 bound while an agent panel takes long requests")
        // Typed into the real field and sent with Return, as the person does.
        check(c.routeReturn(long), "Return handled for a long request")
        check(c.routeDraft.isEmpty, "field cleared for the long request")
        check(begins(h) == 0 && sentFinals(h).isEmpty, "nothing begun or sent for a long final")
        check(h.session.notice == .agentReview && h.session.caption == long, "kept whole for review")
        check(c.routeShownNotice.contains("에이전트 창") && !c.routeShownNotice.contains("200자"),
              "long request reads as a review, not a refusal: \(c.routeShownNotice)")
        check(log.automatic.isEmpty && log.pending.count == 1, "long review scheduled once, after the render")
        log.flush()
        check(log.texts == [long], "long final routed whole")
        check(log.automatic.first?.target.windowID == 77, "long final with its own window")
        // The session's own entry (no field) behaves the same.
        h.session.submit(long)
        log.flush()
        check(log.texts == [long, long], "long final submitted directly routed whole")
        let most = String(repeating: "가", count: LiveText.reviewLimit)
        check(c.routeReturn(most), "Return handled at 2000 scalars")
        log.flush()
        check(log.automatic.last?.text == most && log.automatic.last?.text.unicodeScalars.count == LiveText.reviewLimit,
              "2000 scalars routed")
        check(c.routeReturn(most + "가"), "Return handled at 2001 scalars")
        log.flush()
        check(h.session.notice == .tooLong && log.automatic.count == 3 && log.pending.isEmpty,
              "2001 scalars refused as before")
        check(c.routeShownNotice == LiveController.agentTooLong && c.routeShownNotice.contains("2,000자"),
              "the refusal names the bound that refused it: \(c.routeShownNotice)")
        h.session.submit(String(repeating: "가", count: 300) + "\u{200B}")
        log.flush()
        check(h.session.notice == .malformedInput && log.automatic.count == 3 && log.pending.isEmpty,
              "malformed long text refused")
        check(rendered(h, c), "malformed refusal rendered")
        check(begins(h) == 0 && sentConfirms(h) == 0, "still nothing begun or confirmed")
        check(log.manual.isEmpty, "manual hook untouched")
    }
    // Spoken past the bound: the runtime never gets the final.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        let long = String(repeating: "나", count: 450)
        speak(h, partial: "나나나", final: long)
        check(sentFinals(h).isEmpty && h.session.notice == .agentReview, "spoken long final kept local")
        check(log.automatic.isEmpty && log.pending.count == 1, "spoken long review scheduled once")
        log.flush()
        check(log.texts == [long], "spoken long final routed whole")
        let over = String(repeating: "나", count: LiveText.reviewLimit + 1)
        speak(h, partial: "나나나", final: over)
        log.flush()
        check(sentFinals(h).isEmpty && h.session.notice == .tooLong && log.texts == [long],
              "spoken 2001 scalars refused, never sent")
        check(c.routeShownNotice == LiveController.agentTooLong, "spoken refusal names 2,000자")
    }
}

// MARK: Refused or stale

@MainActor func refusedChecks() {
    // Endings that never route.
    let endings: [(String, LiveReply)] = [
        ("negated", reply("held", reason: "negated")),
        ("clarify", reply("held", reason: "needs_clarification")),
        ("ambiguous locate", reply("held", reason: "target_ambiguous", kind: "locate")),
        ("unknown flow", reply("held", reason: "unknown_flow")),
        ("error", reply("error", reason: "channel_closed")),
        ("stopped", reply("stopped", reason: "user_stop")),
        ("located", reply("located", reason: "ok", kind: "locate", frames: true)),
        ("review with a kind", reply("review", reason: "agent_review", kind: "locate")),
        ("review with a label", reply("review", reason: "agent_review", label: "저장")),
        ("review with a place", reply("review", reason: "agent_review", frames: true)),
        ("review other reason", reply("review", reason: "agent_reviews")),
        ("card", reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                       amount: 15000, previous: 12000, row: 3, frames: true, number: 3)),
    ]
    for (name, ending) in endings {
        let (h, c, log) = routed()
        _ = c.routeReturn(general)
        h.channel.reply(ending)
        c.routeRender()
        log.flush()
        check(log.automatic.isEmpty && log.pending.isEmpty, "\(name): not routed")
        check(h.session.pendingReview == nil, "\(name): nothing reviewable")
        check(sentConfirms(h) == 0, "\(name): nothing confirmed")
        c.close()
    }
    // A review frame before any final (a partial's moment) is a protocol error.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        h.session.pressBegan()
        h.speech.receive?(.listening)
        h.speech.receive?(.partial(general))
        h.channel.reply(agentFrame)
        log.flush()
        check(h.session.notice == .protocolError && log.automatic.isEmpty && log.pending.isEmpty, "no review of a partial")
        check(rendered(h, c), "partial case rendered by a live controller")
        check(sentFinals(h).isEmpty, "a partial is never sent as a final")
    }
    // Words taken back while speaking never go on.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        speak(h, partial: "메일 보내지 마", final: "메일 보내 줘")
        h.channel.reply(agentFrame)
        log.flush()
        check(h.session.notice == .voiceDoubt(.lostWords) && log.automatic.isEmpty && log.pending.isEmpty,
              "lost negation: no review")
        check(rendered(h, c), "lost negation rendered by a live controller")
        speak(h, partial: "메일 보내지 마", final: "메일 보내 줘")
        h.channel.reply(reply("held", reason: "unsupported_intent"))
        log.flush()
        check(h.session.notice == .held("unsupported_intent") && log.automatic.isEmpty && log.pending.isEmpty,
              "lost negation on a hold: no review")
        check(rendered(h, c), "lost negation on a hold rendered by a live controller")
        // Positive control in the same rig: a clean spoken request still routes.
        speak(h, partial: "이 페이지를", final: "이 페이지를 요약해 줘")
        h.channel.reply(agentFrame)
        log.flush()
        check(log.texts == ["이 페이지를 요약해 줘"], "a clean request after them routes")
    }
    // A whole spoken stop word stops here: nothing sent, nothing routed.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        speak(h, partial: "멈춰", final: "멈춰")
        c.routeRender()
        log.flush()
        check(h.session.notice == .stopped && sentFinals(h).isEmpty, "spoken stop ends locally")
        check(log.automatic.isEmpty && log.pending.isEmpty && rendered(h, c), "spoken stop: not routed")
        h.channel.replyInFinal = agentFrame
        _ = c.routeReturn("멈춰 버튼 눌러 줘")
        log.flush()
        check(log.texts == ["멈춰 버튼 눌러 줘"], "a request merely containing the stop word routes")
    }
    // An unverified earlier result keeps a long final refused.
    do {
        let (h, c, log) = routed()
        defer { c.close() }
        h.sent()
        h.channel.reply(reply("unknown", reason: "ok"))
        check(h.session.unresolvedNotice == .unknown, "earlier result unverified")
        h.session.submit(String(repeating: "다", count: 300))
        log.flush()
        check(h.session.notice == .tooLong && log.automatic.isEmpty && log.pending.isEmpty,
              "no long review over an unverified result")
        check(c.routeShownNotice.contains("200자") && !c.routeShownNotice.contains("2,000자"),
              "refused at the real 200자 bound: \(c.routeShownNotice)")
    }
    // Without the automatic hook: nothing is scheduled; the manual button takes the new state.
    do {
        let (h, c, log) = routed(automatic: false)
        defer { c.close() }
        _ = c.routeReturn(general)
        h.channel.reply(agentFrame)
        check(log.pending.isEmpty, "no automatic route without its hook")
        check(c.routeShownNotice.contains("에서 검토하세요"), "manual handoff named: \(c.routeShownNotice)")
        check(c.routeAgentTitle == "에이전트로 보내기…", "button offers the reviewed final")
        c.routePressAgent()
        check(log.manual == [general] && log.automatic.isEmpty, "manual button hands over the review")
    }
    // Without any hook: long text refused as before; a review still ends neutrally.
    do {
        let (h, c, log) = routed(automatic: false, manual: false)
        defer { c.close() }
        check(!h.session.offersAgentReview, "no hook, no review offer")
        check(c.routeShownNotice == LiveNotice.ready.text, "plain idle line without hooks")
        check(c.routeTypingHelp.contains("200자까지"), "typing help keeps the local 200자 bound without hooks")
        check(c.routeReturn(String(repeating: "라", count: 300)), "Return handled for long text without hooks")
        check(h.session.notice == .tooLong && begins(h) == 0, "long text refused without hooks")
        check(c.routeShownNotice == LiveNotice.tooLong.text && c.routeShownNotice.contains("200자"),
              "refusal keeps the local 200자 words without hooks: \(c.routeShownNotice)")
        h.session.submit(String(repeating: "라", count: 300))
        check(h.session.notice == .tooLong && begins(h) == 0, "long text submitted directly refused without hooks")
        _ = c.routeReturn(general)
        h.channel.reply(agentFrame)
        check(h.session.notice == .agentReview && log.pending.isEmpty, "review ends neutrally, nothing routed")
    }
}

@MainActor func staleChecks() {
    /// One scheduled route, then `change` before it runs.
    func scheduled(_ name: String, _ change: (Harness, LiveController) -> Void) {
        let (h, c, log) = routed()
        _ = c.routeReturn(general)
        h.channel.reply(agentFrame)
        check(log.pending.count == 1, "\(name): scheduled")
        change(h, c)
        log.flush()
        check(log.automatic.isEmpty, "\(name): stale route dropped")
        check(sentConfirms(h) == 0, "\(name): nothing confirmed")
        c.close()
    }
    scheduled("typed over") { _, c in c.routeType("다른 요청") }
    scheduled("typed then cleared") { _, c in c.routeType("다"); c.routeType("") }
    scheduled("stop") { _, c in c.routeStop() }
    scheduled("typed stop word") { _, c in _ = c.routeReturn("멈춰") }
    scheduled("repin") { _, c in c.routeRepin() }
    scheduled("close") { _, c in c.close() }
    scheduled("new press") { h, _ in h.session.pressBegan() }
    scheduled("new final") { _, c in _ = c.routeReturn("저장 버튼 어디야?") }
    scheduled("agent busy") { _, c in c.isAgentBusy = { true } }
    scheduled("takeover") { h, _ in h.session.externalTakeover(); h.session.runtimeStopAll(); h.session.spaceChanged() }
    scheduled("app changed") { h, _ in h.session.appActivated(pid: 5) }
    scheduled("window changed") { h, _ in h.target = routeWindow(78) }
    scheduled("window gone") { h, _ in h.target = .failure(.noWindow) }
    scheduled("suspended") { h, _ in h.session.suspended() }
    // A changed window found at the route drops the target too.
    do {
        let (h, c, log) = routed()
        _ = c.routeReturn(general)
        h.channel.reply(agentFrame)
        h.target = routeWindow(78)
        log.flush()
        check(h.session.target == nil && h.session.targetIssue == .changed && log.automatic.isEmpty,
              "changed window: dropped, not routed")
        c.close()
    }
    // A route refused for a busy agent panel is not retried; the button stays.
    do {
        let (h, c, log) = routed()
        _ = c.routeReturn(general)
        h.channel.reply(agentFrame)
        c.isAgentBusy = { true }
        log.flush()
        c.isAgentBusy = nil
        c.routeRender()
        log.flush()
        check(log.automatic.isEmpty && log.pending.isEmpty, "busy agent: not routed, not retried")
        c.routePressAgent()
        check(log.manual == [general], "manual button still offers it")
        c.close()
    }
}

// MARK: Typed words handed to the agent panel by hand

/// What a hand-off of typed words would carry: the words and, only for the
/// exact pinned window, that window re-read now.
@MainActor final class TypedLog {
    var taken: [(draft: String, target: LiveTarget?)] = []
    var begun = 0
    var ended = 0
}

/// A pinned, open (offscreen) panel whose agent hook asks for the typed
/// request the way the menu app's openAgent does, and records the answer.
@MainActor func typedRig(released: Bool = false) -> (Harness, LiveController, RouteLog, TypedLog, LivePanelWindow) {
    let h = Harness()
    h.target = routeWindow()
    let log = RouteLog()
    let typed = TypedLog()
    let c = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
    c.onAgentRequest = { [weak c] draft in
        log.manual.append(draft)
        typed.taken.append((draft: draft, target: c?.takeTypedAgentRequest(draft, menu: false)))
    }
    c.onAutomaticAgentReview = { text, target in log.automatic.append((text: text, target: target)) }
    c.onBeginWindowCheck = { _ in typed.begun += 1 }
    c.onEndWindowCheck = { typed.ended += 1 }
    c.deferReview = { action in log.pending.append(action) }
    let panel = c.routeMount(h.session)
    h.session.pin()
    c.routeShown(true)
    return (h, c, log, typed, panel)
}

/// Nothing ran locally: no directive, final, confirm or microphone start.
@MainActor func untouched(_ h: Harness) -> Bool {
    begins(h) == 0 && sentFinals(h).isEmpty && sentConfirms(h) == 0 && !h.speech.log.contains("start")
}

@MainActor func typedAgentChecks() {
    // Same exact window: the typed words go with that window, re-read now.
    for phrase in ["저장 버튼 눌러 줘", "이 페이지를 요약해 줘"] {
        let (h, c, log, typed, _) = typedRig()
        c.routeType(phrase)
        check(c.routeAgentHelp == LiveController.typedAgentHelp, "\(phrase): typed help shown: \(c.routeAgentHelp)")
        c.routePressAgent()
        check(typed.taken.count == 1 && typed.taken[0].draft == phrase, "\(phrase): typed words handed whole")
        check(typed.taken.first?.target?.windowID == 77 && typed.taken.first?.target?.bundle == "com.example.Sheet",
              "\(phrase): with the exact pinned window")
        check(untouched(h) && log.automatic.isEmpty && log.pending.isEmpty, "\(phrase): nothing run, sent or routed")
        check(h.session.target?.windowID == 77 && h.session.phase == .idle && !h.session.isBusy,
              "\(phrase): the pin and phase stay as they were")
        check(typed.begun == 0 && typed.ended == 0, "\(phrase): no check begun or ended by the take")
        check(h.session.notice == .ready && h.session.targetIssue == nil, "\(phrase): the session notice stays ready")
        check(c.routeDraft == phrase, "\(phrase): the field is left for the app's own close")
        c.close()
    }
    // The menu takes the same words through agentHandoff.
    do {
        let (h, c, _, _, _) = typedRig()
        c.routeType("이 페이지를 요약해 줘")
        let handed = c.agentHandoff() ?? ""
        check(handed == "이 페이지를 요약해 줘", "menu hand-off takes the typed words")
        check(c.takeTypedAgentRequest(handed, menu: true)?.windowID == 77, "menu: exact window")
        check(c.takeTypedAgentRequest(handed, menu: false) == nil, "not the menu and no press: nothing")
        check(c.takeTypedAgentRequest("다른 글", menu: true) == nil, "other words than the field: nothing")
        check(c.takeTypedAgentRequest(handed + " ", menu: true) == nil, "not exactly the field: nothing")
        check(untouched(h), "menu: nothing run")
        c.close()
    }
    // A home draft (Live's field blank) never gets the window.
    do {
        let (h, c, _, _, _) = typedRig()
        check(c.takeTypedAgentRequest("이 페이지를 요약해 줘", menu: false) == nil, "home draft: nothing")
        check(c.takeTypedAgentRequest("", menu: true) == nil, "agent-only open: nothing")
        c.routeType("   ")
        check(c.takeTypedAgentRequest("   ", menu: true) == nil, "blank typed words: nothing")
        check(untouched(h), "home draft: nothing run")
        c.close()
    }
    // A changed, lost or ambiguous window: the words go as a plain draft.
    let moved: [(String, Result<LiveTarget, LiveTargetIssue>)] = [
        ("changed", routeWindow(78)), ("lost", .failure(.noWindow)), ("covered", .failure(.covered)),
    ]
    for (name, now) in moved {
        let (h, c, log, typed, _) = typedRig()
        c.routeType("저장 버튼 눌러 줘")
        c.routeMarkCheck(routeWindow().successTarget)
        h.target = now
        c.routePressAgent()
        check(log.manual == ["저장 버튼 눌러 줘"] && typed.taken.count == 1 && typed.taken[0].target == nil,
              "\(name) window: words kept, no window")
        check(typed.ended == 0 && c.routeChecking, "\(name) window: the take leaves the old check to the close")
        check(untouched(h) && log.automatic.isEmpty, "\(name) window: nothing run")
        c.close()
        check(typed.ended == 1 && !c.routeChecking, "\(name) window: the close ends the old check")
    }
    // A check still marked from an earlier directive ends before the review, once.
    do {
        let (h, c, _, typed, _) = typedRig()
        c.routeType("이 페이지를 요약해 줘")
        c.routeMarkCheck(routeWindow().successTarget)
        check(c.routeChecking && typed.ended == 0, "an older check is still marked")
        c.routePressAgent()
        check(typed.taken.first?.target?.windowID == 77, "marked check: exact window")
        check(typed.ended == 1 && !c.routeChecking && typed.begun == 0, "the stale check ended, none begun here")
        c.close()
        check(typed.ended == 1, "the close never ends a check begun afterwards for the review")
        check(untouched(h), "stale check: nothing run")
    }
    // Not on screen, or speech provenance set: nothing.
    do {
        let (h, c, _, typed, _) = typedRig()
        c.routeType("저장 버튼 눌러 줘")
        c.routeShown(false)
        c.routePressAgent()
        check(typed.taken.count == 1 && typed.taken[0].target == nil, "hidden panel: no window")
        c.routeShown(true)
        c.routeReleased(true)
        check(c.takeTypedAgentRequest("저장 버튼 눌러 줘", menu: true) == nil, "released speech flag: nothing")
        c.routeReleased(false)
        check(c.takeTypedAgentRequest("저장 버튼 눌러 줘", menu: true)?.windowID == 77, "positive control after them")
        check(untouched(h), "hidden or flagged: nothing run")
        c.close()
    }
    // Busy, a card, an unverified result, a busy agent panel or no pin: nothing.
    do {
        let (h, c, _, _, _) = typedRig()
        c.routeType("저장 버튼 눌러 줘")
        c.isAgentBusy = { true }
        check(c.takeTypedAgentRequest("저장 버튼 눌러 줘", menu: true) == nil, "busy agent panel: nothing")
        c.isAgentBusy = nil
        h.session.pressBegan()
        check(c.takeTypedAgentRequest("저장 버튼 눌러 줘", menu: true) == nil, "press in flight: nothing")
        h.session.stop()
        c.close()
    }
    do {
        let (h, c, _, _, _) = typedRig()
        h.sent()
        h.channel.reply(reply("unknown", reason: "ok"))
        check(h.session.unresolvedNotice == .unknown, "earlier result unverified")
        c.routeType("저장 버튼 눌러 줘")
        check(c.takeTypedAgentRequest("저장 버튼 눌러 줘", menu: true) == nil, "unverified result: nothing")
        check(h.session.typedPinnedWindow() == nil, "session: nothing over an unverified result")
        c.close()
    }
    do {
        let (h, c, _, _, _) = typedRig()
        h.target = .failure(.noWindow)
        h.session.pin()
        c.routeType("저장 버튼 눌러 줘")
        check(c.takeTypedAgentRequest("저장 버튼 눌러 줘", menu: true) == nil, "no pin: nothing")
        c.close()
        check(h.session.typedPinnedWindow() == nil, "closed: no pin to re-read")
    }
    // A held final, never typed words, is never taken as typed.
    do {
        let (h, c, log, typed, _) = typedRig()
        c.onAutomaticAgentReview = nil
        _ = c.routeReturn("이 페이지를 요약해 줘")
        h.channel.reply(agentFrame)
        check(c.routeDraft.isEmpty && c.agentHandoff() == "이 페이지를 요약해 줘", "held final offered")
        c.routePressAgent()
        check(log.manual == ["이 페이지를 요약해 줘"] && typed.taken.first?.target == nil, "held final: no typed window")
        check(sentConfirms(h) == 0, "held final: nothing confirmed")
        c.close()
    }
    // Input-method text still composing: nothing until it is committed.
    do {
        let (h, c, _, _, panel) = typedRig()
        if c.routeCompose(panel, committed: "저장 버튼 눌러 ", marked: "줘") {
            check(c.agentHandoff() == nil, "composing: the menu takes nothing")
            check(c.takeTypedAgentRequest(c.routeDraft, menu: true) == nil, "composing: nothing")
            c.routeCommit()
            let committed = c.routeDraft
            check(!committed.isEmpty && c.takeTypedAgentRequest(committed, menu: true)?.windowID == 77,
                  "committed: exact window")
        } else {
            check(false, "an offscreen field editor with marked text")
        }
        check(untouched(h), "composing: nothing run")
        c.close()
    }
    // Typed by hand never carries released-speech provenance, and the read is read-only.
    do {
        let (h, c, _, _, _) = typedRig()
        var sawReleased = true
        c.onAgentRequest = { [weak c] draft in
            sawReleased = c?.routingReleasedSpeech ?? true
            _ = c?.takeTypedAgentRequest(draft, menu: false)
        }
        c.routeType("이 페이지를 요약해 줘")
        c.routePressAgent()
        check(!sawReleased, "typed hand-off is never released speech")
        h.target = routeWindow(78)
        check(h.session.typedPinnedWindow() == nil && h.session.target?.windowID == 77 && h.session.targetIssue == nil,
              "a changed window read leaves the pin as it was")
        check(untouched(h), "provenance: nothing run")
        c.close()
    }
}

// MARK: Manual switch to the agent panel (menu, home) over open Live

/// A visible panel that holds what the switch could not take stays as it is:
/// only brought forward (offscreen: nothing ordered), never re-pinned, shown,
/// closed or cleared. A hidden or never-shown controller never holds.
@MainActor func agentSwitchChecks() {
    // The one rule, from the hand-off and the field.
    let rule: [(String?, String, Bool, Bool, String)] = [
        (nil, "", false, true, "nothing may go: kept"),
        (nil, "", true, true, "nothing may go, home draft: kept"),
        ("", "", false, false, "empty: the switch goes on"),
        ("", "", true, false, "empty, home draft: goes on"),
        ("", "   ", false, false, "blank field: goes on"),
        ("저장 버튼 눌러 줘", "저장 버튼 눌러 줘", false, false, "typed words handed: goes on"),
        ("저장 버튼 눌러 줘", "저장 버튼 눌러 줘", true, true, "typed words, home draft would replace: kept"),
        ("", "저장 버튼 눌러 줘", false, true, "words the hand-off would drop: kept"),
        ("요약해 줘", "", false, false, "held final handed: goes on"),
        ("요약해 줘", "", true, true, "held final, home draft would replace: kept"),
    ]
    for (handoff, field, replacing, kept, name) in rule {
        check(LiveController.keepsForAgentSwitch(handoff: handoff, field: field, replacing: replacing) == kept,
              "switch rule: \(name)")
    }
    // A controller never shown holds nothing.
    do {
        let c = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
        check(!c.holdsForAgentSwitch(replacing: true) && !c.keepForAgentSwitch(), "never shown: never blocks")
    }
    // Empty pinned panel: the menu switch goes on; the notice is untouched.
    do {
        let (h, c, _, _, _) = typedRig()
        let before = c.routeShownNotice
        check(!c.keepForAgentSwitch() && !c.holdsForAgentSwitch(replacing: true), "empty: menu and home go on")
        check(c.routeShownNotice == before, "empty: notice unchanged")
        check(untouched(h), "empty: nothing run")
        c.close()
    }
    // Typed words for the pinned window: the menu takes them; a home draft is refused.
    do {
        let (h, c, _, _, _) = typedRig()
        c.routeType("저장 버튼 눌러 줘")
        check(!c.keepForAgentSwitch(), "typed and pinned: the menu switch takes them")
        check(c.holdsForAgentSwitch(replacing: true), "typed and pinned: a home draft would replace them")
        check(untouched(h), "typed: nothing run")
        c.close()
    }
    // Words in the field after the pin was lost: kept, front only, no re-pin.
    do {
        let (h, c, log, typed, _) = typedRig()
        c.routeType("저장 버튼 눌러 줘")
        h.target = .failure(.noWindow)
        h.session.pin()
        check(h.session.target == nil && !c.routeFieldEnabled && c.routeDraft == "저장 버튼 눌러 줘",
              "lost pin: words still in a disabled field")
        check(c.agentHandoff() == "", "lost pin: the hand-off would carry nothing")
        h.target = routeWindow(78)
        let epoch = c.routeShowEpoch
        let issue = h.session.targetIssue
        check(c.keepForAgentSwitch(), "lost pin: the menu switch keeps the panel")
        check(c.routeDraft == "저장 버튼 눌러 줘", "lost pin: words kept")
        check(c.routeShownNotice == LiveController.agentSwitchKept, "lost pin: says why")
        check(c.routeShowEpoch == epoch && h.session.target == nil && h.session.targetIssue == issue,
              "lost pin: no show, close or re-pin")
        check(log.manual.isEmpty && typed.begun == 0 && typed.ended == 0 && untouched(h),
              "lost pin: nothing handed, checked, run or sent")
        // Hidden afterwards: the same words never block.
        c.routeShown(false)
        check(!c.keepForAgentSwitch() && !c.holdsForAgentSwitch(replacing: true), "lost pin hidden: never blocks")
        c.close()
    }
    // An unverified result: kept even with an empty field; hidden or closed never blocks.
    do {
        let (h, c, _, _, _) = typedRig()
        h.sent()
        // h.sent() itself issues the one fake confirm; nothing after it may add another.
        let baseConfirms = sentConfirms(h)
        check(baseConfirms == 1, "unverified: the send's own confirm is the baseline (\(baseConfirms))")
        h.channel.reply(reply("unknown", reason: "ok"))
        check(h.session.unresolvedNotice == .unknown && c.agentHandoff() == nil, "unverified: nothing may go")
        let epoch = c.routeShowEpoch
        let pinned = h.session.target
        h.target = routeWindow(78)
        check(c.keepForAgentSwitch() && c.routeShowEpoch == epoch, "unverified: kept, no show or close")
        check(h.session.unresolvedNotice == .unknown && h.session.target == pinned, "unverified: result and pin stay")
        check(sentConfirms(h) == baseConfirms, "unverified: nothing confirmed")
        c.close()
        c.routeShown(false)
        check(h.session.unresolvedNotice == .unknown, "closed: the result is still unresolved")
        check(!c.keepForAgentSwitch() && !c.holdsForAgentSwitch(replacing: true), "closed and hidden: never blocks")
        check(sentConfirms(h) == baseConfirms, "closed and hidden: still nothing confirmed")
    }
    // Input-method text composing: kept with its composition; committed, the switch goes on.
    do {
        let (h, c, _, _, panel) = typedRig()
        if c.routeCompose(panel, committed: "저장 버튼 눌러 ", marked: "줘") {
            let draft = c.routeDraft
            let epoch = c.routeShowEpoch
            check(c.keepForAgentSwitch(), "composing: kept")
            check(c.routeComposing && c.routeDraft == draft && c.routeShowEpoch == epoch,
                  "composing: composition and words untouched, no show or close")
            check(c.routeShownNotice == LiveController.agentSwitchKept, "composing: says why")
            c.routeCommit()
            check(!c.keepForAgentSwitch(), "committed: the menu switch takes the words")
        } else {
            check(false, "an offscreen field editor with marked text (switch)")
        }
        check(untouched(h), "composing switch: nothing run")
        c.close()
    }
    // A held final: the menu hands it; a home draft is refused.
    do {
        let (h, c, _, _, _) = typedRig()
        c.onAutomaticAgentReview = nil
        _ = c.routeReturn("이 페이지를 요약해 줘")
        h.channel.reply(agentFrame)
        check(c.agentHandoff() == "이 페이지를 요약해 줘", "held final offered (switch)")
        check(!c.keepForAgentSwitch(), "held final: the menu switch hands it")
        check(c.holdsForAgentSwitch(replacing: true), "held final: a home draft would replace it")
        c.close()
    }
    // Work in flight: held, the notice left to the work.
    do {
        let (h, c, _, _, _) = typedRig()
        h.session.pressBegan()
        let before = c.routeShownNotice
        check(c.holdsForAgentSwitch(replacing: false) && c.keepForAgentSwitch(), "press in flight: held")
        check(c.routeShownNotice == before, "press in flight: notice left to the work")
        h.session.stop()
        c.close()
    }
}

extension Result where Success == LiveTarget {
    var successTarget: LiveTarget {
        if case .success(let target) = self { return target }
        fatalError("fixture target")
    }
}

// MARK: Run

@MainActor func autoRouteRun() -> Int32 {
    // Needs a logged-in GUI session for AppKit views; nothing is shown.
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)
    routedChecks()
    refusedChecks()
    staleChecks()
    typedAgentChecks()
    agentSwitchChecks()
    check(!app.windows.contains(where: \.isVisible), "no window became visible")
    check(app.activationPolicy() == .prohibited, "activation policy unchanged")
    if failures == 0 { print("live-auto-route-pass") } else { print("\(failures) failures") }
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { autoRouteRun() })
