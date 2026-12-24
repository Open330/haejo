// Offscreen checks of the Live panel's keyboard stops and VoiceOver
// announcements. Test only.
//
// tests/test_live_accessibility.py builds this in a temporary folder:
//   * the part above "@@ main" is appended to a temporary copy of
//     setup/LiveController.swift, so it reaches the controller's private
//     state without any production hook beyond the announcement sink;
//   * the part below is main.swift, placed after the stubs and Harness taken
//     from tests/fixtures/live_controller_check.swift (everything before its
//     `@MainActor func run()`).
//
// The panel is built but never ordered on screen. The activation policy is
// .prohibited. No event is posted, no monitor is installed, no window list is
// read, nothing is spoken (every announcement goes to an in-memory recorder)
// and no microphone is opened. Key events are created with NSEvent.keyEvent
// and only handed to a pure check. Every target, transcript and reply is
// synthetic.

// MARK: Companion (same file as LiveController)

extension LiveController {
    /// The real panel around an injected session, announcements recorded. Never shown.
    func a11yMount(_ session: LiveSession,
                   sink: @escaping @MainActor (String, NSAccessibilityPriorityLevel) -> Void) -> LivePanelWindow {
        self.session = session
        session.onChange = { [weak self] in self?.render() }
        let built = panel ?? makePanel()
        announcementSink = sink
        render()
        return built
    }

    /// What render's own hook does, as if the panel were on screen.
    func a11yNoteVisible() {
        guard let session else { return }
        noteAccessibilityState(Self.accessibilityState(session, checkResult: Self.asksResultCheck(session)), visible: true)
    }

