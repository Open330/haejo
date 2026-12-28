// Offscreen checks of the agent panel's Safari tab guard (preview.13, test only).
//
// tests/test_live_agent_tab_panel.py builds this in a temporary folder on top of
// tests/fixtures/live_agent_panel.swift, read as text and never edited:
//   * the part above "@@ main" is appended, after that harness's own companion,
//     to a temporary copy of setup/LiveAgentController.swift, so it reaches the
//     controller's private members without any production hook;
//   * the part below follows that harness's main (its contract stubs, fake
//     session, recorder, timers and in-memory defaults, minus its final run
//     call) after the stubs taken from tests/fixtures/live_controller_check.swift.
//
// The Safari tab check is an injected LiveAgentTabCheck whose verify and cancel
// only count and hold the reply: no Safari, monitor, Apple Event, process or
// connection. Nothing is ordered on screen, nothing activates, the activation
// policy is .prohibited, and no speech, Tend, event or real click is used.

// MARK: Companion (same file as LiveAgentController)

extension LiveAgentController {
    /// showReview without its Live-off guard, placing or ordering (visibility is injected).
    func tabTestShowReview(draft: String, target: LiveTarget) {
        let released = nextReleasedSpeech
        nextReleasedSpeech = false
        userActivity()
        if panel != nil, keepsOpen(draft: draft) { return }
        _ = prepareReview(draft: draft, target: target)
        render()
        if released { quickStart(spoken: draft, origin: .live) }
    }
    /// show(draft:) without its Live-off guard, placing or ordering.
    func tabTestOpenDirect(draft: String) {
        nextReleasedSpeech = false
        userActivity()
        if panel != nil, keepsOpen(draft: draft) { return }
        _ = prepare(draft: draft)
        suggestHanded(draft)
        render()
    }
    /// sendClicked after its real-pointer-event guard (an event cannot be made offscreen).
    func tabTestClick() {
        guard isOpen, let session else { return }
        endQuick(nil)
        if draftView.hasMarkedText() { draftView.unmarkText(); pushDraft(); return }
        guard draftView.string == session.draft else { pushDraft(); return }
        guard let id = session.approvalID, sendControl.boundKey == id else { return }
        confirmChecked(id)
    }
    func tabTestClose() { close() }
    func tabTestCancel() { quickStopPressed() }
    func tabTestEscape() { escapePressed() }
    func tabTestTalk() { holdPressed() }
    func tabTestRuntimeStop() { runtimeStop() }
    func tabTestType(_ text: String) {
        draftView.string = text
        textDidChange(Notification(name: NSText.didChangeNotification, object: draftView))
    }
    func tabTestChoose(_ index: Int) { popup.selectItem(at: index); popupChanged() }
    func tabTestToggleExecute(_ on: Bool) { executeBox.state = on ? .on : .off; executeToggled() }
    func tabTestToggleWindowRef(_ on: Bool) { windowRefBox.state = on ? .on : .off; windowRefToggled() }
    var tabTestPending: Bool { tabPending != nil }
    var tabTestRequired: Bool { tabRequired }
    var tabTestHolds: Bool { tabCheck != nil }
    var tabTestLine: String { quickLine.stringValue }
    var tabTestStopShown: Bool { !quickStop.isHidden }
    var tabTestDraft: String { draftView.string }
    var tabTestBound: UInt64? { sendControl.boundKey }
    var tabTestQuickActive: Bool { quick != nil }
    var tabTestCounting: Bool { quick?.target != nil }
    var tabTestReference: LiveAgentWindowReference? { review?.reference }
    var tabTestWindowNotice: String? { windowNotice }
}

// @@ main

// MARK: Safari tab guard rig

/// The app's one-shot tab check, faked: counts verify and cancel, holds each reply for the test
/// to give (or answers at once with `immediate`). `offer = false` is the app having none to give.
@MainActor final class TabSpy {
    var takes: [LiveAgentWindowReference] = []
    var verifies = 0
    var cancels = 0
    var replies: [@MainActor (Bool) -> Void] = []
    var immediate: Bool?
    var offer = true

    func make(_ reference: LiveAgentWindowReference) -> LiveAgentTabCheck? {
        takes.append(reference)
        guard offer else { return nil }
        return LiveAgentTabCheck(verify: { [unowned self] reply in
            self.verifies += 1
            self.replies.append(reply)
            if let now = self.immediate { reply(now) }
        }, cancel: { [unowned self] in self.cancels += 1 })
    }
    /// The latest check's reply.
    func answer(_ ok: Bool) { replies.last?(ok) }
    /// Every reply ever handed out, again.
    func answerAll(_ ok: Bool) { for reply in replies { reply(ok) } }
}

