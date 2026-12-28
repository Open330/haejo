// Offscreen checks for the Haejo Live agent panel (test only).
//
// tests/test_live_agent_panel.py builds this in a temporary folder:
//   * the part above "@@ main" is appended to a temporary copy of
//     setup/LiveAgentController.swift, so it reaches the controller's private
//     views and actions without any production hook;
//   * the part below is main.swift, placed after the stubs taken from
//     tests/fixtures/live_controller_check.swift (everything before its
//     `@MainActor func run()`), compiled with the real LiveController.swift.
//
// The session is a fake with the LiveAgentSession contract's members; the
// contract types, LiveAgentSession, LiveTendTransport and DesktopSession are
// stubs, never invoked. Nothing is ordered on screen, nothing activates, the
// activation policy is .prohibited, and no speech, Tend, process, connection
// or event is used. Actions are called directly.

// MARK: Companion (same file as LiveAgentController)

extension LiveAgentController {
    /// Opens the injected session and lays the hidden panel out. Never shown.
    func testMount(draft: String) -> LivePanelWindow { prepare(draft: draft) }
    /// showReview's path without placing or ordering anything.
    func testMountReview(draft: String, target: LiveTarget) -> LivePanelWindow { prepareReview(draft: draft, target: target) }
    var testWindowRef: NSButton { windowRefBox }
    var testGuide: NSTextField { reviewGuide }
    var testReviewState: LiveAgentReview? { review }
    func testToggleWindowRef(_ on: Bool) { windowRefBox.state = on ? .on : .off; windowRefToggled() }
    /// The send click's window check alone (a real click cannot be made offscreen).
    func testWindowStillShown() -> Bool { windowStillShown() }
    func testWidth(_ width: CGFloat) { applyWidth(width); render() }
    var testOpen: Bool { isOpen }
    var testSend: LiveConfirmControl { sendControl }
    var testHold: LiveHoldControl { holdControl }
    var testStop: NSButton { stopButton }
    var testRefresh: NSButton { refreshButton }
    var testCloseButton: NSButton { closeButton }
    var testPopup: NSPopUpButton { popup }
    var testExecuteBox: NSButton { executeBox }
    var testExecuteNote: NSTextField { executeNote }
    var testDraft: LiveAgentDraftView { draftView }
    var testDraftScroll: NSScrollView { draftScroll }
    var testPartial: NSTextField { partialLine }
    var testStatus: NSTextField { statusLine }
    var testStatusIcon: NSImageView { statusIcon }
    var testScope: NSTextField { scopeNote }
    var testDestLine: NSTextField { destLine }
    var testProjectLine: NSTextField { projectLine }
    var testChip: LiveChipView { chipView }
    var testChipText: String { chipText.stringValue }
    var testReview: NSButton { reviewButton }
    /// The menu choice path without ordering anything: true when an open panel is kept as is.
    func testReshow(draft: String) -> Bool { keepsOpen(draft: draft) }
    func testPressReview() { reviewPressed() }
    func testClickSend() { sendClicked() }
    func testChoose(_ index: Int) { popup.selectItem(at: index); popupChanged() }
    func testToggleExecute(_ on: Bool) { executeBox.state = on ? .on : .off; executeToggled() }
    func testType(_ text: String) {
        draftView.string = text
        textDidChange(Notification(name: NSText.didChangeNotification, object: draftView))
    }
    func testPressStop() { stopPressed() }
    func testPressRefresh() { refreshPressed() }
    func testPressClose() { closePressed() }
    func testEscape() { escapePressed() }
    func testSuspend() { suspend() }
    func testRuntimeStop() { runtimeStop() }
    var testAnswerButton: NSButton { answerButton }
    var testAnswerRowHidden: Bool { answerRow.isHidden }
    var testAnswerLine: NSTextField { answerLine }
    var testAnswerScroll: NSScrollView { answerScroll }
    var testAnswerView: LiveAgentAnswerView { answerView }
    var testAnswerHeight: CGFloat { answerHeight?.constant ?? 0 }
    var testDraftHeight: CGFloat { draftHeightRule?.constant ?? 0 }
    /// A lookup task exists that has not landed yet.
    var testAnswerPending: Bool { answerTask != nil }
    var testPanelHeight: CGFloat { panel?.frame.height ?? 0 }
    func testPressAnswer() { answerPressed() }
    func testMaxHeight(_ height: CGFloat?) { maxPanelHeightOverride = height; render() }
    // Default agent and quick send.
    var testPinRow: NSStackView { pinRow }
    var testPinLine: NSTextField { pinLine }
    var testPinButton: NSButton { pinButton }
    var testUnpinButton: NSButton { unpinButton }
    var testQuickBox: NSButton { quickBox }
    var testQuickSaveBox: NSButton { quickSaveBox }
    var testQuickRow: NSStackView { quickRow }
    var testQuickLine: NSTextField { quickLine }
    var testQuickStop: NSButton { quickStop }
    /// A quick send is under way (waiting for the pin or counting down).
    var testQuickActive: Bool { quick != nil }
    /// Its countdown runs (the pinned agent is selected).
    var testQuickCounting: Bool { quick?.target != nil }
    func testPressPin() { pinPressed() }
    func testPressUnpin() { unpinPressed() }
    func testToggleQuick(_ on: Bool) { quickBox.state = on ? .on : .off; quickToggled() }
    func testToggleQuickSave(_ on: Bool) { quickSaveBox.state = on ? .on : .off; quickSaveToggled() }
    // Preview.13: quick everyday tasks, a separate consent.
    var testQuickTasksBox: NSButton { quickTasksBox }
    func testToggleQuickTasks(_ on: Bool) { quickTasksBox.state = on ? .on : .off; quickTasksToggled() }
    /// A reply line on screen when the talk button next goes down (what the press reads to call the words
    /// a follow-up). No lookup is made; the next render drops it as for any new words.
    func testReplyOnScreen() { answerPhase = .failed }
    func testPressQuickStop() { quickStopPressed() }
    func testFocusLeft() { focusLeft() }
    /// showReview's steps without placing or ordering anything (visibility is injected).
    func testShowReview(draft: String, target: LiveTarget) {
        let released = nextReleasedSpeech
        nextReleasedSpeech = false
        userActivity()
        _ = prepareReview(draft: draft, target: target)
        if released { quickStart(spoken: draft, origin: .live) }
    }
    /// An automatic answer run is on (its next lookup or the lookup itself pending).
    var testAutoRunning: Bool { autoRunning }
    /// The panel re-reads the session, as on any session change.
    func testRender() { render() }
    /// The talk control's press path.
    func testPressHold() { holdPressed() }
    /// show(draft:)'s steps without placing or ordering anything (the Live-off guard is the app's).
    func testShowDraft(_ draft: String) {
        nextReleasedSpeech = false
        userActivity()
        if panel != nil, keepsOpen(draft: draft) { return }
        _ = prepare(draft: draft)
        suggestHanded(draft)
    }
}

// @@ main

// MARK: Contract stubs (never invoked)

struct LiveAgentDestination: Equatable, Sendable {
    let pane: String
    let agentSessionID: String
    let kind: String
    let project: String
    let session: String
    let socket: String
    var displayName: String {
        "\(kind == "codex" ? "Codex" : "Claude Code") · \((project as NSString).lastPathComponent) · \(session) · \(pane)"
    }
}

struct LiveAgentRequest: Equatable, Sendable {
    let destination: LiveAgentDestination
    let text: String
    let execute: Bool
    let dispatchID: UUID
}

enum LiveAgentDelivery: Equatable, Sendable { case queued(String), unavailable, changed, uncertain }

/// The send limit only (same value as setup/LiveAgentSession.swift).
enum LiveAgentText { static let limit = 2000 }

protocol LiveAgentTransport: Sendable {
    func destinations() async throws -> [LiveAgentDestination]
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery
}

actor LiveTendTransport: LiveAgentTransport {
    init() {}
    /// Same shape as the real nonisolated property; this stub keeps nothing.
    nonisolated var preferCandidate: (@Sendable (String, String) -> Bool)? { get { nil } set {} }
    func destinations() async throws -> [LiveAgentDestination] { [] }
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery { .unavailable }
}

enum DesktopSession: Equatable {
    case available, locked, unavailable
    static func current() -> Self { .unavailable }
}

@MainActor final class LiveAgentSession {
    init(speech: LiveSpeechDriving, transport: any LiveAgentTransport, available: @escaping @MainActor () -> Bool) {}
    var onChange: (() -> Void)?
    var pinnedMatch: ((LiveAgentDestination) -> Bool)?
    var onAcceptedSpeech: ((String) -> Void)?
    var onFreshSpeech: ((String) -> Void)?
    private(set) var destinations: [LiveAgentDestination] = []
    private(set) var selected: LiveAgentDestination?
    private(set) var draft = ""
    private(set) var partial = ""
    private(set) var execute = false
    var status: String { "" }
    var isRecording: Bool { false }
    var isSending: Bool { false }
    var canEdit: Bool { false }
    var canRecord: Bool { false }
    var canRefresh: Bool { false }
    var isLoading: Bool { false }
    var canReview: Bool { false }
    var approvalID: UInt64? { nil }
    func open(draft: String) {}
    func close() {}
    func refresh() {}
    func review() {}
    func select(_ target: LiveAgentDestination?) {}
    func edit(_ text: String) {}
    func setExecute(_ enabled: Bool) {}
    func pressBegan() {}
    func pressEnded() {}
    func stop() {}
    func confirm(approvalID: UInt64) {}
}

// MARK: Fake session and clock

@MainActor final class FakeAgentSession: LiveAgentSessionDriving {
    var onChange: (() -> Void)?
    var destinations: [LiveAgentDestination] = []
    var selected: LiveAgentDestination?
    var draft = ""
    var partial = ""
    var execute = false
    var status = ""
    var isRecording = false
    var isSending = false
    var canEdit = true
    var canRecord = true
    var canRefresh = true
    var isLoading = false
    var canReview = false
    var approvalID: UInt64?
    /// Declared with the protocol's exact type so it is the witness, not the extension's nil.
    var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)?
    var calls: [String] = []
    var edits: [String] = []
    var confirms: [UInt64] = []
    /// What the panel installed: the pin match and the two dictation reports.
    var pinnedMatch: ((LiveAgentDestination) -> Bool)?
    var accepted: ((String) -> Void)?
    var fresh: ((String) -> Void)?
    var installs = 0

    func reset() {
        destinations = []; selected = nil; draft = ""; partial = ""; execute = false; status = ""
        isRecording = false; isSending = false; canEdit = true; canRecord = true; canRefresh = true; approvalID = nil
        isLoading = false; canReview = false; lastQueued = nil
    }
    func installAutomation(pinned: ((LiveAgentDestination) -> Bool)?, accepted: ((String) -> Void)?,
                           fresh: ((String) -> Void)?) {
        installs += 1
        pinnedMatch = pinned; self.accepted = accepted; self.fresh = fresh
    }
    /// The real session's order for a successful dictation: draft, changed(), accepted, then fresh only
    /// when it was pressed on an empty draft and released.
    func speak(_ text: String, released: Bool) {
        let wasEmpty = draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        draft = wasEmpty ? text : draft + " " + text
        changed()
        accepted?(draft)
        if wasEmpty && released { fresh?(draft) }
    }
    func changed() { onChange?() }
    func open(draft: String) { calls.append("open"); self.draft = draft }
    func close() { calls.append("close") }
    func refresh() { calls.append("refresh") }
    func review() { calls.append("review"); canReview = false; changed() }
    func select(_ target: LiveAgentDestination?) { calls.append("select \(target?.pane ?? "nil")"); selected = target; changed() }
    func edit(_ text: String) { calls.append("edit"); edits.append(text); draft = text; changed() }
    func setExecute(_ enabled: Bool) { calls.append("execute \(enabled)"); execute = enabled; changed() }
    func pressBegan() { calls.append("pressBegan") }
    func pressEnded() { calls.append("pressEnded") }
    func stop() { calls.append("stop") }
    func confirm(approvalID: UInt64) { calls.append("confirm"); confirms.append(approvalID) }
}

/// A session that does not report receipts: the protocol extension's nil applies.
@MainActor final class BareAgentSession: LiveAgentSessionDriving {
    var onChange: (() -> Void)?
    var destinations: [LiveAgentDestination] { [] }
    var selected: LiveAgentDestination? { nil }
    var draft: String { "" }
    var partial: String { "" }
    var execute: Bool { false }
    var status: String { "" }
    var isRecording: Bool { false }
    var isSending: Bool { false }
    var canEdit: Bool { false }
    var canRecord: Bool { false }
    var canRefresh: Bool { false }
    var isLoading: Bool { false }
    var canReview: Bool { false }
    var approvalID: UInt64? { nil }
    func open(draft: String) {}
    func close() {}
    func refresh() {}
    func review() {}
    func select(_ target: LiveAgentDestination?) {}
    func edit(_ text: String) {}
    func setExecute(_ enabled: Bool) {}
    func pressBegan() {}
    func pressEnded() {}
    func stop() {}
    func confirm(approvalID: UInt64) {}
}

/// In-memory preferences for the real LiveAgentDefaults: nothing reaches cfprefsd, a plist or settings.
final class MemoryDefaults: UserDefaults {
    var store: [String: Any] = [:]
    init() { super.init(suiteName: nil)! }
    override func object(forKey defaultName: String) -> Any? { store[defaultName] }
    override func set(_ value: Any?, forKey defaultName: String) {
        if let value = value { store[defaultName] = value } else { store[defaultName] = nil }
    }
    override func removeObject(forKey defaultName: String) { store[defaultName] = nil }
}

/// The answer lookup's other end: records each call, returns the set reply. No Tend.
@MainActor final class AnswerDesk {
    var calls: [(destination: LiveAgentDestination, dispatchID: UUID)] = []
    var reply: (state: String, body: String)?
    var available = true
}

/// Lets main-actor tasks (the lookup) run; bounded, offscreen, no events.
@MainActor func agentSettle(_ controller: LiveAgentController, rounds: Int = 200) {
    var left = rounds
    while left > 0 {
        RunLoop.main.run(mode: .default, before: Date(timeIntervalSinceNow: 0.005))
        left -= 1
        if !controller.testAnswerPending && left < rounds - 3 { break }
    }
}

/// What the panel scheduled, made and announced; a class so closures share it.
@MainActor final class AgentRecorder {
    var timers: [AgentTimer] = []
    var made = 0
    var announced: [String] = []
    /// A virtual clock (seconds); only the quick-send rig moves it.
    var now: TimeInterval = 0
}

@MainActor final class AgentTimer {
    let delay: TimeInterval
    let action: @MainActor () -> Void
    var cancelled = false
    var fired = false
    /// When it falls due on the recorder's virtual clock.
    var due: TimeInterval
    init(_ delay: TimeInterval, _ action: @escaping @MainActor () -> Void) { self.delay = delay; self.action = action; due = delay }
    func fire() { if !cancelled && !fired { fired = true; action() } }
    var live: Bool { !cancelled && !fired }
}

/// A lookup that can be held open (a slow or hung Tend) and resumed later.
@MainActor final class HeldLookup {
    var hold = false
    var waiting: [CheckedContinuation<(state: String, body: String)?, Never>] = []
    func resume(_ reply: (state: String, body: String)?) {
        let all = waiting
        waiting = []
        for continuation in all { continuation.resume(returning: reply) }
    }
}

/// Tend's wait's other end: records each call, hands out the queued replies in order and then the
/// set one; may be held open like a wait Tend has not returned yet. No Tend.
@MainActor final class WaitDesk {
    var calls: [(destination: LiveAgentDestination, dispatchID: UUID)] = []
    var queued: [(state: String, body: String)?] = []
    var reply: (state: String, body: String)?
    let held = HeldLookup()
    func next() -> (state: String, body: String)? { queued.isEmpty ? reply : queued.removeFirst() }
}

/// What the automatic run may see: whether the panel counts as on screen.
@MainActor final class AutoProbe { var visible = true }

// MARK: Layout audit

@MainActor func agentLeaves(_ view: NSView) -> [NSView] {
    var out: [NSView] = []
    for sub in view.subviews where !sub.isHidden {
        if sub is NSControl || sub is LivePointerControl || sub is NSScrollView { out.append(sub) } else { out += agentLeaves(sub) }
    }
    return out
}

@MainActor func agentAllViews(_ view: NSView) -> [NSView] { view.subviews + view.subviews.flatMap(agentAllViews) }

@MainActor func agentName(_ view: NSView) -> String {
    if let control = view as? LivePointerControl { return "control '\(control.title)'" }
    if view is NSPopUpButton { return "popup" }
    if let button = view as? NSButton { return "button '\(button.title)'" }
    if let field = view as? NSTextField { return "text '\(field.stringValue.prefix(16))'" }
    return String(describing: type(of: view))
}

/// Leaves outside the panel, overlapping each other, clipped or squeezed.
@MainActor func agentAudit(_ root: NSView) -> [String] {
    var found: [String] = []
    let bounds = root.bounds.insetBy(dx: -0.5, dy: -0.5)
    var frames: [(name: String, frame: NSRect)] = []
    for leaf in agentLeaves(root) {
        let frame = leaf.convert(leaf.bounds, to: root)
        let name = agentName(leaf)
        if frame.width < 1 || frame.height < 1 {
            if !(leaf is NSImageView) { found.append("collapsed \(name)") }
            continue
        }
        if !bounds.contains(frame) { found.append("outside \(name) \(frame)") }
        if let field = leaf as? NSTextField, !field.isEditable, field.maximumNumberOfLines == 0, let cell = field.cell {
            let need = cell.cellSize(forBounds: NSRect(x: 0, y: 0, width: frame.width, height: 10_000)).height
            if need > frame.height + 1 { found.append("clipped \(name) \(need) > \(frame.height)") }
        }
        if let control = leaf as? LivePointerControl, control.intrinsicContentSize.width > frame.width + 0.5 {
            found.append("squeezed \(name)")
        }
        if let button = leaf as? NSButton, !(button is NSPopUpButton), button.fittingSize.width > frame.width + 1 {
            found.append("squeezed \(name)")
        }
        frames.append((name, frame))
    }
    for i in frames.indices {
        for j in frames.indices where j > i {
            let overlap = frames[i].frame.intersection(frames[j].frame)
            if !overlap.isNull, overlap.width > 0.5, overlap.height > 0.5 { found.append("overlap \(frames[i].name) / \(frames[j].name)") }
        }
    }
    return found
}

// MARK: Scenes

let agentDests = [
    LiveAgentDestination(pane: "%31", agentSessionID: "test-31", kind: "codex", project: "/Users/test/workspace/haejo",
                         session: "work", socket: "/tmp/tend-test/default"),
    LiveAgentDestination(pane: "%42", agentSessionID: "test-42", kind: "claude_code", project: "/Users/test/workspace/haejo-live",
                         session: "live", socket: "/tmp/tend-test/default"),
]
let agentLongDest = LiveAgentDestination(
    pane: "%1234", agentSessionID: "test-long", kind: "claude_code",
    project: "/Users/test/workspace/아주-긴-프로젝트-이름/하위-폴더/또-하위-폴더/haejo-live-agent-panel-layout-check",
    session: "매우-긴-세션-이름-for-layout-check", socket: "/tmp/tend-test/other")
let agentDraft = "이 페이지를 요약해 줘"
let agentTaskDraft = "다운로드 폴더에서 가장 최근 파일 찾아 줘"
let agentLongDraft = (1...12).map { "\($0)번째 줄: 다운로드 폴더에서 지난주에 받은 PDF를 찾아서 이름과 받은 날짜를 표로 정리해 줘." }
    .joined(separator: "\n")

struct AgentScene {
    let name: String
    let setup: @MainActor (FakeAgentSession) -> Void
}

// Statuses are the real session's wording for the same state.
let agentScenes: [AgentScene] = [
    AgentScene(name: "loading") { s in
        s.isLoading = true; s.canRefresh = false; s.status = "에이전트 목록을 불러오고 있어요…"
    },
    AgentScene(name: "no-tend") { s in
        s.status = "Tend에 연결된 에이전트가 없어요. Tend에서 Codex나 Claude Code를 띄운 뒤 다시 찾기를 눌러 주세요."
    },
    AgentScene(name: "unselected") { s in
        s.destinations = agentDests; s.draft = agentDraft; s.status = "보낼 에이전트를 골라 주세요."
    },
    AgentScene(name: "question-arming") { s in
        s.destinations = agentDests; s.selected = agentDests[0]; s.draft = agentDraft; s.status = "내용과 대상을 확인해 주세요…"
    },
    AgentScene(name: "question-armed") { s in
        s.destinations = agentDests; s.selected = agentDests[0]; s.draft = agentDraft; s.approvalID = 11
        s.status = "\(agentDests[0].displayName)에 질문으로 보낼 수 있어요."
    },
    AgentScene(name: "task-armed") { s in
        s.destinations = agentDests; s.selected = agentDests[1]; s.draft = agentTaskDraft; s.execute = true; s.approvalID = 12
        s.status = "\(agentDests[1].displayName)에 작업 실행으로 보낼 수 있어요."
    },
    AgentScene(name: "recording") { s in
        s.destinations = agentDests; s.selected = agentDests[0]; s.draft = agentDraft; s.isRecording = true
        s.canEdit = false; s.canRecord = false; s.partial = "핵심만 세 줄로"; s.status = "듣고 있어요. 다 말했으면 버튼을 놓아 주세요."
    },
    AgentScene(name: "recording-empty") { s in
        s.destinations = agentDests; s.isRecording = true; s.canEdit = false; s.canRecord = false
        s.status = "받아쓰기를 준비하고 있어요…"
    },
    AgentScene(name: "sending") { s in
        s.destinations = agentDests; s.selected = agentDests[0]; s.draft = agentDraft; s.isSending = true
        s.canEdit = false; s.canRecord = false; s.canRefresh = false
        s.status = "Tend에 전달하고 있어요…"
    },
    AgentScene(name: "uncertain") { s in
        s.destinations = agentDests; s.selected = agentDests[0]; s.draft = agentDraft
        s.status = "전달됐는지 확인할 수 없어요. 다시 보내기 전에 Tend에서 확인해 주세요."
    },
    AgentScene(name: "held") { s in
        s.destinations = agentDests; s.selected = agentDests[0]; s.draft = agentDraft; s.canReview = true
        s.status = "취소했어요. 아무것도 보내지 않았어요."
    },
    AgentScene(name: "long") { s in
        s.destinations = [agentLongDest] + agentDests; s.selected = agentLongDest; s.draft = agentLongDraft
        s.execute = true; s.approvalID = 13
        s.status = "\(agentLongDest.displayName)에 작업 실행으로 보낼 수 있어요."
    },
]

