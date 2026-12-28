// Offscreen checks of the person's own interventions on the Live panel:
// the approval press, space-to-talk, the hold control, stop and the menu
// reselect. Test only.
//
// tests/test_live_intervention.py builds this in a temporary folder:
//   * the part above "@@ main" is appended to a temporary copy of
//     setup/LiveController.swift, so it reaches the controller's private
//     state and handlers without any production hook;
//   * the part below is main.swift, placed after the stubs and Harness taken
//     from tests/fixtures/live_controller_check.swift (everything before its
//     `@MainActor func run()`).
//
// The panel is built but never ordered on screen. The app's activation policy
// is .prohibited; no event is posted, no monitor is installed, no target or
// window list is read and no microphone is opened. Mouse events are created
// with NSEvent.mouseEvent and handed straight to the controls. Every target,
// transcript and reply is synthetic.

// MARK: Companion (same file as LiveController)

extension LiveController {
    /// The real panel around an injected session. Never shown.
    func interventionMount(_ session: LiveSession) -> LivePanelWindow {
        self.session = session
        session.onChange = { [weak self] in self?.render() }
        let built = panel ?? makePanel()
        render()
        return built
    }

    var interventionConfirm: LiveConfirmControl { confirmControl }
    var interventionHold: LiveHoldControl { holdControl }
    var interventionCard: NSView { cardView }
    var interventionStop: NSButton { stopButton }
    var interventionCancel: NSButton { cardCancel }
    var interventionField: NSTextField { field }
    var interventionHint: String { keyHint.stringValue }
    var interventionKeyTalking: Bool { keyTalking }
    var interventionSpaceHeld: Bool { spaceHeld }
    func interventionPanelKey(_ key: Bool) { panelKeyChanged(key) }
    /// What swallowKey does once its own routing guards passed.
    func interventionBeginSpace() { beginSpaceTalk() }
    func interventionHeldSpace(up: Bool, repeated: Bool) -> Bool? { heldSpace(up: up, repeated: repeated) }
    func interventionStopPressed() { stopPressed() }
    func interventionButton(_ event: NSEvent) { handleStopButton(event) }
    func interventionEscape(_ event: NSEvent, editor: NSTextView? = nil) -> Bool { handleEscape(event, editor: editor) }
    var interventionBanner: Bool { !checkWindow.isHiddenOrHasHiddenAncestor && phaseChip.stringValue == "결과 미확인" }
    var interventionPrior: String { priorResult.stringValue }
    var interventionNotice: String { notice.stringValue }
    func interventionConfirmClicked() { confirmClicked() }
    func interventionRepin() { repinPressed() }
    var interventionDraft: String { field.stringValue }
    /// The first suggestion's own action, as its button sends it.
    func interventionSuggest() { suggestionPressed(suggestButtons[0]) }
    /// A keystroke's effect on the field: new text, then the delegate call.
    func interventionType(_ text: String) {
        field.stringValue = text
        controlTextDidChange(Notification(name: NSControl.textDidChangeNotification, object: field))
    }
    /// Return or Esc as the field editor reports them (no marked text).
    func interventionCommand(_ selector: Selector, editor: NSTextView? = nil) -> Bool {
        control(field, textView: editor ?? NSTextView(), doCommandBy: selector)
    }
}

// @@ main

// MARK: Helpers

let tokenA = String(repeating: "a1", count: 16)
let tokenB = String(repeating: "b2", count: 16)

@MainActor func interventionTarget() -> Result<LiveTarget, LiveTargetIssue> {
    // A pid no process can have, so no real app's icon or state is read.
    .success(LiveTarget(bundle: "com.example.Sheet", pid: pid_t(Int32.max), windowID: 77,
                        frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet"))
}

@MainActor func mounted() -> (Harness, LiveController) {
    let h = Harness()
    h.target = interventionTarget()
    let controller = LiveController(root: URL(fileURLWithPath: "/nonexistent"))
    _ = controller.interventionMount(h.session)
    return (h, controller)
}

/// Same steps as Harness.card, with the card's own token.
@MainActor func offer(_ h: Harness, token: String) {
    h.session.pin()
    h.session.pressBegan()
    h.speech.receive?(.listening)
    h.speech.receive?(.partial("3번째 줄 금액"))
    h.speech.receive?(.final(Harness.spoken))
    h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: token, label: "금액",
                          amount: 15000, previous: 12000, row: 3, frames: true, number: 3))
}

/// A synthetic pointer event at the control's centre, in window coordinates.
/// Handed to the control directly; never posted. The geometry is checked
/// the way the control reads it, so a miss is never mistaken for a refusal.
@MainActor func press(_ type: NSEvent.EventType, on view: NSView, clicks: Int = 1, outside: Bool = false,
                      line: Int = #line) -> NSEvent {
    view.window?.contentView?.layoutSubtreeIfNeeded()
    let local = outside ? NSPoint(x: view.bounds.maxX + 40, y: view.bounds.midY) : NSPoint(x: view.bounds.midX, y: view.bounds.midY)
    let point = view.window == nil ? local : view.convert(local, to: nil)
    let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [], timestamp: 0, windowNumber: 0,
                                   context: nil, eventNumber: 0, clickCount: clicks, pressure: 1)!
    let seen = view.convert(event.locationInWindow, from: nil)
    check(view.bounds.width > 0 && view.bounds.height > 0, "laid-out control has a size", line: line)
    check(view.bounds.contains(seen) != outside, "synthetic point lands \(outside ? "outside" : "inside")", line: line)
    return event
}