/// A fresh controller per scenario: fake session, virtual clock, injected visibility, desktop,
/// window and foreground probes, the tab spy offered as the app's takeTabCheck.
@MainActor final class TabRig {
    let fake: FakeAgentSession
    let record: AgentRecorder
    let store: MemoryDefaults
    let prefs: LiveAgentDefaults
    let controller: LiveAgentController
    let spy = TabSpy()
    var visible = true
    var desktop = true
    var windowShown = true
    var windowFront = true
    var windowAsks = 0
    var frontAsked: [LiveAgentWindowReference] = []

    init(offer: Bool = true, preferences: Bool = false) {
        let fake = FakeAgentSession(), record = AgentRecorder(), store = MemoryDefaults()
        self.fake = fake
        self.record = record
        self.store = store
        prefs = LiveAgentDefaults(defaults: store)
        controller = LiveAgentController(makeSession: { record.made += 1; return fake }, after: { delay, action in
            let timer = AgentTimer(delay, action)
            timer.due = record.now + delay
            record.timers.append(timer)
            return { timer.cancelled = true }
        })
        controller.announce = { text, _ in record.announced.append(text) }
        controller.automaticVisible = { [unowned self] in self.visible }
        controller.desktopAvailable = { [unowned self] in self.desktop }
        controller.windowAvailable = { [unowned self] _ in self.windowAsks += 1; return self.windowShown }
        controller.quickWindowInFront = { [unowned self] reference in self.frontAsked.append(reference); return self.windowFront }
        spy.offer = offer
        let spy = self.spy
        controller.takeTabCheck = { reference in spy.make(reference) }
        if preferences {
            prefs.pin(agentDests[0])
            prefs.setQuickQuestions(true)
            controller.preferences = prefs
        }
    }

    /// Live's review: the listing runs, then the session selects the first (pinned) agent.
    func review(_ words: String, _ target: LiveTarget, released: Bool = false) {
        fake.reset(); fake.destinations = agentDests
        fake.isLoading = true
        controller.nextReleasedSpeech = released
        controller.tabTestShowReview(draft: words, target: target)
        fake.isLoading = false; fake.selected = agentDests[0]; fake.changed()
    }
    /// The direct, unscoped open with the first agent selected.
    func direct(_ draft: String) {
        fake.reset(); fake.destinations = agentDests
        controller.tabTestOpenDirect(draft: draft)
        fake.selected = agentDests[0]; fake.changed()
    }
    func arm(_ id: UInt64) { fake.approvalID = id; fake.changed() }
    /// Live timers except the idle close.
    func liveTimers() -> [AgentTimer] { record.timers.filter { $0.live && $0.delay != LiveAgentController.idleLimit } }
    /// Live tab-check waits.
    func tabTimers() -> [AgentTimer] { record.timers.filter { $0.live && $0.delay == LiveAgentController.tabWait } }
    /// Moves the virtual clock, firing each due live timer (never the idle close), earliest first. Bounded.
    func advance(_ seconds: TimeInterval) {
        let end = record.now + seconds
        var left = 64
        while left > 0, let next = liveTimers().filter({ $0.due <= end + 1e-6 }).min(by: { $0.due < $1.due }) {
            record.now = max(record.now, next.due)
            next.fire()
            left -= 1
        }
        check(left > 0, "tab advance: bounded number of timers")
        record.now = end
    }
    /// Every scheduled callback except the idle close run again, cancelled or not.
    func replayAll() {
        for timer in record.timers where timer.delay != LiveAgentController.idleLimit { timer.action() }
    }
}

let tabSafari = LiveTarget(bundle: "com.apple.Safari", pid: 5151, windowID: 88,
                           frame: CGRect(x: 40, y: 60, width: 800, height: 600), name: "Private Tab Title")
let tabPreview = LiveTarget(bundle: "com.apple.SafariTechnologyPreview", pid: 5252, windowID: 99,
                            frame: CGRect(x: 40, y: 60, width: 800, height: 600), name: "Preview Private Title")
let tabOther = LiveTarget(bundle: "com.apple.TextEdit", pid: 5353, windowID: 111,
                          frame: CGRect(x: 40, y: 60, width: 800, height: 600), name: "Other Private Title")
/// A read-only question about the page: Live attaches the window block.
let tabWords = "이 페이지를 요약해 줘"
/// Not about the screen: no block is attached.
let tabPlain = "메모 앱 열어 줘"
/// An allowed everyday task about the screen (quick tasks only from Live with the block).
let tabScreenTask = "이 페이지 새로고침해 줘"