// Review from Live: spoken words handed over with the pinned window.
let reviewTarget = LiveTarget(bundle: "com.apple.Safari", pid: 4242, windowID: 77,
                              frame: CGRect(x: 913, y: 517, width: 800, height: 600), name: "Secret Title")
let reviewBadTarget = LiveTarget(bundle: "bad bundle/../x", pid: 4242, windowID: 77,
                                 frame: CGRect(x: 0, y: 0, width: 800, height: 600), name: "Sheet")
let reviewLongDraft = "이 화면에서 " + String(repeating: "가", count: LiveAgentText.limit - 10)

struct AgentReviewScene {
    let name: String
    let draft: String
    let target: LiveTarget
    let block: Bool           // the window block starts included
    let offered: Bool         // the checkbox is shown
    let enabled: Bool         // and can be toggled now
    let guide: LiveAgentReviewKind
}

@MainActor func reviewGuideText(_ kind: LiveAgentReviewKind) -> String {
    switch kind {
    case .action: return LiveAgentController.guideAction
    case .reading: return LiveAgentController.guideReading
    case .either: return LiveAgentController.guideEither
    }
}

let agentReviewScenes: [AgentReviewScene] = [
    AgentReviewScene(name: "review-save", draft: "저장 버튼 눌러 줘", target: reviewTarget, block: true, offered: true,
                     enabled: true, guide: .action),
    AgentReviewScene(name: "review-summary", draft: "이 페이지를 요약해 줘", target: reviewTarget, block: true, offered: true,
                     enabled: true, guide: .reading),
    AgentReviewScene(name: "review-english", draft: "Click the Save button on this page", target: reviewTarget, block: true,
                     offered: true, enabled: true, guide: .action),
    AgentReviewScene(name: "review-general", draft: "Explain recursion in one paragraph", target: reviewTarget, block: false,
                     offered: true, enabled: true, guide: .reading),
    AgentReviewScene(name: "review-too-long", draft: reviewLongDraft, target: reviewTarget, block: false, offered: true,
                     enabled: false, guide: .either),
    AgentReviewScene(name: "review-bad-target", draft: "저장 버튼 눌러 줘", target: reviewBadTarget, block: false, offered: false,
                     enabled: false, guide: .action),
]

// The reply to a queued request, read on the person's press. Lines are the agent's report, never a verified result.
let answerSummary = "테스트용 요약이에요.\n1. 첫째 줄\n2. 둘째 줄\n3. 셋째 줄"
let answerLongBody = (1...80).map { "\($0)번째 답변 줄 https://example.invalid/\($0) 테스트 문장이에요." }
    .joined(separator: "\r\n") + String(repeating: "가", count: 2000)
let answerDirtyBody = "앞\u{0007}뒤\u{202E}거꾸로\r\n다음 줄 <b>굵게</b> [링크](https://example.invalid)"

struct AgentAnswerScene {
    let name: String
    let reply: (state: String, body: String)?
    let line: String
    let body: String?         // the exact text shown, nil when no reply box
}

let agentAnswerScenes: [AgentAnswerScene] = [
    AgentAnswerScene(name: "answer-completed", reply: ("completed", answerSummary),
                     line: "에이전트가 보낸 답변", body: answerSummary),
    AgentAnswerScene(name: "answer-long", reply: (" COMPLETED ", answerLongBody),
                     line: "에이전트가 보낸 답변", body: nil),
    AgentAnswerScene(name: "answer-dirty", reply: ("completed", answerDirtyBody),
                     line: "에이전트가 보낸 답변",
                     body: "앞뒤거꾸로\n다음 줄 <b>굵게</b> [링크](https://example.invalid)"),
    AgentAnswerScene(name: "answer-pending", reply: ("pending", ""), line: "요청을 전달했어요. 아직 답변이 없어요.", body: nil),
    AgentAnswerScene(name: "answer-claimed", reply: ("claimed", ""),
                     line: "에이전트가 처리 중이에요.", body: nil),
    AgentAnswerScene(name: "answer-blocked", reply: ("blocked", "승인이 필요해요."), line: "에이전트가 진행하지 못했다고 알렸어요.",
                     body: "승인이 필요해요."),
    AgentAnswerScene(name: "answer-declined", reply: ("declined", "읽기 전용 요청이라 하지 않았어요."),
                     line: "에이전트가 요청을 거절했어요.", body: "읽기 전용 요청이라 하지 않았어요."),
    AgentAnswerScene(name: "answer-failed", reply: ("failed", "테스트 오류"), line: "에이전트가 실패했다고 알렸어요.", body: "테스트 오류"),
    AgentAnswerScene(name: "answer-expired", reply: ("expired", ""), line: "처리되지 않은 채 요청이 만료됐어요.", body: nil),
    AgentAnswerScene(name: "answer-cancelled", reply: ("canceled", ""), line: "요청이 취소됐어요.", body: nil),
    AgentAnswerScene(name: "answer-unknown", reply: ("mystery", "?"), line: "알 수 없는 상태예요. Tend에서 확인해 주세요.", body: "?"),
    AgentAnswerScene(name: "answer-error", reply: nil, line: "답변을 읽지 못했어요. 잠시 뒤 다시 눌러 주세요.", body: nil),
]

/// Words a report line must never use: it is the agent's word, not a checked result.
let answerOverclaims = ["성공", "검증", "확인됐", "완료됐"]

// MARK: Run