/// Synthetic source facts through the control's own test hook. The events
/// above are created in this process, so the production check rightly calls
/// them Haejo's own; each test says which source it means instead.
@MainActor final class SourceFacts {
    var haejo = false
    var asked = 0
    init(_ control: LiveConfirmControl) {
        control.isHaejoSourced = { [weak self] _ in
            guard let self else { return true }       // unknown counts as Haejo: refused
            self.asked += 1
            return self.haejo
        }
    }
}

/// Records every click the confirm control fires, with the card it was bound to.
@MainActor final class ClickLog {
    var keys: [UInt64?] = []
    init(_ control: LiveConfirmControl) {
        let original = control.onClick
        control.onClick = { [weak self, unowned control] in
            self?.keys.append(control.boundKey)
            original?()
        }
    }
}

@MainActor func confirmsSent(_ h: Harness) -> Int { h.channel.log.filter { $0.hasPrefix("confirm") }.count }
@MainActor func finals(_ h: Harness) -> Int { h.channel.log.filter { $0.hasPrefix("final") }.count }
@MainActor func finishes(_ h: Harness) -> Int { h.speech.log.filter { $0 == "finish" }.count }
@MainActor func listening(_ h: Harness) -> Bool { h.session.phase == .preparing || h.session.phase == .listening }

// MARK: Approval press