@MainActor func tabRun() -> Int32 {
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    _ = NSApplication.shared.setActivationPolicy(.prohibited)
    var scenarios = 0
    var id: UInt64 = 7_000
    func next() -> UInt64 { id += 1; return id }
    /// The check answered no (the tab changed, or it could not tell), no answer in time, none to ask.
    let notice = LiveAgentController.quickTabNotice
    let late = LiveAgentController.quickTabLate
    let unavailable = LiveAgentController.quickTabUnavailable
    let stopped = LiveAgentController.quickTabStopped

    check(LiveAgentController.tabBundles == ["com.apple.Safari", "com.apple.SafariTechnologyPreview"],
          "tab guard: Safari and Safari Technology Preview only")
    check(LiveAgentController.tabWait == 3, "tab guard: bounded 3 s wait")
    check(!LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),
          "this binary is not the production host: only an offered check turns the guard on here")
    check(LiveAgentController.refersToScreen(tabWords) && LiveAgentController.refersToScreen(tabScreenTask)
          && !LiveAgentController.refersToScreen(tabPlain), "precondition: which words carry the window block")
    check(LiveAgentIntent.plan(tabWords) == .question, "precondition: the page question is a question")
    check(LiveAgentIntent.plan(tabScreenTask) == .task && LiveAgentIntent.quickTaskAllowed(tabScreenTask),
          "precondition: the screen task is an allowed quick task")
    check(Set([notice, late, unavailable, stopped]).count == 4, "tab lines: each reason has its own line")
    for line in [notice, late, unavailable, stopped, LiveAgentController.quickTabChecking] {
        for target in [tabSafari, tabPreview, tabOther] {
            check(!line.contains(target.name) && !line.contains(target.bundle), "tab lines name no window: \(line)")
        }
    }

    /// No window title anywhere the panel wrote, and nothing announced (never on screen).
    func noLeak(_ rig: TabRig, _ label: String) {
        let written = rig.fake.edits + [rig.fake.draft, rig.controller.tabTestLine, rig.controller.tabTestDraft]
        for target in [tabSafari, tabPreview, tabOther] {
            check(!written.contains { $0.contains(target.name) }, "\(label): no window title written")
        }
        check(rig.record.announced.isEmpty, "\(label): never visible, nothing announced")
        check(rig.record.made == 1, "\(label): one session")
    }

    for target in [tabSafari, tabPreview] {
        let ref = LiveAgentWindowReference(target)!
        let kind = target.bundle
        let blocked = ref.adding(to: tabWords)
        check(ref.bundle == target.bundle && ref.pid == target.pid && ref.windowID == target.windowID, "\(kind): reference")

        // A held check, then a pass: the click waits, then the same checked confirm goes exactly once.
        do {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) manual pass"
            rig.review(tabWords, target)
            check(fake.draft == blocked && c.tabTestDraft == blocked && c.tabTestReference == ref,
                  "\(label): block attached for the pinned window")
            check(spy.takes == [ref], "\(label): one check taken, for the exact window")
            check(c.tabTestRequired && c.tabTestHolds && spy.verifies == 0 && spy.cancels == 0,
                  "\(label): required and held; nothing asked on open")
            check(rig.tabTimers().isEmpty && !c.tabTestPending, "\(label): nothing waits before a send")
            let a = next(); rig.arm(a)
            check(c.tabTestBound == a && fake.confirms.isEmpty, "\(label): armed, nothing sent")
            c.tabTestClick()
            check(fake.confirms.isEmpty && spy.verifies == 1 && c.tabTestPending && c.isBusy, "\(label): the click waits for the check")
            check(c.tabTestLine == LiveAgentController.quickTabChecking && c.tabTestStopShown, "\(label): checking line with cancel")
            check(rig.tabTimers().count == 1, "\(label): one bounded wait")
            c.tabTestClick()
            check(spy.verifies == 1 && fake.confirms.isEmpty && c.tabTestPending && rig.tabTimers().count == 1,
                  "\(label): a second click starts no second check")
            let asks = rig.windowAsks
            spy.answer(true)
            check(fake.confirms == [a], "\(label): passed, sent once")
            check(!c.tabTestPending && !c.isBusy && spy.cancels == 1 && rig.tabTimers().isEmpty,
                  "\(label): the check stopped once and its wait was cancelled")
            check(rig.windowAsks > asks, "\(label): the window was rechecked at the confirm")
            check(fake.draft == blocked, "\(label): the reviewed words went with their block")
            spy.answer(true)
            spy.answerAll(false)
            rig.replayAll()
            check(fake.confirms == [a] && fake.draft == blocked, "\(label): duplicate and stale replies do nothing")
            c.tabTestClick()
            check(fake.confirms == [a] && spy.verifies == 1, "\(label): the one-shot is spent: no second verify or send")
            check(fake.draft == tabWords && !ref.isIncluded(in: fake.draft) && c.tabTestLine == unavailable,
                  "\(label): a spent check takes the block out and keeps the words")
            c.tabTestToggleWindowRef(true)
            check(!ref.isIncluded(in: fake.draft), "\(label): a spent window is never offered again")
            c.tabTestClose()
            check(spy.cancels == 1 && !c.isBusy, "\(label): cancel ran once")
            noLeak(rig, label)
            scenarios += 1
        }

        // The tab changed: nothing sent, only the block comes out, the reason shown; a late pass sends nothing.
        do {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) changed"
            rig.review(tabWords, target)
            let a = next(); rig.arm(a); c.tabTestClick()
            check(c.tabTestPending && spy.verifies == 1 && fake.confirms.isEmpty, "\(label): waiting")
            spy.answer(false)
            check(fake.confirms.isEmpty && !c.tabTestPending && spy.cancels == 1 && rig.tabTimers().isEmpty,
                  "\(label): nothing sent, check stopped")
            check(fake.draft == tabWords && c.tabTestDraft == tabWords && c.tabTestReference == nil,
                  "\(label): only the block came out, its reference forgotten")
            check(c.tabTestLine == notice && !c.tabTestStopShown, "\(label): says why")
            spy.answer(true); spy.answerAll(true); rig.replayAll()
            check(fake.confirms.isEmpty, "\(label): a late pass sends nothing")
            c.tabTestToggleWindowRef(true)
            check(!ref.isIncluded(in: fake.draft), "\(label): the block cannot be put back")
            let b = next(); rig.arm(b); c.tabTestClick()
            check(fake.confirms == [b] && spy.verifies == 1 && fake.draft == tabWords,
                  "\(label): a new click sends the words alone, without window info")
            noLeak(rig, label)
            scenarios += 1
        }

        // The app had no check to give: unverifiable, never sent with the block.
        do {
            let rig = TabRig(offer: false); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) missing"
            rig.review(tabWords, target)
            check(spy.takes == [ref] && c.tabTestRequired && !c.tabTestHolds, "\(label): offered, none given, still required")
            let a = next(); rig.arm(a); c.tabTestClick()
            check(fake.confirms.isEmpty && spy.verifies == 0 && !c.tabTestPending && rig.tabTimers().isEmpty,
                  "\(label): nothing sent, nothing waits")
            check(fake.draft == tabWords && c.tabTestReference == nil && c.tabTestLine == unavailable, "\(label): block out, says why")
            rig.replayAll()
            check(fake.confirms.isEmpty, "\(label): stale wait sends nothing")
            noLeak(rig, label)
            scenarios += 1
        }

        // No reply within the bounded wait: unverifiable; the reply after it is ignored.
        do {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) timeout"
            rig.review(tabWords, target)
            let a = next(); rig.arm(a); c.tabTestClick()
            rig.advance(LiveAgentController.tabWait - 0.01)
            check(c.tabTestPending && fake.confirms.isEmpty && spy.cancels == 0, "\(label): still waiting just before the limit")
            rig.advance(0.02)
            check(!c.tabTestPending && fake.confirms.isEmpty && spy.cancels == 1 && fake.draft == tabWords && c.tabTestLine == late,
                  "\(label): unverifiable at the limit: block out, nothing sent")
            spy.answer(true)
            check(fake.confirms.isEmpty, "\(label): a pass after the limit sends nothing")
            noLeak(rig, label)
            scenarios += 1
        }

        // Close while waiting: stopped; a late pass, the old wait and the old reply never reach the next open.
        do {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) stale after close"
            rig.review(tabWords, target)
            let a = next(); rig.arm(a); c.tabTestClick()
            let first = rig.tabTimers().first
            check(first != nil && c.tabTestPending, "\(label): waiting")
            c.tabTestClose()
            check(!c.tabTestPending && spy.cancels == 1 && rig.tabTimers().isEmpty && !c.isBusy, "\(label): close stops the check")
            spy.answer(true)
            check(fake.confirms.isEmpty, "\(label): a pass after close sends nothing")
            rig.review(tabWords, target)
            check(spy.takes == [ref, ref] && c.tabTestHolds && c.tabTestRequired && !c.tabTestPending,
                  "\(label): a new open takes its own check")
            let b = next(); rig.arm(b); c.tabTestClick()
            check(spy.verifies == 2 && c.tabTestPending, "\(label): the new check is asked")
            first?.action()
            spy.replies.first?(true)
            check(c.tabTestPending && fake.confirms.isEmpty, "\(label): the old wait and the old reply touch nothing")
            spy.answer(true)
            check(fake.confirms == [b] && !c.tabTestPending, "\(label): the new pass sends once")
            noLeak(rig, label)
            scenarios += 1
        }

        // Anything the person does while waiting ends the check for good; nothing goes after it.
        let edited = blocked.replacingOccurrences(of: tabWords, with: "이 페이지를 자세히 요약해 줘")
        let actions: [(String, String, @MainActor (TabRig) -> Void)] = [
            ("edit", "", { $0.controller.tabTestType(edited) }),
            ("cancel", stopped, { $0.controller.tabTestCancel() }),
            ("escape", stopped, { $0.controller.tabTestEscape() }),
            ("another agent", "", { $0.controller.tabTestChoose(2) }),
            ("talk", "", { $0.controller.tabTestTalk() }),
            ("runtime stop", "", { $0.controller.tabTestRuntimeStop() }),
            ("mode", "", { $0.controller.tabTestToggleExecute(true) }),
        ]
        for (name, line, act) in actions {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) \(name) while waiting"
            rig.review(tabWords, target)
            let a = next(); rig.arm(a); c.tabTestClick()
            check(c.tabTestPending && spy.verifies == 1, "\(label): waiting")
            act(rig)
            check(!c.tabTestPending && spy.cancels == 1 && rig.tabTimers().isEmpty && fake.confirms.isEmpty,
                  "\(label): stopped, nothing sent")
            check(c.tabTestLine == line, "\(label): line '\(c.tabTestLine)'")
            check(ref.isIncluded(in: fake.draft), "\(label): the block stays until a send needs it")
            spy.answer(true); spy.answerAll(true)
            rig.advance(LiveAgentController.tabWait + 0.1)
            check(fake.confirms.isEmpty, "\(label): a late pass sends nothing")
            c.tabTestClick()
            check(fake.confirms.isEmpty && spy.verifies == 1, "\(label): the next click cannot reuse the spent check")
            check(!ref.isIncluded(in: fake.draft) && c.tabTestLine == unavailable, "\(label): unverifiable: block out, says why")
            noLeak(rig, label)
            scenarios += 1
        }

        // Anything else that changed while waiting: a pass is refused, the block comes out, nothing goes.
        let changes: [(String, @MainActor (TabRig) -> Void)] = [
            ("new approval", { $0.arm(9_999) }),
            ("unarmed", { $0.fake.approvalID = nil; $0.fake.changed() }),
            ("hidden", { $0.visible = false }),
            ("desktop locked", { $0.desktop = false }),
            ("recording", { $0.fake.isRecording = true; $0.fake.changed() }),
            ("sending", { $0.fake.isSending = true; $0.fake.changed() }),
            ("agent changed elsewhere", { $0.fake.selected = agentDests[1]; $0.fake.changed() }),
            ("agent gone", { $0.fake.selected = nil; $0.fake.changed() }),
            ("mode changed elsewhere", { $0.fake.execute = true; $0.fake.changed() }),
            ("draft changed elsewhere", { $0.fake.draft = ref.adding(to: "이 페이지를 번역해 줘"); $0.fake.changed() }),
            ("held for review", { $0.fake.canReview = true; $0.fake.changed() }),
        ]
        for (name, change) in changes {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) \(name) then pass"
            rig.review(tabWords, target)
            let a = next(); rig.arm(a); c.tabTestClick()
            change(rig)
            check(c.tabTestPending && fake.confirms.isEmpty, "\(label): still waiting (nothing the person did)")
            spy.answer(true)
            check(fake.confirms.isEmpty && !c.tabTestPending && spy.cancels == 1 && rig.tabTimers().isEmpty,
                  "\(label): refused, nothing sent")
            check(c.tabTestReference == nil && c.tabTestLine == notice, "\(label): reference forgotten, says why")
            rig.replayAll(); spy.answerAll(true)
            check(fake.confirms.isEmpty, "\(label): nothing later")
            noLeak(rig, label)
            scenarios += 1
        }

        // A synchronous reply: a pass goes once, a failure takes the block out; nothing is left waiting.
        for ok in [true, false] {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) immediate \(ok)"
            spy.immediate = ok
            rig.review(tabWords, target)
            let a = next(); rig.arm(a); c.tabTestClick()
            check(spy.verifies == 1 && spy.cancels == 1 && !c.tabTestPending && rig.tabTimers().isEmpty, "\(label): settled at once")
            if ok {
                check(fake.confirms == [a] && fake.draft == blocked, "\(label): sent once")
            } else {
                check(fake.confirms.isEmpty && fake.draft == tabWords && c.tabTestLine == notice, "\(label): block out, nothing sent")
            }
            spy.answerAll(true); rig.replayAll()
            check(fake.confirms == (ok ? [a] : []), "\(label): nothing more")
            noLeak(rig, label)
            scenarios += 1
        }

        // The window closed during the check: a pass still meets the window recheck, which takes the block out.
        do {
            let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) window gone while waiting"
            rig.review(tabWords, target)
            let a = next(); rig.arm(a); c.tabTestClick()
            rig.windowShown = false
            spy.answer(true)
            check(fake.confirms.isEmpty && !c.tabTestPending && fake.draft == tabWords
                  && c.tabTestWindowNotice == LiveAgentController.windowGoneNotice, "\(label): nothing sent, window notice")
            noLeak(rig, label)
            scenarios += 1
        }

        // Automatic: a quick question's countdown ends in the same wait, rechecked in full when the pass comes.
        do {
            let rig = TabRig(preferences: true); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) automatic pass"
            rig.review(tabWords, target, released: true)
            check(c.tabTestCounting && !fake.execute && fake.draft == blocked && spy.takes == [ref] && spy.verifies == 0,
                  "\(label): counting down with the block, nothing asked")
            let a = next(); rig.arm(a)
            rig.advance(c.quickDelay + 0.01)
            check(fake.confirms.isEmpty && spy.verifies == 1 && c.tabTestPending && !c.tabTestQuickActive,
                  "\(label): the countdown's end waits for the check")
            check(c.tabTestLine == LiveAgentController.quickTabChecking && c.tabTestStopShown, "\(label): checking line with cancel")
            check(!rig.frontAsked.isEmpty && rig.frontAsked.allSatisfy { $0 == ref }, "\(label): foreground asked for the pinned window")
            let fronts = rig.frontAsked.count
            spy.answer(true)
            check(fake.confirms == [a] && !c.tabTestPending && spy.cancels == 1, "\(label): passed, sent once")
            check(rig.frontAsked.count > fronts, "\(label): foreground asked again before it went")
            spy.answer(true); spy.answerAll(true); rig.replayAll()
            rig.advance(c.quickDelay + LiveAgentController.pinWait + LiveAgentController.tabWait)
            check(fake.confirms == [a], "\(label): no duplicate")
            noLeak(rig, label)
            scenarios += 1
        }

        // Automatic refusals: the check, the foreground, the consent, the pin, a new plan, time, the person.
        let autoRefusals: [(String, String?, Bool, @MainActor (TabRig) -> Void)] = [
            ("changed", notice, false, { $0.spy.answer(false) }),
            ("foreground changed", notice, false, { $0.windowFront = false; $0.spy.answer(true) }),
            ("pin moved elsewhere", notice, false, { $0.prefs.pin(agentDests[1]); $0.fake.changed(); $0.spy.answer(true) }),
            ("questions withdrawn", notice, false, { $0.prefs.setQuickQuestions(false); $0.fake.changed(); $0.spy.answer(true) }),
            ("new quick plan", notice, false, { $0.fake.fresh?(tabWords); $0.spy.answer(true) }),
            ("timeout", late, false, { $0.advance(LiveAgentController.tabWait + 0.01); $0.spy.answer(true) }),
            ("cancel", stopped, true, { $0.controller.tabTestCancel(); $0.spy.answer(true) }),
            ("close", nil, true, { $0.controller.tabTestClose(); $0.spy.answer(true) }),
        ]
        for (name, line, keepsBlock, act) in autoRefusals {
            let rig = TabRig(preferences: true); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) automatic \(name)"
            rig.review(tabWords, target, released: true)
            let a = next(); rig.arm(a)
            rig.advance(c.quickDelay + 0.01)
            check(c.tabTestPending && spy.verifies == 1 && fake.confirms.isEmpty, "\(label): waiting")
            act(rig)
            check(fake.confirms.isEmpty && !c.tabTestPending && !c.tabTestQuickActive && spy.cancels == 1,
                  "\(label): refused, nothing sent")
            if let line {
                check(c.tabTestLine == line && c.tabTestLine != LiveAgentController.quickFailed, "\(label): line '\(c.tabTestLine)'")
                check(ref.isIncluded(in: fake.draft) == keepsBlock, "\(label): block \(keepsBlock ? "kept" : "out")")
            }
            spy.answerAll(true); rig.replayAll()
            rig.advance(c.quickDelay + LiveAgentController.pinWait + LiveAgentController.tabWait)
            check(fake.confirms.isEmpty, "\(label): nothing later")
            noLeak(rig, label)
            scenarios += 1
        }

        // Automatic with a synchronous reply: once, or refused without a second notice.
        for ok in [true, false] {
            let rig = TabRig(preferences: true); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) automatic immediate \(ok)"
            spy.immediate = ok
            rig.review(tabWords, target, released: true)
            let a = next(); rig.arm(a)
            rig.advance(c.quickDelay + 0.01)
            check(spy.verifies == 1 && spy.cancels == 1 && !c.tabTestPending && !c.tabTestQuickActive, "\(label): settled at once")
            if ok {
                check(fake.confirms == [a], "\(label): sent once")
            } else {
                check(fake.confirms.isEmpty && fake.draft == tabWords && c.tabTestLine == notice, "\(label): block out, says why")
            }
            spy.answerAll(true); rig.replayAll()
            check(fake.confirms == (ok ? [a] : []), "\(label): nothing more")
            noLeak(rig, label)
            scenarios += 1
        }

        // Automatic, the window closed during the check: the window path, not a failed-send notice.
        do {
            let rig = TabRig(preferences: true); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) automatic window gone"
            rig.review(tabWords, target, released: true)
            let a = next(); rig.arm(a)
            rig.advance(c.quickDelay + 0.01)
            rig.windowShown = false
            spy.answer(true)
            check(fake.confirms.isEmpty && fake.draft == tabWords && c.tabTestWindowNotice == LiveAgentController.windowGoneNotice
                  && c.tabTestLine != LiveAgentController.quickFailed, "\(label): nothing sent, window notice only")
            noLeak(rig, label)
            scenarios += 1
        }

        // A quick everyday task about the screen: the same guard, pass and failure.
        for ok in [true, false] {
            let rig = TabRig(preferences: true); let c = rig.controller, fake = rig.fake, spy = rig.spy
            let label = "\(kind) screen task \(ok)"
            rig.prefs.setQuickTasks(true)
            rig.review(tabScreenTask, target, released: true)
            check(c.tabTestCounting && fake.execute && ref.isIncluded(in: fake.draft) && spy.takes == [ref],
                  "\(label): counting down as a task with the block")
            let a = next(); rig.arm(a)
            rig.advance(c.quickDelay + 0.01)
            check(c.tabTestPending && spy.verifies == 1 && fake.confirms.isEmpty, "\(label): waits for the check")
            spy.answer(ok)
            check(fake.confirms == (ok ? [a] : []) && !c.tabTestPending, "\(label): \(ok ? "sent once" : "nothing sent")")
            if !ok { check(!ref.isIncluded(in: fake.draft) && c.tabTestLine == notice, "\(label): block out, says why") }
            spy.answerAll(true); rig.replayAll()
            check(fake.confirms == (ok ? [a] : []), "\(label): nothing more")
            noLeak(rig, label)
            scenarios += 1
        }
    }

    // Outside Safari, the direct path, and Safari without the block: behaviour exactly as before.
    do {
        let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
        let label = "other app manual"
        let otherRef = LiveAgentWindowReference(tabOther)!
        rig.review(tabWords, tabOther)
        check(fake.draft == otherRef.adding(to: tabWords) && spy.takes.isEmpty && !c.tabTestRequired && !c.tabTestHolds,
              "\(label): block attached, no check taken or required")
        let a = next(); rig.arm(a); c.tabTestClick()
        check(fake.confirms == [a] && spy.verifies == 0 && !c.tabTestPending && rig.tabTimers().isEmpty, "\(label): sent at once")
        noLeak(rig, label)
        scenarios += 1
    }
    do {
        let rig = TabRig(preferences: true); let c = rig.controller, fake = rig.fake, spy = rig.spy
        let label = "other app automatic"
        rig.review(tabWords, tabOther, released: true)
        check(c.tabTestCounting && spy.takes.isEmpty, "\(label): counting, no check taken")
        let a = next(); rig.arm(a)
        rig.advance(c.quickDelay + 0.01)
        check(fake.confirms == [a] && spy.verifies == 0 && !c.tabTestPending, "\(label): sent at the end as before")
        noLeak(rig, label)
        scenarios += 1
    }
    do {
        let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
        let label = "direct unscoped"
        let safariBlock = LiveAgentWindowReference(tabSafari)!.adding(to: tabWords)
        rig.direct(safariBlock)
        check(fake.draft == safariBlock && c.tabTestReference == nil && spy.takes.isEmpty && !c.tabTestRequired,
              "\(label): no review, no check, not required")
        let a = next(); rig.arm(a); c.tabTestClick()
        check(fake.confirms == [a] && spy.verifies == 0 && !c.tabTestPending, "\(label): sent at once")
        noLeak(rig, label)
        scenarios += 1
    }
    do {
        let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
        let label = "direct after a Safari review"
        rig.review(tabWords, tabSafari)
        check(c.tabTestRequired && spy.takes.count == 1, "\(label): the review required its check")
        c.tabTestClose()
        check(spy.cancels == 1 && spy.verifies == 0, "\(label): close cancels an unused check once")
        rig.direct(tabWords)
        check(!c.tabTestRequired && !c.tabTestHolds && spy.takes.count == 1, "\(label): nothing carried over")
        let a = next(); rig.arm(a); c.tabTestClick()
        check(fake.confirms == [a] && spy.verifies == 0 && spy.cancels == 1, "\(label): sent at once")
        noLeak(rig, label)
        scenarios += 1
    }
    do {
        let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
        let label = "Safari without the block"
        let ref = LiveAgentWindowReference(tabSafari)!
        rig.review(tabPlain, tabSafari)
        check(fake.draft == tabPlain && spy.takes == [ref] && c.tabTestRequired && c.tabTestHolds,
              "\(label): no block yet; the open's one check is held, required")
        let a = next(); rig.arm(a); c.tabTestClick()
        check(fake.confirms == [a] && spy.verifies == 0 && !c.tabTestPending, "\(label): words without the block go as before, unasked")
        c.tabTestToggleWindowRef(true)
        check(ref.isIncluded(in: fake.draft), "\(label): block put in by hand")
        let b = next(); rig.arm(b); c.tabTestClick()
        check(fake.confirms == [a] && spy.verifies == 1 && c.tabTestPending, "\(label): a hand-added block waits for the same check")
        spy.answer(true)
        check(fake.confirms == [a, b] && ref.isIncluded(in: fake.draft) && spy.cancels == 1, "\(label): passed, sent once with the block")
        spy.answerAll(true); rig.replayAll()
        check(fake.confirms == [a, b], "\(label): nothing more")
        noLeak(rig, label)
        scenarios += 1
    }
    do {
        let rig = TabRig(offer: false); let c = rig.controller, fake = rig.fake, spy = rig.spy
        let label = "Safari without the block, none offered"
        let ref = LiveAgentWindowReference(tabSafari)!
        rig.review(tabPlain, tabSafari)
        check(spy.takes == [ref] && c.tabTestRequired && !c.tabTestHolds, "\(label): asked, none given, required")
        c.tabTestToggleWindowRef(true)
        check(fake.draft == tabPlain && !ref.isIncluded(in: fake.draft), "\(label): an unverifiable window is not offered")
        let a = next(); rig.arm(a); c.tabTestClick()
        check(fake.confirms == [a] && fake.draft == tabPlain, "\(label): the words alone go as before")
        noLeak(rig, label)
        scenarios += 1
    }
    do {
        let rig = TabRig(); let c = rig.controller, fake = rig.fake, spy = rig.spy
        let label = "Safari block taken out by hand"
        rig.review(tabWords, tabSafari)
        c.tabTestToggleWindowRef(false)
        check(fake.draft == tabWords && c.tabTestHolds, "\(label): block out, check still held")
        let a = next(); rig.arm(a); c.tabTestClick()
        check(fake.confirms == [a] && spy.verifies == 0, "\(label): sent without asking")
        c.tabTestClose()
        check(spy.cancels == 1, "\(label): the unused check is cancelled once")
        noLeak(rig, label)
        scenarios += 1
    }
    do {
        let rig = TabRig(); let c = rig.controller, fake = rig.fake
        let label = "test host without an offered check"
        c.takeTabCheck = nil
        rig.review(tabWords, tabSafari)
        check(!c.tabTestRequired && !c.tabTestHolds && rig.spy.takes.isEmpty,
              "\(label): not required only because this binary is not the production host")
        let a = next(); rig.arm(a); c.tabTestClick()
        check(fake.confirms == [a], "\(label): sent as in .12")
        noLeak(rig, label)
        scenarios += 1
    }

    print(failures == 0 ? "live-agent-tab-pass \(scenarios)" : "live-agent-tab-failures \(failures)")
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { tabRun() })