@MainActor func agentRun() -> Int32 {
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    let app = NSApplication.shared
    _ = app.setActivationPolicy(.prohibited)

    let fake = FakeAgentSession()
    let record = AgentRecorder()
    let controller = LiveAgentController(makeSession: { record.made += 1; return fake }, after: { delay, action in
        let timer = AgentTimer(delay, action)
        record.timers.append(timer)
        return { timer.cancelled = true }
    })
    controller.announce = { text, _ in record.announced.append(text) }
    var rendered = 0

    // Scenes at both widths and appearances: layout, then what each control offers.
    for width in [LiveAgentController.width, LiveAgentController.compactWidth] {
        for appearance in [NSAppearance.Name.aqua, .darkAqua] {
            for scene in agentScenes {
                fake.reset()
                scene.setup(fake)
                let panel = controller.testMount(draft: fake.draft)
                panel.appearance = NSAppearance(named: appearance)
                controller.testWidth(width)
                guard let root = panel.contentView else { check(false, "no content"); continue }
                root.layoutSubtreeIfNeeded()
                let label = "\(scene.name) \(Int(width)) \(appearance.rawValue)"
                check(root.frame.width == width, "\(label): width \(root.frame.width)")
                for finding in agentAudit(root) { check(false, "\(label): \(finding)") }
                guard let rep = root.bitmapImageRepForCachingDisplay(in: root.bounds) else { check(false, "\(label): no bitmap"); continue }
                root.cacheDisplay(in: root.bounds, to: rep)

                let send = controller.testSend
                check(send.isEnabled == (fake.approvalID != nil), "\(label): send armed only with an approvalID")
                check(send.boundKey == fake.approvalID, "\(label): send bound to the current approvalID")
                check(send.title == (fake.execute ? "작업 요청" : "질문 보내기"), "\(label): send title")
                check(!send.isHiddenOrHasHiddenAncestor, "\(label): send always visible")
                check(controller.testPartial.isHidden == !fake.isRecording, "\(label): partial only while recording")
                if fake.isRecording, !fake.partial.isEmpty {
                    check(controller.testPartial.stringValue.contains(fake.partial), "\(label): partial shown")
                    check(!controller.testDraft.string.contains(fake.partial), "\(label): partial kept out of the draft")
                }
                check(controller.testStop.isHidden == !(fake.isRecording || fake.isSending), "\(label): stop while busy")
                check(controller.testHold.isEnabled == (fake.canRecord || fake.isRecording), "\(label): talk availability")
                check(controller.testHold.isHidden == (fake.isSending && !fake.isRecording), "\(label): stop replaces talk while sending")
                check(controller.testDraft.isEditable == fake.canEdit, "\(label): draft editable")
                check(controller.testDraft.string == fake.draft, "\(label): draft shown")
                check(controller.testExecuteBox.state == (fake.execute ? .on : .off), "\(label): option state")
                check(controller.testExecuteBox.isEnabled == fake.canEdit, "\(label): option availability")
                check(controller.testRefresh.isEnabled == fake.canRefresh, "\(label): refresh availability")
                check(controller.testPopup.isEnabled == (fake.canEdit && !fake.destinations.isEmpty), "\(label): popup availability")
                let selectedIndex = fake.selected.flatMap { fake.destinations.firstIndex(of: $0) }.map { $0 + 1 } ?? 0
                check(controller.testPopup.indexOfSelectedItem == selectedIndex, "\(label): popup selection")
                check(controller.testPopup.numberOfItems == fake.destinations.count + 1, "\(label): popup items")
                let noneTitle = !fake.destinations.isEmpty ? "에이전트 고르기" : fake.isLoading ? "에이전트 찾는 중…" : "찾은 에이전트 없음"
                check(controller.testPopup.itemTitle(at: 0) == noneTitle, "\(label): explicit unselected item")
                if fake.selected == nil {
                    check(controller.testPopup.titleOfSelectedItem == noneTitle, "\(label): popup names the missing choice")
                }
                if let target = fake.selected {
                    check(!controller.testDestLine.isHidden, "\(label): destination line shown")
                    check(controller.testDestLine.stringValue.contains(target.pane), "\(label): pane shown")
                    check(controller.testDestLine.stringValue.contains(target.kind == "codex" ? "Codex" : "Claude Code"), "\(label): kind shown")
                    check(!controller.testProjectLine.isHidden && controller.testProjectLine.toolTip == target.project, "\(label): project shown")
                } else {
                    check(controller.testDestLine.isHidden && controller.testProjectLine.isHidden,
                          "\(label): no repeated destination text without a choice")
                }
                check(controller.testReview.isHiddenOrHasHiddenAncestor == !fake.canReview, "\(label): review only for a held draft")
                check(controller.testReview.title == "다시 검토" && controller.testReview.title != controller.testRefresh.title,
                      "\(label): review is not the list refresh")
                check(!(fake.canReview && fake.approvalID != nil), "\(label): scene sanity")
                check(!controller.testStatus.isHiddenOrHasHiddenAncestor && !controller.testStatus.stringValue.isEmpty,
                      "\(label): status always shown")
                check(controller.testStatusIcon.image != nil, "\(label): status symbol")
                check(controller.testScope.stringValue == "확인한 문장만 보내요. 소리나 화면은 보내지 않아요. Tend와 모델 기록에 남을 수 있어요.",
                      "\(label): scope note")
                check(!controller.testScope.isHiddenOrHasHiddenAncestor, "\(label): scope visible")
                check(controller.testChip.tone != .success, "\(label): no success look")
                if fake.isRecording { check(controller.testChipText == "듣는 중", "\(label): chip names recording") }
                else if fake.isSending { check(controller.testChipText == "보내는 중", "\(label): chip names sending") }
                check(!answerOverclaims.contains { controller.testChipText.contains($0) }, "\(label): chip claims nothing")
                check(controller.testExecuteNote.stringValue.contains(fake.execute ? "작업 요청" : "질문으로"), "\(label): option note")
                rendered += 1
            }
        }
    }
    // Review scenes: verbatim words, the optional window block, guidance; nothing chosen or armed.
    var reviewed = 0
    let expectedBlock = "참고: 요청 속 화면은 말할 때 앞에 있던 이 창이에요.\n앱 com.apple.Safari · pid 4242 · 창 번호 77"
    for width in [LiveAgentController.width, LiveAgentController.compactWidth] {
        for appearance in [NSAppearance.Name.aqua, .darkAqua] {
            for scene in agentReviewScenes {
                fake.reset()
                fake.destinations = agentDests
                let panel = controller.testMountReview(draft: scene.draft, target: scene.target)
                panel.appearance = NSAppearance(named: appearance)
                controller.testWidth(width)
                guard let root = panel.contentView else { check(false, "no content"); continue }
                root.layoutSubtreeIfNeeded()
                let label = "\(scene.name) \(Int(width)) \(appearance.rawValue)"
                check(root.frame.width == width, "\(label): width \(root.frame.width)")
                for finding in agentAudit(root) { check(false, "\(label): \(finding)") }
                guard let rep = root.bitmapImageRepForCachingDisplay(in: root.bounds) else { check(false, "\(label): no bitmap"); continue }
                root.cacheDisplay(in: root.bounds, to: rep)

                let shown = controller.testDraft.string
                let expected = scene.block ? scene.draft + "\n\n" + expectedBlock : scene.draft
                check(shown == expected && fake.draft == expected, "\(label): draft verbatim, block only when expected")
                check(shown.hasPrefix(scene.draft), "\(label): spoken words first and uncut")
                check(controller.testDraft.isEditable, "\(label): editable")
                check(!shown.contains(scene.target.name) && !shown.contains("913") && !shown.contains("517"),
                      "\(label): no window name or frame")
                if scene.block {
                    check(shown.contains(scene.target.bundle) && shown.contains("pid \(scene.target.pid)")
                          && shown.contains("창 번호 \(scene.target.windowID)"), "\(label): real target fields")
                    check(shown.components(separatedBy: "\n").suffix(2).joined(separator: "\n") == expectedBlock,
                          "\(label): exactly two added lines")
                }
                let box = controller.testWindowRef
                check(box.isHiddenOrHasHiddenAncestor == !scene.offered, "\(label): window option offered")
                check(controller.testReviewState?.reference == LiveAgentWindowReference(scene.target), "\(label): validated reference")
                if scene.offered {
                    check(box.state == (scene.block ? .on : .off), "\(label): option mirrors the text")
                    check(box.isEnabled == scene.enabled, "\(label): option availability")
                    check(box.title == LiveAgentController.windowRefTitle, "\(label): option title")
                }
                check(!controller.testGuide.isHiddenOrHasHiddenAncestor && controller.testGuide.stringValue == reviewGuideText(scene.guide),
                      "\(label): guidance \(controller.testGuide.stringValue)")
                check(!fake.execute && controller.testExecuteBox.state == .off && controller.testSend.title == "질문 보내기",
                      "\(label): mode never chosen for the person")
                check(fake.selected == nil && controller.testPopup.indexOfSelectedItem == 0, "\(label): no destination chosen")
                check(!controller.testSend.isEnabled && fake.confirms.isEmpty, "\(label): nothing armed or sent")
                check(!fake.calls.contains { $0.hasPrefix("execute") || $0.hasPrefix("select") }, "\(label): no choice made")
                reviewed += 1
            }
        }
    }
    check(LiveAgentWindowReference(reviewBadTarget) == nil, "bad bundle refused")
    check(LiveAgentWindowReference(LiveTarget(bundle: "com.x", pid: 0, windowID: 77, frame: .zero, name: "")) == nil, "pid zero refused")
    check(LiveAgentWindowReference(LiveTarget(bundle: "com.x", pid: 9, windowID: 0, frame: .zero, name: "")) == nil, "window zero refused")
    check(LiveAgentController.refersToScreen("저장 버튼 눌러 줘") && LiveAgentController.refersToScreen("이 페이지를 요약해 줘"),
          "both examples point at the screen")
    check(LiveAgentController.reviewKind("저장 버튼 눌러 줘") == .action, "save is an action")
    check(LiveAgentController.reviewKind("이 페이지를 요약해 줘") == .reading, "summary is reading")
    // Generic wording alone never attaches the window; direct references still do.
    for generic in ["이메일 보내 줘", "민지에게 이메일 써 줘", "Send an email to Mina", "I'm here to help, explain recursion",
                    "여기 근처 맛집 알려 줘", "Come here and summarize the plan"] {
        check(!LiveAgentController.refersToScreen(generic), "generic wording stays without the window: \(generic)")
    }
    for direct in ["저장 버튼 눌러 줘", "Click the Save button", "Press Save button", "이 페이지를 요약해 줘",
                   "Summarize this page", "이 메일 요약해 줘", "여기 보이는 표 정리해 줘"] {
        check(LiveAgentController.refersToScreen(direct), "direct wording points at the screen: \(direct)")
    }
    check(LiveAgentController.reviewDraft("이메일 보내 줘", reference: LiveAgentWindowReference(reviewTarget)) == "이메일 보내 줘",
          "generic email request opens without the block")

    // A stale automatic block: the send click takes out exactly the block, sends nothing, keeps the words.
    @MainActor final class WindowProbe { var asked: [LiveAgentWindowReference] = []; var shown = true }
    let probe = WindowProbe()
    controller.windowAvailable = { probe.asked.append($0); return probe.shown }
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMountReview(draft: "저장 버튼 눌러 줘", target: reviewTarget)
    let staleBlock = "저장 버튼 눌러 줘\n\n" + expectedBlock
    check(controller.testWindowStillShown() && probe.asked == [LiveAgentWindowReference(reviewTarget)!]
          && controller.testDraft.string == staleBlock, "shown window: asked once, send goes on unchanged")
    controller.testType("저장 버튼 눌러 줘\n\n" + expectedBlock + " 그리고 닫아 줘")
    probe.asked = []
    check(controller.testWindowStillShown() && probe.asked.count == 1, "exact block amid edited words: still checked, kept")
    controller.testType("저장 버튼만 눌러 줘\n\n참고: 직접 쓴 줄")
    probe.asked = []; probe.shown = false
    check(controller.testWindowStillShown() && probe.asked.isEmpty
          && controller.testDraft.string == "저장 버튼만 눌러 줘\n\n참고: 직접 쓴 줄", "no block: nothing asked, typed text untouched")
    controller.testType(staleBlock)
    let editsBefore = fake.edits.count
    check(!controller.testWindowStillShown(), "gone window stops this send")
    check(controller.testDraft.string == "저장 버튼 눌러 줘" && fake.draft == "저장 버튼 눌러 줘"
          && fake.edits.count == editsBefore + 1, "only the block removed, as one ordinary edit")
    check(fake.confirms.isEmpty && !fake.calls.contains("confirm"), "stale block: nothing sent")
    check(controller.testReviewState == LiveAgentReview(reference: nil) && controller.testWindowRef.isHiddenOrHasHiddenAncestor,
          "stale reference forgotten, cannot be put back")
    check(controller.testGuide.stringValue == LiveAgentController.windowGoneNotice
          && !controller.testGuide.isHiddenOrHasHiddenAncestor && controller.testDraft.isEditable, "notice shown, still editable")
    probe.asked = []
    check(controller.testWindowStillShown() && probe.asked.isEmpty, "remaining words: next send neither blocked nor retargeted")
    controller.testType("저장 버튼 눌러 줘. 다시 봤어요")
    check(controller.testGuide.stringValue == LiveAgentController.reviewGuidance("저장 버튼 눌러 줘. 다시 봤어요", execute: false),
          "the person's edit clears the notice")
    controller.testPressClose()
    controller.windowAvailable = nil

    // Toggling the window block: exact, reversible, an ordinary edit; never a mode or a send.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMountReview(draft: "저장 버튼 눌러 줘", target: reviewTarget)
    let withBlock = "저장 버튼 눌러 줘\n\n" + expectedBlock
    controller.testToggleWindowRef(false)
    check(controller.testDraft.string == "저장 버튼 눌러 줘" && fake.edits.last == "저장 버튼 눌러 줘", "block removed exactly")
    check(controller.testWindowRef.state == .off, "option off")
    controller.testToggleWindowRef(true)
    check(controller.testDraft.string == withBlock && fake.draft == withBlock, "block restored exactly")
    controller.testToggleWindowRef(true)
    check(controller.testDraft.string == withBlock, "never added twice")
    controller.testType("저장 버튼 눌러 줘. 그다음 창을 닫아 줘\n\n" + expectedBlock)
    check(controller.testWindowRef.state == .on, "edited words keep the block")
    controller.testType("저장 버튼 눌러 줘")
    check(controller.testWindowRef.state == .off, "typed removal turns the option off")
    check(!fake.calls.contains { $0.hasPrefix("execute") } && fake.confirms.isEmpty, "toggling chooses and sends nothing")
    controller.testToggleExecute(true)
    check(controller.testGuide.stringValue == LiveAgentController.guideExecuteOn && controller.testSend.title == "작업 요청",
          "person's own work request choice")
    controller.testToggleExecute(false)
    fake.canEdit = false; fake.changed()
    let lockedText = controller.testDraft.string
    controller.testToggleWindowRef(true)
    check(controller.testDraft.string == lockedText && !controller.testWindowRef.isEnabled, "no toggle while locked")
    fake.canEdit = true; fake.changed()

    // Reopen: a menu re-show keeps everything; close forgets; reopening gives the same review again.
    fake.selected = agentDests[1]; fake.changed()
    check(controller.testReshow(draft: ""), "review panel kept on re-show")
    check(controller.testReviewState != nil && !controller.testGuide.isHiddenOrHasHiddenAncestor
          && fake.selected == agentDests[1], "review state and choice kept on re-show")
    controller.testPressClose()
    check(controller.testReviewState == nil && controller.testDraft.string.isEmpty, "close forgets the review")
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMountReview(draft: "이 페이지를 요약해 줘", target: reviewTarget)
    check(controller.testDraft.string == "이 페이지를 요약해 줘\n\n" + expectedBlock && fake.calls.last == "open",
          "reopened review starts the same")
    // The direct path after a review: raw draft, no review controls.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "이 페이지를 요약해 줘")
    check(controller.testDraft.string == "이 페이지를 요약해 줘" && controller.testReviewState == nil
          && controller.testWindowRef.isHiddenOrHasHiddenAncestor && controller.testGuide.isHiddenOrHasHiddenAncestor,
          "direct show stays as it was")
    controller.testPressClose()

    check(record.made == 1,"one session for every open")

    // Choosing: explicit none, then each destination by its own row.
    fake.reset(); fake.destinations = agentDests; fake.draft = agentDraft
    _ = controller.testMount(draft: agentDraft)
    controller.testChoose(2)
    check(fake.selected == agentDests[1] && fake.calls.last == "select %42", "choose second")
    controller.testChoose(0)
    check(fake.selected == nil && fake.calls.last == "select nil", "choose none")

    // Editing: typed text goes to the session; a later session draft replaces it.
    controller.testType("고친 문장")
    check(fake.edits.last == "고친 문장" && controller.testDraft.string == "고친 문장", "typed edit")
    fake.draft = "말로 확정한 문장"; fake.changed()
    check(controller.testDraft.string == "말로 확정한 문장", "speech final shown")
    controller.testDraft.setSelectedRange(NSRange(location: (controller.testDraft.string as NSString).length, length: 0))
    controller.testDraft.insertNewline(nil)
    check(fake.edits.last?.hasSuffix("\n") == true, "Return inserts a line break")

    // Option: off by default, explicit on.
    controller.testToggleExecute(true)
    check(fake.calls.last == "execute true" && controller.testSend.title == "작업 요청", "work request option")
    controller.testToggleExecute(false)
    check(fake.calls.last == "execute false" && controller.testSend.title == "질문 보내기", "question again")

    // Chosen again from the menu with no new draft: unsent text, choice and mode all stay.
    controller.testChoose(1)
    controller.testType("다운로드 폴더에서 가장 최근 파일 찾아 줘")
    controller.testToggleExecute(true)
    controller.testDraft.setSelectedRange(NSRange(location: 3, length: 4))
    let callsBeforeReshow = fake.calls.count
    let timersBeforeReshow = record.timers.count
    check(controller.testReshow(draft: ""), "open panel kept on re-show")
    check(fake.calls.count == callsBeforeReshow, "re-show neither reopens nor closes the session: \(fake.calls.suffix(2))")
    check(controller.testOpen && controller.testDraft.string == "다운로드 폴더에서 가장 최근 파일 찾아 줘"
          && fake.draft == controller.testDraft.string, "unsent text kept on re-show")
    check(controller.testDraft.selectedRange() == NSRange(location: 3, length: 4), "editor selection kept on re-show")
    check(fake.selected == agentDests[0] && controller.testPopup.indexOfSelectedItem == 1, "choice kept on re-show")
    check(fake.execute && controller.testSend.title == "작업 요청", "mode kept on re-show")
    check(record.timers.count == timersBeforeReshow + 1 && record.timers[timersBeforeReshow - 1].cancelled,
          "re-show restarts idle")
    check(!controller.testReshow(draft: "새로 넘겨받은 말"), "a new handed draft opens fresh when calm")
    fake.isRecording = true; fake.changed()
    check(controller.testReshow(draft: "새로 넘겨받은 말") && fake.calls.count == callsBeforeReshow, "busy panel only comes forward")
    fake.isRecording = false; fake.changed()
    controller.testToggleExecute(false)
    controller.testChoose(0)

    // Review: only for a held draft, one pointer press, never a send.
    check(controller.testReview.isHiddenOrHasHiddenAncestor, "no review without a held draft")
    check(controller.testReview.refusesFirstResponder && controller.testReview.keyEquivalent.isEmpty, "review is pointer only")
    controller.testPressReview()
    check(!fake.calls.contains("review"), "no review when not offered")
    fake.canReview = true; fake.changed()
    check(!controller.testReview.isHiddenOrHasHiddenAncestor && controller.testReview.isEnabled, "review offered")
    controller.testPressReview()
    check(fake.calls.last == "review" && fake.confirms.isEmpty, "review asks the session, sends nothing")
    check(controller.testReview.isHiddenOrHasHiddenAncestor && !controller.testSend.isEnabled, "review never arms the send by itself")

    // Talk, stop, refresh.
    controller.testHold.onPress?()
    controller.testHold.onRelease?()
    check(Array(fake.calls.suffix(2)) == ["pressBegan", "pressEnded"], "hold to talk")
    controller.testPressRefresh()
    check(fake.calls.last == "refresh", "refresh")
    fake.canRefresh = false; fake.changed()
    let refreshes = fake.calls.filter { $0 == "refresh" }.count
    controller.testPressRefresh()
    check(fake.calls.filter { $0 == "refresh" }.count == refreshes, "no refresh while locked")
    fake.canEdit = false; fake.changed()
    let before = fake.calls.count
    controller.testChoose(1); controller.testToggleExecute(true)
    check(fake.calls.count == before, "no choice or option while locked")
    fake.canEdit = true; fake.canRefresh = true; fake.changed()

    // No default send: no key equivalents, no keyboard or Accessibility press, no click without a real event.
    fake.selected = agentDests[0]; fake.approvalID = 21; fake.changed()
    guard let root = controller.testSend.window?.contentView else { check(false, "no root"); return 1 }
    for button in agentAllViews(root).compactMap({ $0 as? NSButton }) {
        check(button.keyEquivalent.isEmpty, "no key equivalent on \(agentName(button))")
    }
    check(!controller.testSend.acceptsFirstResponder, "send never key view")
    check(!controller.testSend.accessibilityPerformPress(), "send refuses Accessibility press")
    check(controller.testSend.isEnabled && controller.testSend.boundKey == 21, "send armed")
    controller.testClickSend()
    check(fake.confirms.isEmpty, "no send without a real pointer click")
    fake.approvalID = 22; fake.changed()
    check(controller.testSend.boundKey == 22, "rebinds to a new approvalID")
    fake.approvalID = nil; fake.changed()
    check(!controller.testSend.isEnabled && controller.testSend.boundKey == nil, "locks without an approvalID")

    // Plain text only, nothing for text services.
    let draft = controller.testDraft
    check(!draft.isRichText && !draft.importsGraphics && !draft.isContinuousSpellCheckingEnabled && !draft.isGrammarCheckingEnabled
          && !draft.isAutomaticSpellingCorrectionEnabled && !draft.isAutomaticTextReplacementEnabled
          && !draft.isAutomaticQuoteSubstitutionEnabled && !draft.isAutomaticDashSubstitutionEnabled
          && !draft.isAutomaticLinkDetectionEnabled && !draft.isAutomaticDataDetectionEnabled
          && !draft.isAutomaticTextCompletionEnabled && !draft.usesFindBar && draft.enabledTextCheckingTypes == 0
          && draft.inlinePredictionType == .no && draft.writingToolsBehavior == NSWritingToolsBehavior.none && draft.allowsUndo, "plain draft")
    check(draft.validRequestor(forSendType: .string, returnType: nil) == nil, "no Services export")
    check(controller.testDraftScroll.hasVerticalScroller && controller.testDraftScroll.documentView === draft, "draft scrolls")

    // Accessibility names.
    let named: [(NSView, String)] = [(controller.testPopup, "popup"), (draft, "draft"), (controller.testSend, "send"),
                                     (controller.testHold, "hold"), (controller.testStop, "stop"), (controller.testRefresh, "refresh"),
                                     (controller.testCloseButton, "close"), (controller.testExecuteBox, "option")]
    for (element, name) in named {
        check(!(element.accessibilityLabel() ?? "").isEmpty, "accessibility label: \(name)")
    }

    // Esc: stops while busy, closes otherwise.
    fake.isRecording = true; fake.changed()
    controller.testEscape()
    check(fake.calls.last == "stop" && controller.testOpen, "Esc stops recording")
    fake.isRecording = false; fake.changed()
    controller.testEscape()
    check(fake.calls.last == "close" && !controller.testOpen, "Esc closes when calm")

    // Late callbacks after close change nothing.
    fake.reset(); fake.status = "열림"
    _ = controller.testMount(draft: "")
    let staleCallback = fake.onChange
    controller.testPressClose()
    check(!controller.testOpen && fake.onChange == nil && fake.calls.last == "close", "close")
    check(controller.testDraft.string.isEmpty, "draft forgotten on close")
    fake.status = "늦게 온 상태"
    staleCallback?()
    check(controller.testStatus.stringValue != "늦게 온 상태", "late callback ignored")

    // Three minutes idle closes; never mid-send; an earlier open's timer does nothing.
    fake.reset()
    _ = controller.testMount(draft: "")
    guard let first = record.timers.last else { check(false, "no idle timer"); return 1 }
    check(first.delay == 180, "idle limit")
    first.fire()
    check(!controller.testOpen, "idle closes")
    fake.reset()
    _ = controller.testMount(draft: "")
    first.action()   // even run past its cancel, an earlier open's timer is ignored
    check(controller.testOpen, "earlier timer ignored")
    fake.isSending = true; fake.changed()
    let sendingTimer = record.timers.last!
    sendingTimer.fire()
    check(controller.testOpen && record.timers.last !== sendingTimer, "idle waits for a send")
    fake.isSending = false; fake.changed()
    let armedTimer = record.timers.last!
    controller.testType("새 문장")
    check(armedTimer.cancelled && record.timers.last !== armedTimer, "editing restarts idle")

    // Lock, sleep or console switch closes; the global stop only stops.
    controller.testRuntimeStop()
    check(fake.calls.last == "stop" && controller.testOpen, "global stop")
    controller.testSuspend()
    check(!controller.testOpen && fake.calls.last == "close", "suspend closes")
    controller.testSuspend()
    check(fake.calls.filter { $0 == "close" }.count >= 1 && !controller.testOpen, "suspend when closed")

    // MARK: Answer: one press reads this open's last queued request once.
    let desk = AnswerDesk()
    controller.lookupAnswer = { destination, dispatchID in
        desk.calls.append((destination, dispatchID))
        return desk.reply
    }
    controller.desktopAvailable = { desk.available }

    // The protocol witness: the fake's own lastQueued through the existential; nil by default elsewhere.
    let witnessID = UUID()
    fake.lastQueued = (agentDests[0], witnessID)
    let driving: any LiveAgentSessionDriving = fake
    check(driving.lastQueued?.dispatchID == witnessID && driving.lastQueued?.destination == agentDests[0],
          "fake lastQueued is the protocol witness")
    let bare: any LiveAgentSessionDriving = BareAgentSession()
    check(bare.lastQueued == nil, "default lastQueued is nil")
    fake.lastQueued = nil

    /// A queued send in this open: the session's draft is empty, target and receipt stay.
    func queue(_ destination: LiveAgentDestination) -> UUID {
        let id = UUID()
        fake.selected = destination; fake.draft = ""; fake.approvalID = nil; fake.isSending = false
        fake.lastQueued = (destination, id)
        // The session's own wording for an exact receipt, so the scene shows the real notice.
        fake.status = "\(destination.displayName)에 전달했어요 · 접수 \(id.uuidString.lowercased().prefix(8))). 답은 ‘답변 확인’으로 볼 수 있어요."
        fake.changed()
        return id
    }

    var answered = 0
    for width in [LiveAgentController.width, LiveAgentController.compactWidth] {
        for appearance in [NSAppearance.Name.aqua, .darkAqua] {
            for scene in agentAnswerScenes {
                fake.reset(); fake.destinations = agentDests
                desk.available = true
                let panel = controller.testMountReview(draft: agentDraft, target: reviewTarget)
                panel.appearance = NSAppearance(named: appearance)
                controller.testWidth(width)
                let label = "\(scene.name) \(Int(width)) \(appearance.rawValue)"
                check(controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "\(label): no answer button before a send")
                let edits = fake.edits.count
                let id = queue(agentDests[0])
                check(!controller.testAnswerButton.isHiddenOrHasHiddenAncestor && controller.testAnswerButton.isEnabled,
                      "\(label): answer button after the queued send")
                check(controller.testAnswerLine.isHiddenOrHasHiddenAncestor, "\(label): nothing read before the press")
                let short = String(id.uuidString.lowercased().prefix(8))
                check(controller.testAnswerButton.title == LiveAgentController.answerTitle
                      && controller.testStatus.stringValue == fake.status && fake.status.contains("접수 \(short)")
                      && !fake.status.contains("dispatch"), "\(label): queued notice names its own receipt")
                desk.reply = scene.reply
                let before = desk.calls.count
                controller.testPressAnswer()
                check(controller.testAnswerLine.stringValue == "답변 확인 중…" && !controller.testAnswerButton.isEnabled,
                      "\(label): checking, one press at a time")
                controller.testPressAnswer()
                agentSettle(controller)
                check(desk.calls.count == before + 1, "\(label): exactly one lookup per press")
                check(desk.calls.last?.dispatchID == id && desk.calls.last?.destination == agentDests[0],
                      "\(label): lookup only for this receipt")
                guard let root = panel.contentView else { check(false, "no content"); continue }
                root.layoutSubtreeIfNeeded()
                check(root.frame.width == width, "\(label): width \(root.frame.width)")
                for finding in agentAudit(root) { check(false, "\(label): \(finding)") }
                guard let rep = root.bitmapImageRepForCachingDisplay(in: root.bounds) else { check(false, "\(label): no bitmap"); continue }
                root.cacheDisplay(in: root.bounds, to: rep)

                let line = controller.testAnswerLine.stringValue
                check(!controller.testAnswerLine.isHiddenOrHasHiddenAncestor && line == scene.line, "\(label): line \(line)")
                check(!answerOverclaims.contains { line.contains($0) }, "\(label): never a verified success")
                check(controller.testChip.tone != .success, "\(label): no success look")
                // The chip names the request's actual state (the agent's report), not the draft review it no longer is.
                let chipText = controller.testChipText
                check(!chipText.isEmpty && !answerOverclaims.contains { chipText.contains($0) }, "\(label): chip claims nothing: \(chipText)")
                if scene.reply != nil { check(chipText != "검토", "\(label): chip shows the request state, not 검토") }
                let shown = controller.testAnswerView.string
                if scene.name == "answer-long" {
                    check(shown.hasSuffix(LiveAgentController.answerCut)
                          && shown.unicodeScalars.count == LiveAgentController.answerLimit
                            + LiveAgentController.answerCut.unicodeScalars.count && !shown.contains("\r"),
                          "\(label): long reply cut visibly")
                    check(controller.testAnswerHeight <= LiveAgentController.answerMaxHeight
                          && controller.testAnswerHeight >= LiveAgentController.answerMinHeight, "\(label): bounded box")
                    check(controller.testAnswerScroll.hasVerticalScroller, "\(label): long reply scrolls")
                } else if let body = scene.body {
                    check(shown == body, "\(label): reply text exact")
                } else {
                    check(shown.isEmpty, "\(label): no reply text")
                }
                let boxed = !shown.isEmpty
                check(controller.testAnswerScroll.isHiddenOrHasHiddenAncestor == !boxed, "\(label): reply box only with text")
                check(controller.testDraftHeight == (boxed ? 48 : 92), "\(label): draft gives room to a reply")
                if let storage = controller.testAnswerView.textStorage, storage.length > 0 {
                    var linked = false
                    storage.enumerateAttribute(.link, in: NSRange(location: 0, length: storage.length)) { value, _, _ in
                        if value != nil { linked = true }
                    }
                    check(!linked, "\(label): no links")
                }
                check(controller.testGuide.isHiddenOrHasHiddenAncestor && controller.testWindowRef.isHiddenOrHasHiddenAncestor,
                      "\(label): review aids step aside")
                check(!controller.testScope.isHiddenOrHasHiddenAncestor, "\(label): scope stays")
                check(!controller.testExecuteNote.isHiddenOrHasHiddenAncestor, "\(label): mode note stays")
                check(controller.testDraft.string.isEmpty && fake.draft.isEmpty && fake.edits.count == edits,
                      "\(label): reply never in the draft")
                check(!controller.testAnswerButton.isHiddenOrHasHiddenAncestor && controller.testAnswerButton.isEnabled,
                      "\(label): can check again by hand")
                check(controller.testAnswerButton.title == LiveAgentController.recheckTitle, "\(label): one re-check button")
                // The delivery notice gives way to one line naming the request; the answer speaks for its state.
                let sent = controller.testStatus.stringValue
                check(sent == "\(agentDests[0].displayName)에 보낸 요청 · 접수 \(short)", "\(label): status names the request: \(sent)")
                check(!sent.contains("전달했어요") && !sent.contains("답변 확인") && !sent.contains("Tend")
                      && !sent.contains(":") && !sent.contains(";"), "\(label): no contradictory delivery notice")
                check(!answerOverclaims.contains { sent.contains($0) }, "\(label): status claims nothing")
                check(!record.announced.contains(sent), "\(label): naming line not announced over the answer")
                // No polling: time passing reads nothing more.
                agentSettle(controller, rounds: 20)
                check(desk.calls.count == before + 1, "\(label): no automatic re-check")
                check(!record.announced.contains { $0.contains(shown) && !shown.isEmpty }, "\(label): reply never announced")
                answered += 1
            }
        }
    }
    check(record.timers.allSatisfy { $0.delay == LiveAgentController.idleLimit }, "only idle timers, no polling timer")

    // A small screen: the reply box gives up height first.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    controller.testWidth(LiveAgentController.compactWidth)
    _ = queue(agentDests[0])
    desk.reply = ("completed", answerLongBody)
    controller.testPressAnswer(); agentSettle(controller)
    let roomy = controller.testAnswerHeight
    controller.testMaxHeight(420)
    check(controller.testPanelHeight <= 420 || controller.testAnswerHeight == LiveAgentController.answerMinHeight,
          "fits a short screen: \(controller.testPanelHeight)")
    check(controller.testAnswerHeight <= roomy && controller.testAnswerHeight >= LiveAgentController.answerMinHeight,
          "reply box shrinks within bounds")
    controller.testMaxHeight(nil)

    // The reply view: read only, plain, selectable; nothing for text services.
    let reply = controller.testAnswerView
    check(!reply.isEditable && reply.isSelectable && !reply.isRichText && !reply.importsGraphics
          && !reply.isAutomaticLinkDetectionEnabled && !reply.isAutomaticDataDetectionEnabled
          && !reply.isContinuousSpellCheckingEnabled && reply.enabledTextCheckingTypes == 0
          && reply.inlinePredictionType == .no && reply.writingToolsBehavior == NSWritingToolsBehavior.none
          && !reply.allowsUndo && !reply.displaysLinkToolTips, "plain read-only reply")
    check(reply.validRequestor(forSendType: .string, returnType: nil) == nil, "no Services export of the reply")
    check(controller.testAnswerScroll.documentView === reply, "reply scrolls in its own box")
    check(controller.testAnswerButton.refusesFirstResponder && controller.testAnswerButton.keyEquivalent.isEmpty
          && !(controller.testAnswerButton.accessibilityLabel() ?? "").isEmpty, "answer button pointer only, named")
    check(reply.accessibilityLabel() == "에이전트 답변", "reply named, not read aloud by label")

    // A new draft hides the reply; the button stays for this receipt.
    controller.testType("다음 질문")
    check(controller.testAnswerLine.isHiddenOrHasHiddenAncestor && controller.testAnswerScroll.isHiddenOrHasHiddenAncestor
          && controller.testAnswerView.string.isEmpty && controller.testDraftHeight == 92, "new draft hides the reply")
    check(!controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "receipt still checkable")
    controller.testType("")

    // Re-show keeps the shown reply; press restarts idle.
    desk.reply = ("pending", "")
    let idleBefore = record.timers.last
    controller.testPressAnswer(); agentSettle(controller)
    check(idleBefore?.cancelled == true && record.timers.last !== idleBefore, "answer press restarts idle")
    check(controller.testReshow(draft: "") && controller.testAnswerLine.stringValue == "요청을 전달했어요. 아직 답변이 없어요.",
          "re-show keeps the reply")

    // Another agent chosen, recording or sending: no button, reply dropped, press reads nothing.
    var calls = desk.calls.count
    fake.selected = agentDests[1]; fake.changed()
    check(controller.testAnswerButton.isHiddenOrHasHiddenAncestor && controller.testAnswerLine.isHiddenOrHasHiddenAncestor,
          "changed target drops the answer")
    controller.testPressAnswer(); agentSettle(controller, rounds: 5)
    check(desk.calls.count == calls, "no lookup for another target")
    fake.selected = agentDests[0]; fake.isRecording = true; fake.changed()
    check(controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "no answer while recording")
    fake.isRecording = false; fake.isSending = true; fake.changed()
    check(controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "no answer while sending")
    controller.testPressAnswer(); agentSettle(controller, rounds: 5)
    check(desk.calls.count == calls, "no lookup while busy")
    fake.isSending = false; fake.changed()

    // Without the app's lookup: no button.
    let lookup = controller.lookupAnswer
    controller.lookupAnswer = nil; fake.changed()
    check(controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "no lookup, no button")
    controller.lookupAnswer = lookup; fake.changed()
    check(!controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "button back with the lookup")

    // Stale results land nowhere: new send, new draft, stop, global stop, close, suspend.
    desk.reply = ("completed", answerSummary)
    let stale: [(String, @MainActor () -> Void)] = [
        ("new send", { fake.isSending = true; fake.changed(); _ = queue(agentDests[0]) }),
        ("new draft", { controller.testType("새로 말한 문장") }),
        ("stop", { controller.testPressStop() }),
        ("global stop", { controller.testRuntimeStop() }),
        ("target change", { fake.selected = agentDests[1]; fake.changed() }),
    ]
    for (name, change) in stale {
        fake.reset(); fake.destinations = agentDests
        _ = controller.testMount(draft: "")
        _ = queue(agentDests[0])
        calls = desk.calls.count
        controller.testPressAnswer()
        change()
        agentSettle(controller)
        check(desk.calls.count == calls, "\(name): dropped before reading")
        check(controller.testAnswerLine.isHiddenOrHasHiddenAncestor && controller.testAnswerView.string.isEmpty,
              "\(name): stale answer not shown")
    }
    let endings: [(String, @MainActor () -> Void)] = [
        ("close", { controller.testPressClose() }),
        ("suspend", { controller.testSuspend() }),
    ]
    for (name, end) in endings {
        fake.reset(); fake.destinations = agentDests
        _ = controller.testMount(draft: "")
        _ = queue(agentDests[0])
        calls = desk.calls.count
        controller.testPressAnswer()
        end()
        agentSettle(controller)
        check(!controller.testOpen && desk.calls.count == calls && controller.testAnswerView.string.isEmpty,
              "\(name): nothing read or kept")
    }
    // A result arriving after the desktop locked shows nothing of the reply.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    _ = queue(agentDests[0])
    controller.testPressAnswer()
    desk.available = false
    agentSettle(controller)
    check(controller.testAnswerLine.stringValue == "지금은 답변을 확인할 수 없어요." && controller.testAnswerView.string.isEmpty,
          "unavailable on arrival")
    // Unavailable at the press: nothing read.
    calls = desk.calls.count
    controller.testPressAnswer(); agentSettle(controller, rounds: 5)
    check(desk.calls.count == calls && controller.testAnswerLine.stringValue == "지금은 답변을 확인할 수 없어요.",
          "unavailable at the press")
    desk.available = true

    // Reopen: an earlier open's receipt is never checked, even with the same session.
    let earlier = queue(agentDests[0])
    controller.testPressClose()
    _ = controller.testMount(draft: "")
    fake.selected = agentDests[0]; fake.changed()
    check(fake.lastQueued?.dispatchID == earlier && controller.testAnswerButton.isHiddenOrHasHiddenAncestor,
          "reopen hides the earlier receipt")
    calls = desk.calls.count
    controller.testPressAnswer(); agentSettle(controller, rounds: 5)
    check(desk.calls.count == calls, "reopen reads nothing")
    _ = queue(agentDests[0])
    check(!controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "this open's own send is checkable")
    controller.testPressClose()
    check(record.made == 1, "still one session")

    // MARK: Automatic answer: this open's exact receipt, panel on screen, bounded, read only.
    // Legacy defaults: nothing automatic, no pin, no injected probes until the app sets them.
    let pristine = LiveAgentController(makeSession: { fake }, after: { _, _ in {} })
    check(!pristine.enableAutomaticAnswers, "automatic answers off by default")
    check(pristine.preferences == nil && pristine.automaticVisible == nil && pristine.windowAvailable == nil
          && pristine.lookupAnswer == nil && !pristine.nextReleasedSpeech && pristine.quickDelay == 2
          && pristine.quickWindowInFront == nil,
          "legacy defaults: no preferences, probes or lookup")
    let held = HeldLookup()
    controller.lookupAnswer = { destination, dispatchID in
        desk.calls.append((destination, dispatchID))
        if held.hold {
            return await withCheckedContinuation { continuation in
                MainActor.assumeIsolated { held.waiting.append(continuation) }
            }
        }
        return desk.reply
    }
    let shown = AutoProbe()
    let autoRecord = AgentRecorder()
    controller.announce = { text, _ in autoRecord.announced.append(text) }
    func autoTimers() -> [AgentTimer] {
        record.timers.filter { $0.live && $0.delay != LiveAgentController.idleLimit && $0.delay != LiveAgentController.autoBudget }
    }
    func deadlines() -> [AgentTimer] { record.timers.filter { $0.live && $0.delay == LiveAgentController.autoBudget } }
    /// Fires the run's next wait and lets its lookup land; nil when nothing is waiting.
    func fireAuto() -> TimeInterval? {
        guard let timer = autoTimers().first else { return nil }
        timer.fire()
        agentSettle(controller)
        return timer.delay
    }
    /// Any waits still live, then any deadline: a run that should have ended would read here first.
    func fireEverything() {
        while let timer = autoTimers().first { timer.fire(); agentSettle(controller) }
        for timer in deadlines() { timer.fire() }
        agentSettle(controller)
    }
    let delays = LiveAgentController.autoDelays
    check(delays.first == 0.4 && delays.dropFirst().allSatisfy { $0 >= 1 && $0 <= 4 } && delays.dropFirst().first == 1
          && delays.reduce(0, +) <= LiveAgentController.autoBudget && LiveAgentController.autoBudget <= 120
          && delays.count < 60 && zip(delays.dropFirst(), delays.dropFirst(2)).allSatisfy { $0 <= $1 },
          "bounded backoff: \(delays)")
    controller.enableAutomaticAnswers = true

    // The real visibility check: an offscreen panel (never ordered in) stays manual.
    controller.automaticVisible = nil
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    var autoCalls = desk.calls.count
    _ = queue(agentDests[0])
    check(!controller.testAutoRunning && autoTimers().isEmpty && controller.testAnswerLine.isHiddenOrHasHiddenAncestor
          && desk.calls.count == autoCalls, "offscreen panel: no automatic run")
    controller.automaticVisible = { shown.visible }
    fake.changed()
    check(!controller.testAutoRunning && autoTimers().isEmpty, "a receipt first seen off screen stays manual")
    controller.testPressClose()

    // The whole run: waiting, progress without a body, the final reply, then nothing more.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    check(!controller.testAutoRunning && autoTimers().isEmpty, "nothing to wait for before a send")
    autoCalls = desk.calls.count
    let autoEdits = fake.edits.count
    let autoID = queue(agentDests[0])
    check(controller.testAutoRunning && autoTimers().map(\.delay) == [0.4] && deadlines().count == 1, "run starts: one soon wait, one deadline")
    check(desk.calls.count == autoCalls, "no lookup before the first wait")
    check(controller.testAnswerLine.stringValue == "답변을 기다리고 있어요…" && controller.testAnswerView.string.isEmpty,
          "waiting line, no body")
    check(!controller.testAnswerButton.isHiddenOrHasHiddenAncestor, "manual check still offered")
    desk.reply = ("pending", "숨은 본문")
    check(fireAuto() == 0.4, "first lookup after 0.4 s")
    check(desk.calls.count == autoCalls + 1 && desk.calls.last?.dispatchID == autoID && desk.calls.last?.destination == agentDests[0],
          "automatic lookup for this receipt only")
    check(controller.testAnswerLine.stringValue == "요청을 전달했어요. 답변을 기다리고 있어요…" && controller.testAnswerView.string.isEmpty
          && controller.testAnswerScroll.isHiddenOrHasHiddenAncestor, "pending: progress line, body withheld")
    check(controller.testChipText != "검토" && controller.testChip.tone != .success
          && !answerOverclaims.contains { controller.testChipText.contains($0) }, "pending: chip shows the wait, claims nothing")
    check(autoTimers().map(\.delay) == [delays[1]], "next wait \(delays[1]) s")
    check(controller.testAnswerButton.isEnabled && controller.testAnswerButton.title == LiveAgentController.recheckTitle,
          "manual check between lookups")
    desk.reply = ("claimed", "작업 중 본문")
    _ = fireAuto()
    check(controller.testAnswerLine.stringValue == "에이전트가 처리 중이에요. 답변을 기다리고 있어요…" && controller.testAnswerView.string.isEmpty,
          "claimed: progress line, body withheld")
    _ = fireAuto()
    desk.reply = ("completed", answerSummary)
    _ = fireAuto()
    check(desk.calls.count == autoCalls + 4, "one lookup per wait")
    check(controller.testAnswerLine.stringValue == "에이전트가 보낸 답변" && controller.testAnswerView.string == answerSummary
          && !controller.testAnswerScroll.isHiddenOrHasHiddenAncestor, "final reply shown")
    check(!controller.testAutoRunning && autoTimers().isEmpty && deadlines().isEmpty, "final state: run over, deadline cancelled")
    check(autoRecord.announced == ["답변을 기다리고 있어요…", "요청을 전달했어요. 답변을 기다리고 있어요…",
                                   "에이전트가 처리 중이에요. 답변을 기다리고 있어요…", "에이전트가 보낸 답변"],
          "each state announced once: \(autoRecord.announced)")
    check(!autoRecord.announced.contains { $0.contains("테스트용") || $0.contains("본문") }, "reply never announced")
    check(controller.testDraft.string.isEmpty && fake.edits.count == autoEdits && fake.confirms.isEmpty && !fake.calls.contains("confirm"),
          "nothing sent, draft untouched")
    check(controller.testStatus.stringValue == "\(agentDests[0].displayName)에 보낸 요청 · 접수 \(autoID.uuidString.lowercased().prefix(8))",
          "status names the request")
    // Every timer callback run again, even past its cancel: nothing more is read or changed.
    for timer in record.timers where timer.delay != LiveAgentController.idleLimit { timer.action() }
    agentSettle(controller)
    check(desk.calls.count == autoCalls + 4 && controller.testAnswerView.string == answerSummary, "late callbacks read nothing")
    fake.changed()
    check(!controller.testAutoRunning && autoTimers().isEmpty, "no second run for the same receipt")
    controller.testPressAnswer(); agentSettle(controller)
    check(desk.calls.count == autoCalls + 5 && autoTimers().isEmpty && !controller.testAutoRunning, "re-check by hand: one read, no run")
    // A new send from this open gets its own run.
    let nextID = queue(agentDests[0])
    check(controller.testAutoRunning && autoTimers().map(\.delay) == [0.4] && controller.testAnswerView.string.isEmpty,
          "a new receipt starts fresh")
    desk.reply = ("completed", "두 번째 답변")
    _ = fireAuto()
    check(desk.calls.last?.dispatchID == nextID && controller.testAnswerView.string == "두 번째 답변", "new receipt's own reply")
    controller.testPressClose()

    // Out of waits while the agent still works: one line, no spam, re-check offered.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    autoRecord.announced = []
    autoCalls = desk.calls.count
    _ = queue(agentDests[0])
    desk.reply = ("pending", "")
    var waited: [TimeInterval] = []
    while let delay = fireAuto() {
        waited.append(delay)
        if waited.count > 200 { break }
    }
    check(waited == delays, "every wait in order, then none")
    check(desk.calls.count == autoCalls + delays.count, "one lookup per wait: \(desk.calls.count - autoCalls)")
    check(!controller.testAutoRunning && deadlines().isEmpty, "run over")
    check(controller.testAnswerLine.stringValue == "아직 답변이 없어요. ‘다시 확인’으로 다시 볼 수 있어요."
          && controller.testAnswerButton.isEnabled && controller.testAnswerButton.title == LiveAgentController.recheckTitle,
          "spent: optional re-check")
    check(autoRecord.announced == ["답변을 기다리고 있어요…", "요청을 전달했어요. 답변을 기다리고 있어요…",
                                   "아직 답변이 없어요. ‘다시 확인’으로 다시 볼 수 있어요."],
          "no announcement spam: \(autoRecord.announced)")
    desk.reply = ("completed", answerSummary)
    controller.testPressAnswer(); agentSettle(controller)
    check(controller.testAnswerView.string == answerSummary && controller.testAnswerLine.stringValue == "에이전트가 보낸 답변"
          && autoTimers().isEmpty, "re-check by hand after the run")
    controller.testPressClose()

    // The deadline ends a run whatever the lookups do: a hung lookup lands nowhere.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    autoCalls = desk.calls.count
    _ = queue(agentDests[0])
    desk.reply = ("claimed", "")
    _ = fireAuto()
    held.hold = true
    autoTimers().first?.fire(); agentSettle(controller, rounds: 10)
    check(desk.calls.count == autoCalls + 2 && controller.testAnswerPending && !controller.testAnswerButton.isEnabled,
          "one lookup out at a time; the button waits for it")
    check(autoTimers().isEmpty, "no next wait while a lookup is out")
    controller.testPressAnswer(); agentSettle(controller, rounds: 5)
    check(desk.calls.count == autoCalls + 2, "no second lookup by hand while one is out")
    deadlines().first?.fire()
    check(!controller.testAutoRunning && !controller.testAnswerPending && controller.testAnswerButton.isEnabled,
          "deadline ends the run with a lookup out")
    check(controller.testAnswerLine.stringValue == "에이전트가 아직 처리 중이에요. ‘다시 확인’으로 다시 볼 수 있어요.", "spent at the deadline")
    held.hold = false
    held.resume(("completed", "늦게 온 답변"))
    agentSettle(controller, rounds: 10)
    check(controller.testAnswerView.string.isEmpty && controller.testAnswerLine.stringValue != "에이전트가 보낸 답변",
          "late reply lands nowhere")
    controller.testPressClose()
    // Nothing read by the deadline: the read failure, with the re-check.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    _ = queue(agentDests[0])
    held.hold = true
    autoTimers().first?.fire(); agentSettle(controller, rounds: 10)
    deadlines().first?.fire()
    check(controller.testAnswerLine.stringValue == "답변을 읽지 못했어요. 잠시 뒤 다시 눌러 주세요."
          && controller.testAnswerButton.isEnabled && controller.testAnswerButton.title == LiveAgentController.recheckTitle,
          "nothing read by the deadline")
    held.hold = false
    held.resume(nil)
    agentSettle(controller, rounds: 10)
    controller.testPressClose()

    // Unreadable lookups end the run after the limit; an unknown state ends it with the body withheld.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    autoCalls = desk.calls.count
    _ = queue(agentDests[0])
    desk.reply = nil
    while fireAuto() != nil {}
    check(desk.calls.count == autoCalls + LiveAgentController.autoFailureLimit && !controller.testAutoRunning
          && controller.testAnswerLine.stringValue == "답변을 읽지 못했어요. 잠시 뒤 다시 눌러 주세요.", "failures stop the run")
    controller.testPressClose()
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    _ = queue(agentDests[0])
    desk.reply = ("mystery", "알 수 없는 본문")
    _ = fireAuto()
    check(!controller.testAutoRunning && autoTimers().isEmpty && controller.testAnswerView.string.isEmpty
          && controller.testAnswerLine.stringValue == "알 수 없는 상태예요. Tend에서 확인해 주세요.", "unknown state: stop, body withheld")
    controller.testPressClose()

    // Anything the person does, or the panel leaving the screen, ends the run; nothing restarts it.
    let cancels: [(String, Int, @MainActor () -> Void)] = [
        ("hidden", 0, { shown.visible = false }),
        ("new draft", 0, { controller.testType("다음 질문") }),
        ("target change", 0, { fake.selected = agentDests[1]; fake.changed() }),
        ("talk", 0, { controller.testPressHold() }),
        ("recording", 0, { fake.isRecording = true; fake.changed() }),
        ("stop", 0, { controller.testPressStop() }),
        ("global stop", 0, { controller.testRuntimeStop() }),
        ("desktop", 0, { desk.available = false }),
        ("manual press", 1, { controller.testPressAnswer() }),
        ("close", 0, { controller.testPressClose() }),
        ("suspend", 0, { controller.testSuspend() }),
    ]
    for (name, extra, change) in cancels {
        fake.reset(); fake.destinations = agentDests
        _ = controller.testMount(draft: "")
        _ = queue(agentDests[0])
        desk.reply = ("pending", "")
        _ = fireAuto()
        check(controller.testAutoRunning && autoTimers().count == 1, "\(name): running")
        autoCalls = desk.calls.count
        change()
        fireEverything()
        check(!controller.testAutoRunning && autoTimers().isEmpty && deadlines().isEmpty, "\(name): run ended")
        check(desk.calls.count == autoCalls + extra, "\(name): nothing more read automatically")
        check(controller.testAnswerView.string.isEmpty, "\(name): no body")
        if name == "desktop" {
            check(controller.testAnswerLine.stringValue == "지금은 답변을 확인할 수 없어요.", "desktop: unavailable line")
        }
        shown.visible = true; desk.available = true; fake.isRecording = false
        if controller.testOpen {
            fake.changed(); controller.testType("")
            check(!controller.testAutoRunning && autoTimers().isEmpty, "\(name): never restarted for this receipt")
        }
        controller.testPressClose()
    }
    // Hidden or locked while a lookup is out: its result shows nothing.
    for name in ["hidden at arrival", "locked at arrival"] {
        fake.reset(); fake.destinations = agentDests
        _ = controller.testMount(draft: "")
        _ = queue(agentDests[0])
        held.hold = true
        autoTimers().first?.fire(); agentSettle(controller, rounds: 10)
        if name == "hidden at arrival" { shown.visible = false } else { desk.available = false }
        held.hold = false
        held.resume(("completed", "가려진 답변"))
        agentSettle(controller)
        check(!controller.testAutoRunning && autoTimers().isEmpty && controller.testAnswerView.string.isEmpty, "\(name): nothing shown")
        shown.visible = true; desk.available = true
        controller.testPressClose()
    }

    // A receipt first seen with the person already moved on, another agent, a locked desktop
    // or no lookup stays manual; one seen mid-send waits for the send to finish.
    let firstSight: [(String, @MainActor () -> Void, @MainActor () -> Void)] = [
        ("typed draft", { fake.draft = "이어서 쓴 문장" }, { fake.draft = "" }),
        ("other agent", { fake.selected = agentDests[1] }, { fake.selected = agentDests[0] }),
        ("locked", { desk.available = false }, { desk.available = true }),
        ("hidden", { shown.visible = false }, { shown.visible = true }),
    ]
    for (name, before, undo) in firstSight {
        fake.reset(); fake.destinations = agentDests
        _ = controller.testMount(draft: "")
        autoCalls = desk.calls.count
        fake.selected = agentDests[0]; fake.lastQueued = (agentDests[0], UUID())
        before()
        fake.changed()
        undo()
        fake.changed()
        fireEverything()
        check(!controller.testAutoRunning && autoTimers().isEmpty && desk.calls.count == autoCalls, "\(name): stays manual")
        controller.testPressClose()
    }
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    let savedLookup = controller.lookupAnswer
    controller.lookupAnswer = nil
    _ = queue(agentDests[0])
    check(!controller.testAutoRunning && autoTimers().isEmpty, "no lookup: no run")
    controller.lookupAnswer = savedLookup
    controller.testPressClose()
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    fake.selected = agentDests[0]; fake.isSending = true; fake.lastQueued = (agentDests[0], UUID()); fake.changed()
    check(!controller.testAutoRunning && autoTimers().isEmpty, "mid-send: not yet")
    fake.isSending = false; fake.changed()
    check(controller.testAutoRunning && autoTimers().map(\.delay) == [0.4], "after the send: run starts")
    controller.testPressClose()
    // Reopen: an earlier open's receipt never starts a run.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    _ = queue(agentDests[0])
    controller.testPressClose()
    _ = controller.testMount(draft: "")
    fake.selected = agentDests[0]; fake.changed()
    fireEverything()
    check(!controller.testAutoRunning && autoTimers().isEmpty && controller.testAnswerButton.isHiddenOrHasHiddenAncestor,
          "reopen: earlier receipt not read")
    controller.testPressClose()
    // MARK: Automatic answer with Tend's wait: one fast peek, then one wait at a time until the last word.
    check(LiveAgentController(makeSession: { fake }, after: { _, _ in {} }).waitForAnswer == nil, "no wait unless the app sets it")
    let gap = LiveAgentController.autoWaitGap
    let requestLimit = LiveAgentController.autoRequestLimit
    check(gap == 0.15 && requestLimit >= 55 && requestLimit <= 60 && delays.count < requestLimit, "wait bounds: \(gap) \(requestLimit)")
    let waits = WaitDesk()
    controller.waitForAnswer = { destination, dispatchID in
        waits.calls.append((destination, dispatchID))
        if waits.held.hold {
            return await withCheckedContinuation { continuation in
                MainActor.assumeIsolated { waits.held.waiting.append(continuation) }
            }
        }
        return waits.next()
    }
    let waitStub = controller.waitForAnswer
    var waitCalls = 0
    /// Mounts, queues a send and lets the first peek see it pending: the run is attached.
    func attachWait() -> UUID {
        fake.reset(); fake.destinations = agentDests
        _ = controller.testMount(draft: "")
        autoRecord.announced = []
        autoCalls = desk.calls.count
        waitCalls = waits.calls.count
        waits.queued = []; waits.reply = nil
        let id = queue(agentDests[0])
        desk.reply = ("pending", "숨은 본문")
        check(fireAuto() == 0.4 && desk.calls.count == autoCalls + 1 && waits.calls.count == waitCalls,
              "wait: the first read is a peek")
        return id
    }

    // A single terminal reply: progress without a body, the final reply once, then nothing more.
    let waitID = attachWait()
    check(controller.testAutoRunning && autoTimers().map(\.delay) == [gap] && deadlines().count == 1,
          "wait: next read after the short gap, deadline kept")
    check(controller.testAnswerLine.stringValue == "요청을 전달했어요. 답변을 기다리고 있어요…" && controller.testAnswerView.string.isEmpty,
          "wait: pending, body withheld")
    waits.queued = [("claimed", "작업 중 본문")]
    waits.reply = ("completed", answerSummary)
    check(fireAuto() == gap && waits.calls.count == waitCalls + 1 && desk.calls.count == autoCalls + 1,
          "wait: a wait, not another peek")
    check(waits.calls.last?.dispatchID == waitID && waits.calls.last?.destination == agentDests[0], "wait: for this receipt only")
    check(controller.testAnswerLine.stringValue == "에이전트가 처리 중이에요. 답변을 기다리고 있어요…" && controller.testAnswerView.string.isEmpty
          && controller.testAnswerScroll.isHiddenOrHasHiddenAncestor, "wait: claimed, body withheld")
    check(autoTimers().map(\.delay) == [gap], "wait: one next wait")
    check(fireAuto() == gap && waits.calls.count == waitCalls + 2 && desk.calls.count == autoCalls + 1, "wait: second wait")
    check(controller.testAnswerLine.stringValue == "에이전트가 보낸 답변" && controller.testAnswerView.string == answerSummary
          && !controller.testAnswerScroll.isHiddenOrHasHiddenAncestor, "wait: final reply shown")
    check(!controller.testAutoRunning && autoTimers().isEmpty && deadlines().isEmpty && controller.testAnswerButton.isEnabled,
          "wait: final state ends the run")
    check(autoRecord.announced == ["답변을 기다리고 있어요…", "요청을 전달했어요. 답변을 기다리고 있어요…",
                                   "에이전트가 처리 중이에요. 답변을 기다리고 있어요…", "에이전트가 보낸 답변"],
          "wait: each state announced once: \(autoRecord.announced)")
    check(!autoRecord.announced.contains { $0.contains("본문") || $0.contains("테스트용") }, "wait: reply never announced")
    for timer in record.timers where timer.delay != LiveAgentController.idleLimit { timer.action() }
    agentSettle(controller)
    check(waits.calls.count == waitCalls + 2 && desk.calls.count == autoCalls + 1 && controller.testAnswerView.string == answerSummary,
          "wait: late callbacks read nothing")
    controller.testPressAnswer(); agentSettle(controller)
    check(desk.calls.count == autoCalls + 2 && waits.calls.count == waitCalls + 2 && !controller.testAutoRunning,
          "wait: a press peeks once, never waits")
    check(fake.confirms.isEmpty && !fake.calls.contains("confirm") && controller.testDraft.string.isEmpty && fake.draft.isEmpty,
          "wait: nothing sent, draft untouched")
    controller.testPressClose()

    // A final first peek needs no wait; a failed first peek keeps the sparse peeks until one sees the request waiting.
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    waitCalls = waits.calls.count
    _ = queue(agentDests[0])
    desk.reply = ("completed", "바로 온 답변")
    _ = fireAuto()
    check(waits.calls.count == waitCalls && !controller.testAutoRunning && autoTimers().isEmpty
          && controller.testAnswerView.string == "바로 온 답변", "wait: none after a final first peek")
    controller.testPressClose()
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    autoCalls = desk.calls.count
    waitCalls = waits.calls.count
    _ = queue(agentDests[0])
    desk.reply = nil
    _ = fireAuto()
    check(autoTimers().map(\.delay) == [delays[1]] && waits.calls.count == waitCalls, "wait: not before a waiting state")
    desk.reply = ("claimed", "")
    check(fireAuto() == delays[1] && desk.calls.count == autoCalls + 2 && autoTimers().map(\.delay) == [gap],
          "wait: attached on the first waiting state")
    waits.queued = []; waits.reply = ("blocked", "막힌 이유")
    _ = fireAuto()
    check(waits.calls.count == waitCalls + 1 && controller.testAnswerView.string == "막힌 이유" && !controller.testAutoRunning,
          "wait: another final state shows its reply")
    controller.testPressClose()

    // Unsupported (nil) wait: this receipt goes back to the sparse peeks for good, its state kept.
    _ = attachWait()
    waits.reply = nil
    check(fireAuto() == gap && waits.calls.count == waitCalls + 1, "unsupported: one wait tried")
    check(controller.testAutoRunning && autoTimers().map(\.delay) == [delays[1]] && deadlines().count == 1,
          "unsupported: back to the sparse schedule")
    check(controller.testAnswerLine.stringValue == "요청을 전달했어요. 답변을 기다리고 있어요…" && controller.testAnswerView.string.isEmpty,
          "unsupported: no failure shown")
    waits.reply = ("completed", "기다림으로 온 답변")
    desk.reply = ("claimed", "")
    check(fireAuto() == delays[1] && desk.calls.count == autoCalls + 2 && waits.calls.count == waitCalls + 1, "unsupported: a peek")
    check(autoTimers().map(\.delay) == [delays[2]], "unsupported: the receipt stays on peeks")
    desk.reply = ("completed", answerSummary)
    check(fireAuto() == delays[2] && waits.calls.count == waitCalls + 1 && controller.testAnswerView.string == answerSummary
          && !controller.testAutoRunning, "unsupported: the peek brings the reply")
    controller.testPressClose()
    // The app takes its wait away mid-run: the next read is a peek, then the sparse schedule.
    _ = attachWait()
    controller.waitForAnswer = nil
    desk.reply = ("pending", "")
    check(fireAuto() == gap && desk.calls.count == autoCalls + 2 && waits.calls.count == waitCalls
          && autoTimers().map(\.delay) == [delays[1]], "wait removed: peeks again")
    controller.waitForAnswer = waitStub
    check(fireAuto() == delays[1] && waits.calls.count == waitCalls && autoTimers().map(\.delay) == [delays[2]],
          "wait set again: this receipt stays on peeks")
    controller.testPressClose()

    // A wait returning at once never spins: every automatic request together stops at the limit.
    _ = attachWait()
    desk.reply = ("pending", "")
    waits.reply = ("claimed", "")
    var gaps: [TimeInterval] = []
    while let delay = fireAuto() {
        gaps.append(delay)
        if gaps.count > 200 { break }
    }
    let requests = (desk.calls.count - autoCalls) + (waits.calls.count - waitCalls)
    check(requests == requestLimit && desk.calls.count == autoCalls + 1 && gaps.count == requestLimit - 1
          && gaps.allSatisfy { $0 == gap }, "request cap: \(requests) requests, \(gaps.count) gaps")
    check(!controller.testAutoRunning && deadlines().isEmpty && controller.testAnswerButton.isEnabled
          && controller.testAnswerLine.stringValue == "에이전트가 아직 처리 중이에요. ‘다시 확인’으로 다시 볼 수 있어요.",
          "request cap: spent, re-check offered")
    check(autoRecord.announced == ["답변을 기다리고 있어요…", "요청을 전달했어요. 답변을 기다리고 있어요…",
                                   "에이전트가 처리 중이에요. 답변을 기다리고 있어요…",
                                   "에이전트가 아직 처리 중이에요. ‘다시 확인’으로 다시 볼 수 있어요."],
          "request cap: no announcement spam: \(autoRecord.announced)")
    fireEverything()
    check((desk.calls.count - autoCalls) + (waits.calls.count - waitCalls) == requestLimit, "request cap: nothing after")
    controller.testPressClose()

    // Hidden at the gap: no wait starts.
    _ = attachWait()
    shown.visible = false
    autoTimers().first?.fire(); agentSettle(controller)
    check(waits.calls.count == waitCalls && !controller.testAutoRunning && autoTimers().isEmpty && deadlines().isEmpty,
          "hidden at the gap: no wait")
    shown.visible = true
    controller.testPressClose()

    // A wait out: one at a time, the manual check waits; anything that ends the run lets it land nowhere.
    let waitCancels: [(String, @MainActor () -> Void)] = [
        ("talk", { controller.testPressHold() }),
        ("new draft", { controller.testType("다음 질문") }),
        ("hidden", { shown.visible = false; fake.changed() }),
        ("target change", { fake.selected = agentDests[1]; fake.changed() }),
        ("stop", { controller.testPressStop() }),
        ("close", { controller.testPressClose() }),
        ("deadline", { _ = deadlines().first?.fire() }),
    ]
    for (name, change) in waitCancels {
        _ = attachWait()
        let peeks = desk.calls.count
        waits.held.hold = true
        autoTimers().first?.fire(); agentSettle(controller, rounds: 10)
        check(waits.calls.count == waitCalls + 1 && controller.testAnswerPending && !controller.testAnswerButton.isEnabled
              && autoTimers().isEmpty && controller.testAutoRunning, "\(name): one wait out, nothing else scheduled")
        controller.testPressAnswer(); agentSettle(controller, rounds: 5)
        check(desk.calls.count == peeks && waits.calls.count == waitCalls + 1, "\(name): no press while the wait is out")
        change()
        check(!controller.testAutoRunning && !controller.testAnswerPending && autoTimers().isEmpty && deadlines().isEmpty,
              "\(name): run and wait ended")
        waits.held.hold = false
        waits.held.resume(("completed", "늦게 온 답변"))
        agentSettle(controller, rounds: 10)
        fireEverything()
        check(controller.testAnswerView.string.isEmpty && controller.testAnswerLine.stringValue != "에이전트가 보낸 답변"
              && desk.calls.count == peeks && waits.calls.count == waitCalls + 1, "\(name): late reply lands nowhere")
        if name == "deadline" {
            check(controller.testAnswerLine.stringValue == "아직 답변이 없어요. ‘다시 확인’으로 다시 볼 수 있어요."
                  && controller.testAnswerButton.isEnabled, "deadline: spent with a wait out, re-check offered")
        }
        shown.visible = true
        if controller.testOpen {
            fake.selected = agentDests[0]; fake.changed(); controller.testType("")
            check(!controller.testAutoRunning && autoTimers().isEmpty, "\(name): never restarted for this receipt")
            controller.testPressClose()
        }
    }
    check(waits.held.waiting.isEmpty, "no wait left hanging")
    controller.waitForAnswer = nil

    // Off again: the press-only path, exactly.
    controller.enableAutomaticAnswers = false
    fake.reset(); fake.destinations = agentDests
    _ = controller.testMount(draft: "")
    autoCalls = desk.calls.count
    _ = queue(agentDests[0])
    fireEverything()
    check(!controller.testAutoRunning && autoTimers().isEmpty && desk.calls.count == autoCalls
          && controller.testAnswerButton.title == LiveAgentController.answerTitle, "off: no run")
    controller.testPressClose()
    controller.automaticVisible = nil
    controller.announce = { text, _ in record.announced.append(text) }
    check(fake.confirms.isEmpty && !fake.calls.contains("confirm"), "automatic answers never send")

    check(fake.confirms.isEmpty, "nothing sent in the whole run")
    check(record.announced.isEmpty, "nothing announced while never visible")
    check(controller.testPinRow.isHiddenOrHasHiddenAncestor && controller.testQuickBox.isHiddenOrHasHiddenAncestor
          && controller.testQuickRow.isHiddenOrHasHiddenAncestor, "no preferences: preview.11 panel, no pin or quick controls")
    check(fake.installs > 0 && fake.pinnedMatch == nil && fake.accepted == nil && fake.fresh == nil,
          "no preferences: no pin match and no speech reports installed")

    let quickRendered = quickRun()
    check(app.activationPolicy() == .prohibited, "activation policy")
    check(app.windows.filter(\.isVisible).isEmpty, "no visible window")
    if failures == 0 { print("live-agent-quick-pass \(quickRendered)") }
    if failures == 0 { print("live-agent-review-pass \(reviewed)") }
    if failures == 0 { print("live-agent-answer-pass \(answered)") }
    print(failures == 0 ? "live-agent-panel-pass \(rendered)" : "live-agent-panel-failures \(failures)")
    return failures == 0 ? 0 : 1
}