@MainActor func approvalChecks() {
    // The production source check refuses what this process synthesizes,
    // including the test events below; the mounted control does too.
    do {
        let (h, c) = mounted()
        let control = c.interventionConfirm
        let log = ClickLog(control)
        offer(h, token: tokenA); h.advance(1)
        let own = press(.leftMouseDown, on: control)
        check(LiveEventSource.isHaejo(own), "own synthetic event is Haejo-sourced for the real check")
        control.mouseDown(with: own)
        check(control.isEnabled && !control.isPressed, "real check refuses an own-process down on an armed card")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty, "real check: no click")
        // Same card, explicit facts: Haejo-sourced down or up refused, system pair clicks.
        let sources = SourceFacts(control)
        sources.haejo = true
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(!control.isPressed && sources.asked == 1, "Haejo-sourced down refused")
        sources.haejo = false
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "system-sourced down on armed card is a press")
        sources.haejo = true
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty && !control.isPressed, "Haejo-sourced up refused")
        sources.haejo = false
        control.mouseDown(with: press(.leftMouseDown, on: control))
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.count == 1 && log.keys.first == h.session.approvalID, "system click on the armed card")
        check(confirmsSent(h) == 0, "a control click alone sends no confirm")
        c.close()
    }

    // Down on A, A expires, B is offered and armed, up: B never fires.
    do {
        let (h, c) = mounted()
        let control = c.interventionConfirm
        let log = ClickLog(control)
        let sources = SourceFacts(control)
        check(!control.isEnabled && control.boundKey == nil, "no card: unarmed and unbound")
        offer(h, token: tokenA)
        check(h.session.card != nil, "card A offered")
        check(!control.isEnabled && control.boundKey == nil, "card A shown but not armed")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(!control.isPressed, "down before arming is not a press")
        h.advance(1)
        guard h.session.card != nil, let keyA = h.session.approvalID else { return check(false, "card A armed") }
        check(control.isEnabled && control.boundKey == keyA, "armed for card A")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty, "down before arming never clicks once armed")

        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "down on armed A is a press")
        h.advance(30)
        check(h.session.card == nil, "card A expired")
        check(!control.isPressed && !control.isEnabled && control.boundKey == nil, "expiry ends the press on A")
        offer(h, token: tokenB)
        h.advance(1)
        guard h.session.card != nil, let keyB = h.session.approvalID else { return check(false, "card B armed") }
        check(keyB != keyA, "card B has its own session identity")
        check(control.isEnabled && control.boundKey == keyB, "armed for card B")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty, "a down on A never fires B after expiry")
        check(!control.isPressed, "stale up leaves nothing pressed")

        // A fresh press on B is one click bound to B.
        control.mouseDown(with: press(.leftMouseDown, on: control))
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys == [keyB], "a deliberate click on B binds to B")
        // Without a real left mouse-up delivered to the panel nothing is sent.
        check(confirmsSent(h) == 0, "no confirm without a real pointer event")
        c.interventionConfirmClicked()
        check(confirmsSent(h) == 0, "the handler alone never confirms")
        check(sources.asked > 0, "source facts consulted")
        c.close()
    }

    // Down on A, the card is hidden by stop, B is armed, up: nothing.
    do {
        let (h, c) = mounted()
        let control = c.interventionConfirm
        let log = ClickLog(control)
        let sources = SourceFacts(control)
        offer(h, token: tokenA); h.advance(1)
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed && sources.asked == 1, "pressed on A")
        c.interventionStopPressed()
        check(h.session.card == nil && c.interventionCard.isHidden, "stop hides the card")
        check(!control.isPressed && control.boundKey == nil, "stop ends the press")
        offer(h, token: tokenB); h.advance(1)
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty, "a down on A never fires B after hide")
        c.close()
    }

    // The card view hidden on its own (no session change): the press ends.
    do {
        let (h, c) = mounted()
        let control = c.interventionConfirm
        let log = ClickLog(control)
        let sources = SourceFacts(control)
        offer(h, token: tokenA); h.advance(1)
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "pressed before the hide")
        c.interventionCard.isHidden = true
        check(!control.isPressed, "hiding an ancestor ends the press")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        c.interventionCard.isHidden = false
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty, "no click across a hide")
        // Shown again: the same armed card takes a new deliberate click.
        control.mouseDown(with: press(.leftMouseDown, on: control))
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.count == 1 && sources.asked > 0, "positive click after unhide")
        c.close()
    }

    // Closing the panel mid-press, then a new card on the same controller.
    do {
        let (h, c) = mounted()
        let control = c.interventionConfirm
        let log = ClickLog(control)
        let sources = SourceFacts(control)
        offer(h, token: tokenA); h.advance(1)
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed && sources.asked == 1, "pressed before close")
        c.close()
        check(!control.isPressed && !control.isEnabled && control.boundKey == nil, "close ends and unbinds")
        _ = c.interventionMount(h.session)
        offer(h, token: tokenB); h.advance(1)
        check(control.isEnabled, "new card armed after reopening")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty, "no click across close")
        c.close()
    }

    // Control level: rebinding, disabling, moving windows, double clicks.
    do {
        let control = LiveConfirmControl(title: "이 금액 입력", symbol: nil)
        control.frame = NSRect(x: 0, y: 0, width: 120, height: 30)
        control.isHaejoSourced = { _ in false }
        var fired = 0
        control.onClick = { fired += 1 }
        control.bind(1); control.isEnabled = true
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "control-level press")
        control.bind(2)
        check(!control.isPressed, "rebinding ends the press")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(fired == 0, "identity change while enabled never clicks")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        control.bind(2)
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(fired == 1, "same binding keeps a deliberate click")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "pressed before disable")
        control.isEnabled = false; control.isEnabled = true
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(fired == 1, "disable then re-arm voids the press")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "pressed before own hide")
        control.isHidden = true
        check(!control.isPressed, "hiding ends the press")
        control.isHidden = false
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(fired == 1, "no click across own hide")
        control.mouseDown(with: press(.leftMouseDown, on: control, clicks: 2))
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(fired == 1, "double click refused")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        control.mouseUp(with: press(.leftMouseUp, on: control, outside: true))
        check(fired == 1, "release outside refused")
        control.bind(nil)
        control.mouseDown(with: press(.leftMouseDown, on: control))
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(fired == 2, "an enabled control keeps the R1 click without a card key")

        // Moving to another window (or out of one) ends the press.
        let first = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 200, height: 60), styleMask: [.borderless],
                             backing: .buffered, defer: true)
        let second = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 200, height: 60), styleMask: [.borderless],
                              backing: .buffered, defer: true)
        first.isReleasedWhenClosed = false; second.isReleasedWhenClosed = false
        first.contentView?.addSubview(control)
        control.bind(3)
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "pressed in first window")
        second.contentView?.addSubview(control)
        check(!control.isPressed, "move to another window ends the press")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(fired == 2, "no click across windows")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed, "pressed before removal")
        control.removeFromSuperview()
        check(!control.isPressed, "removal ends the press")
        check(!first.isVisible && !second.isVisible, "helper windows never shown")
    }

    // Session identity: one per card, stable across renders, never shared.
    // Two presentations that look exactly alike (same token, kind, label,
    // amount, row and shown time) are still two cards, and a press on the
    // first never clicks the second.
    do {
        let (h, c) = mounted()
        let control = c.interventionConfirm
        let log = ClickLog(control)
        let sources = SourceFacts(control)
        check(h.session.approvalID == nil, "no card, no identity")
        let shownAt = h.now
        offer(h, token: tokenA)
        guard let first = h.session.card, let idA = h.session.approvalID else { return check(false, "first card") }
        check(control.boundKey == nil && !control.isEnabled, "shown, not yet armed")
        h.advance(1)
        check(h.session.approvalID == idA && control.boundKey == idA, "arming keeps the identity")
        _ = c.interventionMount(h.session)                // one more render of the same card
        check(h.session.approvalID == idA && control.boundKey == idA, "re-render keeps the identity")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        check(control.isPressed && sources.asked == 1, "pressed on the first card")

        h.session.stop()
        check(h.session.approvalID == nil && control.boundKey == nil && !control.isPressed, "no card clears it")
        h.now = shownAt                                    // the twin is shown at the very same time
        offer(h, token: tokenA)
        guard let second = h.session.card, let idB = h.session.approvalID else { return check(false, "twin card") }
        check(second == first, "the twin looks exactly like the first card")
        check(idB != idA, "the twin is a different card")
        h.advance(1)
        check(control.isEnabled && control.boundKey == idB, "armed for the twin only")
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys.isEmpty && !control.isPressed, "a press on the first card never clicks its twin")
        control.mouseDown(with: press(.leftMouseDown, on: control))
        control.mouseUp(with: press(.leftMouseUp, on: control))
        check(log.keys == [idB], "a deliberate click on the twin binds to the twin")
        check(confirmsSent(h) == 0, "the control alone sends nothing")

        // Once confirmed through the session, no card identity remains to bind.
        h.session.confirm(byPointer: true)
        check(h.session.phase == .working && h.session.approvalID == nil, "no identity while awaiting the result")
        check(control.boundKey == nil && !control.isEnabled, "nothing armed while awaiting the result")
        c.close()
    }
}

// MARK: Talk