    var a11ySpoken: String? { spokenState }
    var a11yPanel: LivePanelWindow? { panel }
    var a11yField: NSTextField { field }
    var a11ySuggestions: [NSButton] { suggestButtons }
    var a11yCancel: NSButton { cardCancel }
    var a11yStop: NSButton { stopButton }
    var a11yRepin: NSButton { repinButton }
    var a11yConfirm: LiveConfirmControl { confirmControl }
    var a11yHold: LiveHoldControl { holdControl }
    var a11yObservers: Int { keyTraversalObservers.count }
    static var a11yStopSelector: Selector { #selector(stopButtonPressed) }
    static func a11yIsKeyRepeat(_ event: NSEvent) -> Bool { isKeyRepeat(event) }
    /// The stop button's own action, outside any event (as AX press or a test calls it).
    func a11yStopButtonPressed() { stopButtonPressed() }
    func a11yCancelPressed() { cardCancelPressed() }
    func a11yRepinPressed() { repinPressed() }
    func a11yClosePressed() { closePressed() }

    /// The header's close button, found by its action.
    var a11yClose: NSButton? {
        func find(_ view: NSView) -> NSButton? {
            if let button = view as? NSButton, button.action == #selector(closePressed) { return button }
            for sub in view.subviews { if let found = find(sub) { return found } }
            return nil
        }
        return panel?.contentView.flatMap(find)
    }
}

// @@ main

// MARK: Helpers

/// Witness of LiveOverlayDriving.showMarks for the stub: draws every number asked.
extension LiveOverlay {
    @discardableResult
    func showMarks(windowID: CGWindowID, pid: pid_t, windowFrame: CGRect, marks: [[Int]]) -> [Int] { marks.map { $0[0] } }
}

@MainActor final class Spoken {
    var items: [(text: String, priority: NSAccessibilityPriorityLevel)] = []
    var texts: [String] { items.map(\.text) }
}

@MainActor func a11yTarget() -> Result<LiveTarget, LiveTargetIssue> {
    // A pid no process can have, so no real app's icon or state is read.
    .success(LiveTarget(bundle: "com.example.Sheet", pid: pid_t(Int32.max), windowID: 77,
                        frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet"))
}

@MainActor func mounted() -> (Harness, LiveController, Spoken) {
    let h = Harness()
    h.target = a11yTarget()
    let spoken = Spoken()
    let controller = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
    _ = controller.a11yMount(h.session) { text, priority in spoken.items.append((text, priority)) }
    return (h, controller, spoken)
}

@MainActor func confirmsSent(_ h: Harness) -> Int { h.channel.log.filter { $0.hasPrefix("confirm") }.count }

/// Nothing VoiceOver hears names a value, a transcript, the bundle or the window.
@MainActor func quiet(_ spoken: Spoken, _ name: String, line: Int = #line) {
    for text in spoken.texts {
        for secret in ["15000", "15,000", "12,000", "12000", Harness.spoken, "com.example", "Sheet", "77", "ab" + "ab"] {
            check(!text.contains(secret), "\(name): announcement free of \(secret)", line: line)
        }
    }
}

func keyEvent(_ type: NSEvent.EventType, repeated: Bool, code: UInt16 = 49) -> NSEvent {
    NSEvent.keyEvent(with: type, location: .zero, modifierFlags: [], timestamp: 0, windowNumber: 0, context: nil,
                     characters: " ", charactersIgnoringModifiers: " ", isARepeat: repeated, keyCode: code)!
}

// MARK: Keyboard stops

@MainActor func keyboardChecks() {
    let (h, c, _) = mounted()
    guard let close = c.a11yClose else { return check(false, "close button missing") }
    let buttons = c.a11ySuggestions + [c.a11yCancel, c.a11yStop, c.a11yRepin, close]
    let safe: [NSView] = [c.a11yField] + buttons
    for (index, view) in safe.enumerated() {
        check(view.nextKeyView === safe[(index + 1) % safe.count], "tab order step \(index)")
    }
    // Walking the loop never reaches approve or talk.
    var walked: [NSView] = []
    var view: NSView? = c.a11yField
    for _ in 0..<12 { guard let current = view else { break }; walked.append(current); view = current.nextKeyView }
    for (name, forbidden) in [("confirm", c.a11yConfirm as NSView), ("hold", c.a11yHold)] {
        check(!walked.contains { $0 === forbidden }, "\(name) never in the tab loop")
    }
    // Safe buttons take focus only while the panel is key; never the others.
    func refusing() -> [Bool] { buttons.map(\.refusesFirstResponder) }
    check(refusing().allSatisfy { $0 }, "safe buttons refuse focus while the panel is not key")
    let panel = c.a11yPanel!
    check(c.a11yObservers == 2, "one key and one resign observer")
    NotificationCenter.default.post(name: NSWindow.didBecomeKeyNotification, object: panel)
    check(refusing().allSatisfy { !$0 }, "safe buttons join the tab order once the panel is key")
    for (name, button) in [("대상 지정", c.a11yRepin), ("닫기", close)] {
        check(walked.contains { $0 === button } && !button.refusesFirstResponder, "\(name) in safe loop while key")
        check(button.accessibilityLabel() == name && button.accessibilityHelp()?.isEmpty == false, "\(name) name and help")
    }
    check(!c.a11yConfirm.acceptsFirstResponder && !c.a11yHold.acceptsFirstResponder, "approve and talk never focusable")
    NotificationCenter.default.post(name: NSWindow.didResignKeyNotification, object: panel)
    check(refusing().allSatisfy { $0 }, "safe buttons leave the tab order when the panel resigns key")
    // A re-render of a panel that is not key keeps them out.
    NotificationCenter.default.post(name: NSWindow.didBecomeKeyNotification, object: panel)
    h.session.pin()
    check(refusing().allSatisfy { $0 }, "render follows the real key state")
    // Hidden controls are never key views: no card, no cancel stop.
    check(c.a11yCancel.isHiddenOrHasHiddenAncestor && !c.a11yCancel.canBecomeKeyView, "hidden cancel is no tab stop")

    // An armed card: keyboard, key equivalents and AX press never approve.
    h.card()
    h.advance(1)
    check(h.session.cardArmed && c.a11yConfirm.isEnabled, "card armed")
    check(!c.a11yCancel.isHiddenOrHasHiddenAncestor && c.a11yCancel.isEnabled && c.a11yStop.isHidden
          && !c.a11yStop.canBecomeKeyView, "only the card cancel stays reachable")
    check(c.a11yCancel.accessibilityLabel() == "취소" && c.a11yCancel.accessibilityHelp()?.contains("Esc") == true, "cancel help")
    check(!c.a11yConfirm.accessibilityPerformPress() && !c.a11yHold.accessibilityPerformPress(), "AX press refused")
    for code: UInt16 in [49, 36, 76] {
        check(!c.a11yConfirm.performKeyEquivalent(with: keyEvent(.keyDown, repeated: false, code: code)), "key \(code) refused")
    }
    check(confirmsSent(h) == 0 && h.session.phase == .confirming, "nothing approved by keys or AX")

    // Stop by its button: a held key's repeats are refused, a plain press stops.
    check(c.a11yStop.action == LiveController.a11yStopSelector && c.a11yStop.target === c, "stop routes through the repeat guard")
    check(LiveController.a11yIsKeyRepeat(keyEvent(.keyDown, repeated: true)), "held space repeat refused")
    check(LiveController.a11yIsKeyRepeat(keyEvent(.keyDown, repeated: true, code: 36)), "held return repeat refused")
    check(!LiveController.a11yIsKeyRepeat(keyEvent(.keyDown, repeated: false)), "first press passes")
    check(!LiveController.a11yIsKeyRepeat(keyEvent(.keyUp, repeated: false)), "release passes")
    let mouse = NSEvent.mouseEvent(with: .leftMouseUp, location: .zero, modifierFlags: [], timestamp: 0, windowNumber: 0,
                                   context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!
    check(!LiveController.a11yIsKeyRepeat(mouse), "pointer press passes")
    c.a11yCancelPressed()
    check(h.session.card == nil && confirmsSent(h) == 0 && h.session.notice == .stopped, "cancel closes the card, sends nothing")
    h.session.pressBegan()
    c.a11yStopButtonPressed()
    check(!h.session.isBusy && confirmsSent(h) == 0 && h.session.notice == .stopped, "stop ends listening, sends nothing")

    // Help names Esc only as a panel-key shortcut and never promises undo.
    let help = c.a11yStop.accessibilityHelp() ?? ""
    check(help.contains("Esc") && help.contains("키보드 초점") && help.contains("되돌리지 않아요"), "stop help accurate")
    check((c.a11yConfirm.accessibilityHelp() ?? "").contains("마우스"), "approve help says pointer only")
    check((c.a11yField.accessibilityHelp() ?? "").contains("마우스로만"), "field help says approve is pointer only")
    c.close()
}

@MainActor func recoveryChecks() {
    let (h, c, spoken) = mounted()
    for issue: LiveTargetIssue in [.noFrontApp, .ownApp, .notRegular, .invalidBundle, .noWindow, .covered, .tooSmall,
                                   .invalidGeometry, .changed, .gone, .spaceChanged, .appChanged, .expired] {
        h.target = .failure(issue)
        c.a11yRepinPressed()
        c.a11yNoteVisible()
        check(spoken.texts.last?.contains("‘대상 지정’") == true && spoken.items.last?.priority == .high,
              "\(issue) offers spoken recovery")
        check(!c.a11yField.isEnabled && !c.a11yHold.isEnabled, "\(issue) field and microphone off")
        for control in [c.a11yField as NSView, c.a11yHold, c.a11yRepin] {
            let help = control.accessibilityHelp() ?? ""
            check(help.contains("맨 앞") && help.contains("대상 지정") && !help.contains("스페이스")
                  && !help.contains("Return"), "\(issue) accessible target recovery: \(help)")
        }
    }
    h.target = a11yTarget()
    c.a11yRepinPressed()
    check(c.a11yHold.isEnabled && c.a11yField.isEnabled && h.session.notice == .ready, "repin enables input")
    check(!h.channel.log.contains { $0 != "cancel" } && !h.speech.log.contains("start"), "repin never starts a request")
    h.sent()
    check(c.a11yStop.accessibilityLabel() == "확인 중단" && c.a11yStop.accessibilityHelp()?.contains("결과 확인만") == true,
          "post-click stop clearly limited to waiting")
    c.a11yStopButtonPressed()
    c.a11yNoteVisible()
    check(h.session.notice == .uncertain && spoken.texts.last?.contains("이전 요청을 보낸 창") == true, "check previous window")
    check(c.a11yStop.accessibilityHelp()?.contains("안내와 입력만") == true, "clear explains its scope")
    c.a11yCancelPressed()
    c.a11yRepinPressed()
    check(h.session.notice == .uncertain && !c.a11yHold.filled && c.a11yHold.subdued, "no stale cancel or primary mic")
    c.a11yClosePressed()
    check(c.a11ySpoken == nil && h.session.target == nil, "close releases the target and resets the announcement")
    c.a11yRepinPressed()
    c.a11yNoteVisible()
    check(spoken.texts.suffix(2).allSatisfy { $0.contains("이전 요청을 보낸 창") }, "warning heard again on reopen")
    check(h.session.notice == .uncertain && confirmsSent(h) == 1, "close and repin keep the warning, never repeat")
    quiet(spoken, "recovery")
    c.close()
}

// MARK: Announcements

@MainActor func announcementChecks() {
    do {
        // Hidden panel: renders never speak and never use up a state.
        let (h, c, spoken) = mounted()
        h.card()
        h.advance(25)
        check(spoken.items.isEmpty && c.a11ySpoken == nil, "hidden panel says nothing")
        // Shown, only the state current then: the urgent countdown, once.
        c.a11yNoteVisible(); c.a11yNoteVisible()
        check(spoken.texts == ["확인 카드가 5초 뒤 취소돼요."], "only the current state, once: \(spoken.texts)")
        c.close()
    }
    do {
        // First heard 8 s into the card: the lifetime and the seconds really
        // left, said once; later renders stay quiet until the urgent mark.
        let (h, c, spoken) = mounted()
        h.card()
        h.advance(8)
        c.a11yNoteVisible()
        let late = spoken.texts.first ?? ""
        check(spoken.items.count == 1 && late.contains("승인 시간은 \(Int(LiveSession.cardLifetime))초")
              && late.contains("지금 22초 남았어요"), "late listener hears lifetime and time left: \(late)")
        for _ in 0..<5 { h.advance(1); c.a11yNoteVisible() }
        check(spoken.items.count == 1, "no per-second speech after a late start: \(spoken.texts)")
        c.close()
    }
    do {
        // Card, one urgent warning, expiry: three announcements over 31 renders.
        let (h, c, spoken) = mounted()
        c.a11yNoteVisible()
        check(spoken.items.isEmpty, "ready is silent")
        h.card()
        c.a11yNoteVisible()
        check(spoken.items.count == 1 && spoken.items[0].priority == .high, "new card announced at high priority")
        let first = spoken.texts.first ?? ""
        check(first.contains("확인 카드가 나왔어요") && first.contains("금액 입력 확인") && first.contains("마우스로만")
              && first.contains("승인 시간은 \(Int(LiveSession.cardLifetime))초이고, 지나면 취소돼요"),
              "card announcement says what, how and how long: \(first)")
        // Heard at once: the full lifetime is the time left, so no second figure.
        check(!first.contains("남았어요"), "fresh card names no separate time left: \(first)")
        // The card's own words say the lifetime too; its line counts what is left.
        check(h.session.card.map { $0.note.contains("승인 시간은 \(Int(LiveSession.cardLifetime))초예요") && !$0.note.contains("뒤 만료") } == true,
              "note names the lifetime, never a deadline of its own")
        for _ in 0..<40 { h.advance(1); c.a11yNoteVisible() }
        let urgent = spoken.texts.filter { $0.contains("초 뒤 취소돼요") }
        check(urgent == ["확인 카드가 10초 뒤 취소돼요."], "urgent once at 10 s: \(urgent)")
        check(h.session.notice == .expired && spoken.texts.last == LiveNotice.expired.text
              && spoken.items.last?.priority == .high, "expiry announced as a warning")
        check(spoken.items.count == 3, "no per-second speech: \(spoken.texts)")
        quiet(spoken, "card")
        c.close()
    }
    do {
        // Stop before approval; the same failure twice is said twice.
        let (h, c, spoken) = mounted()
        h.card(); c.a11yNoteVisible()
        h.session.stop(); c.a11yNoteVisible()
        check(spoken.texts.last == LiveNotice.stopped.text && spoken.items.last?.priority == .medium, "stop announced")
        h.card(); c.a11yNoteVisible()
        h.session.stop(); c.a11yNoteVisible(); c.a11yNoteVisible()
        check(spoken.texts.filter { $0 == LiveNotice.stopped.text }.count == 2, "each stop is its own transition")
        check(spoken.texts.filter { $0.contains("확인 카드가 나왔어요") }.count == 2, "each card is its own approval")
        quiet(spoken, "stop")
        c.close()
    }
    do {
        // Pressed, then stopped before any readback: unverified, short, high, once.
        let (h, c, spoken) = mounted()
        h.sent(); c.a11yNoteVisible()
        h.session.stop(); c.a11yNoteVisible(); h.advance(5); c.a11yNoteVisible()
        let unverified = spoken.texts.filter { $0.hasPrefix("결과를 확인하지 못했어요") }
        check(unverified.count == 1 && unverified[0].hasSuffix(LiveNotice.noResend), "unverified said once: \(spoken.texts)")
        check(spoken.items.last?.priority == .high, "unverified at high priority")
        check(!spoken.texts.contains { $0.contains("되돌렸") || $0.contains("취소했어요") }, "no undo claim after a press")
        quiet(spoken, "unverified")
        c.close()
    }
    do {
        // A newer input error is different from the prior, unresolved result.
        let (h, c, spoken) = mounted()
        h.sent()
        h.channel.reply(reply("unknown"))
        c.a11yNoteVisible()
        h.session.pressBegan()
        c.a11yNoteVisible()
        h.speech.receive?(.unavailable("released_early"))
        c.a11yNoteVisible(); c.a11yNoteVisible()
        let alert = spoken.texts.last ?? ""
        check(spoken.items.count == 2 && spoken.items.last?.priority == .high
              && alert.contains(LiveNotice.checkWindow) && alert.contains(LiveNotice.noResend)
              && alert.contains("버튼을 일찍 놓아 새 요청은 보내지 않았어요"),
              "previous result and new error announced once, without retry instructions")
        h.session.pressBegan()
        h.session.textEdited()
        c.a11yNoteVisible()
        check(spoken.texts.last?.contains("이전 요청을 취소") == false
              && spoken.texts.last?.contains(LiveNotice.checkWindow) == true, "editing never claims a reversal")
        c.a11yStopButtonPressed()
        c.a11yNoteVisible()
        check(spoken.texts.last == LiveNotice.stopped.text && h.session.unresolvedNotice == nil, "quiet clear ends warning")
        quiet(spoken, "follow-up")
        c.close()
    }
    do {
        // Verified result: its own notice, medium; the working wait stays silent.
        let (h, c, spoken) = mounted()
        h.sent(); c.a11yNoteVisible()
        let before = spoken.items.count
        h.advance(3); c.a11yNoteVisible(); h.advance(3); c.a11yNoteVisible()
        check(spoken.items.count == before, "working and its waited seconds are silent")
        h.channel.reply(reply("verified"))
        c.a11yNoteVisible(); c.a11yNoteVisible()
        check(h.session.notice == .verified && spoken.items.count == before + 1
              && spoken.texts.last == LiveNotice.verified.text && spoken.items.last?.priority == .medium, "done announced once")
        c.close()
    }
    do {
        // Survey: counts, numbers shown for 5 s, then a low-priority end.
        let (h, c, spoken) = mounted()
        h.session.pin()
        h.session.submit("버튼에 번호 붙여줘")
        var marked = LiveReply(state: "surveyed", reason: "survey_marked", kind: "survey", token: nil, label: nil, amount: nil,
                               previous: nil, row: nil, windowFrame: CGRect(x: 0, y: 0, width: 800, height: 600),
                               targetFrame: nil, number: nil)
        marked.surveyCounts = ["button": 4, "link": 0, "search": 0, "text": 0, "checkbox": 0, "radio": 0, "popup": 0]
        marked.surveyOrdered = ["button"]
        marked.markKind = "button"
        marked.marks = [[1, 10, 10, 80, 24], [2, 100, 10, 80, 24]]
        h.channel.reply(marked)
        c.a11yNoteVisible()
        if case .surveyMarked(_, let shown) = h.session.notice, !shown.isEmpty {
            check(spoken.texts.last?.hasSuffix("5초 동안 보여 줘요.") == true, "marks announced with their time")
            h.advance(6); c.a11yNoteVisible()
            check(spoken.texts.last == "번호 표시가 끝났어요." && spoken.items.last?.priority == .low, "marks end, low priority")
        } else {
            check(false, "survey reply did not mark: \(h.session.notice)")
        }
        c.close()
    }
    do {
        // Listening and partial captions are never announced.
        let (h, c, spoken) = mounted()
        h.session.pin(); c.a11yNoteVisible()
        h.session.pressBegan(); c.a11yNoteVisible()
        h.speech.receive?(.listening); c.a11yNoteVisible()
        h.speech.receive?(.partial("3번째 줄")); c.a11yNoteVisible()
        h.speech.receive?(.partial("3번째 줄 금액")); c.a11yNoteVisible()
        check(spoken.items.isEmpty, "talking is silent: \(spoken.texts)")
        c.close()
    }
}

// MARK: Run

@MainActor func a11yRun() -> Int32 {
    // Needs a logged-in GUI session for AppKit views; nothing is shown.
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)
    keyboardChecks()
    recoveryChecks()
    announcementChecks()
    check(!app.windows.contains(where: \.isVisible), "no window became visible")
    check(!app.windows.contains(where: \.isKeyWindow), "no window became key")
    check(app.activationPolicy() == .prohibited, "activation policy unchanged")
    if failures == 0 { print("live-accessibility-pass") } else { print("\(failures) failures") }
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { a11yRun() })