// MARK: Default agent and quick send

/// Everything a quick-send check controls: a fresh fake, clock, preferences, visibility and window probe.
@MainActor final class QuickRig {
    let fake: FakeAgentSession
    let record: AgentRecorder
    let store: MemoryDefaults
    let prefs: LiveAgentDefaults
    let controller: LiveAgentController
    var visible = true
    var desktop = true
    var windowShown = true
    var windowAsks = 0
    /// The app's foreground check: the pinned window is still the one in front (unchanged).
    var windowFront = true
    var frontAsked: [LiveAgentWindowReference] = []

    init() {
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
        controller.preferences = prefs
        controller.automaticVisible = { [unowned self] in self.visible }
        controller.desktopAvailable = { [unowned self] in self.desktop }
        installWindowProbe()
    }

    /// The app's window revalidation (bundle, pid, window number still on screen), counted.
    func installWindowProbe() {
        controller.windowAvailable = { [unowned self] _ in self.windowAsks += 1; return self.windowShown }
        // Successful and unchanged by default, so the gone-window checks still exercise the window revalidation.
        controller.quickWindowInFront = { [unowned self] reference in self.frontAsked.append(reference); return self.windowFront }
    }

    /// Pinned to the first agent, quick questions on (save and everyday tasks as given; tasks off as in .12).
    func optIn(save: Bool = false, tasks: Bool = false) {
        store.store = [:]
        prefs.pin(agentDests[0]); prefs.setQuickQuestions(true); prefs.setQuickSave(save); prefs.setQuickTasks(tasks)
    }