@MainActor func talkChecks() {
    // Normal space release still finishes and sends the final.
    do {
        let (h, c) = mounted()
        h.session.pin()
        c.interventionBeginSpace()
        check(c.interventionKeyTalking && c.interventionSpaceHeld, "space press started")
        h.speech.receive?(.listening)
        check(c.interventionHeldSpace(up: false, repeated: true) == true, "repeats swallowed")
        check(c.interventionHeldSpace(up: true, repeated: false) == true, "release swallowed")
        check(finishes(h) == 1 && h.session.phase == .finalizing, "release finishes once")
        check(!c.interventionKeyTalking && !c.interventionSpaceHeld, "released")
        h.speech.receive?(.final(Harness.spoken))
        check(finals(h) == 1, "normal release sends its final")
        c.close()
    }

    // Each way the release can be lost: cancel, never finish, nothing sent.
    let losses: [(String, @MainActor (Harness, LiveController) -> Void)] = [
        ("panel key loss", { _, c in c.interventionPanelKey(false) }),
        ("lost release then fresh down", { _, c in _ = c.interventionHeldSpace(up: false, repeated: false) }),
        ("stop", { _, c in c.interventionStopPressed() }),
        ("stop-all", { h, _ in h.session.runtimeStopAll() }),
        ("target app changed", { h, _ in h.session.appActivated(pid: 1) }),
        ("takeover", { h, _ in h.session.externalTakeover() }),
        ("close", { _, c in c.close() }),
    ]
    for (name, lose) in losses {
        let (h, c) = mounted()
        h.session.pin()
        c.interventionBeginSpace()
        h.speech.receive?(.listening)
        h.speech.receive?(.partial("3번째 줄 금액"))
        check(listening(h), "\(name): listening")
        lose(h, c)
        check(!listening(h), "\(name): microphone press ended")
        check(h.speech.log.last == "cancel", "\(name): speech cancelled")
        check(!c.interventionKeyTalking, "\(name): no key press left")
        // The real release may still arrive while the space is held.
        if c.interventionSpaceHeld { check(c.interventionHeldSpace(up: true, repeated: false) == true, "\(name): release swallowed") }
        check(!c.interventionSpaceHeld, "\(name): nothing held")
        h.speech.receive?(.final(Harness.spoken))       // late words of the cancelled press
        check(finishes(h) == 0 && finals(h) == 0, "\(name): no surprise transcription")
        check(confirmsSent(h) == 0, "\(name): nothing confirmed")
        check(c.interventionStop.accessibilityLabel() == c.interventionStop.title, "\(name): stop named as it reads")
        c.close()
    }

    // An unverified result, then a talk press lost to key loss or a lost
    // release: the warning stays, on the panel and after reopen or retarget.
    let autoLosses: [(String, @MainActor (LiveController) -> Void)] = [
        ("panel key loss", { c in c.interventionPanelKey(false) }),
        ("lost release then fresh down", { c in _ = c.interventionHeldSpace(up: false, repeated: false) }),
    ]
    for (name, lose) in autoLosses {
        let (h, c) = mounted()
        sentApproval(h)
        h.channel.reply(reply("unknown", reason: "x"))
        check(h.session.notice == .unknown && !h.session.isBusy, "\(name): result unverified")
        let channelBefore = h.channel.log.count
        c.interventionPanelKey(true)
        c.interventionBeginSpace()
        h.speech.receive?(.listening)
        h.speech.receive?(.partial("4번째 줄 금액"))
        check(listening(h) && c.interventionStop.accessibilityLabel() == "중단", "\(name): talking, stop named 중단")
        lose(c)
        check(!listening(h) && h.speech.log.last == "cancel", "\(name): press cancelled")
        check(h.session.notice == .unknown, "\(name): warning still shown")
        check(c.interventionHint.contains("결과를 먼저 확인"), "\(name): hint still asks for the check")
        check(c.interventionStop.title == "지우기" && c.interventionStop.accessibilityLabel() == "지우기",
              "\(name): stop named as it reads")
        if c.interventionSpaceHeld { _ = c.interventionHeldSpace(up: true, repeated: false) }
        h.speech.receive?(.final(Harness.spoken))
        let after = h.channel.log.dropFirst(channelBefore)
        check(after.allSatisfy { !$0.hasPrefix("final") && !$0.hasPrefix("confirm") }, "\(name): nothing sent or confirmed: \(after)")
        c.interventionRepin()
        check(h.session.notice == .unknown, "\(name): kept on retarget")
        c.close(); _ = c.interventionMount(h.session); h.session.pin()
        check(h.session.notice == .unknown, "\(name): kept on reopen")
        // The person's own clear still clears.
        c.interventionStopPressed()
        check(h.session.notice == .stopped, "\(name): explicit stop clears")
        c.interventionRepin()
        check(h.session.notice == .ready && confirmsSent(h) == 1, "\(name): cleared, never resent")
        c.close()
    }

    // Hold control: a stop ends the pointer press; its later up does nothing.
    do {
        let (h, c) = mounted()
        let hold = c.interventionHold
        h.session.pin()
        check(hold.isEnabled, "hold enabled with a target")
        hold.mouseDown(with: press(.leftMouseDown, on: hold))
        check(hold.isPressed && listening(h), "hold press started")
        c.interventionStopPressed()
        check(!hold.isPressed, "stop ends the hold press")
        hold.mouseUp(with: press(.leftMouseUp, on: hold))
        check(finishes(h) == 0, "late up after stop finishes nothing")
        hold.mouseDown(with: press(.leftMouseDown, on: hold))
        hold.isEnabled = false
        check(!hold.isPressed, "disabling ends the hold press")
        hold.isEnabled = true
        hold.mouseDown(with: press(.leftMouseDown, on: hold))
        hold.mouseUp(with: press(.leftMouseUp, on: hold))
        check(finishes(h) == 1, "normal hold release finishes")
        c.close()
    }

    // A tap, then a real hold inside the double-click interval: the second
    // press listens too, once, and its release finishes it.
    do {
        let hold = LiveHoldControl(title: "누르고 말하기", symbol: nil)
        hold.frame = NSRect(x: 0, y: 0, width: 120, height: 30)
        var log: [String] = []
        hold.onPress = { log.append("press") }; hold.onRelease = { log.append("release") }
        hold.mouseDown(with: press(.leftMouseDown, on: hold)); hold.mouseUp(with: press(.leftMouseUp, on: hold))
        hold.mouseDown(with: press(.leftMouseDown, on: hold, clicks: 2))
        check(hold.isPressed && log == ["press", "release", "press"], "second quick hold listens: \(log)")
        hold.mouseDown(with: press(.leftMouseDown, on: hold, clicks: 3))
        check(log == ["press", "release", "press"], "a press already held never starts again: \(log)")
        hold.mouseUp(with: press(.leftMouseUp, on: hold, clicks: 2))
        check(!hold.isPressed && log == ["press", "release", "press", "release"], "second hold finishes once: \(log)")
        hold.isEnabled = false
        hold.mouseDown(with: press(.leftMouseDown, on: hold, clicks: 2))
        check(!hold.isPressed && log.count == 4, "disabled hold still refuses")
    }

    // A pointer press takes over from a held space; the space's release
    // no longer finishes it, the pointer's does.
    do {
        let (h, c) = mounted()
        let hold = c.interventionHold
        h.session.pin()
        c.interventionBeginSpace()
        h.speech.receive?(.listening)
        hold.mouseDown(with: press(.leftMouseDown, on: hold))
        check(!c.interventionKeyTalking && c.interventionSpaceHeld, "pointer owns the press")
        check(c.interventionHeldSpace(up: true, repeated: false) == true && finishes(h) == 0, "space release ignored")
        hold.mouseUp(with: press(.leftMouseUp, on: hold))
        check(finishes(h) == 1, "pointer release finishes once")
        c.close()
    }
}

// MARK: Stop, hint and menu reselect

@MainActor func panelChecks() {
    let (h, c) = mounted()
    check(!c.interventionHint.contains("Esc"), "no Esc promise while the panel is not key")
    check(c.interventionStop.toolTip?.contains("Esc") == false, "stop tooltip without Esc while not key")
    c.interventionPanelKey(true)
    check(c.interventionHint.contains("Esc") && c.interventionStop.toolTip?.contains("Esc") == true, "Esc hint while key")
    c.interventionPanelKey(false)
    check(!c.interventionHint.contains("Esc"), "Esc hint gone after key loss")

    // A suggestion fills the field while the target app still has the keyboard:
    // the hint says to click the field before Return, until the text is gone.
    do {
        let (h, c) = mounted()
        h.session.pin()
        check(!c.interventionHint.contains("Return"), "no Return hint for an empty field")
        c.interventionSuggest()
        check(!c.interventionDraft.isEmpty && finals(h) == 0, "suggestion only fills")
        check(c.interventionHint.contains("입력창 클릭 후 Return"), "filled field asks for a click first: \(c.interventionHint)")
        c.interventionPanelKey(true)
        check(!c.interventionHint.contains("클릭"), "no click asked once the panel has the keyboard: \(c.interventionHint)")
        c.interventionPanelKey(false)
        c.interventionStopPressed()
        check(c.interventionDraft.isEmpty && !c.interventionHint.contains("Return"), "cleared field drops the hint: \(c.interventionHint)")
        c.close()
    }

    var phases: [LiveSession.Phase] = []
    func stopUsable() {
        phases.append(h.session.phase)
        let card = h.session.card != nil
        let control = card ? c.interventionCancel : c.interventionStop
        check(control.isEnabled && !control.isHiddenOrHasHiddenAncestor, "stop usable in \(h.session.phase)")
        check(c.interventionStop.isHidden == card && c.interventionCancel.isHiddenOrHasHiddenAncestor == !card,
              "a single stop or cancel in \(h.session.phase)")
        // The tooltip says what stopping does now: cancel work, or clear what is shown.
        let tip = control.toolTip ?? ""
        check(tip.contains(card ? "실행하지 않고" : h.session.isBusy ? "진행 중인 요청" : "지웁니다"), "stop tooltip in \(h.session.phase)")
        // The hint names the button by its current title, never one that is not there.
        let hint = c.interventionHint
        let expected = card ? "취소" : h.session.isBusy ? "중단" : "지우기"
        check(control.title == expected, "stop title in \(h.session.phase)")
        check(control.accessibilityLabel() == control.title, "stop label is its title in \(h.session.phase)")
        check(["취소", "중단", "지우기"].filter(hint.contains) == [expected],
              "hint matches the stop button in \(h.session.phase): \(hint)")
    }
    h.session.pin(); stopUsable()
    h.session.pressBegan(); stopUsable()
    h.speech.receive?(.listening); stopUsable()
    h.speech.receive?(.final(Harness.spoken)); stopUsable()
    h.channel.reply(reply("confirm", reason: "awaiting_confirmation", kind: "set_amount", token: tokenA, label: "금액",
                          amount: 15000, previous: 12000, row: 3, frames: true, number: 3))
    stopUsable()
    check(phases.contains(.listening) && phases.contains(.thinking), "stop checked during active work")
    c.close()

    // Idle and key: Esc clears, as the 지우기 button does.
    do {
        let (h, c) = mounted()
        h.session.pin()
        c.interventionPanelKey(true)
        check(c.interventionHint.contains("Esc") && c.interventionHint.contains("지우기") && !c.interventionHint.contains("중단"),
              "idle key hint: \(c.interventionHint)")
        c.interventionPanelKey(false)
        check(!c.interventionHint.contains("Esc") && c.interventionHint.contains("지우기"), "idle hint without Esc")
        c.close()
    }

    check(LiveController.keepsWork(visible: true, busy: true), "reselect keeps work on an open busy panel")
    check(!LiveController.keepsWork(visible: true, busy: false), "idle open panel re-pins as before")
    check(!LiveController.keepsWork(visible: false, busy: true) && !LiveController.keepsWork(visible: false, busy: false),
          "a hidden panel opens as before")
}