    /// A fresh direct open on an empty draft, with the listing and the pinned agent already shown.
    func openDirect(selected: LiveAgentDestination? = agentDests[0], listed: [LiveAgentDestination] = agentDests) {
        fake.reset(); fake.destinations = listed
        visible = true; desktop = true; windowShown = true; windowFront = true
        _ = controller.testMount(draft: "")
        fake.selected = selected; fake.changed()
    }

    /// Hold, speak, release: the session's own report order.
    func say(_ words: String, released: Bool = true) {
        controller.testHold.onPress?()
        controller.testHold.onRelease?()
        fake.speak(words, released: released)
    }

    func live(_ words: String, released: Bool, selected: LiveAgentDestination? = agentDests[0]) {
        fake.reset(); fake.destinations = agentDests
        visible = true; desktop = true; windowShown = true; windowFront = true
        // As the real open: its own listing runs; then the session picks the confirmed pin.
        fake.isLoading = true
        controller.nextReleasedSpeech = released
        controller.testShowReview(draft: words, target: reviewTarget)
        fake.isLoading = false; fake.selected = selected; fake.changed()
    }

    /// The session arms an approval (after its own armDelay).
    func arm(_ id: UInt64) { fake.approvalID = id; fake.changed() }

    func timer(_ delay: TimeInterval) -> AgentTimer? { record.timers.last { $0.delay == delay && !$0.cancelled } }
    /// Everything scheduled and still live except the idle close: the pin wait, the countdown and its tick.
    func quickTimers() -> [AgentTimer] { record.timers.filter { $0.live && $0.delay != LiveAgentController.idleLimit } }
    /// Moves the virtual clock on, firing each live non-idle timer due by then, earliest first, one at a
    /// time (a timer may schedule the next). Bounded; the idle close is never fired here.
    func advance(_ seconds: TimeInterval) {
        let end = record.now + seconds
        var left = 64
        while left > 0, let next = quickTimers().filter({ $0.due <= end + 1e-6 }).min(by: { $0.due < $1.due }) {
            record.now = max(record.now, next.due)
            next.fire()
            left -= 1
        }
        check(left > 0, "advance: bounded number of timers")
        record.now = end
    }
    /// The whole countdown from now: its 2 s and a little more.
    func fireCountdown() { advance(controller.quickDelay + 0.01) }
    /// The live quick timers' due times from now, sorted.
    func offsets() -> [TimeInterval] { quickTimers().map { ($0.due - record.now) }.sorted() }
}

@MainActor func quickRun() -> Int {
    let rig = QuickRig()
    let c = rig.controller, fake = rig.fake, prefs = rig.prefs
    var rendered = 0
    check(c.quickDelay == 2 && LiveAgentController.pinWait == 5, "countdown 2 s, pin wait 5 s")

    // Pin controls: explicit, exact, replaceable, removable also when the agent is missing. Nothing sent.
    rig.store.store = [:]
    rig.openDirect(selected: nil)
    check(!c.testPinRow.isHiddenOrHasHiddenAncestor && c.testPinLine.stringValue == "기본 에이전트 없음", "pin row shown")
    check(c.testPinButton.isHiddenOrHasHiddenAncestor && c.testUnpinButton.isHiddenOrHasHiddenAncestor
          && c.testQuickBox.isHiddenOrHasHiddenAncestor && c.testQuickSaveBox.isHiddenOrHasHiddenAncestor,
          "no pin: only the line")
    check(fake.pinnedMatch == nil && fake.accepted != nil && fake.fresh != nil, "no pin: no match, speech reports installed")
    c.testChoose(1)
    check(!c.testPinButton.isHiddenOrHasHiddenAncestor && c.testPinButton.title == "기본으로 정하기", "pin offered for the pick")
    c.testPressPin()
    check(prefs.hasPin && prefs.matches(agentDests[0]) && !prefs.matches(agentDests[1]), "pinned exactly the pick")
    check(!prefs.quickQuestions && !prefs.quickSave && !prefs.quickTasks, "pinning turns quick options off")
    check(fake.pinnedMatch?(agentDests[0]) == true && fake.pinnedMatch?(agentDests[1]) == false, "session learns the pin")
    check(c.testPinLine.stringValue == "기본 에이전트예요" && c.testPinButton.isHiddenOrHasHiddenAncestor
          && !c.testUnpinButton.isHiddenOrHasHiddenAncestor, "pinned pick: unpin offered")
    check(!c.testQuickBox.isHiddenOrHasHiddenAncestor && c.testQuickBox.state == .off
          && c.testQuickSaveBox.isHiddenOrHasHiddenAncestor, "quick questions offered off, save hidden")
    check(c.testQuickTasksBox.isHiddenOrHasHiddenAncestor, "quick tasks hidden before questions")
    c.testToggleQuickSave(true)
    check(!prefs.quickSave, "save cannot go on before questions")
    c.testToggleQuickTasks(true)
    check(!prefs.quickTasks && !prefs.quickSave, "tasks cannot go on before questions")
    c.testToggleQuick(true)
    check(prefs.quickQuestions && !c.testQuickSaveBox.isHiddenOrHasHiddenAncestor, "questions on, save offered")
    check(!c.testQuickTasksBox.isHiddenOrHasHiddenAncestor && c.testQuickTasksBox.state == .off && !prefs.quickTasks,
          "questions on: tasks offered, off")
    // Flag independence: each consent is its own; neither turns the other on or off.
    c.testToggleQuickTasks(true)
    check(prefs.quickTasks && !prefs.quickSave && c.testQuickTasksBox.state == .on && c.testQuickSaveBox.state == .off,
          "tasks on alone, save untouched")
    c.testToggleQuickSave(true)
    check(prefs.quickSave && prefs.quickTasks, "save on beside tasks")
    c.testToggleQuickTasks(false)
    check(!prefs.quickTasks && prefs.quickSave && c.testQuickSaveBox.state == .on, "tasks off leaves save on")
    c.testToggleQuickSave(false)
    c.testToggleQuickTasks(true)
    check(prefs.quickTasks && !prefs.quickSave, "save off leaves tasks on")
    c.testToggleQuickSave(true)
    check(prefs.quickSave && c.testQuickSaveBox.state == .on, "save on")
    c.testToggleQuick(false)
    check(!prefs.quickQuestions && !prefs.quickSave && c.testQuickSaveBox.isHiddenOrHasHiddenAncestor, "questions off clears save")
    check(!prefs.quickTasks && c.testQuickTasksBox.isHiddenOrHasHiddenAncestor, "questions off clears and hides tasks")
    // The box: its own title, identifier, help and order (right after the save box), no shortcut.
    let tasksBox = c.testQuickTasksBox
    check(tasksBox.title == LiveAgentController.quickTasksTitle && tasksBox.title != c.testQuickSaveBox.title
          && tasksBox.title != c.testQuickBox.title && !tasksBox.title.isEmpty, "tasks box: distinct title")
    check(tasksBox.identifier?.rawValue == "haejo.agent.quickTasks" && tasksBox.accessibilityIdentifier() == "haejo.agent.quickTasks",
          "tasks box: identifier haejo.agent.quickTasks")
    check(!(tasksBox.accessibilityHelp() ?? "").isEmpty && !(tasksBox.toolTip ?? "").isEmpty && tasksBox.keyEquivalent.isEmpty,
          "tasks box: help and tooltip, no shortcut")
    if let stack = tasksBox.superview as? NSStackView, let save = stack.arrangedSubviews.firstIndex(of: c.testQuickSaveBox),
       let tasks = stack.arrangedSubviews.firstIndex(of: tasksBox) {
        check(tasks == save + 1, "tasks box right after the save box")
    } else { check(false, "tasks box and save box share one stack") }
    c.testChoose(2)
    check(c.testPinButton.title == "기본으로 바꾸기" && c.testPinLine.stringValue == "기본은 다른 에이전트", "replace offered")
    c.testToggleQuick(true)
    c.testToggleQuickTasks(true)
    check(prefs.quickTasks, "tasks on before replacing the pin")
    c.testPressPin()
    check(prefs.matches(agentDests[1]) && !prefs.matches(agentDests[0]) && !prefs.quickQuestions, "replaced, options off")
    check(!prefs.quickTasks && !prefs.quickSave, "a new pin carries no tasks consent over")
    fake.destinations = [agentDests[0]]; fake.selected = nil; fake.changed()
    check(c.testPinLine.stringValue == "기본 에이전트가 목록에 없음" && !c.testUnpinButton.isHiddenOrHasHiddenAncestor,
          "missing pinned agent still removable")
    c.testPressUnpin()
    check(!prefs.hasPin && fake.pinnedMatch == nil && c.testQuickBox.isHiddenOrHasHiddenAncestor, "unpinned")
    fake.canEdit = false; fake.selected = agentDests[0]; fake.changed()
    c.testPressPin()
    check(!prefs.hasPin, "no pin while locked")
    check(fake.confirms.isEmpty && rig.record.timers.allSatisfy { $0.delay == LiveAgentController.idleLimit },
          "settings send and schedule nothing")
    c.testPressClose()
    check(rig.store.store.values.allSatisfy { !"\($0)".contains("%3") && !"\($0)".contains("tend-test") },
          "no destination text stored")

    // The direct path: a fresh, released, read-only question to the selected pin counts down, then one checked confirm.
    rig.optIn()
    rig.openDirect()
    func near(_ a: TimeInterval, _ b: TimeInterval) -> Bool { abs(a - b) < 1e-6 }
    let half = c.quickDelay / 2
    let questionLine = { (seconds: Int) in "\(seconds)초 뒤 \(agentDests[0].displayName)에 질문으로 보내요." }
    rig.say("이 페이지를 요약해 줘")
    check(!fake.execute && c.testQuickCounting, "question counts down to the pin")
    let line = c.testQuickLine.stringValue
    check(line == questionLine(2) && !c.testQuickRow.isHiddenOrHasHiddenAncestor
          && !c.testQuickStop.isHiddenOrHasHiddenAncestor, "countdown names recipient, mode and time: \(line)")
    check(fake.confirms.isEmpty, "nothing before the countdown ends")
    // Exactly the countdown is scheduled: a visible tick at half the delay and the end at the full delay
    // (both at once, or the end after the tick); the pin wait is gone.
    let scheduled = rig.offsets()
    check(!scheduled.isEmpty && scheduled.count <= 2 && near(scheduled[0], half)
          && scheduled.allSatisfy { near($0, half) || near($0, c.quickDelay) } && rig.timer(LiveAgentController.pinWait) == nil,
          "countdown: one tick at 1 s, the end at 2 s: \(scheduled)")
    rig.arm(31)
    rig.advance(half - 0.01)
    check(fake.confirms.isEmpty && c.testQuickLine.stringValue == questionLine(2), "before the tick: still 2 s, nothing sent")
    rig.advance(0.01)
    check(fake.confirms.isEmpty && c.testQuickCounting && c.testQuickLine.stringValue == questionLine(1)
          && !c.testQuickStop.isHiddenOrHasHiddenAncestor, "the tick: 1 s left shown, nothing sent: \(c.testQuickLine.stringValue)")
    check(rig.offsets().count == 1 && near(rig.offsets()[0], c.quickDelay - half), "after the tick: only the end, 1 s on")
    rig.advance(c.quickDelay - half - 0.01)
    check(fake.confirms.isEmpty, "1.99 s: nothing sent yet")
    rig.advance(0.01)
    check(fake.confirms == [31] && !c.testQuickActive, "2 s total: one confirm with the armed approval")
    check(rig.quickTimers().isEmpty && c.testQuickStop.isHiddenOrHasHiddenAncestor, "nothing left scheduled after the send")
    var sent: [UInt64] = [31]
    // Every quick callback ever made, run again past its end: nothing more.
    for timer in rig.record.timers where timer.delay != LiveAgentController.idleLimit { timer.action() }
    rig.fireCountdown()
    check(fake.confirms == sent && !c.testQuickActive && rig.quickTimers().isEmpty, "never again, nothing rescheduled")
    c.testPressClose()

    // What never starts one: typed, joined, early final, task, ambiguous, no opt-in, no pin, manual other pick.
    let never: [(String, @MainActor () -> Void)] = [
        ("typed", { rig.optIn(); rig.openDirect(); c.testType("이 페이지를 요약해 줘") }),
        ("joined", { rig.optIn(); rig.openDirect(); c.testType("먼저"); rig.say("이 페이지를 요약해 줘") }),
        ("early final", { rig.optIn(); rig.openDirect(); rig.say("이 페이지를 요약해 줘", released: false) }),
        ("task", { rig.optIn(); rig.openDirect(); rig.say("다운로드 폴더 열어 줘") }),
        ("ambiguous", { rig.optIn(); rig.openDirect(); rig.say("결제해 줘") }),
        ("save on direct", { rig.optIn(save: true); rig.openDirect(); rig.say("저장 버튼 눌러 줘") }),
        ("no opt-in", { rig.optIn(); prefs.setQuickQuestions(false); rig.openDirect(); rig.say("이 페이지를 요약해 줘") }),
        ("no pin", { rig.store.store = [:]; rig.openDirect(); rig.say("이 페이지를 요약해 줘") }),
        ("opened draft", { rig.optIn(); fake.reset(); fake.destinations = agentDests
                           _ = c.testMount(draft: "이 페이지를 요약해 줘"); fake.selected = agentDests[0]; fake.changed() }),
        ("live typed", { rig.optIn(); rig.live("이 페이지를 요약해 줘", released: false) }),
        ("mixed clauses", { rig.optIn(); rig.openDirect(); rig.say("이 페이지를 요약해 줘 그리고 열어 줘") }),
    ]
    for (name, run) in never {
        run()
        check(!c.testQuickActive && c.testQuickStop.isHiddenOrHasHiddenAncestor, "\(name): no countdown")
        rig.arm(41)
        rig.fireCountdown()
        rig.timer(LiveAgentController.pinWait)?.fire()
        check(!c.testQuickActive && fake.confirms == sent, "\(name): no quick send")
        check(rig.quickTimers().isEmpty, "\(name): nothing left scheduled")
        c.testPressClose()
    }
    // The other agent picked by hand: the plan ends at once.
    rig.optIn(); rig.openDirect(selected: agentDests[1])
    rig.say("이 페이지를 요약해 줘")
    check(!c.testQuickActive && (c.testQuickLine.stringValue == LiveAgentController.quickPinMissing
          || c.testQuickLine.stringValue == LiveAgentController.quickStopped), "other pick: stopped with a notice")
    rig.arm(42); rig.fireCountdown()
    check(fake.confirms == sent && rig.quickTimers().isEmpty, "other pick: nothing sent or scheduled")
    c.testPressClose()

    // Anything during the countdown stops it for good; the old timer then does nothing.
    let stops: [(String, @MainActor () -> Void)] = [
        ("edit", { c.testType("이 페이지를 요약해 줘 자세히") }),
        ("popup", { c.testChoose(2) }),
        ("mode", { c.testToggleExecute(true) }),
        ("refresh", { c.testPressRefresh() }),
        ("talk", { c.testHold.onPress?() }),
        ("stop", { c.testPressStop() }),
        ("cancel", { c.testPressQuickStop() }),
        ("escape", { c.testEscape() }),
        ("focus", { c.testFocusLeft() }),
        ("global stop", { c.testRuntimeStop() }),
        ("hidden", { rig.visible = false; fake.changed() }),
        ("setting", { c.testToggleQuick(false) }),
        ("unpinned elsewhere", { prefs.clear(); fake.changed() }),
        ("new approval", { rig.arm(52) }),
        ("doubt", { fake.canReview = true; fake.changed() }),
        ("receipt", { fake.lastQueued = (agentDests[0], UUID()); fake.changed() }),
        ("locked", { fake.canEdit = false; fake.changed() }),
        ("recording", { fake.isRecording = true; fake.changed() }),
        ("pin gone", { fake.selected = nil; fake.changed() }),
    ]
    for (name, change) in stops {
        for tick in [false, true] {
            let label = "\(name)\(tick ? " after the tick" : "")"
            rig.optIn(); rig.openDirect()
            rig.say("이 페이지를 요약해 줘")
            rig.arm(51)
            if tick { rig.advance(half) }
            let pending = rig.quickTimers()
            check(c.testQuickCounting && !pending.isEmpty
                  && c.testQuickLine.stringValue == questionLine(tick ? 1 : 2), "\(label): counting")
            change()
            // The panel repaints the stop itself: the countdown line never stays up after it ended,
            // even when the session reports no change (a refresh or a press to talk).
            check(!c.testQuickActive && fake.confirms == sent, "\(label): stopped, nothing sent")
            let notice = name == "pin gone" ? LiveAgentController.quickPinMissing : LiveAgentController.quickStopped
            check(c.testQuickLine.stringValue == notice && !c.testQuickRow.isHiddenOrHasHiddenAncestor
                  && c.testQuickStop.isHiddenOrHasHiddenAncestor, "\(label): notice shown: \(c.testQuickLine.stringValue)")
            check(rig.quickTimers().isEmpty, "\(label): tick and end both cancelled")
            // The old tick and end, run anyway: no label change, nothing scheduled, nothing sent.
            for timer in pending { timer.action() }
            rig.advance(c.quickDelay + LiveAgentController.pinWait)
            check(!c.testQuickActive && fake.confirms == sent && rig.quickTimers().isEmpty
                  && c.testQuickLine.stringValue == notice, "\(label): stale callbacks do nothing")
            c.testPressClose()
        }
    }
    // A stale tick from a cancelled countdown never moves a newer countdown's label or time.
    rig.optIn(); rig.openDirect()
    rig.say("이 페이지를 요약해 줘")
    rig.arm(53)
    let firstRun = rig.quickTimers()
    c.testPressQuickStop()
    check(c.testQuickLine.stringValue == LiveAgentController.quickStopped && rig.quickTimers().isEmpty, "cancelled: notice, nothing live")
    fake.draft = ""; fake.approvalID = nil; fake.changed()
    rig.say("이 페이지를 요약해 줘")
    rig.arm(54)
    check(c.testQuickCounting && c.testQuickLine.stringValue == questionLine(2), "a new released question counts down afresh")
    for timer in firstRun { timer.action() }
    check(c.testQuickCounting && c.testQuickLine.stringValue == questionLine(2) && fake.confirms == sent,
          "old tick and end: the new line stays at 2 s, nothing sent")
    rig.advance(half)
    check(c.testQuickLine.stringValue == questionLine(1) && fake.confirms == sent, "its own tick: 1 s")
    rig.advance(c.quickDelay - half)
    sent.append(54)
    check(fake.confirms == sent && rig.quickTimers().isEmpty, "the new countdown sends once, on its own time")
    c.testPressClose()
    // Checks at the end itself: no approval, desktop gone, hidden, close and sleep.
    let ends: [(String, @MainActor () -> Void)] = [
        ("not armed", { }),
        ("desktop", { rig.desktop = false }),
        ("hidden", { rig.visible = false }),
        ("close", { c.testPressClose() }),
        ("sleep", { c.testSuspend() }),
    ]
    for (name, change) in ends {
        rig.optIn(); rig.openDirect()
        rig.say("이 페이지를 요약해 줘")
        if name != "not armed" { rig.arm(61) }
        let pending = rig.quickTimers()
        change()
        rig.fireCountdown()
        for timer in pending { timer.action() }
        check(!c.testQuickActive && fake.confirms == sent && rig.quickTimers().isEmpty, "\(name): nothing sent at the end")
        c.testPressClose()
    }

    // Waiting for this open's listing to confirm the pin: bounded, then counted down or dropped.
    rig.optIn(); rig.openDirect(selected: nil)
    fake.isLoading = true; fake.changed()
    rig.say("이 페이지를 요약해 줘")
    check(c.testQuickActive && !c.testQuickCounting && c.testQuickLine.stringValue == LiveAgentController.quickWaiting,
          "waits for the pin")
    let wait = rig.timer(LiveAgentController.pinWait)
    fake.isLoading = false; fake.selected = agentDests[0]; fake.changed()
    check(c.testQuickCounting && wait?.cancelled == true, "pin confirmed: countdown replaces the wait")
    check(rig.offsets().first.map { near($0, half) } == true, "pin confirmed: the tick comes 1 s on")
    rig.arm(71); rig.fireCountdown()
    sent.append(71)
    check(fake.confirms == sent, "pin found in time: one confirm")
    c.testPressClose()
    rig.optIn(); rig.openDirect(selected: nil)
    fake.isLoading = true; fake.changed()
    rig.say("이 페이지를 요약해 줘")
    check(rig.offsets().count == 1 && near(rig.offsets()[0], LiveAgentController.pinWait), "waiting: only the 5 s pin wait, no tick")
    rig.advance(LiveAgentController.pinWait)
    check(!c.testQuickActive && c.testQuickLine.stringValue == LiveAgentController.quickPinMissing, "wait ends with a notice")
    fake.isLoading = false; fake.selected = agentDests[0]; rig.arm(72); rig.fireCountdown()
    check(fake.confirms == sent && rig.quickTimers().isEmpty, "late pin: nothing sent or scheduled")
    c.testPressClose()
    rig.optIn(); rig.openDirect(selected: nil)
    rig.say("이 페이지를 요약해 줘")
    check(!c.testQuickActive && c.testQuickLine.stringValue == LiveAgentController.quickPinMissing, "listed without the pin")
    c.testPressClose()

    // Live: a released utterance only; the window block intact; quick save only with its own opt-in.
    rig.optIn()
    rig.live("이 페이지를 요약해 줘", released: true)
    check(!c.nextReleasedSpeech && c.testQuickCounting && !fake.execute, "live released question counts down")
    rig.arm(81); rig.windowAsks = 0; rig.frontAsked = []; rig.fireCountdown()
    sent.append(81)
    check(fake.confirms == sent && rig.windowAsks == 1, "live: one confirm after the window check")
    check(rig.frontAsked.contains(LiveAgentWindowReference(reviewTarget)!)
          && rig.frontAsked.allSatisfy { $0 == LiveAgentWindowReference(reviewTarget)! },
          "live: the foreground check asked for the pinned window only")
    c.testPressClose()
    rig.optIn()
    rig.live("이 페이지를 요약해 줘", released: true)
    rig.windowShown = false; rig.arm(82); rig.fireCountdown()
    check(fake.confirms == sent && !fake.draft.contains("창 번호"), "live: gone window, block removed, nothing sent")
    c.testPressClose()
    // The literal save presses a button: its mode is a task. Without the quick-save opt-in it is only suggested.
    rig.optIn(save: false)
    rig.live("저장 버튼 눌러 줘", released: true)
    check(!c.testQuickActive && fake.execute && c.testSend.title == LiveAgentController.taskTitle
          && c.testQuickStop.isHiddenOrHasHiddenAncestor, "save without its opt-in: task suggested for review, no countdown")
    rig.arm(86); rig.fireCountdown()
    check(fake.confirms == sent && rig.quickTimers().isEmpty, "save without its opt-in: nothing sent")
    c.testPressClose()
    // Both opt-ins and the block intact: a counted-down work request, revalidated, sent once.
    rig.optIn(save: true)
    rig.live("저장 버튼 눌러 줘", released: true)
    let saveLine = c.testQuickLine.stringValue
    check(c.testQuickCounting && fake.execute && fake.draft.contains("창 번호")
          && saveLine == "2초 뒤 \(agentDests[0].displayName)에 작업 요청으로 보내요.",
          "quick save counts down as a task with the block: \(saveLine)")
    rig.arm(83); rig.windowAsks = 0
    rig.advance(half)
    check(fake.confirms == sent && c.testQuickLine.stringValue == "1초 뒤 \(agentDests[0].displayName)에 작업 요청으로 보내요.",
          "quick save tick: 1 s, nothing sent")
    rig.fireCountdown()
    sent.append(83)
    check(fake.confirms == sent && fake.execute && rig.windowAsks >= 1 && !c.testQuickActive,
          "quick save: one confirm as a task, after the window was revalidated")
    for timer in rig.record.timers where timer.delay != LiveAgentController.idleLimit { timer.action() }
    check(fake.confirms == sent && rig.quickTimers().isEmpty, "quick save: forwarded once only")
    c.testPressClose()
    // No window revalidation available: quick save is not offered by itself.
    c.windowAvailable = nil
    rig.optIn(save: true)
    rig.live("저장 버튼 눌러 줘", released: true)
    check(!c.testQuickActive && fake.execute && c.testQuickStop.isHiddenOrHasHiddenAncestor,
          "no revalidation callback: quick save unavailable, task only suggested")
    rig.arm(87); rig.fireCountdown()
    check(fake.confirms == sent && rig.quickTimers().isEmpty, "no revalidation callback: nothing sent")
    c.testPressClose()
    rig.installWindowProbe()
    rig.optIn(save: true)
    rig.live("저장 버튼 눌러 줘", released: true)
    c.testToggleWindowRef(false)
    rig.arm(84); rig.fireCountdown()
    check(!c.testQuickActive && fake.confirms == sent, "block taken out: stopped")
    c.testPressClose()
    rig.optIn(save: true)
    rig.live("저장 버튼 눌러 줘", released: true)
    rig.windowShown = false; rig.arm(88); rig.fireCountdown()
    check(fake.confirms == sent && !fake.draft.contains("창 번호"), "quick save: gone window, nothing sent")
    c.testPressClose()

    // Another window in front at the countdown's end (the pinned one still on screen), or no foreground
    // check at all: no automatic question or save. The words, the block and the armed send stay for the person.
    let pinnedRef = LiveAgentWindowReference(reviewTarget)!
    let expectedQuickBlock = "참고: 요청 속 화면은 말할 때 앞에 있던 이 창이에요.\n앱 com.apple.Safari · pid 4242 · 창 번호 77"
    check(LiveAgentController.quickWindowChanged == "보던 창이 바뀌어 자동으로 보내지 않았어요.", "window-changed notice wording")
    let frontCases: [(String, String, Bool)] = [
        ("question, other window in front", "이 페이지를 요약해 줘", false),
        ("save, other window in front", "저장 버튼 눌러 줘", false),
        ("question, no foreground check", "이 페이지를 요약해 줘", true),
        ("save, no foreground check", "저장 버튼 눌러 줘", true),
    ]
    var frontApproval: UInt64 = 300
    for (name, words, unwired) in frontCases {
        rig.optIn(save: true)
        rig.live(words, released: true)
        let blocked = words + "\n\n" + expectedQuickBlock
        check(c.testQuickCounting && fake.draft == blocked, "\(name): counting with the block")
        frontApproval += 1
        let id = frontApproval
        rig.arm(id)
        let pending = rig.quickTimers()
        let edits = fake.edits.count
        if unwired { c.quickWindowInFront = nil } else { rig.windowFront = false }
        rig.windowAsks = 0
        rig.fireCountdown()
        check(fake.confirms == sent && !c.testQuickActive, "\(name): nothing sent")
        check(rig.windowShown && c.windowAvailable != nil, "\(name): the window itself still counts as shown")
        let notice = c.testQuickLine.stringValue == LiveAgentController.quickWindowChanged
            || c.testGuide.stringValue == LiveAgentController.quickWindowChanged
        check(notice && c.testGuide.stringValue != LiveAgentController.windowGoneNotice,
              "\(name): says the window changed: \(c.testQuickLine.stringValue) / \(c.testGuide.stringValue)")
        check(fake.draft == blocked && c.testDraft.string == blocked && fake.edits.count == edits && c.testDraft.isEditable,
              "\(name): words and block kept, editable, no edit made")
        check(c.testReviewState?.reference == pinnedRef && c.testWindowRef.state == .on, "\(name): reference kept")
        // Every old tick and end, run again and the clock moved on: still nothing sent or scheduled.
        for timer in pending { timer.action() }
        for timer in rig.record.timers where timer.delay != LiveAgentController.idleLimit { timer.action() }
        rig.advance(c.quickDelay + LiveAgentController.pinWait)
        check(fake.confirms == sent && !c.testQuickActive && rig.quickTimers().isEmpty, "\(name): old timers never send")
        // The person may still send by hand to the same, unchanged window now behind: the click's own
        // window check passes and the send stays armed for this approval.
        check(fake.approvalID == id && c.testSend.isEnabled && c.testSend.boundKey == id, "\(name): send still armed by hand")
        check(c.testWindowStillShown() && rig.windowAsks >= 1 && fake.draft == blocked && fake.edits.count == edits,
              "\(name): a manual click's window check passes, block untouched")
        check(fake.confirms == sent, "\(name): the check alone sends nothing")
        if unwired { rig.installWindowProbe() }
        rig.windowFront = true
        c.testPressClose()
    }
    // The foreground mismatch noticed before the end (a repaint mid-countdown) stops it the same way.
    rig.optIn()
    rig.live("이 페이지를 요약해 줘", released: true)
    rig.arm(320)
    rig.advance(half)
    rig.windowFront = false
    fake.changed()
    rig.fireCountdown()
    check(fake.confirms == sent && !c.testQuickActive && rig.quickTimers().isEmpty
          && fake.draft.contains("창 번호"), "mismatch mid-countdown: nothing sent, block kept")
    c.testPressClose()
    // The same window back in front after a stop never restarts it by itself.
    rig.optIn()
    rig.live("이 페이지를 요약해 줘", released: true)
    rig.arm(321); rig.windowFront = false; rig.fireCountdown()
    rig.windowFront = true; fake.changed(); rig.fireCountdown()
    check(fake.confirms == sent && !c.testQuickActive && rig.quickTimers().isEmpty, "back in front: no automatic restart")
    c.testPressClose()
    // A standalone (direct) question has no window reference: the foreground check is not needed for it.
    for unwired in [false, true] {
        rig.optIn(); rig.openDirect()
        if unwired { c.quickWindowInFront = nil } else { rig.windowFront = false }
        rig.say("이 페이지를 요약해 줘")
        check(c.testQuickCounting && c.testReviewState == nil, "standalone question counts down without a window")
        let id: UInt64 = unwired ? 323 : 322
        rig.arm(id); rig.fireCountdown()
        sent.append(id)
        check(fake.confirms == sent && !c.testQuickActive,
              "standalone question sent once \(unwired ? "without a foreground check" : "with another window in front")")
        if unwired { rig.installWindowProbe() }
        rig.windowFront = true
        c.testPressClose()
    }
    // A gone window with the foreground check passing: the window revalidation still stops it (layered).
    rig.optIn()
    rig.live("이 페이지를 요약해 줘", released: true)
    rig.windowFront = true; rig.windowShown = false; rig.arm(324); rig.fireCountdown()
    check(fake.confirms == sent && !fake.draft.contains("창 번호"), "front but gone: revalidation still stops it")
    c.testPressClose()
    rig.optIn(save: true)
    fake.reset(); fake.destinations = agentDests
    c.nextReleasedSpeech = true
    c.testShowReview(draft: "저장 버튼 눌러 줘", target: reviewBadTarget)
    fake.selected = agentDests[0]; fake.changed(); rig.arm(85); rig.fireCountdown()
    check(!c.testQuickActive && fake.confirms == sent && !c.nextReleasedSpeech, "no valid window: no quick save")
    c.testPressClose()
    // A suggested task, then a new spoken question: the mode goes back to a question and counts down as one.
    rig.optIn()
    rig.live("다운로드 폴더 열어 줘", released: true)
    check(fake.execute && !c.testQuickActive, "released task: suggested, never counted down")
    fake.draft = ""; fake.approvalID = nil; fake.changed()
    rig.say("이 페이지를 요약해 줘")
    check(!fake.execute && c.testSend.title == LiveAgentController.questionTitle && c.testQuickCounting
          && c.testQuickLine.stringValue == questionLine(2), "task then question: execute reset, counted down as a question")
    rig.arm(89); rig.fireCountdown()
    sent.append(89)
    check(fake.confirms == sent && !fake.execute, "task then question: one question sent")
    c.testPressClose()

    // Suggested mode: from fresh words; the person's own choice sticks for the request; a new request starts over.
    rig.store.store = [:]
    rig.live("다운로드 폴더 열어 줘", released: false)
    check(fake.execute && c.testExecuteNote.stringValue.hasPrefix(LiveAgentController.modeAutoNote), "live typed task suggested")
    c.testToggleExecute(false)
    check(!fake.execute && !c.testExecuteNote.stringValue.hasPrefix(LiveAgentController.modeAutoNote), "manual question")
    rig.say("그리고 파일 이름 바꿔 줘")
    check(!fake.execute, "joined words keep the manual mode")
    fake.draft = ""; fake.changed()
    rig.say("이 페이지를 요약해 줘")
    check(!fake.execute, "new request: question")
    // A question joined by a task clause is mixed: never silently promoted to a task.
    rig.say("그리고 열어 줘")
    check(!fake.execute && LiveAgentIntent.plan(fake.draft) == .review, "mixed clauses: no silent promotion")
    // One clear imperative spoken in two parts (no manual choice in this request): a task is suggested.
    fake.draft = ""; fake.changed()
    rig.say("다운로드 폴더")
    rig.say("열어 줘")
    check(fake.draft == "다운로드 폴더 열어 줘" && fake.execute
          && c.testExecuteNote.stringValue.hasPrefix(LiveAgentController.modeAutoNote), "joined single imperative suggests a task")
    c.testToggleExecute(true)
    fake.draft = ""; fake.changed()
    rig.say("이 페이지를 요약해 줘")
    check(!fake.execute, "a task never carries into a new question")
    check(fake.confirms == sent && !c.testQuickActive, "suggestions send nothing")
    c.testPressClose()
    // Without preferences: no suggestion, no quick send, .11 behaviour.
    c.preferences = nil
    fake.reset(); fake.destinations = agentDests
    c.nextReleasedSpeech = true
    c.testShowReview(draft: "다운로드 폴더 열어 줘", target: reviewTarget)
    check(!fake.execute && fake.accepted == nil && fake.fresh == nil && fake.pinnedMatch == nil, "no preferences: nothing")
    c.testPressClose()
    c.preferences = prefs

    handedDraftRun(rig, sent: sent)
    quickTaskRun(rig, sent: &sent)
    liveSwitchRun(rig, sent: sent)

    // Layout with the new controls, both widths and appearances.
    let layouts: [(String, @MainActor () -> Void)] = [
        ("pin-none", { rig.store.store = [:]; rig.openDirect(selected: agentDests[1]) }),
        ("pin-on", { rig.optIn(save: true); rig.openDirect() }),
        ("pin-other", { rig.optIn(); rig.openDirect(selected: agentLongDest, listed: [agentLongDest] + agentDests) }),
        ("countdown", { rig.optIn(); rig.openDirect(); rig.say("이 페이지를 요약해 줘"); rig.arm(91) }),
        ("countdown-1s", { rig.optIn(); rig.openDirect(); rig.say("이 페이지를 요약해 줘"); rig.arm(92); rig.advance(half) }),
        ("stopped", { rig.optIn(); rig.openDirect(); rig.say("이 페이지를 요약해 줘"); c.testPressQuickStop() }),
        // Preview.13: all three consents on; a quick task counting down; a task that stays manual, with its line.
        ("tasks-on", { rig.optIn(save: true, tasks: true); rig.openDirect() }),
        ("task-countdown", { rig.optIn(save: true, tasks: true); rig.openDirect(); rig.say("메모 앱 열어 줘"); rig.arm(93) }),
        ("task-manual", { rig.optIn(save: true, tasks: true); rig.openDirect(); rig.say("다운로드 폴더 열어 줘"); rig.arm(94) }),
    ]
    // Optional PNGs of each layout (tests/test_live_agent_panel.py passes a fresh folder when asked).
    let renderDirectory = ProcessInfo.processInfo.arguments.dropFirst().first
        .flatMap { $0.isEmpty ? nil : URL(fileURLWithPath: $0) }
    for width in [LiveAgentController.width, LiveAgentController.compactWidth] {
        for appearance in [NSAppearance.Name.aqua, .darkAqua] {
            for (name, setup) in layouts {
                setup()
                guard let panel = c.testSend.window, let root = panel.contentView else { check(false, "no root"); continue }
                panel.appearance = NSAppearance(named: appearance)
                c.testWidth(width)
                root.layoutSubtreeIfNeeded()
                let label = "\(name) \(Int(width)) \(appearance.rawValue)"
                check(root.frame.width == width, "\(label): width")
                for finding in agentAudit(root) { check(false, "\(label): \(finding)") }
                guard let rep = root.bitmapImageRepForCachingDisplay(in: root.bounds) else { check(false, "\(label): bitmap"); continue }
                root.cacheDisplay(in: root.bounds, to: rep)
                check(!c.testSend.isHiddenOrHasHiddenAncestor && !c.testScope.isHiddenOrHasHiddenAncestor, "\(label): send and scope stay")
                for button in [c.testPinButton, c.testUnpinButton, c.testQuickBox, c.testQuickSaveBox, c.testQuickTasksBox,
                               c.testQuickStop] {
                    check(button.keyEquivalent.isEmpty && !(button.accessibilityLabel() ?? "").isEmpty, "\(label): named, no shortcut")
                }
                check(!c.testQuickStop.isHiddenOrHasHiddenAncestor == name.contains("countdown"), "\(label): cancel only while counting")
                if name == "countdown-1s" {
                    check(c.testQuickLine.stringValue == questionLine(1) && !c.testQuickLine.isHiddenOrHasHiddenAncestor,
                          "\(label): 1 s left drawn")
                }
                // The .12 save layout stays compact: the tasks box sits right under the save box at the same gap.
                if name == "pin-on" || name.hasPrefix("task") {
                    let boxes = [c.testQuickBox, c.testQuickSaveBox, c.testQuickTasksBox]
                    check(boxes.allSatisfy { !$0.isHiddenOrHasHiddenAncestor }, "\(label): all three boxes shown")
                    let frames = boxes.map { $0.convert($0.bounds, to: root) }
                    let gaps = zip(frames, frames.dropFirst()).map { abs($0.midY - $1.midY) - ($0.height + $1.height) / 2 }
                    check(gaps.allSatisfy { $0 >= -0.5 && $0 <= 4.5 }, "\(label): boxes stacked tightly, in order: \(gaps)")
                    check(c.testQuickTasksBox.state == (name.hasPrefix("task") ? .on : .off)
                          && c.testQuickSaveBox.state == .on && c.testQuickBox.state == .on, "\(label): box states")
                }
                if name == "task-countdown" {
                    check(c.testQuickLine.stringValue == "2초 뒤 \(agentDests[0].displayName)에 작업 요청으로 보내요."
                          && !c.testQuickLine.isHiddenOrHasHiddenAncestor && c.testSend.title == LiveAgentController.taskTitle,
                          "\(label): task countdown drawn as a work request")
                }
                if name == "task-manual" {
                    check(c.testQuickLine.stringValue == LiveAgentController.quickTaskManual
                          && !c.testQuickLine.isHiddenOrHasHiddenAncestor && c.testSend.isEnabled && c.testSend.boundKey == 94,
                          "\(label): manual line drawn, the send left to a click")
                }
                if let directory = renderDirectory {
                    let look = appearance == .darkAqua ? "dark" : "light"
                    let file = directory.appendingPathComponent("live-agent-quick-\(name)-\(Int(width))-\(look).png")
                    if let png = rep.representation(using: .png, properties: [:]) {
                        do { try png.write(to: file) } catch { check(false, "\(label): png not written") }
                    } else { check(false, "\(label): no png") }
                }
                rendered += 1
                c.testPressClose()
            }
        }
    }
    check(fake.confirms == sent, "layouts send nothing")
    check(rig.record.made == 1, "one session")
    check(rig.record.announced.isEmpty, "never visible, nothing announced")
    return rendered
}