// MARK: Awaiting the readback

/// A card clicked through the session's own pointer path, as the controller
/// fixtures do; the result is not in yet.
@MainActor func sentApproval(_ h: Harness) {
    offer(h, token: tokenA); h.advance(1)
    h.session.confirm(byPointer: true)
}

@MainActor func workingChecks() {
    // Mundane input inside Haejo while a sent approval awaits its readback
    // leaves it waiting; nothing is queued, sent or started.
    do {
        let (h, c) = mounted()
        let hold = c.interventionHold
        sentApproval(h)
        check(h.session.phase == .working && confirmsSent(h) == 1, "approval sent, readback awaited")
        let channelBefore = h.channel.log.count
        let starts = h.speech.log.filter { $0 == "start" }.count
        check(!hold.isEnabled, "talk control off while awaiting the readback")
        hold.mouseDown(with: press(.leftMouseDown, on: hold))
        check(!hold.isPressed, "hold press ignored")
        hold.mouseUp(with: press(.leftMouseUp, on: hold))
        c.interventionBeginSpace()
        check(c.interventionSpaceHeld && !c.interventionKeyTalking, "accidental space swallowed, no talk")
        check(c.interventionHeldSpace(up: false, repeated: true) == true, "its repeats swallowed")
        check(c.interventionHeldSpace(up: true, repeated: false) == true, "its release swallowed")
        c.interventionType("4번째 줄 금액 2만 원")
        check(c.interventionCommand(#selector(NSResponder.insertNewline(_:))), "Return consumed")
        check(c.interventionDraft == "4번째 줄 금액 2만 원", "draft kept in the field, not sent")
        check(h.session.phase == .working, "still awaiting the readback")
        check(h.channel.log.count == channelBefore, "nothing sent or cancelled on the channel")
        check(h.speech.log.filter { $0 == "start" }.count == starts && finishes(h) == 0, "microphone never started")
        let stop = c.interventionStop
        check(stop.isEnabled && !stop.isHidden && stop.title == "확인 중단" && stop.accessibilityLabel() == stop.title,
              "stop usable while awaiting")
        check(stop.toolTip?.contains("되돌리지") == true && stop.toolTip?.contains("Esc") == false,
              "stop tooltip says it does not undo, no Esc while not key")
        check(c.interventionHint.contains("확인 중단") && c.interventionHint.contains("되돌릴 수 없어요") && !c.interventionHint.contains("Esc")
              && !c.interventionHint.contains("스페이스"), "hint names the stop button, no Esc or talk")
        c.interventionPanelKey(true)
        check(c.interventionHint.contains("Esc") && stop.toolTip?.contains("Esc") == true, "Esc named only while key")
        c.interventionPanelKey(false)

        // The readback arrives and is kept; input works again.
        h.channel.reply(reply("verified", kind: "set_amount", label: "금액", amount: 15000, previous: 12000, row: 3))
        check(h.session.phase == .finished, "verified result kept")
        check(hold.isEnabled, "talk control back after the readback")
        check(stop.toolTip?.contains("지웁니다") == true, "finished: stop now clears")
        hold.mouseDown(with: press(.leftMouseDown, on: hold))
        check(hold.isPressed && listening(h), "positive talk press after re-enable")
        hold.mouseUp(with: press(.leftMouseUp, on: hold))
        check(finishes(h) == 1, "its release finishes once")
        c.close()
    }

    // Every deliberate way out still ends the wait at once, and nothing is re-sent.
    let enders: [(String, @MainActor (Harness, LiveController) -> Void)] = [
        ("stop", { _, c in c.interventionStopPressed() }),
        ("Esc in the field", { _, c in _ = c.interventionCommand(#selector(NSResponder.cancelOperation(_:))) }),
        ("repin", { _, c in c.interventionRepin() }),
        ("close", { _, c in c.close() }),
        ("takeover", { h, _ in h.session.externalTakeover() }),
        ("stop-all", { h, _ in h.session.runtimeStopAll() }),
    ]
    for (name, end) in enders {
        let (h, c) = mounted()
        sentApproval(h)
        check(h.session.phase == .working, "\(name): awaiting")
        end(h, c)
        check(h.session.phase != .working, "\(name): ends the wait")
        check(h.session.notice == .uncertain, "\(name): approval already sent, result unverified")
        check(confirmsSent(h) == 1, "\(name): nothing re-sent")
        c.close()
    }

    // Outside the readback, Return and edits behave as before.
    do {
        let (h, c) = mounted()
        h.session.pin()
        c.interventionType(Harness.spoken)
        check(c.interventionCommand(#selector(NSResponder.insertNewline(_:))) && finals(h) == 1
              && c.interventionDraft.isEmpty, "Return submits when nothing awaits")
        c.close()
    }
    do {
        let (h, c) = mounted()
        offer(h, token: tokenA)
        check(h.session.card != nil, "card waits for the click")
        c.interventionType("다른 지시")
        check(h.session.card == nil && h.session.phase != .working, "an edit still voids an unclicked card")
        c.close()
    }
}

@MainActor func missingTargetChecks() {
    let (h, c) = mounted()
    h.target = .failure(.covered)
    h.session.pin()
    let hold = c.interventionHold
    for key in [true, false] {
        c.interventionPanelKey(key)
        check(!hold.isEnabled && !hold.filled && !c.interventionField.isEnabled, "no target: controls disabled while key \(key)")
        check(!c.interventionHint.contains("스페이스") && !c.interventionHint.contains("Return")
              && c.interventionHint.contains("대상 지정") && c.interventionHint.contains("Esc") == key, "no target: \(c.interventionHint)")
        let before = (h.speech.log, h.channel.log)
        hold.mouseDown(with: press(.leftMouseDown, on: hold))
        c.interventionBeginSpace()
        check(!hold.isPressed && !c.interventionKeyTalking, "cannot start a press")
        c.interventionType("금액 5만 원")
        check(c.interventionCommand(#selector(NSResponder.insertNewline(_:))), "stale Return absorbed")
        check(h.session.notice == .target(.covered) && h.speech.log == before.0 && h.channel.log == before.1,
              "no request, even from a stale editor")
        h.target = interventionTarget()
        c.interventionRepin()
        hold.mouseUp(with: press(.leftMouseUp, on: hold))
        _ = c.interventionHeldSpace(up: true, repeated: false)
        check(hold.isEnabled && c.interventionField.isEnabled && h.session.phase == .idle, "pin restores input")
        check(finishes(h) == 0 && finals(h) == 0 && confirmsSent(h) == 0, "repin and late releases never submit")
        h.target = .failure(.covered)
        c.interventionRepin()
    }
    c.close()
}

// MARK: A stop gesture cannot also dismiss its own result

/// Models a field editor with an in-progress Korean composition, without an input method.
@MainActor final class ComposingEditor: NSTextView {
    override func hasMarkedText() -> Bool { true }
}

@MainActor func resultGestureChecks() {
    func escape(repeatKey: Bool) -> NSEvent {
        NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [], timestamp: 0, windowNumber: 0,
                         context: nil, characters: "\u{1b}", charactersIgnoringModifiers: "\u{1b}",
                         isARepeat: repeatKey, keyCode: 53)!
    }
    for firstClick in [1, 2] {
        let (h, c) = mounted()
        sentApproval(h)
        let stop = c.interventionStop
        c.interventionButton(press(.leftMouseUp, on: stop, clicks: firstClick))
        check(h.session.notice == .uncertain && c.interventionBanner, "active stop still works at click \(firstClick)")
        c.interventionType("미완성 초안")
        for count in [2, 3] {
            c.interventionButton(press(.leftMouseUp, on: stop, clicks: count))
            check(h.session.notice == .uncertain && c.interventionBanner && c.interventionDraft == "미완성 초안",
                  "multi-click \(count) does not clear the new warning or draft")
        }
        c.interventionRepin()
        check(c.interventionBanner && confirmsSent(h) == 1, "warning remains on repin without a second approval")
        c.interventionButton(press(.leftMouseUp, on: stop))
        check(!c.interventionBanner && h.session.unresolvedNotice == nil && c.interventionDraft.isEmpty,
              "a separate quiet click clears the warning and draft")
        c.close()
    }
    do {
        let (h, c) = mounted()
        sentApproval(h)
        let editor = ComposingEditor()
        c.interventionType("한")
        let before = h.channel.log
        check(!c.interventionEscape(escape(repeatKey: false), editor: editor), "Esc reaches the input method")
        check(!c.interventionCommand(#selector(NSResponder.cancelOperation(_:)), editor: editor), "editor cancel stays with IME")
        check(c.interventionDraft == "한" && h.session.phase == .working && h.channel.log == before, "composition does not stop work")
        check(c.interventionEscape(escape(repeatKey: false)) && h.session.notice == .uncertain, "plain Esc ends the wait")
        c.interventionType("새 초안")
        check(!c.interventionEscape(escape(repeatKey: false), editor: editor)
              && !c.interventionCommand(#selector(NSResponder.cancelOperation(_:)), editor: editor), "composition over warning")
        for _ in 0..<3 {
            check(c.interventionEscape(escape(repeatKey: true)), "Esc repeats swallowed")
            check(c.interventionBanner && h.session.notice == .uncertain && c.interventionDraft == "새 초안",
                  "repeated Esc does not also clear")
        }
        check(c.interventionEscape(escape(repeatKey: false)) && h.session.unresolvedNotice == nil
              && !c.interventionBanner && c.interventionDraft.isEmpty && confirmsSent(h) == 1,
              "a distinct quiet Esc clears, sends nothing")
        c.close()
    }
}

@MainActor func unresolvedFollowUpChecks() {
    let endings: [(String, @MainActor (Harness) -> Void, String)] = [
        ("empty", { $0.session.submit("") }, "새 입력이 비어"),
        ("too long", { $0.session.submit(String(repeating: "한", count: 201)) }, "200자를 넘었어요"),
        ("invalid", { $0.session.submit("중\u{202e}단") }, "제어 문자"),
        ("early release", { h in
            h.session.pressBegan()
            h.speech.eventsInFinish = [.unavailable("released_early")]
            h.session.pressEnded()
        }, "버튼을 일찍 놓아"),
        ("speech failure", { h in h.session.pressBegan(); h.speech.receive?(.unavailable("microphone_denied")) },
         LiveNotice.speech("microphone_denied").text),
        ("invalid final", { h in h.session.pressBegan(); h.speech.receive?(.final("")) }, "말소리를 듣지 못해"),
        ("editing", { h in h.session.pressBegan(); h.session.textEdited() }, "듣고 있던 말은 보내지 않았어요"),
        ("takeover", { h in h.session.pressBegan(); h.session.externalTakeover() }, "직접 조작"),
        ("runtime stop", { h in h.session.pressBegan(); h.session.runtimeStopAll() }, "새 요청을 중단"),
    ]
    for (name, end, current) in endings {
        let (h, c) = mounted()
        sentApproval(h)
        h.channel.reply(reply("unknown"))
        let before = finals(h)
        end(h)
        check(!h.session.isBusy && h.session.unresolvedNotice == .unknown && c.interventionBanner,
              "\(name): prior warning stays visible")
        check(c.interventionPrior == LiveNotice.unknown.text && c.interventionNotice.contains(current),
              "\(name): prior alert and current help both shown: \(c.interventionNotice)")
        check(!c.interventionNotice.contains("다시") && !c.interventionNotice.contains("이전 요청을 취소"),
              "\(name): no retry advice or suggestion that the earlier action was reversed")
        check(!c.interventionHold.filled && c.interventionHold.subdued && !c.interventionHint.contains("스페이스")
              && c.interventionField.placeholderString == "이전 창 확인", "\(name): no repeat invitation")
        check(finals(h) == before && confirmsSent(h) == 1, "\(name): nothing resent")
        h.session.submit("저장 버튼 어디야?")
        check(finals(h) == before + 1 && !c.interventionBanner && c.interventionPrior.isEmpty,
              "\(name): a handed-over final moves on from the warning")
        h.channel.reply(reply("held", reason: "not_found"))
        check(h.session.unresolvedNotice == nil && !c.interventionBanner && c.interventionPrior.isEmpty && confirmsSent(h) == 1,
              "\(name): warning stays gone after new final")
        c.close()
    }
}

/// Every speech failure, new copy included: over an unverified earlier result
/// it names only the new request; idle, the full actionable notice stays.
@MainActor func unresolvedSpeechCopyChecks() {
    let reasons = ["microphone_denied", "microphone_restricted", "microphone_usage_description_missing",
                   "released_during_permission", "permission_timeout", "prepare_timeout", "released_early",
                   "microphone_unavailable", "audio_interrupted", "no_audio_input", "silent_input",
                   "model_unavailable", "no_speech", "unfinalized_speech", "timeout", "too_long", "overflow",
                   "analyzer_failed", "unknown_reason"]
    for reason in reasons {
        let (h, c) = mounted()
        sentApproval(h)
        h.channel.reply(reply("unknown"))
        h.session.pressBegan(); h.speech.receive?(.unavailable(reason))
        let shown = c.interventionNotice
        check(h.session.unresolvedNotice == .unknown && c.interventionPrior == LiveNotice.unknown.text
              && shown == LiveController.speechFollowUp(reason) && shown.contains("새 요청"),
              "\(reason): prior alert kept, current names the new request: \(shown)")
        for word in ["다시", "아무것도 보내지 않았", "이전 요청을 취소", "적어 주세요"] {
            check(!shown.contains(word), "\(reason): follow-up avoids \(word): \(shown)")
        }
        check(confirmsSent(h) == 1, "\(reason): nothing resent")
        c.close()
        let (idle, ic) = mounted()
        idle.session.pin(); idle.session.pressBegan(); idle.speech.receive?(.unavailable(reason))
        check(idle.session.unresolvedNotice == nil && !ic.interventionBanner
              && ic.interventionNotice.contains(LiveNotice.speech(reason).text),
              "\(reason): idle keeps the full speech notice: \(ic.interventionNotice)")
        ic.close()
    }
    check(LiveNotice.speechText("microphone_denied").contains("시스템 설정"), "denied keeps the settings path")
}

// MARK: Run

@MainActor func interventionRun() -> Int32 {
    // Needs a logged-in GUI session for AppKit views; nothing is shown.
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)
    approvalChecks()
    talkChecks()
    panelChecks()
    missingTargetChecks()
    workingChecks()
    resultGestureChecks()
    unresolvedFollowUpChecks()
    unresolvedSpeechCopyChecks()
    check(!app.windows.contains(where: \.isVisible), "no window became visible")
    check(app.activationPolicy() == .prohibited, "activation policy unchanged")
    if failures == 0 { print("live-intervention-pass") } else { print("\(failures) failures") }
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { interventionRun() })