// MARK: Preview.14 handed typed drafts

/// A nonblank draft handed by show(draft:) (typed at home, a menu open, Live's fallback): its words suggest
/// the mode once at that fresh open, with the 문장 note; a screen request says no window goes with it and
/// names ‘라이브 시작’/‘대상 지정’. Blank drafts, reshows, editor changes and the .11 panel stay as they were.
@MainActor func handedDraftRun(_ rig: QuickRig, sent: [UInt64]) {
    let c = rig.controller, fake = rig.fake, prefs = rig.prefs
    let typed = LiveAgentController.typedModeNote, spoken = LiveAgentController.modeAutoNote
    func guideShown() -> Bool { !c.testGuide.isHiddenOrHasHiddenAncestor }
    func handed(_ draft: String) { fake.reset(); fake.destinations = agentDests; c.testShowDraft(draft) }
    check(typed != spoken && !typed.contains("말") && typed.hasSuffix(" "), "typed note names the sentence, not speech")
    check(LiveAgentController.handedScreenNote.contains("‘라이브 시작’")
          && LiveAgentController.handedScreenNote.contains("‘대상 지정’"), "screen note names the existing controls")

    // The installed .13 report: a typed save-button request handed over opened as a plain question.
    rig.store.store = [:]
    handed("저장 버튼 눌러 줘")
    check(fake.execute && c.testSend.title == LiveAgentController.taskTitle
          && c.testExecuteNote.stringValue.hasPrefix(typed) && !c.testExecuteNote.stringValue.hasPrefix(spoken),
          "handed typed save: task suggested from the sentence")
    check(guideShown() && c.testGuide.stringValue == LiveAgentController.handedScreenNote
          && c.testGuide.accessibilityLabel() == LiveAgentController.handedScreenNote,
          "handed screen request: visible note")
    check(c.testReviewState == nil && fake.draft == "저장 버튼 눌러 줘" && !fake.draft.contains("창 번호")
          && c.testWindowRef.isHiddenOrHasHiddenAncestor, "handed screen request: nothing attached, text unchanged")
    check(!c.testQuickActive && fake.confirms == sent && rig.quickTimers().isEmpty, "handed task: nothing sent or scheduled")
    // Compact width: the note wraps inside the panel, nothing clipped or overlapping.
    if let panel = c.testSend.window, let root = panel.contentView {
        c.testWidth(LiveAgentController.compactWidth)
        root.layoutSubtreeIfNeeded()
        check(root.frame.width == LiveAgentController.compactWidth, "handed note compact: width")
        for finding in agentAudit(root) { check(false, "handed note compact: \(finding)") }
        let frame = c.testGuide.convert(c.testGuide.bounds, to: root)
        check(frame.minX >= 0 && frame.maxX <= root.bounds.width && frame.height > 0, "handed note compact: inside \(frame)")
        c.testWidth(LiveAgentController.width)
    } else { check(false, "handed note: no panel") }
    // A reshow with nothing new keeps the person's own mode; an editor change never re-suggests.
    c.testToggleExecute(false)
    c.testShowDraft("")
    check(!fake.execute && !c.testExecuteNote.stringValue.hasPrefix(typed), "reshow: the person's mode kept")
    c.testType("저장 버튼 눌러 줘 그리고 메모 앱 열어 줘")
    check(!fake.execute, "editor change: no suggestion")
    // Words edited away from the screen: the note goes with them.
    c.testType("메모 앱 열어 줘")
    check(!guideShown(), "screen words edited away: note hidden")
    c.testPressClose()
    check(!guideShown() || c.testGuide.stringValue != LiveAgentController.handedScreenNote, "close forgets the note")

    // An unrelated handed question: question suggested, no screen note.
    handed("설치 문서를 요약해 줘")
    check(!fake.execute && c.testExecuteNote.stringValue.hasPrefix(typed) && !guideShown(), "handed question: no warning")
    // Typed into the editor afterwards: neither the mode nor the note follows the editor.
    c.testType("이 페이지 새로고침해 줘")
    check(!fake.execute && !guideShown(), "editor-typed screen task: no suggestion, no note")
    // Speech afterwards is speech again: the 말 note.
    fake.draft = ""; fake.changed()
    rig.say("메모 앱 열어 줘", released: false)
    check(fake.execute && c.testExecuteNote.stringValue.hasPrefix(spoken), "later speech: 말 note")
    c.testPressClose()

    // A blank handed draft (a bare menu open): no suggestion, no note, the session's own mode.
    handed("")
    check(!fake.execute && !c.testExecuteNote.stringValue.hasPrefix(typed)
          && !c.testExecuteNote.stringValue.hasPrefix(spoken) && !guideShown(), "blank handed draft: nothing suggested")
    c.testType("저장 버튼 눌러 줘")
    check(!fake.execute && !guideShown(), "blank open then typed: no suggestion, no note")
    c.testPressClose()

    // Every quick consent on: a handed typed task is still only suggested; a click sends.
    rig.optIn(save: true, tasks: true)
    handed("메모 앱 열어 줘")
    fake.selected = agentDests[0]; fake.changed(); rig.arm(140)
    check(fake.execute && !c.testQuickActive && rig.quickTimers().isEmpty && fake.confirms == sent
          && c.testSend.isEnabled && c.testSend.boundKey == 140, "handed typed task with quick tasks on: no automatic send")
    c.testPressClose()

    // Without preferences (.11): nothing suggested, no note.
    c.preferences = nil
    handed("저장 버튼 눌러 줘")
    check(!fake.execute && !c.testExecuteNote.stringValue.hasPrefix(typed) && !guideShown(), "no preferences: .11 kept")
    c.testPressClose()
    c.preferences = prefs
    rig.store.store = [:]
    check(fake.confirms == sent, "handed drafts send nothing")
}

// MARK: Preview.13 quick everyday tasks

/// Counts the injected Safari tab check's calls. No Safari, no Apple Events.
@MainActor final class TabProbe {
    var verifies = 0
    var cancels = 0
}

/// Quick tasks: a separate consent on top of quick questions and a pin. Only a clear, allowed, released
/// task counts down; about the screen only from Live with its exact window block and window checks.
/// Everything else stays exactly as in .12 (suggested, a click sends), now with one line saying why.
@MainActor func quickTaskRun(_ rig: QuickRig, sent: inout [UInt64]) {
    let c = rig.controller, fake = rig.fake, prefs = rig.prefs
    let half = c.quickDelay / 2
    let taskLine = { (seconds: Int) in "\(seconds)초 뒤 \(agentDests[0].displayName)에 작업 요청으로 보내요." }
    let pinnedRef = LiveAgentWindowReference(reviewTarget)!
    let everyday = ["메모 앱 열어 줘", "Open Notes", "설치 문서의 오타를 고쳐 줘"]
    for words in everyday {
        check(LiveAgentIntent.plan(words) == .task && LiveAgentIntent.quickTaskAllowed(words)
              && !LiveAgentController.taskNeedsScreen(words), "precondition: \(words) is an allowed everyday task")
    }
    let screenTasks = ["이 페이지 새로고침해 줘", "Go to the next tab"]
    for words in screenTasks {
        check(LiveAgentIntent.quickTaskAllowed(words) && LiveAgentController.taskNeedsScreen(words)
              && LiveAgentController.refersToScreen(words), "precondition: \(words) is an allowed task about the screen")
    }
    var id: UInt64 = 400
    func next() -> UInt64 { id += 1; return id }
    /// Every quick callback ever made run again, then the clock moved on: nothing more may happen.
    func staleNothing(_ label: String) {
        for timer in rig.record.timers where timer.delay != LiveAgentController.idleLimit { timer.action() }
        rig.advance(c.quickDelay + LiveAgentController.pinWait)
        check(fake.confirms == sent && !c.testQuickActive && rig.quickTimers().isEmpty, "\(label): stale callbacks send nothing")
    }

    // Direct speech: an allowed everyday task, tasks on, counts down 2 s as a work request and goes once.
    for words in everyday {
        rig.optIn(tasks: true); rig.openDirect()
        rig.say(words)
        check(fake.execute && c.testQuickCounting && c.testQuickLine.stringValue == taskLine(2)
              && c.testSend.title == LiveAgentController.taskTitle && !c.testQuickStop.isHiddenOrHasHiddenAncestor,
              "direct \(words): counts down as a work request: \(c.testQuickLine.stringValue)")
        check(fake.draft == words && c.testReviewState == nil, "direct \(words): words verbatim, no window block")
        let approval = next()
        rig.arm(approval)
        rig.advance(half)
        check(fake.confirms == sent && c.testQuickLine.stringValue == taskLine(1), "direct \(words): tick, nothing sent")
        rig.advance(c.quickDelay - half)
        sent.append(approval)
        check(fake.confirms == sent && fake.execute && !c.testQuickActive && rig.quickTimers().isEmpty,
              "direct \(words): one confirm as a task")
        staleNothing("direct \(words)")
        c.testPressClose()
    }

    // Tasks off (the .12 consent, with or without save): the same words wait for a click, silently.
    for save in [false, true] {
        for words in everyday {
            rig.optIn(save: save, tasks: false); rig.openDirect()
            rig.say(words)
            let approval = next()
            rig.arm(approval)
            check(!c.testQuickActive && fake.execute && c.testQuickStop.isHiddenOrHasHiddenAncestor
                  && c.testQuickRow.isHiddenOrHasHiddenAncestor, "tasks off (save \(save)) \(words): suggested, no countdown, no line")
            check(c.testSend.isEnabled && c.testSend.boundKey == approval, "tasks off \(words): a click may still send it")
            rig.fireCountdown(); rig.timer(LiveAgentController.pinWait)?.fire()
            check(fake.confirms == sent, "tasks off (save \(save)) \(words): nothing sent")
            c.testPressClose()
        }
    }

    // A version 1 record (no tasks key) reads with tasks off; its quick save still works; a change writes v2.
    rig.optIn(save: true, tasks: true)
    if var stored = rig.store.store[LiveAgentDefaults.storageKey] as? [String: Any] {
        stored["tasks"] = nil
        stored["v"] = 1
        rig.store.store[LiveAgentDefaults.storageKey] = stored
    }
    check(prefs.hasPin && prefs.quickQuestions && prefs.quickSave && !prefs.quickTasks, "v1 record: tasks off, the rest kept")
    rig.openDirect()
    check(!c.testQuickTasksBox.isHiddenOrHasHiddenAncestor && c.testQuickTasksBox.state == .off, "v1 record: tasks offered off")
    rig.say("메모 앱 열어 줘")
    rig.arm(next()); rig.fireCountdown()
    check(!c.testQuickActive && fake.confirms == sent && c.testQuickRow.isHiddenOrHasHiddenAncestor, "v1 record: task not quick")
    c.testPressClose()
    rig.live("저장 버튼 눌러 줘", released: true)
    check(c.testQuickCounting && fake.execute, "v1 record: quick save still counts down")
    let saveApproval = next()
    rig.arm(saveApproval); rig.fireCountdown()
    sent.append(saveApproval)
    check(fake.confirms == sent, "v1 record: quick save sent once")
    c.testToggleQuickTasks(true)
    check(prefs.quickTasks && prefs.quickSave
          && ((rig.store.store[LiveAgentDefaults.storageKey] as? [String: Any])?["v"] as? Int) == 2, "v1 record: a change writes v2")
    c.testPressClose()

    // Flag independence at the start: save without tasks never makes a task quick; tasks without save never
    // make the literal save quick (it stays a suggested task, as in .12).
    rig.optIn(save: false, tasks: true)
    rig.live("저장 버튼 눌러 줘", released: true)
    check(!c.testQuickActive && fake.execute && c.testQuickStop.isHiddenOrHasHiddenAncestor, "tasks on, save off: no quick save")
    rig.arm(next()); rig.fireCountdown()
    check(fake.confirms == sent, "tasks on, save off: nothing sent")
    c.testPressClose()

    // High impact, private, system, bulk, chained or ambiguous: never quick, even with every consent on.
    let manual = ["다운로드 폴더 열어 줘", "터미널 열어 줘", "메일 앱 열어 줘", "이 문서 저장해 줘", "전체 선택해 줘", "이메일 보내 줘",
                  "결제해 줘", "메모 앱 열고 새 문서 만들어 줘", "Open Terminal", "Open Mail", "Run the build", "Select all",
                  "Send the email to Bob", "Delete all files", "Submit the form", "Open Notes and create a new note"]
    for words in manual {
        check(!LiveAgentIntent.quickTaskAllowed(words), "precondition: \(words) is never a quick task")
        rig.optIn(save: true, tasks: true); rig.openDirect()
        rig.say(words)
        check(!c.testQuickActive && c.testQuickStop.isHiddenOrHasHiddenAncestor, "manual \(words): no countdown")
        if LiveAgentIntent.plan(words) == .task {
            check(fake.execute && c.testQuickLine.stringValue == LiveAgentController.quickTaskManual
                  && !c.testQuickRow.isHiddenOrHasHiddenAncestor, "manual \(words): says it waits for a click")
        }
        let approval = next()
        rig.arm(approval)
        check(c.testSend.isEnabled && c.testSend.boundKey == approval && fake.draft == words,
              "manual \(words): words kept, a click may send")
        rig.fireCountdown(); rig.timer(LiveAgentController.pinWait)?.fire()
        check(fake.confirms == sent && rig.quickTimers().isEmpty, "manual \(words): nothing sent or scheduled")
        c.testPressClose()
    }
    for words in ["이 메일 보내 줘", "확인 버튼 눌러 줘"] {
        rig.optIn(save: true, tasks: true)
        rig.live(words, released: true)
        check(!c.testQuickActive, "live manual \(words): no countdown")
        rig.arm(next()); rig.fireCountdown()
        check(fake.confirms == sent, "live manual \(words): nothing sent")
        c.testPressClose()
    }

    // Not released on purpose, typed, or joined to earlier words: never quick.
    let unreleased: [(String, @MainActor () -> Void)] = [
        ("typed", { c.testType("메모 앱 열어 줘") }),
        ("early final", { rig.say("메모 앱 열어 줘", released: false) }),
        ("joined", { c.testType("먼저"); rig.say("메모 앱 열어 줘") }),
    ]
    for (name, run) in unreleased {
        rig.optIn(tasks: true); rig.openDirect()
        run()
        rig.arm(next()); rig.fireCountdown()
        check(!c.testQuickActive && fake.confirms == sent, "\(name) task: no quick send")
        c.testPressClose()
    }
    rig.optIn(tasks: true)
    rig.live("메모 앱 열어 줘", released: false)
    rig.arm(next()); rig.fireCountdown()
    check(!c.testQuickActive && fake.confirms == sent, "live typed task: no quick send")
    c.testPressClose()

    // Words said over a reply follow it up: never a quick task, and the line says so.
    rig.optIn(tasks: true); rig.openDirect()
    c.testReplyOnScreen()
    rig.say("메모 앱 열어 줘")
    check(!c.testQuickActive && c.testQuickLine.stringValue == LiveAgentController.quickTaskManual, "follow-up task: manual")
    rig.arm(next()); rig.fireCountdown()
    check(fake.confirms == sent, "follow-up task: nothing sent")
    c.testPressClose()

    // Live, not about the screen: no block is added and the task counts down without one.
    for words in ["메모 앱 열어 줘", "Open Notes"] {
        rig.optIn(tasks: true)
        rig.live(words, released: true)
        check(!c.nextReleasedSpeech && c.testQuickCounting && fake.execute && fake.draft == words
              && c.testQuickLine.stringValue == taskLine(2), "live \(words): counts down, no block")
        let approval = next()
        rig.arm(approval); rig.fireCountdown()
        sent.append(approval)
        check(fake.confirms == sent && !c.testQuickActive, "live \(words): sent once")
        c.testPressClose()
    }
    // A block added by hand mid-countdown makes it about the screen: it stops.
    rig.optIn(tasks: true)
    rig.live("메모 앱 열어 줘", released: true)
    rig.arm(next())
    c.testToggleWindowRef(true)
    rig.fireCountdown()
    check(!c.testQuickActive && fake.confirms == sent, "live task, block added: stopped")
    staleNothing("live task, block added")
    c.testPressClose()

    // Live, about the screen (a page, a tab): exact block, the app's window checks, the pinned window in front.
    for words in screenTasks {
        rig.optIn(tasks: true)
        rig.live(words, released: true)
        check(c.testQuickCounting && fake.execute && fake.draft.hasPrefix(words) && pinnedRef.isIncluded(in: fake.draft),
              "live screen \(words): counts down with the block")
        let approval = next()
        rig.arm(approval); rig.windowAsks = 0; rig.frontAsked = []
        rig.fireCountdown()
        sent.append(approval)
        check(fake.confirms == sent && rig.windowAsks >= 1, "live screen \(words): sent once after the window check")
        check(!rig.frontAsked.isEmpty && rig.frontAsked.allSatisfy { $0 == pinnedRef },
              "live screen \(words): the foreground (tab) check asked for the pinned window at the end")
        staleNothing("live screen \(words)")
        c.testPressClose()
    }
    // Another window or tab in front at the end: nothing sent, words and block kept, a click still may.
    for words in screenTasks {
        rig.optIn(tasks: true)
        rig.live(words, released: true)
        let approval = next()
        rig.arm(approval)
        let draft = fake.draft
        rig.windowFront = false
        rig.fireCountdown()
        check(fake.confirms == sent && !c.testQuickActive, "live screen \(words), other front: nothing sent")
        check(c.testQuickLine.stringValue == LiveAgentController.quickWindowChanged
              || c.testGuide.stringValue == LiveAgentController.quickWindowChanged, "live screen \(words), other front: says so")
        check(fake.draft == draft && c.testSend.isEnabled && c.testSend.boundKey == approval,
              "live screen \(words), other front: kept for a click")
        staleNothing("live screen \(words), other front")
        c.testPressClose()
    }
    // The window gone at the end: the block goes, nothing sent.
    rig.optIn(tasks: true)
    rig.live("이 페이지 새로고침해 줘", released: true)
    rig.arm(next()); rig.windowShown = false; rig.fireCountdown()
    check(fake.confirms == sent && !pinnedRef.isIncluded(in: fake.draft), "live screen, window gone: nothing sent, block out")
    c.testPressClose()
    // The block taken out mid-countdown: stopped.
    rig.optIn(tasks: true)
    rig.live("이 페이지 새로고침해 줘", released: true)
    rig.arm(next()); c.testToggleWindowRef(false); rig.fireCountdown()
    check(!c.testQuickActive && fake.confirms == sent, "live screen, block out: stopped")
    c.testPressClose()
    // A Safari tab check the app injects later: asked once at a screen task's end; only a pass sends.
    for pass in [true, false] {
        let probe = TabProbe()
        c.takeTabCheck = { _ in
            LiveAgentTabCheck(verify: { reply in probe.verifies += 1; reply(pass) }, cancel: { probe.cancels += 1 })
        }
        rig.optIn(tasks: true)
        rig.live("이 페이지 새로고침해 줘", released: true)
        check(c.testQuickCounting && pinnedRef.isIncluded(in: fake.draft), "tab check \(pass): counts down with the block")
        check(probe.verifies == 0 && fake.confirms == sent, "tab check \(pass): nothing asked or sent before the end")
        let approval = next()
        rig.arm(approval); rig.fireCountdown()
        if pass {
            sent.append(approval)
            check(fake.confirms == sent && probe.verifies == 1, "tab check passed: sent once")
        } else {
            check(fake.confirms == sent && probe.verifies == 1 && !pinnedRef.isIncluded(in: fake.draft)
                  && c.testQuickLine.stringValue == LiveAgentController.quickTabNotice,
                  "tab check failed: nothing sent, block out, says why: \(c.testQuickLine.stringValue)")
        }
        staleNothing("tab check \(pass)")
        check(probe.verifies == 1, "tab check \(pass): asked once")
        c.testPressClose()
        c.takeTabCheck = nil
    }
    // Without the app's foreground or window check, or from direct speech, a screen task never starts.
    let screenManual: [(String, @MainActor () -> Void)] = [
        ("no foreground check", { c.quickWindowInFront = nil; rig.live("이 페이지 새로고침해 줘", released: true) }),
        ("no window check", { c.windowAvailable = nil; rig.live("이 페이지 새로고침해 줘", released: true) }),
        ("direct", { rig.openDirect(); rig.say("이 페이지 새로고침해 줘") }),
        ("direct tab", { rig.openDirect(); rig.say("Go to the next tab") }),
    ]
    for (name, run) in screenManual {
        rig.optIn(tasks: true)
        run()
        check(!c.testQuickActive && c.testQuickLine.stringValue == LiveAgentController.quickTaskScreen,
              "screen task, \(name): manual with its line: \(c.testQuickLine.stringValue)")
        rig.arm(next()); rig.fireCountdown()
        check(fake.confirms == sent, "screen task, \(name): nothing sent")
        rig.installWindowProbe()
        c.testPressClose()
    }

    // Anything during a task countdown stops it for good: the person, a setting, the pin, the session.
    let stops: [(String, @MainActor () -> Void)] = [
        ("edit", { c.testType("메모 앱 열어 줘 그리고 새 메모") }),
        ("popup", { c.testChoose(2) }),
        ("mode", { c.testToggleExecute(false) }),
        ("cancel", { c.testPressQuickStop() }),
        ("escape", { c.testEscape() }),
        ("talk", { c.testHold.onPress?() }),
        ("tasks box off", { c.testToggleQuickTasks(false) }),
        ("questions box off", { c.testToggleQuick(false) }),
        ("save box", { c.testToggleQuickSave(true) }),
        ("tasks withdrawn elsewhere", { prefs.setQuickTasks(false); fake.changed() }),
        ("pin moved elsewhere", { prefs.pin(agentDests[1]); prefs.setQuickQuestions(true); prefs.setQuickTasks(true); fake.changed() }),
        ("unpinned elsewhere", { prefs.clear(); fake.changed() }),
        ("new approval", { rig.arm(9_999) }),
        ("receipt", { fake.lastQueued = (agentDests[0], UUID()); fake.changed() }),
        ("hidden", { rig.visible = false; fake.changed() }),
        ("locked", { fake.canEdit = false; fake.changed() }),
    ]
    for (name, change) in stops {
        for tick in [false, true] {
            let label = "task \(name)\(tick ? " after the tick" : "")"
            rig.optIn(tasks: true); rig.openDirect()
            rig.say("메모 앱 열어 줘")
            let approval = next()
            rig.arm(approval)
            if tick { rig.advance(half) }
            check(c.testQuickCounting && c.testQuickLine.stringValue == taskLine(tick ? 1 : 2), "\(label): counting")
            change()
            check(!c.testQuickActive && fake.confirms == sent && rig.quickTimers().isEmpty, "\(label): stopped, nothing sent")
            check(c.testQuickLine.stringValue == LiveAgentController.quickStopped, "\(label): notice: \(c.testQuickLine.stringValue)")
            staleNothing(label)
            if name == "edit" || name == "cancel" {
                // The manual path stays: the (edited) words, the armed send, a click away.
                check(c.testSend.isEnabled && c.testSend.boundKey == approval && c.testDraft.string == fake.draft,
                      "\(label): left for a click")
            }
            c.testPressClose()
        }
    }
    // Checks at the end itself, and a new open never inherits a countdown.
    let ends: [(String, @MainActor () -> Void)] = [
        ("not armed", { }),
        ("desktop", { rig.desktop = false }),
        ("close", { c.testPressClose() }),
        ("sleep", { c.testSuspend() }),
        ("reopened", { rig.openDirect() }),
    ]
    for (name, change) in ends {
        rig.optIn(tasks: true); rig.openDirect()
        rig.say("메모 앱 열어 줘")
        if name != "not armed" { rig.arm(next()) }
        change()
        if ["close", "sleep", "reopened"].contains(name) { check(!c.testQuickActive, "task \(name): no countdown carried over") }
        staleNothing("task \(name)")
        c.testPressClose()
    }
    check(rig.record.announced.isEmpty, "quick tasks: never visible, nothing announced")
}

// MARK: Preview.14 manual switch to Live

/// keepForLiveSwitch (the app asks it after its busy guard, from the menu or home, before closing the panel):
/// a closed or blank idle panel lets the switch go on; unsent words, a composition, a countdown, a sent
/// request or an answer check keep the panel exactly as it is, with one short line saying to close it first.
/// A countdown stops as for a press; the line goes with the next activity or close; close still discards.
/// Never ordered on screen (the panel is not visible, so nothing comes forward).
@MainActor func liveSwitchRun(_ rig: QuickRig, sent: [UInt64]) {
    let c = rig.controller, fake = rig.fake
    let notice = LiveAgentController.liveSwitchNotice
    func lineShown() -> Bool { !c.testQuickRow.isHiddenOrHasHiddenAncestor && c.testQuickLine.stringValue.contains(notice) }
    func lineGone() -> Bool { !c.testQuickLine.stringValue.contains(notice) }
    check(notice.contains("라이브") && notice.contains("닫아") && !notice.contains("보냈"), "switch line: plain Korean, no claim")

    // Closed: nothing to keep.
    c.testPressClose()
    check(!c.keepForLiveSwitch() && !c.testOpen, "closed: switch goes on")

    // Blank idle: the switch goes on; the panel is left for the app to close, unchanged.
    rig.optIn(); rig.openDirect()
    let calls = fake.calls.count
    check(!c.keepForLiveSwitch() && c.testOpen && lineGone() && fake.calls.count == calls, "blank idle: switch goes on, untouched")
    c.testPressClose()

    // Typed words: kept as they are; the line shows, beside the status, and is readable by VoiceOver.
    rig.optIn(); rig.openDirect()
    c.testType("회의록 정리해 줘")
    let status = c.testStatus.stringValue
    let before = fake.calls.count
    check(c.keepForLiveSwitch(), "typed words: switch refused")
    check(c.testOpen && c.testDraft.string == "회의록 정리해 줘" && fake.draft == "회의록 정리해 줘"
          && fake.calls.count == before && fake.confirms == sent, "typed words: kept, nothing called or sent")
    check(lineShown() && c.testQuickLine.accessibilityLabel() == c.testQuickLine.stringValue
          && c.testQuickStop.isHiddenOrHasHiddenAncestor, "typed words: line shown and labelled: \(c.testQuickLine.stringValue)")
    check(c.testStatus.stringValue == status && !c.testStatus.isHiddenOrHasHiddenAncestor, "typed words: status untouched")
    // The next activity clears it; a second attempt shows it again; close clears it and discards as before.
    c.testType("회의록 정리해 줘 지금")
    check(lineGone() && c.testQuickRow.isHiddenOrHasHiddenAncestor, "typed words: next edit clears the line")
    check(c.keepForLiveSwitch() && lineShown(), "typed words: shown again on a second attempt")
    c.testPressClose()
    check(!c.testOpen && c.testDraft.string == "" && fake.calls.last == "close", "explicit close still discards")
    rig.optIn(); rig.openDirect()
    check(lineGone() && !c.keepForLiveSwitch(), "reopened blank: no line carried over")
    c.testPressClose()

    // A composition in progress (no committed words yet) is kept, the composition untouched.
    rig.optIn(); rig.openDirect()
    c.testDraft.setMarkedText("ㅎ", selectedRange: NSRange(location: 1, length: 0),
                              replacementRange: NSRange(location: NSNotFound, length: 0))
    if c.testDraft.hasMarkedText() {
        check(c.keepForLiveSwitch() && c.testDraft.hasMarkedText() && fake.draft.isEmpty && lineShown(),
              "composition: kept and untouched")
    }
    c.testPressClose()

    // A quick countdown: stopped as for a press, nothing sent then or later; the armed send stays a click away.
    rig.optIn(); rig.openDirect()
    rig.say("이 페이지를 요약해 줘")
    rig.arm(701)
    check(c.testQuickCounting, "countdown before the switch")
    check(c.keepForLiveSwitch(), "countdown: switch refused")
    check(!c.testQuickActive && rig.quickTimers().isEmpty && fake.confirms == sent, "countdown: stopped, nothing sent")
    check(c.testQuickLine.stringValue == LiveAgentController.quickStopped + " " + notice && c.testQuickStop.isHiddenOrHasHiddenAncestor,
          "countdown: stop notice and switch line: \(c.testQuickLine.stringValue)")
    rig.fireCountdown()
    check(fake.confirms == sent && fake.draft == "이 페이지를 요약해 줘" && c.testSend.isEnabled && c.testSend.boundKey == 701,
          "countdown: never sent later, left for a click")
    c.testPressClose()

    // A sent request of this open with its answer being read: kept, the lookup not cancelled.
    rig.optIn(); rig.openDirect()
    let savedLookup = c.lookupAnswer
    c.lookupAnswer = { _, _ in (state: "completed", body: "답변") }
    fake.lastQueued = (destination: agentDests[0], dispatchID: UUID()); fake.changed()
    check(!c.testAnswerRowHidden, "receipt: answer check offered")
    let receiptStatus = c.testStatus.stringValue
    check(c.keepForLiveSwitch() && lineShown() && c.testStatus.stringValue == receiptStatus, "receipt: switch refused, status kept")
    // openDirect() makes the panel visible; this run is the hidden case, so hide it before the answer check.
    rig.visible = false
    let announcedBeforeAnswer = rig.record.announced
    c.testPressAnswer()
    check(c.testAnswerPending, "answer: check under way")
    check(rig.record.announced == announcedBeforeAnswer && rig.record.announced.isEmpty,
          "answer hidden: nothing announced: \(rig.record.announced)")
    check(fake.confirms == sent, "answer hidden: nothing confirmed")
    check(c.keepForLiveSwitch() && c.testAnswerPending && fake.lastQueued != nil && lineShown(), "answer: kept, check not cancelled")
    c.testPressClose()
    c.lookupAnswer = savedLookup

    // Busy (the app's own guard comes first): kept, unchanged, no line.
    rig.optIn(); rig.openDirect()
    fake.isRecording = true; fake.changed()
    check(c.keepForLiveSwitch() && lineGone() && fake.isRecording, "recording: kept as before, no line")
    fake.isRecording = false
    c.testPressClose()

    // Without preferences (the .11 panel) the same keep and line.
    c.preferences = nil
    fake.reset(); fake.destinations = agentDests
    _ = c.testMount(draft: "")
    c.testType("빌드 로그 봐 줘")
    check(c.keepForLiveSwitch() && lineShown() && c.testDraft.string == "빌드 로그 봐 줘", "no preferences: kept with the line")
    c.testPressClose()
    c.preferences = rig.prefs
    check(fake.confirms == sent && rig.record.announced.isEmpty, "switch: nothing sent, never visible, nothing announced")
}

exit(MainActor.assumeIsolated { agentRun() })
