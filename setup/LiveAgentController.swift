import AppKit

// Haejo Live agent panel: one reviewed request to one chosen Tend agent.
//
// The AppKit shell only. LiveAgentSession owns speech, the draft, the chosen
// destination and approval; LiveTendTransport alone talks to Tend. Nothing
// here launches a process, opens a connection, activates an app, takes focus
// or logs the draft. A send is one deliberate pointer click on the armed
// button, bound to the session's approvalID; there is no send shortcut.
//
// Preview.12, only with `preferences` set: the person may pin one exact agent
// as the default and opt in to quick questions (and, on top, quick save). Then
// a read-only question spoken and released on purpose (or a Live released
// utterance) to the available pinned agent goes after a visible, cancellable
// countdown (2, then 1) through the same checked confirm as a click. Typed,
// pasted, joined or opened text, tasks, ambiguous words and anything changed
// never go by themselves. The mode is suggested from fresh words until the
// person picks it; a new spoken or typed request after a send starts as a
// question unless the person chose the mode for it.
//
// Preview.13, again only with `preferences`: a third, separate, default-off
// consent (quick tasks) lets a clear everyday task the intent allows go the
// same way, spoken and released on purpose: one about the screen only from
// Live with its exact window block and that window still in front, any other
// one as standalone released speech. Quick save keeps its own consent; a
// task never rides on the question or save opt-ins.

// MARK: Palette (same values as LiveController)

private func agentAdaptive(_ light: NSColor, _ dark: NSColor) -> NSColor {
    NSColor(name: nil) { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light }
}
private let agentCoral = NSColor(srgbRed: 250/255, green: 107/255, blue: 59/255, alpha: 1)
private let agentMuted = agentAdaptive(NSColor(srgbRed: 0.30, green: 0.33, blue: 0.31, alpha: 1),
                                       NSColor(srgbRed: 0.77, green: 0.80, blue: 0.78, alpha: 1))
private let agentWarning = agentAdaptive(NSColor(srgbRed: 0.62, green: 0.22, blue: 0.05, alpha: 1),
                                         NSColor(srgbRed: 1.0, green: 0.66, blue: 0.52, alpha: 1))
private let agentAccentText = agentAdaptive(NSColor(srgbRed: 168/255, green: 58/255, blue: 16/255, alpha: 1),
                                            NSColor(srgbRed: 1, green: 150/255, blue: 110/255, alpha: 1))

// MARK: Session seam

/// What the panel reads and calls. LiveAgentSession is the real one; tests
/// inject a fake that runs no speech and no transport.
@MainActor protocol LiveAgentSessionDriving: AnyObject {
    var onChange: (() -> Void)? { get set }
    var destinations: [LiveAgentDestination] { get }
    var selected: LiveAgentDestination? { get }
    var draft: String { get }
    var partial: String { get }
    var execute: Bool { get }
    var status: String { get }
    var isRecording: Bool { get }
    var isSending: Bool { get }
    var canEdit: Bool { get }
    var canRecord: Bool { get }
    var canRefresh: Bool { get }
    /// The list is still being read; an empty list then is not "no agents".
    var isLoading: Bool { get }
    /// An unchanged held draft may be looked at again with review(); never arms by itself.
    var canReview: Bool { get }
    var approvalID: UInt64? { get }
    /// The last request Tend queued from this session (its agent and dispatch id); nil until one was.
    var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)? { get }
    func open(draft: String)
    func close()
    func refresh()
    func review()
    func select(_ target: LiveAgentDestination?)
    func edit(_ text: String)
    func setExecute(_ enabled: Bool)
    func pressBegan()
    func pressEnded()
    func stop()
    func confirm(approvalID: UInt64)
    /// The pinned-agent match (ordering of a pick only, nil without a pin) and the two
    /// dictation reports. None of them is consent; the session never sends from them.
    func installAutomation(pinned: ((LiveAgentDestination) -> Bool)?, accepted: ((String) -> Void)?,
                           fresh: ((String) -> Void)?)
}

extension LiveAgentSessionDriving {
    /// No receipt unless the session itself reports one.
    var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)? { nil }
    /// A session without these hooks: no pin, no speech reports, so nothing automatic.
    func installAutomation(pinned: ((LiveAgentDestination) -> Bool)?, accepted: ((String) -> Void)?,
                           fresh: ((String) -> Void)?) {}
}

extension LiveAgentSession: LiveAgentSessionDriving {
    func installAutomation(pinned: ((LiveAgentDestination) -> Bool)?, accepted: ((String) -> Void)?,
                           fresh: ((String) -> Void)?) {
        pinnedMatch = pinned
        onAcceptedSpeech = accepted
        onFreshSpeech = fresh
    }
}

/// One queued request: where it went and Tend's dispatch id for it.
typealias LiveAgentQueuedReceipt = (destination: LiveAgentDestination, dispatchID: UUID)

// MARK: AppKit pieces

/// A destination menu that takes the first click in a panel of an inactive app.
final class LiveAgentPopUpButton: NSPopUpButton {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// The draft: plain text only. No rich text, spelling or grammar checks,
/// substitutions, completion, predictions, Writing Tools, data detectors,
/// find bar or Services export; the context menu is cut, copy, paste and
/// select all. Return inserts a line break and never sends. Tab leaves.
final class LiveAgentDraftView: NSTextView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func validRequestor(forSendType sendType: NSPasteboard.PasteboardType?,
                                 returnType: NSPasteboard.PasteboardType?) -> Any? { nil }
    override func insertTab(_ sender: Any?) { window?.selectNextKeyView(sender) }
    override func insertBacktab(_ sender: Any?) { window?.selectPreviousKeyView(sender) }
    /// Esc goes to the panel (stop or close), not to word completion.
    override func cancelOperation(_ sender: Any?) {
        guard !hasMarkedText() else { return }
        window?.cancelOperation(sender)
    }
    override func menu(for event: NSEvent) -> NSMenu? {
        let menu = NSMenu()
        menu.addItem(withTitle: "잘라내기", action: #selector(NSText.cut(_:)), keyEquivalent: "")
        menu.addItem(withTitle: "복사하기", action: #selector(NSText.copy(_:)), keyEquivalent: "")
        menu.addItem(withTitle: "붙여넣기", action: #selector(NSTextView.pasteAsPlainText(_:)), keyEquivalent: "")
        menu.addItem(withTitle: "모두 선택", action: #selector(NSText.selectAll(_:)), keyEquivalent: "")
        return menu
    }

    func configurePlain() {
        isRichText = false
        importsGraphics = false
        allowsImageEditing = false
        usesFontPanel = false
        usesRuler = false
        usesInspectorBar = false
        usesFindBar = false
        isIncrementalSearchingEnabled = false
        isContinuousSpellCheckingEnabled = false
        isGrammarCheckingEnabled = false
        isAutomaticSpellingCorrectionEnabled = false
        isAutomaticQuoteSubstitutionEnabled = false
        isAutomaticDashSubstitutionEnabled = false
        isAutomaticTextReplacementEnabled = false
        isAutomaticLinkDetectionEnabled = false
        isAutomaticDataDetectionEnabled = false
        isAutomaticTextCompletionEnabled = false
        smartInsertDeleteEnabled = false
        displaysLinkToolTips = false
        enabledTextCheckingTypes = 0
        inlinePredictionType = .no
        writingToolsBehavior = NSWritingToolsBehavior.none
        allowsUndo = true
        isSelectable = true
        drawsBackground = true
        backgroundColor = .textBackgroundColor
        textColor = .textColor
        insertionPointColor = .textColor
        font = .systemFont(ofSize: 13)
        typingAttributes = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.textColor]
        textContainerInset = NSSize(width: 4, height: 6)
    }
}

@MainActor private func agentLabel(_ text: String, size: CGFloat, weight: NSFont.Weight = .regular,
                                   color: NSColor = .labelColor) -> NSTextField {
    let field = NSTextField(wrappingLabelWithString: text)
    field.font = .systemFont(ofSize: size, weight: weight)
    field.textColor = color
    field.isSelectable = false
    field.setContentCompressionResistancePriority(.required, for: .vertical)
    field.setContentHuggingPriority(.required, for: .vertical)
    return field
}

/// One line, cut in the middle or at the head instead of running past the panel.
@MainActor private func agentOneLine(_ field: NSTextField, _ mode: NSLineBreakMode) {
    field.maximumNumberOfLines = 1
    field.cell?.wraps = false
    field.cell?.lineBreakMode = mode
    field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
}

/// An agent's reply, read only: plain selectable text, no links, data
/// detectors, editing, Services export or text checking. The context menu is
/// copy and select all; nothing is copied unless the person chooses it.
final class LiveAgentAnswerView: NSTextView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func validRequestor(forSendType sendType: NSPasteboard.PasteboardType?,
                                 returnType: NSPasteboard.PasteboardType?) -> Any? { nil }
    override func insertTab(_ sender: Any?) { window?.selectNextKeyView(sender) }
    override func insertBacktab(_ sender: Any?) { window?.selectPreviousKeyView(sender) }
    override func menu(for event: NSEvent) -> NSMenu? {
        let menu = NSMenu()
        menu.addItem(withTitle: "복사하기", action: #selector(NSText.copy(_:)), keyEquivalent: "")
        menu.addItem(withTitle: "모두 선택", action: #selector(NSText.selectAll(_:)), keyEquivalent: "")
        return menu
    }

    func configureReadOnly() {
        isEditable = false
        isSelectable = true
        isRichText = false
        importsGraphics = false
        allowsImageEditing = false
        usesFontPanel = false
        usesRuler = false
        usesInspectorBar = false
        usesFindBar = false
        isIncrementalSearchingEnabled = false
        isContinuousSpellCheckingEnabled = false
        isGrammarCheckingEnabled = false
        isAutomaticSpellingCorrectionEnabled = false
        isAutomaticQuoteSubstitutionEnabled = false
        isAutomaticDashSubstitutionEnabled = false
        isAutomaticTextReplacementEnabled = false
        isAutomaticLinkDetectionEnabled = false
        isAutomaticDataDetectionEnabled = false
        isAutomaticTextCompletionEnabled = false
        smartInsertDeleteEnabled = false
        displaysLinkToolTips = false
        enabledTextCheckingTypes = 0
        inlinePredictionType = .no
        writingToolsBehavior = NSWritingToolsBehavior.none
        allowsUndo = false
        drawsBackground = true
        backgroundColor = .textBackgroundColor
        textColor = .textColor
        font = LiveAgentController.answerFont
        typingAttributes = [.font: LiveAgentController.answerFont, .foregroundColor: NSColor.textColor]
        textContainerInset = NSSize(width: 4, height: 5)
    }
}

// MARK: Review from Live

/// The window Live was pinned to, reduced to what may be shown and sent:
/// a canonical bundle id, a positive pid and a non-zero CGWindowID. Never the
/// display name, title, URL, frame, pixels, controls or clipboard.
struct LiveAgentWindowReference: Equatable {
    let bundle: String
    let pid: pid_t
    let windowID: CGWindowID

    init?(_ target: LiveTarget) {
        guard LiveTargetPicker.isCanonicalBundle(target.bundle), target.pid > 0, target.windowID > 0 else { return nil }
        bundle = target.bundle
        pid = target.pid
        windowID = target.windowID
    }

    /// Two visible lines, appended to the editable draft only.
    var block: String {
        "참고: 요청 속 화면은 말할 때 앞에 있던 이 창이에요.\n앱 \(bundle) · pid \(pid) · 창 번호 \(windowID)"
    }
    /// The draft with the block after one blank line.
    func adding(to text: String) -> String { text + "\n\n" + block }
    /// The draft without the block (the first one, with its blank line when present).
    func removing(from text: String) -> String {
        for piece in ["\n\n" + block, block] {
            if let range = text.range(of: piece) { return text.replacingCharacters(in: range, with: "") }
        }
        return text
    }
    func isIncluded(in text: String) -> Bool { text.contains(block) }
}

/// One Safari tab check for one Live review open, made by the app for the pinned window.
/// `verify` runs at most once and its first reply is the only one read; `cancel` stops the
/// app's monitor and runs at most once (also when verify was never used). Reads nothing itself.
@MainActor final class LiveAgentTabCheck {
    private var verifyBody: ((@escaping @MainActor (Bool) -> Void) -> Void)?
    private var cancelBody: (() -> Void)?
    private var answered = false

    init(verify: @escaping (@escaping @MainActor (Bool) -> Void) -> Void, cancel: @escaping () -> Void) {
        verifyBody = verify
        cancelBody = cancel
    }

    /// Starts the one verify. False when it was already used or stopped (nothing runs then).
    func start(_ reply: @escaping @MainActor (Bool) -> Void) -> Bool {
        guard let verify = verifyBody, cancelBody != nil else { return false }
        verifyBody = nil
        verify { [weak self] ok in
            guard let self, self.cancelBody != nil, !self.answered else { return }
            self.answered = true
            reply(ok)
        }
        return true
    }

    /// Stops it for good; a later reply is ignored.
    func cancel() {
        verifyBody = nil
        guard let body = cancelBody else { return }
        cancelBody = nil
        body()
    }
}

/// Soft guidance only: which existing button fits. Never selects anything.
enum LiveAgentReviewKind: Equatable { case action, reading, either }

/// What showReview opened with; nil on the direct show(draft:) path.
struct LiveAgentReview: Equatable {
    let reference: LiveAgentWindowReference?
}

// MARK: Controller

/// The agent request panel. Opened from Live with a draft; nothing is sent
/// until the person picks a destination, reviews the text and clicks once.
@MainActor final class LiveAgentController: NSObject, NSTextViewDelegate {
    static let width: CGFloat = 440
    static let compactWidth: CGFloat = 360
    /// Closed after this long without a press, edit or choice (never mid-send).
    static let idleLimit: TimeInterval = 180
    static let scopeText = "확인한 문장만 보내요. 소리나 화면은 보내지 않아요. Tend와 모델 기록에 남을 수 있어요."
    static let questionTitle = "질문 보내기"
    static let taskTitle = "작업 요청"
    static let unselectedTitle = "에이전트 고르기"
    static let loadingTitle = "에이전트 찾는 중…"
    static let noneFoundTitle = "찾은 에이전트 없음"
    static let reviewTitle = "다시 검토"
    static let windowRefTitle = "보던 창 정보 넣기 (앱·창 번호만)"
    static let guideAction = "버튼을 누르려면 ‘작업 실행 요청’을 켜세요."
    static let guideReading = "요약이나 설명은 ‘질문 보내기’로 요청할 수 있어요."
    static let guideEither = "할 일이면 ‘작업 실행 요청’을 켜고, 질문이면 ‘질문 보내기’로 보내세요."
    static let guideExecuteOn = "묻기만 하려면 ‘작업 실행 요청’을 끄세요."
    static let answerTitle = "답변 확인"
    /// The same button once a state or reply is on screen.
    static let recheckTitle = "다시 확인"
    /// Shown text only; a longer reply is cut here with a visible note.
    static let answerLimit = 4000
    static let answerCut = "\n… (뒷부분 생략, 전체는 Tend에서 확인)"
    static let answerFont = NSFont.systemFont(ofSize: 12)
    static let answerMinHeight: CGFloat = 48
    static let answerMaxHeight: CGFloat = 150
    /// The longest wait for this open's listing to confirm the pinned agent before a quick send is dropped.
    static let pinWait: TimeInterval = 5
    static let pinTitle = "기본으로 정하기"
    static let repinTitle = "기본으로 바꾸기"
    static let unpinTitle = "기본 해제"
    static let quickTitle = "말로 한 질문은 기본 에이전트에 바로 보내기"
    static let quickSaveTitle = "보던 창 ‘저장 버튼 눌러 줘’도 바로 보내기"
    static let quickTasksTitle = "말로 한 일반 작업도 바로 보내기"
    static let quickTasksIdentifier = "haejo.agent.quickTasks"
    static let quickTasksTip = "에이전트가 실제로 작업을 실행해요. 2초 안에 ‘취소’하면 안 보내요. 보내기·삭제·결제 같은 민감한 일은 빼요."
    static let quickTasksHelp = "따로 켜면 말로 하고 손을 뗀 분명한 일상 작업을 2초 뒤 기본 에이전트에 작업 요청으로 보내고, 에이전트가 실제로 실행해요. 그 사이 ‘취소’를 누르면 보내지 않아요. 보내기, 삭제, 결제, 제출 같은 민감한 작업과 애매한 말은 직접 눌러 보내요. 화면을 가리키는 작업은 Live에서 보던 창이 그대로일 때만 보내요."
    /// A spoken task quick tasks could not take: why it waits for a click instead.
    static let quickTaskManual = "이 작업은 바로 보내지 않아요. 문장을 확인하고 직접 눌러 보내세요."
    static let quickTaskScreen = "화면을 가리키는 작업은 Live에서 보던 창이 그대로일 때만 바로 보내요. 확인하고 직접 눌러 보내세요."
    static let quickCancelTitle = "취소"
    static let quickHintText = "보내지 않으려면 ‘취소’를 누르세요."
    static let quickStopped = "자동 보내기를 멈췄어요. 보내려면 버튼을 직접 누르세요."
    /// A manual switch to Live (menu or home) while this panel holds work: nothing is closed or lost.
    static let liveSwitchNotice = "라이브로 바꾸려면 이 패널을 먼저 닫아 주세요. 쓰던 내용은 그대로 두었어요."
    static let quickPinMissing = "기본 에이전트를 찾지 못해 자동으로 보내지 않았어요."
    static let quickWaiting = "기본 에이전트를 확인하고 있어요. 보내기 전에 알려 드려요."
    /// A finished countdown whose checked confirm refused: nothing went, and it is never retried.
    static let quickFailed = "자동으로 보내지 않았어요. 문장을 확인하고 직접 눌러 보내세요."
    static let modeAutoNote = "말에 맞춰 골랐어요. "
    /// The same note for a handed typed draft (home, menu, Live's fallback): its words, not speech.
    static let typedModeNote = "문장에 맞춰 골랐어요. "
    /// A handed draft that points at the screen: show(draft:) never attaches a window, so say so and
    /// name the controls that do. Shown in the guide line; nothing is read, added or sent for it.
    static let handedScreenNote = "보던 창 정보는 함께 가지 않아요. 창에 대한 부탁은 ‘라이브 시작’으로 하고, 대상이 없을 때만 ‘대상 지정’을 누르세요."
    /// The header chip with preferences: the state, never a task outcome.
    static let chipQuick = "전송 대기"
    static let chipWaiting = "답변 대기"
    static let chipArrived = "답변 도착"
    static let chipCheck = "확인 필요"
    static let draftLeadText = "보낼 문장 · 보내기 전에 고칠 수 있어요"
    /// The draft's lead while a reply is on screen and the draft is empty (preferences only).
    static let followUpLead = "이어서 묻기 · 말하거나 입력하세요"
    private static let edge: CGFloat = 16
    private static let draftHeight: CGFloat = 92
    /// The draft while a reply is on screen: it is empty then, and the reply needs the room.
    private static let draftCompactHeight: CGFloat = 48

    typealias Scheduler = @MainActor (TimeInterval, @escaping @MainActor () -> Void) -> () -> Void

    private let makeSession: @MainActor () -> any LiveAgentSessionDriving
    private let after: Scheduler
    private var session: (any LiveAgentSessionDriving)?
    private var panel: LivePanelWindow?
    private var isOpen = false
    /// Bumped on every open and close; callbacks from an earlier one are ignored.
    private var epoch: UInt64 = 0
    private var cancelIdle: (() -> Void)?
    private var observers: [(center: NotificationCenter, token: NSObjectProtocol)] = []
    private var keyObservers: [NSObjectProtocol] = []
    /// The destinations the menu was built from, in menu order after the unselected item.
    private var shownDestinations: [LiveAgentDestination]?
    /// The last text handed to session.edit; a different session draft came from elsewhere (speech, open).
    private var editedDraft: String?
    private var spokenStatus: String?
    /// Set only by showReview for this open; cleared by show(draft:) opening fresh and by close.
    private var review: LiveAgentReview?
    /// Reads one queued request's state and reply from Tend, on the person's
    /// press, or within one bounded automatic run when the app enabled it;
    /// never for anything but this open's last queued request to the
    /// still-chosen agent. Set by the app; nil hides the button and runs nothing.
    /// Main-actor isolated so the call never sends the closure across isolation (Swift 6).
    var lookupAnswer: (@MainActor (LiveAgentDestination, UUID) async -> (state: String, body: String)?)?
    /// Tend's read-only wait on the same request: returns its state and reply when the request
    /// reaches a final state or after Tend's short timeout, nil when the host cannot wait (or
    /// the read failed). Set by the app; tests inject a stub. Used only inside an automatic run,
    /// after a peek saw the request pending or claimed; presses and the first read stay peeks.
    var waitForAnswer: (@MainActor (LiveAgentDestination, UUID) async -> (state: String, body: String)?)?
    /// Checked on press and again when the reply arrives; a locked or switched-out session shows nothing.
    var desktopAvailable: @MainActor () -> Bool = { DesktopSession.current() == .available }
    /// Asked once per checked confirm (a send click or a finished countdown), only while the
    /// automatic window block is in the draft exactly: is that window still on screen with the
    /// same pid and bundle? Set by the app; nil skips the check for a click (tests inject a
    /// stub), and a quick save or a quick task about the screen never starts or goes without it.
    var windowAvailable: (@MainActor (LiveAgentWindowReference) -> Bool)?
    /// Asked only by a finished countdown whose draft holds the window block: is that window
    /// still the frontmost target? Reads no titles or pixels. Nil or false: no automatic send.
    var quickWindowInFront: (@MainActor (LiveAgentWindowReference) -> Bool)?
    static let quickWindowChanged = "보던 창이 바뀌어 자동으로 보내지 않았어요."
    /// Shown in the guide line after a stale window block was taken out; cleared by the next edit, open or close.
    private var windowNotice: String?
    static let windowGoneNotice = "말할 때 보던 창이 닫혔거나 바뀌어서 창 정보 두 줄을 뺐어요. 보내지 않았어요. 문장을 확인하고 다시 보내 주세요."
    /// Safari tab guard (Live review only): the app's one-shot check for the pinned Safari window,
    /// taken once when a Live review opens with that window's block. Nil from the app: none.
    var takeTabCheck: ((LiveAgentWindowReference) -> LiveAgentTabCheck?)?
    static let tabBundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]
    /// The longest a send waits for the tab check before it counts as unverifiable.
    static let tabWait: TimeInterval = 3
    static let quickTabChecking = "Safari 탭 확인 중…"
    /// The header chip while a send waits for the tab check (a click or a finished countdown).
    static let chipTab = "탭 확인 중"
    /// The check answered: the tab changed, or it could not tell (also past the monitor's own lifetime).
    static let quickTabNotice = "Safari 탭이 바뀌었거나 확인하지 못해 보내지 않았어요. 창 정보 두 줄만 빼고 문장은 그대로 두었어요. 다시 누르면 창 정보 없이 보내요. 화면이 필요하면 그 탭에서 Live로 다시 말해 주세요."
    /// No answer within tabWait.
    static let quickTabLate = "Safari 탭을 3초 안에 확인하지 못해 보내지 않았어요. 창 정보 두 줄만 빼고 문장은 그대로 두었어요. 다시 누르면 창 정보 없이 보내요. 화면이 필요하면 Live로 다시 말해 주세요."
    /// No check for this open (none handed over, or already used): nothing could be asked.
    static let quickTabUnavailable = "이번에는 Safari 탭을 확인할 수 없어 보내지 않았어요. 창 정보 두 줄만 빼고 문장은 그대로 두었어요. 다시 누르면 창 정보 없이 보내요. 화면이 필요하면 Live로 다시 말해 주세요."
    static let quickTabStopped = "Safari 탭 확인을 멈췄어요. 보내지 않았어요."
    /// This open's Safari block must pass the tab check before it goes (production, or a check was offered).
    private var tabRequired = false
    /// This open's one-shot, kept until close or a new open so it is always stopped.
    private var tabCheck: LiveAgentTabCheck?
    /// This open's one-shot was started (whatever its answer, sent or stopped): the window cannot
    /// be verified again, so once its block is out it is no longer offered (offeredReference).
    private var tabSpent = false
    /// Why the waiting check ended without a pass; a timeout leaves the default.
    private enum TabFailure { case late, answered, unavailable }
    private var tabFailure = TabFailure.late
    /// A send waiting for the tab check: everything it must still match when the reply comes.
    private struct TabPending {
        let serial: UInt64
        let epoch: UInt64
        let approval: UInt64
        let draft: String
        let execute: Bool
        let destination: LiveAgentDestination?
        let reference: LiveAgentWindowReference
        let quick: QuickPlan?
        let quickToken: UInt64
    }
    private var tabPending: TabPending?
    private var tabSerial: UInt64 = 0
    private var tabTimeout: (() -> Void)?
    /// Set only around the one confirm a passed check makes.
    private var tabVerified = false
    /// Set by a finished countdown around its confirm; a tab check started then takes it (and its notices).
    private var confirmingPlan: QuickPlan?
    /// The answer check's state for the current receipt.
    enum AnswerPhase: Equatable { case none, checking, report(state: String, body: String), failed, unavailable }
    private var answerPhase = AnswerPhase.none
    /// The dispatch id answerPhase belongs to.
    private var answerFor: UUID?
    /// Bumped whenever a lookup's result must be ignored.
    private var answerGeneration: UInt64 = 0
    private var answerTask: Task<Void, Never>?
    /// session.lastQueued's dispatch id when this open began: an earlier open's receipt is never checked.
    private var openedReceipt: UUID?
    private var spokenAnswer: String?
    /// The session's delivery notice when the answer was asked for. While a state or reply
    /// is shown, that notice gives way to one short line naming the request; any newer notice stays.
    private var answerNotice: String?
    /// Automatic answer updates: set once by the app. Off keeps the press-only path exactly.
    /// On, a request this open queued with Tend's exact receipt is read again on its own while
    /// the panel stays on screen and calm: first after `autoDelays[0]`, then backing off, never
    /// past `autoBudget`, one lookup at a time, and never again after a final state. With the
    /// app's `waitForAnswer`, a request seen pending or claimed is followed by Tend's wait instead,
    /// a short gap apart, never more than `autoRequestLimit` requests in all. Anything
    /// the person does (talk, type, choose, stop, close, check by hand) ends it for that receipt.
    var enableAutomaticAnswers = false
    /// One automatic run's waits between lookups, in order: fast first, then 1 s growing to 4 s,
    /// all within the budget. The run also ends at `autoBudget` whatever the lookups do.
    static let autoBudget: TimeInterval = 120
    static let autoDelays: [TimeInterval] = {
        var delays: [TimeInterval] = [0.4]
        var total: TimeInterval = 0.4
        var next: TimeInterval = 1
        while total + next <= 120 {
            delays.append(next)
            total += next
            next = min(4, next * 1.5)
        }
        return delays
    }()
    /// Unreadable lookups in a row that end an automatic run.
    static let autoFailureLimit = 3
    /// With Tend's wait, the pause between one wait's return and the next wait: Tend holds each
    /// wait open itself, so the run stays one request at a time without its own polling.
    static let autoWaitGap: TimeInterval = 0.15
    /// Every automatic request for one receipt, peeks and waits together: a wait that returns
    /// at once cannot turn the run into a busy loop. Ends the run like running out of waits.
    static let autoRequestLimit = 56
    /// An automatic run is on for answerFor; no next lookup is scheduled once it is off.
    private var autoRunning = false
    /// It ran out of time or lookups while the agent had not finished: the line says so.
    private var autoSpent = false
    /// The receipt an automatic run was considered for; each receipt gets at most one run.
    private var autoFor: UUID?
    private var autoStep = 0
    private var autoFailures = 0
    /// Identifies the run's latest scheduled callback; an earlier or repeated one reads nothing.
    private var autoTick: UInt64 = 0
    /// Automatic requests made for this receipt so far, against `autoRequestLimit`.
    private var autoRequests = 0
    /// This receipt may use Tend's wait: the app set it when the run began and no wait came back
    /// unreadable. Once off it stays off for the receipt (the sparse peeks take over).
    private var autoWaits = false
    /// A read of this run saw the request pending or claimed: from then on waits replace peeks.
    private var autoAttached = false
    private var autoNext: (() -> Void)?
    private var autoDeadline: (() -> Void)?
    /// Set while prepare opens the session; an earlier open's receipt is never picked up then.
    private var opening = false
    /// Tests only: a smaller usable screen height.
    private var maxPanelHeightOverride: CGFloat?
    /// Accessibility only: replaceable so tests record instead of speaking. Status only, never the draft.
    var announce: @MainActor (String, NSWindow) -> Void = { text, window in
        NSAccessibility.post(element: window, notification: .announcementRequested,
                             userInfo: [.announcement: text, .priority: NSAccessibilityPriorityLevel.medium.rawValue])
    }

    /// The default-agent pin and quick-send opt-ins, injected by the app before the first show.
    /// Nil keeps the preview.11 panel: no pin controls, no suggested mode, nothing automatic.
    var preferences: LiveAgentDefaults?
    /// Told once after the person's own pin or quick-send change in this panel, after it
    /// is applied; it gets no value and may only re-read the settings (the app holds its
    /// target weakly). Never called for anything else, never on a timer.
    var preferencesChanged: (@MainActor () -> Void)?
    /// One-shot provenance from Live, set right before showReview: this draft is a standalone
    /// utterance the person pressed and released. Read and cleared by the next show of any kind.
    var nextReleasedSpeech = false
    /// Tests only: whether the panel counts as on screen. Nil reads the real panel.
    var automaticVisible: (() -> Bool)?
    /// How long a quick send waits on screen, cancellable, before its checked confirm.
    var quickDelay: TimeInterval = 2

    /// A quick send under way: waiting for the pinned agent, then counting down.
    /// Everything it was started for must still hold at every render and at the end.
    private struct QuickPlan {
        let token: UInt64
        let intent: LiveAgentIntent
        /// The exact session draft and mode it was started for.
        let draft: String
        let execute: Bool
        /// This open's receipt at the start: a send meanwhile ends the plan.
        let receipt: UUID?
        /// The pinned agent, once confirmed and selected; the countdown runs only then.
        var target: LiveAgentDestination?
        /// The first approval armed during the countdown; any other one ends the plan.
        var approval: UInt64?
        /// A quick save's (or screen task's) window block at the start; the same one must still be there at the end.
        let reference: LiveAgentWindowReference?
        /// The released words a quick task was allowed for; rechecked to the end (empty otherwise).
        let spoken: String
        /// A quick task about the screen: it needs Live's exact window block and that window in front.
        let screen: Bool
        /// The countdown passed its half (one extra scheduled call): the line shows the last second.
        var halfway = false
    }
    private enum QuickOrigin { case direct, live }
    private var quick: QuickPlan?
    private var quickToken: UInt64 = 0
    /// Cancels the pin wait or the countdown, whichever runs.
    private var cancelQuick: (() -> Void)?
    /// Why the last quick send did not go; cleared by the next start, activity, open or close.
    private var quickNotice: String?
    /// Set by keepForLiveSwitch; shown beside any quick notice, cleared by the next activity, open or close.
    private var liveSwitchNotice: String?
    private var spokenQuick: String?
    /// The person chose the mode by hand for this request: no suggestion overrides it.
    private var manualMode = false
    /// The mode on screen was suggested from the words (shown on the note).
    private var modeSuggested = false
    /// That suggestion came from a handed typed draft, not speech (the note says 문장, not 말).
    private var typedSuggestion = false
    /// This open's handed draft pointed at the screen with no window attached (preferences only).
    private var handedScreen = false
    /// The draft when the talk button went down: an empty one means a new request.
    private var draftAtPress: String?
    /// The talk button went down with a reply or answer check on screen: those words follow it up,
    /// so they never start a quick task.
    private var followUpAtPress = false
    /// A request was confirmed and no new words or hand-picked mode followed yet: the mode on
    /// screen belongs to that request, so the next new one starts as a question (preferences only).
    private var afterSend = false
    private var mainStack: NSStackView?
    private let statusRow = NSStackView()

    private(set) var panelWidth: CGFloat = LiveAgentController.width
    private var widthRules: [(constraint: NSLayoutConstraint, inset: CGFloat, view: NSView)] = []

    private let titleLabel = agentLabel("에이전트에게 요청", size: 13, weight: .semibold)
    private let chipView = LiveChipView()
    private let chipIcon = NSImageView()
    private let chipText = agentLabel("", size: 11, weight: .semibold)
    private let closeButton = LiveFirstMouseButton(image: NSImage(systemSymbolName: "xmark", accessibilityDescription: "닫기") ?? NSImage(),
                                                   target: nil, action: nil)
    private let destLead = agentLabel("보낼 곳", size: 12, weight: .medium, color: agentMuted)
    private let popup = LiveAgentPopUpButton(frame: .zero, pullsDown: false)
    private let refreshButton = LiveFirstMouseButton(title: "다시 찾기", target: nil, action: nil)
    private let destLine = agentLabel("", size: 11, color: agentMuted)
    private let projectLine = agentLabel("", size: 11, color: agentMuted)
    private let draftLead = agentLabel(LiveAgentController.draftLeadText, size: 12, weight: .medium, color: agentMuted)
    private let draftScroll = NSScrollView()
    private let draftView = LiveAgentDraftView(frame: NSRect(x: 0, y: 0, width: LiveAgentController.width - 32,
                                                             height: LiveAgentController.draftHeight))
    private let partialLine = agentLabel("", size: 12, weight: .medium, color: agentAccentText)
    private let windowRefBox = LiveFirstMouseButton(checkboxWithTitle: LiveAgentController.windowRefTitle, target: nil, action: nil)
    private let reviewGuide = agentLabel("", size: 11, color: agentMuted)
    private let executeBox = LiveFirstMouseButton(checkboxWithTitle: "작업 실행 요청", target: nil, action: nil)
    private let executeNote = agentLabel("", size: 11, color: agentMuted)
    private let scopeNote = agentLabel(LiveAgentController.scopeText, size: 11, color: agentMuted)
    private let statusIcon = NSImageView()
    private let statusLine = agentLabel("", size: 12)
    private let reviewButton = LiveFirstMouseButton(title: LiveAgentController.reviewTitle, target: nil, action: nil)
    private let reviewRow = NSStackView()
    private let holdControl = LiveHoldControl(title: "누르고 말하기", symbol: "mic.fill")
    private let stopButton = LiveFirstMouseButton(title: "중단", target: nil, action: nil)
    private let sendControl = LiveConfirmControl(title: LiveAgentController.questionTitle, symbol: "paperplane.fill")
    private let answerButton = LiveFirstMouseButton(title: LiveAgentController.answerTitle, target: nil, action: nil)
    private let answerRow = NSStackView()
    private let answerLine = agentLabel("", size: 11, weight: .medium, color: agentMuted)
    private let answerScroll = NSScrollView()
    private let answerView = LiveAgentAnswerView(frame: NSRect(x: 0, y: 0, width: LiveAgentController.width - 32,
                                                               height: LiveAgentController.answerMinHeight))
    private var answerHeight: NSLayoutConstraint?
    private var draftHeightRule: NSLayoutConstraint?
    // Default agent and quick send: shown only with preferences.
    private let pinLine = agentLabel("", size: 11, color: agentMuted)
    private let pinButton = LiveFirstMouseButton(title: LiveAgentController.pinTitle, target: nil, action: nil)
    private let unpinButton = LiveFirstMouseButton(title: LiveAgentController.unpinTitle, target: nil, action: nil)
    private let pinRow = NSStackView()
    private let quickBox = LiveFirstMouseButton(checkboxWithTitle: LiveAgentController.quickTitle, target: nil, action: nil)
    private let quickSaveBox = LiveFirstMouseButton(checkboxWithTitle: LiveAgentController.quickSaveTitle, target: nil, action: nil)
    private let quickTasksBox = LiveFirstMouseButton(checkboxWithTitle: LiveAgentController.quickTasksTitle, target: nil, action: nil)
    private let quickLine = agentLabel("", size: 12, weight: .semibold, color: agentAccentText)
    private let quickStop = LiveFirstMouseButton(title: LiveAgentController.quickCancelTitle, target: nil, action: nil)
    /// Beside the cancel button while a quick send runs: how to stop it, plainly.
    private let quickHint = agentLabel(LiveAgentController.quickHintText, size: 11, color: agentMuted)
    private let quickRow = NSStackView()

    /// The real session: microphone speech, Tend transport (the pinned agent's row read
    /// first, ordering only), desktop session check.
    override init() {
        makeSession = {
            let transport = LiveTendTransport()
            transport.preferCandidate = { LiveAgentDefaults.prefers($0, $1) }
            return LiveAgentSession(speech: LiveSpeech(), transport: transport,
                                    available: { DesktopSession.current() == .available })
        }
        after = LiveAgentController.schedule
        super.init()
    }

    /// Tests: an injected session and one-shot scheduler; nothing real runs.
    init(makeSession: @escaping @MainActor () -> any LiveAgentSessionDriving, after: @escaping Scheduler) {
        self.makeSession = makeSession
        self.after = after
        super.init()
    }

    private static func schedule(_ delay: TimeInterval, _ action: @escaping @MainActor () -> Void) -> () -> Void {
        let task = Task { @MainActor in
            try? await Task.sleep(for: .seconds(delay))
            if !Task.isCancelled { action() }
        }
        return { task.cancel() }
    }

    /// Recording, sending, or a send waiting for the Safari tab check.
    var isBusy: Bool {
        guard isOpen, let session else { return false }
        return session.isRecording || session.isSending || tabPending != nil
    }

    /// Whether a draft handed from the home window may replace what the panel holds: true when
    /// closed, or open with nothing the person could lose: not recording or sending, no countdown,
    /// no composition, no unsent words (in the editor or the session), no held draft to review
    /// again, no sent request of this open whose state or reply could still be checked, no answer
    /// on screen or being read, and no notice still to be read. Reads only; changes nothing.
    var canAcceptHomeDraft: Bool {
        guard isOpen, let session, panel != nil else { return true }
        func blank(_ text: String) -> Bool { text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        return !session.isRecording && !session.isSending && quick == nil && tabPending == nil && !draftView.hasMarkedText()
            && blank(session.draft) && blank(draftView.string) && !session.canReview
            && currentReceipt(session) == nil && answerPhase == .none && answerTask == nil && !autoRunning
            && windowNotice == nil && quickNotice == nil
    }

    /// A manual switch to Live (menu or home), asked after the app's busy guard and before the
    /// panel would be closed or stepped aside: false when closed, panel-less or holding nothing
    /// the person could lose (canAcceptHomeDraft), so the switch goes on as before. Otherwise the
    /// panel stays as it is, words, composition, receipt and answer (or its check) untouched;
    /// a quick countdown stops as for any press; a short visible, spoken line says to close the
    /// panel first; an already visible panel comes forward without activating Haejo or becoming
    /// key. Busy (recording, sending, tab check) is only kept, unchanged. True means: do not switch.
    @MainActor func keepForLiveSwitch() -> Bool {
        guard isOpen, let panel, session != nil, !canAcceptHomeDraft else { return false }
        if isBusy { return true }
        // The countdown ends as for a click; any older notice (why a send did not go) stays on screen.
        if quick != nil { userActivity() }
        liveSwitchNotice = Self.liveSwitchNotice
        // Announced again for this attempt even if the same line was shown before.
        spokenQuick = nil
        restartIdle()
        render()
        if panel.isVisible { panel.orderFrontRegardless() }
        return true
    }

    /// Opens the panel with `draft` for review. Never activates Haejo or makes
    /// the panel key; it becomes key only when the person clicks the draft.
    /// Chosen again while open with no new draft, or while recording or
    /// sending, it only brings the panel forward with everything kept.
    /// A handed draft (typed at home, Live's words, a menu open) is never
    /// released speech: nothing here or after it starts a quick send for it.
    func show(draft: String) {
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }
        // A manual open is never a released utterance.
        nextReleasedSpeech = false
        userActivity()
        if let panel, keepsOpen(draft: draft) {
            panel.orderFrontRegardless()
            return
        }
        let panel = prepare(draft: draft)
        suggestHanded(draft)
        place(panel)
        panel.orderFrontRegardless()
        render()   // announce the status once visible
    }

    /// A handed plain draft, newly accepted by show(draft:) (typed at home, a menu open, Live's
    /// fallback): once, at this fresh open, its words suggest the mode as Live's review does. A blank
    /// draft, a reshow (keepsOpen) and editor changes never come here; nothing is chosen, armed or sent.
    /// A draft that points at the screen also gets the visible note that no window goes with it.
    private func suggestHanded(_ draft: String) {
        guard preferences != nil, review == nil,
              !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        handedScreen = Self.refersToScreen(draft)
        suggestMode(draft, newRequest: true)
        typedSuggestion = modeSuggested
        render()
    }

    /// The automatic Live route: the person's words, verbatim and editable,
    /// for review. A request about the screen starts with two visible lines
    /// naming the pinned window (bundle, pid, window number) after a blank
    /// line; one checkbox removes or restores exactly those lines. Nothing is
    /// chosen, armed or sent here: destination, question or work request and
    /// the send stay the person's own clicks. Busy or reopened with no new
    /// draft, the open panel only comes forward, as with show(draft:).
    ///
    /// With preferences, the mode is suggested from the words, and only a
    /// released utterance (nextReleasedSpeech, one-shot) may start a quick send,
    /// once the panel is on screen; it still passes every check of a click.
    func showReview(draft: String, target: LiveTarget) {
        let released = nextReleasedSpeech
        nextReleasedSpeech = false
        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }
        userActivity()
        if let panel, keepsOpen(draft: draft) {
            panel.orderFrontRegardless()
            return
        }
        let panel = prepareReview(draft: draft, target: target)
        place(panel)
        panel.orderFrontRegardless()
        render()
        if released { quickStart(spoken: draft, origin: .live) }
    }

    /// The text showReview opens with: the draft unchanged, plus the window
    /// block only when the draft points at the screen and the whole still
    /// fits the send limit. Never cut, never hidden text.
    static func reviewDraft(_ draft: String, reference: LiveAgentWindowReference?) -> String {
        guard let reference, refersToScreen(draft),
              !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return draft }
        let joined = reference.adding(to: draft)
        return joined.unicodeScalars.count <= LiveAgentText.limit ? joined : draft
    }

    private static func lowered(_ text: String) -> (compact: String, words: String) {
        let lower = text.lowercased()
        let compact = String(String.UnicodeScalarView(lower.unicodeScalars.filter {
            !CharacterSet.whitespacesAndNewlines.contains($0)
        }))
        let parts = lower.components(separatedBy: CharacterSet.alphanumerics.inverted).filter { !$0.isEmpty }
        return (compact, " " + parts.joined(separator: " ") + " ")
    }

    private static func mentions(_ text: String, korean: [String], english: [String]) -> Bool {
        let (compact, words) = lowered(text)
        return korean.contains { compact.contains($0) } || english.contains { words.contains(" \($0) ") }
    }

    /// Whether the words point at what is on screen. Only decides the
    /// optional window block's initial state; never refuses anything.
    /// A bare "이메일" (email) or "here", or a "여기" not tied to what is shown,
    /// is not a pointer at the window by itself; "이 메일" (this mail) spoken
    /// apart still is.
    static func refersToScreen(_ text: String) -> Bool {
        mentions(text,
                 korean: ["이페이지", "이화면", "이창", "이탭", "이문서", "이사이트", "이거", "이것", "지금보",
                          "여기보이", "여기나온", "여기나와", "여기적힌", "여기에보이", "여기에나온", "여기에나와", "여기에적힌",
                          "화면", "페이지", "버튼", "웹사이트",
                          // Preview.13: tabs, scrolling, links and fields on what is shown.
                          "스크롤", "새탭", "다음탭", "이전탭", "옆탭", "탭을", "탭에서", "탭으로", "링크", "입력칸", "이칸"],
                 english: ["this page", "this screen", "this window", "this tab", "this document", "this site", "this email",
                           "this mail", "shown here", "see here", "listed here", "on screen", "screen", "page", "button", "window",
                           "tab", "tabs", "scroll", "link", "this link", "this field"])
            || text.range(of: #"(^|\s)이\s+메일"#, options: .regularExpression) != nil
    }

    /// Korean words that point at something without naming it (whole spoken words only).
    private static let deicticKo: Set<String> = [
        "이", "그", "저", "요", "이거", "그거", "저거", "이걸", "그걸", "저걸", "이것", "그것", "저것", "이건", "그건", "저건",
        "이게", "그게", "저게", "여기", "거기", "저기", "여기서", "거기서", "여기에", "거기에", "이런", "그런", "저런",
        "위", "아래", "위에", "아래에", "위쪽", "아래쪽", "지금", "현재", "선택한", "선택된", "열린", "열려", "열려있는",
    ]
    private static let deicticEn: Set<String> = [
        "this", "that", "these", "those", "it", "its", "here", "there", "above", "below", "current", "currently",
        "visible", "selected", "highlighted",
    ]

    /// Whether a task leans on what is on screen, for quick tasks only (stricter than the window
    /// block): refersToScreen, or any word that points at something unnamed. Such a task may go by
    /// itself only from Live with the exact window block; never decides the block or the mode.
    static func taskNeedsScreen(_ text: String) -> Bool {
        if refersToScreen(text) { return true }
        let tokens = lowered(text).words.split(separator: " ").map(String.init)
        // Korean particles stay attached ("이거를"); a leading deictic stem still counts.
        let koStems = ["이거", "그거", "저거", "이것", "그것", "저것", "여기", "거기", "저기"]
        return tokens.contains { token in
            deicticKo.contains(token) || deicticEn.contains(token) || koStems.contains { token.hasPrefix($0) }
        }
    }

    /// Soft guidance toward the existing controls; never selects the mode.
    static func reviewKind(_ text: String) -> LiveAgentReviewKind {
        let action = mentions(text,
                              korean: ["눌러", "누르", "클릭", "저장", "열어", "닫아", "입력", "실행", "삭제", "지워", "바꿔",
                                       "고쳐", "채워", "선택", "제출", "올려", "내려받", "다운로드", "적어", "넣어", "보내줘"],
                              english: ["click", "press", "tap", "save", "open", "close", "type", "fill", "delete", "submit",
                                        "download", "upload", "send", "run", "select", "enter", "fix", "change"])
        let reading = mentions(text,
                               korean: ["요약", "설명", "알려", "뭐야", "뭐예요", "뭐지", "무슨", "어떤", "읽어", "번역", "정리해", "몇"],
                               english: ["summarize", "summarise", "summary", "explain", "what", "why", "how", "tell",
                                         "read", "translate", "describe"])
        return action == reading ? .either : action ? .action : .reading
    }

    /// The visible guidance line for the current draft and mode.
    static func reviewGuidance(_ text: String, execute: Bool) -> String {
        if execute { return guideExecuteOn }
        switch reviewKind(text) {
        case .action: return guideAction
        case .reading: return guideReading
        case .either: return guideEither
        }
    }

    /// Stops recording or waiting, forgets the draft and hides the panel.
    func close() {
        isOpen = false
        epoch &+= 1
        cancelIdle?(); cancelIdle = nil
        removeWatchers()
        holdControl.cancelPress()
        sendControl.bind(nil); sendControl.isEnabled = false
        endQuick(nil)
        resetTab()
        quickNotice = nil
        liveSwitchNotice = nil
        spokenQuick = nil
        manualMode = false
        modeSuggested = false
        typedSuggestion = false
        handedScreen = false
        draftAtPress = nil
        followUpAtPress = false
        afterSend = false
        session?.onChange = nil
        session?.installAutomation(pinned: nil, accepted: nil, fresh: nil)
        session?.close()
        clearDraftView()
        dropAnswer()
        openedReceipt = nil
        spokenStatus = nil
        review = nil
        windowNotice = nil
        panel?.orderOut(nil)
    }

    /// An open panel chosen again: busy, or no new draft handed over. The
    /// unsent text, its composition, the chosen agent and mode all stay; only
    /// the idle timer restarts. Close, lock and idle still forget everything.
    private func keepsOpen(draft: String) -> Bool {
        guard isOpen, panel != nil, session != nil, isBusy || draft.isEmpty else { return false }
        restartIdle()
        render()
        return true
    }

    /// showReview's hidden half: the reviewed text and window reference, laid out, never ordered on screen.
    private func prepareReview(draft: String, target: LiveTarget) -> LivePanelWindow {
        let reference = LiveAgentWindowReference(target)
        let text = Self.reviewDraft(draft, reference: reference)
        let panel = prepare(draft: text, review: LiveAgentReview(reference: reference))
        // Safari only: the guard is required in production or when the app offers a check. The
        // one-shot is claimed once here, whether or not the block is attached now, so a later
        // checkbox opt-in in this open is checked by the same monitor Live already began (nothing
        // new is read or started). A text-only send never starts it (tabCleared); close or the
        // next open stops it (resetTab).
        if let reference, Self.tabBundles.contains(reference.bundle) {
            tabRequired = takeTabCheck != nil || LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)
            tabCheck = takeTabCheck?(reference)
        }
        // Typed or spoken, a handed request starts with the mode its words suggest.
        suggestMode(draft, newRequest: true)
        return panel
    }

    /// Opens the session and lays the hidden panel out. Orders nothing on screen.
    private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {
        self.review = review
        windowNotice = nil
        let session = self.session ?? makeSession()
        self.session = session
        let panel = self.panel ?? makePanel()
        epoch &+= 1
        let current = epoch
        isOpen = true
        session.onChange = { [weak self] in
            guard let self, self.isOpen, self.epoch == current else { return }
            self.render()
        }
        installWatchers()
        editedDraft = nil
        spokenStatus = nil
        dropAnswer()
        endQuick(nil)
        resetTab()
        quickNotice = nil
        liveSwitchNotice = nil
        spokenQuick = nil
        manualMode = false
        modeSuggested = false
        typedSuggestion = false
        handedScreen = false
        draftAtPress = nil
        followUpAtPress = false
        afterSend = false
        // Before open, so this open's first listing already knows the pin.
        installAutomation(session)
        opening = true
        session.open(draft: draft)
        openedReceipt = session.lastQueued?.dispatchID
        opening = false
        render()
        restartIdle()
        return panel
    }

    // MARK: Building

    private func makePanel() -> LivePanelWindow {
        let panel = LivePanelWindow(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: 320),
                                    styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isMovableByWindowBackground = true
        panel.animationBehavior = .utilityWindow
        panel.collectionBehavior = [.fullScreenAuxiliary, .ignoresCycle]
        panel.title = "Haejo 에이전트 요청"
        panel.setAccessibilityLabel("Haejo 에이전트 요청")
        panel.onEscape = { [weak self] in self?.escapePressed() }

        let surface = LiveSurfaceView()
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8
        stack.edgeInsets = NSEdgeInsets(top: 12, left: Self.edge, bottom: 14, right: Self.edge)
        stack.translatesAutoresizingMaskIntoConstraints = false
        surface.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: surface.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: surface.trailingAnchor),
            stack.topAnchor.constraint(equalTo: surface.topAnchor),
            stack.bottomAnchor.constraint(equalTo: surface.bottomAnchor),
        ])
        fit(surface, inset: 0)
        let row = 2 * Self.edge

        // Header: mark, title, status chip; close.
        let mark = NSImageView()
        mark.image = NSImage(systemSymbolName: "bubble.left.and.text.bubble.right", accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: 13, weight: .semibold).applying(.init(paletteColors: [agentCoral])))
        agentOneLine(titleLabel, .byTruncatingTail)
        agentOneLine(chipText, .byTruncatingTail)
        chipText.setContentCompressionResistancePriority(.required, for: .horizontal)
        chipIcon.imageScaling = .scaleProportionallyDown
        chipView.setViews([chipIcon, chipText], in: .leading)
        chipView.spacing = 4
        chipView.alignment = .centerY
        chipView.wantsLayer = true
        chipView.edgeInsets = NSEdgeInsets(top: 3, left: 8, bottom: 3, right: 9)
        chipView.setAccessibilityElement(true)
        chipView.setAccessibilityRole(.staticText)
        closeButton.target = self
        closeButton.action = #selector(closePressed)
        closeButton.isBordered = false
        closeButton.toolTip = "닫기"
        closeButton.setAccessibilityLabel("닫기")
        closeButton.setAccessibilityHelp("보내지 않은 문장을 지우고 패널을 닫습니다.")
        let headerSpacer = NSView()
        headerSpacer.setContentHuggingPriority(.init(1), for: .horizontal)
        let header = NSStackView(views: [mark, titleLabel, chipView, headerSpacer, closeButton])
        header.spacing = 8
        header.alignment = .centerY
        fit(header, inset: row)

        // Destination: explicit unselected default, retry when Tend had none.
        agentOneLine(destLead, .byClipping)
        destLead.setContentCompressionResistancePriority(.required, for: .horizontal)
        popup.target = self
        popup.action = #selector(popupChanged)
        popup.controlSize = .regular
        (popup.cell as? NSPopUpButtonCell)?.lineBreakMode = .byTruncatingMiddle
        popup.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        popup.setContentHuggingPriority(.defaultLow, for: .horizontal)
        popup.setAccessibilityLabel("보낼 에이전트")
        popup.setAccessibilityHelp("고른 에이전트에만 보냅니다. 기본 에이전트를 정해 두면 같은 세션을 찾아 미리 골라요.")
        refreshButton.target = self
        refreshButton.action = #selector(refreshPressed)
        refreshButton.bezelStyle = .rounded
        refreshButton.image = NSImage(systemSymbolName: "arrow.clockwise", accessibilityDescription: nil)
        refreshButton.imagePosition = .imageLeading
        refreshButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        refreshButton.setAccessibilityLabel("에이전트 다시 찾기")
        refreshButton.setAccessibilityHelp("Tend에서 보낼 수 있는 에이전트 목록을 다시 읽습니다. 아무것도 보내지 않습니다.")
        let destRow = NSStackView(views: [destLead, popup, refreshButton])
        destRow.spacing = 8
        destRow.alignment = .centerY
        fit(destRow, inset: row)
        agentOneLine(destLine, .byTruncatingTail)
        agentOneLine(projectLine, .byTruncatingMiddle)
        fit(destLine, inset: row)
        fit(projectLine, inset: row)

        // Default agent and quick send (preferences only): the person's own explicit choices.
        agentOneLine(pinLine, .byTruncatingTail)
        func small(_ button: NSButton, _ action: Selector, _ label: String, _ help: String) {
            button.target = self
            button.action = action
            button.controlSize = .small
            button.font = .systemFont(ofSize: 11)
            button.setAccessibilityLabel(label)
            button.setAccessibilityHelp(help)
        }
        small(pinButton, #selector(pinPressed), "고른 에이전트를 기본으로",
              "지금 고른 에이전트를 기본으로 정해요. 바로 보내기 설정은 꺼져요. 아무것도 보내지 않아요.")
        small(unpinButton, #selector(unpinPressed), "기본 에이전트 해제",
              "기본 에이전트와 바로 보내기 설정을 지워요. 아무것도 보내지 않아요.")
        for button in [pinButton, unpinButton] {
            button.bezelStyle = .rounded
            button.setContentCompressionResistancePriority(.required, for: .horizontal)
        }
        pinRow.setViews([pinLine, pinButton, unpinButton], in: .leading)
        pinRow.spacing = 6
        pinRow.alignment = .centerY
        fit(pinRow, inset: row)
        small(quickBox, #selector(quickToggled), "말로 한 질문 바로 보내기",
              "켜면 기본 에이전트에 말로 한 읽기 질문을 2초 뒤에 보내요. 그 사이 ‘취소’를 누르면 보내지 않아요. 작업 요청은 아래에서 따로 켜지 않으면 직접 눌러 보내요.")
        small(quickSaveBox, #selector(quickSaveToggled), "저장 버튼 요청도 바로 보내기",
              "따로 켜면 Live에서 보던 창의 ‘저장 버튼 눌러 줘’를 2초 뒤에 작업 요청으로 보내요. 그 사이 ‘취소’를 누르면 보내지 않아요. 창이 바뀌었으면 보내지 않아요.")
        small(quickTasksBox, #selector(quickTasksToggled), Self.quickTasksTitle, Self.quickTasksHelp)
        quickTasksBox.toolTip = Self.quickTasksTip
        quickTasksBox.identifier = NSUserInterfaceItemIdentifier(Self.quickTasksIdentifier)
        quickTasksBox.setAccessibilityIdentifier(Self.quickTasksIdentifier)
        for box in [quickBox, quickSaveBox, quickTasksBox] {
            // One line each at the compact width: a long title is cut, never wrapped over the draft.
            box.lineBreakMode = .byTruncatingTail
            box.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            fit(box, inset: row)
        }

        // Draft: visible, multi-line, scrolls for long input.
        agentOneLine(draftLead, .byTruncatingTail)
        fit(draftLead, inset: row)
        draftView.configurePlain()
        draftView.delegate = self
        draftView.minSize = NSSize(width: 0, height: Self.draftHeight)
        draftView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        draftView.isVerticallyResizable = true
        draftView.isHorizontallyResizable = false
        draftView.autoresizingMask = [.width]
        draftView.textContainer?.widthTracksTextView = true
        draftView.setAccessibilityLabel("보낼 문장")
        draftView.setAccessibilityHelp("보내기 전에 고칠 수 있습니다. Return은 줄을 바꾸고 보내지 않습니다.")
        draftScroll.documentView = draftView
        draftScroll.hasVerticalScroller = true
        draftScroll.hasHorizontalScroller = false
        draftScroll.autohidesScrollers = true
        draftScroll.borderType = .bezelBorder
        draftScroll.drawsBackground = true
        draftScroll.backgroundColor = .textBackgroundColor
        let draftRule = draftScroll.heightAnchor.constraint(equalToConstant: Self.draftHeight)
        draftRule.isActive = true
        draftHeightRule = draftRule
        fit(draftScroll, inset: row)

        // Words still being heard: their own line, never inside the draft.
        partialLine.maximumNumberOfLines = 3
        partialLine.lineBreakMode = .byTruncatingHead
        partialLine.setAccessibilityLabel("듣는 중인 말, 아직 문장에 넣지 않음")
        fit(partialLine, inset: row)
        partialLine.isHidden = true

        // Review from Live only: the reversible window block, then which existing button fits.
        windowRefBox.target = self
        windowRefBox.action = #selector(windowRefToggled)
        windowRefBox.setAccessibilityLabel("보던 창 정보 넣기")
        windowRefBox.setAccessibilityHelp("켜면 문장 끝에 앱 번들, pid, 창 번호 두 줄을 넣고, 끄면 그 두 줄을 지워요. 창 이름, 주소, 화면은 넣지 않아요.")
        windowRefBox.toolTip = "문장 끝의 두 줄로 보여요. 창 이름, 주소, 화면은 넣지 않아요."
        windowRefBox.isHidden = true
        fit(windowRefBox, inset: row)
        fit(reviewGuide, inset: row)
        reviewGuide.isHidden = true
        executeBox.target = self
        executeBox.action = #selector(executeToggled)
        executeBox.setAccessibilityLabel("작업 실행 요청")
        executeBox.setAccessibilityHelp("켜면 파일 수정이나 명령 실행을 요청합니다. 끄면 질문으로만 보냅니다.")
        fit(executeNote, inset: row)
        fit(scopeNote, inset: row)
        scopeNote.setAccessibilityLabel(Self.scopeText)

        statusIcon.imageScaling = .scaleProportionallyDown
        statusIcon.widthAnchor.constraint(equalToConstant: 14).isActive = true
        statusIcon.heightAnchor.constraint(equalToConstant: 15).isActive = true
        fit(statusLine, inset: row + 20)
        statusRow.setViews([statusIcon, statusLine], in: .leading)
        statusRow.spacing = 6
        statusRow.alignment = .top
        // Shown only for a held draft nothing has sent: arms again after the usual
        // delay; the send itself still needs its own click. Pointer only.
        reviewButton.target = self
        reviewButton.action = #selector(reviewPressed)
        reviewButton.bezelStyle = .rounded
        reviewButton.controlSize = .small
        reviewButton.font = .systemFont(ofSize: 11)
        reviewButton.image = NSImage(systemSymbolName: "text.magnifyingglass", accessibilityDescription: nil)
        reviewButton.imagePosition = .imageLeading
        reviewButton.refusesFirstResponder = true
        reviewButton.setAccessibilityLabel("이 문장 다시 검토")
        reviewButton.setAccessibilityHelp("보내지 않은 이 문장을 다시 확인할게요. 보내려면 그다음 보내기 버튼을 따로 눌러야 해요.")
        reviewRow.setViews([reviewButton], in: .leading)
        reviewRow.isHidden = true
        reviewRow.edgeInsets = NSEdgeInsets(top: 0, left: 20, bottom: 0, right: 0)
        // After a queued send only: one press reads that request's state and reply once. Pointer only.
        answerButton.target = self
        answerButton.action = #selector(answerPressed)
        answerButton.bezelStyle = .rounded
        answerButton.controlSize = .small
        answerButton.font = .systemFont(ofSize: 11)
        answerButton.image = NSImage(systemSymbolName: "text.bubble", accessibilityDescription: nil)
        answerButton.imagePosition = .imageLeading
        answerButton.refusesFirstResponder = true
        answerButton.setAccessibilityLabel("보낸 요청의 답변 확인")
        answerButton.setAccessibilityHelp("방금 보낸 요청의 상태와 에이전트 답변을 한 번 읽어 와요. 아무것도 보내지 않아요.")
        answerRow.setViews([answerButton], in: .leading)
        answerRow.isHidden = true
        answerRow.edgeInsets = NSEdgeInsets(top: 0, left: 20, bottom: 0, right: 0)
        let statusBlock = NSStackView(views: [statusRow, reviewRow, answerRow])
        statusBlock.orientation = .vertical
        statusBlock.alignment = .leading
        statusBlock.spacing = 6

        // Actions: talk, stop, then the one send. No key equivalent anywhere.
        holdControl.minimumWidth = 120
        holdControl.onPress = { [weak self] in self?.holdPressed() }
        holdControl.onRelease = { [weak self] in self?.session?.pressEnded() }
        holdControl.setAccessibilityHelp("누르는 동안 듣고, 떼면 문장을 확정합니다. 확정한 문장은 보내기 전에 고칠 수 있어요. 질문 바로 보내기(따로 켜면 일반 작업도)를 켜 두면 2초 안에 취소하지 않으면 보내요.")
        stopButton.target = self
        stopButton.action = #selector(stopPressed)
        stopButton.bezelStyle = .rounded
        stopButton.setAccessibilityLabel("중단")
        stopButton.setAccessibilityHelp("듣기나 보내기를 멈춥니다. 이미 전달된 요청은 되돌리지 않습니다.")
        sendControl.isEnabled = false
        sendControl.controlHeight = 32
        sendControl.minimumWidth = 112
        sendControl.lockedSymbol = "lock.fill"
        sendControl.onClick = { [weak self] in self?.sendClicked() }
        sendControl.setAccessibilityHelp("이 버튼은 마우스 클릭으로 한 번 보냅니다. 바로 보내기를 켠 음성 요청은 2초 뒤 자동으로 갈 수 있어요.")
        sendControl.toolTip = "마우스로 한 번 눌러 보냅니다"
        // The reply: an agent's report in its own bounded, read-only box; never in the draft.
        fit(answerLine, inset: row)
        answerLine.isHidden = true
        answerView.configureReadOnly()
        answerView.minSize = NSSize(width: 0, height: Self.answerMinHeight)
        answerView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        answerView.isVerticallyResizable = true
        answerView.isHorizontallyResizable = false
        answerView.autoresizingMask = [.width]
        answerView.textContainer?.widthTracksTextView = true
        answerView.setAccessibilityLabel("에이전트 답변")
        answerView.setAccessibilityHelp("에이전트가 보낸 글이에요. 확인된 결과가 아니에요. 고르고 복사할 수 있어요.")
        answerScroll.documentView = answerView
        answerScroll.hasVerticalScroller = true
        answerScroll.hasHorizontalScroller = false
        answerScroll.autohidesScrollers = true
        answerScroll.borderType = .bezelBorder
        answerScroll.drawsBackground = true
        answerScroll.backgroundColor = .textBackgroundColor
        let answerRule = answerScroll.heightAnchor.constraint(equalToConstant: Self.answerMinHeight)
        answerRule.isActive = true
        answerHeight = answerRule
        fit(answerScroll, inset: row)
        answerScroll.isHidden = true

        // A quick send's countdown: recipient, mode, time, and one cancel. Also why one did not go.
        quickLine.setAccessibilityLabel("자동 보내기")
        quickStop.target = self
        quickStop.action = #selector(quickStopPressed)
        quickStop.bezelStyle = .rounded
        quickStop.controlSize = .small
        quickStop.font = .systemFont(ofSize: 11, weight: .semibold)
        quickStop.image = NSImage(systemSymbolName: "xmark.circle.fill", accessibilityDescription: nil)
        quickStop.imagePosition = .imageLeading
        quickStop.setContentCompressionResistancePriority(.required, for: .horizontal)
        quickStop.setAccessibilityLabel("자동 보내기 취소")
        quickStop.setAccessibilityHelp("눌러서 보내지 않고 멈춰요. Esc는 이 패널이 선택돼 있을 때만 멈춰요.")
        quickStop.toolTip = "눌러서 자동 보내기를 멈춰요"
        fit(quickLine, inset: row)
        agentOneLine(quickHint, .byTruncatingTail)
        quickHint.setAccessibilityElement(false)   // the button's own help and the announcement say it
        let stopRow = NSStackView(views: [quickStop, quickHint])
        stopRow.spacing = 8
        stopRow.alignment = .centerY
        quickRow.orientation = .vertical
        quickRow.setViews([quickLine, stopRow], in: .leading)
        quickRow.spacing = 4
        quickRow.alignment = .leading
        quickRow.isHidden = true

        let actionSpacer = NSView()
        actionSpacer.setContentHuggingPriority(.init(1), for: .horizontal)
        let actions = NSStackView(views: [holdControl, stopButton, actionSpacer, sendControl])
        actions.spacing = 8
        actions.alignment = .centerY
        fit(actions, inset: row)

        stack.setViews([header, destRow, destLine, projectLine, pinRow, quickBox, quickSaveBox, quickTasksBox, draftLead, draftScroll,
                        partialLine, windowRefBox, reviewGuide, executeBox, executeNote, scopeNote, quickRow, statusBlock,
                        answerLine, answerScroll, actions],
                       in: .leading)
        stack.setCustomSpacing(4, after: pinRow)
        stack.setCustomSpacing(2, after: quickBox)
        stack.setCustomSpacing(2, after: quickSaveBox)
        stack.setCustomSpacing(10, after: quickTasksBox)
        stack.setCustomSpacing(4, after: windowRefBox)
        stack.setCustomSpacing(12, after: header)
        stack.setCustomSpacing(2, after: destLine)
        stack.setCustomSpacing(10, after: projectLine)
        stack.setCustomSpacing(4, after: draftLead)
        stack.setCustomSpacing(2, after: executeBox)
        stack.setCustomSpacing(10, after: scopeNote)
        stack.setCustomSpacing(14, after: statusBlock)
        stack.setCustomSpacing(4, after: answerLine)
        stack.setCustomSpacing(14, after: answerScroll)
        mainStack = stack

        // Buttons take keyboard focus only while the panel is already key, so a
        // click on them never makes it key. Send and talk are never key views.
        let traversal: [NSView] = [popup, refreshButton, pinButton, unpinButton, quickBox, quickSaveBox, quickTasksBox, draftView,
                                   windowRefBox, executeBox, quickStop, stopButton, closeButton]
        for (index, view) in traversal.enumerated() { view.nextKeyView = traversal[(index + 1) % traversal.count] }
        syncKeyTraversal(panelKey: false)
        for (name, key) in [(NSWindow.didBecomeKeyNotification, true), (NSWindow.didResignKeyNotification, false)] {
            keyObservers.append(NotificationCenter.default.addObserver(forName: name, object: panel, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    self?.syncKeyTraversal(panelKey: key)
                    // Focus went to another workflow: a quick send under way stops.
                    if !key { self?.focusLeft() }
                }
            })
        }
        panel.contentView = surface
        self.panel = panel
        return panel
    }

    private func syncKeyTraversal(panelKey: Bool) {
        for button in [refreshButton, pinButton, unpinButton, quickBox, quickSaveBox, quickTasksBox, windowRefBox, executeBox, quickStop,
                       stopButton, closeButton] as [NSButton] { button.refusesFirstResponder = !panelKey }
        popup.refusesFirstResponder = !panelKey
    }

    // MARK: Rendering

    static func kindName(_ kind: String) -> String {
        switch kind {
        case "codex": return "Codex"
        case "claude_code": return "Claude Code"
        default: return kind
        }
    }

    private func render() {
        guard isOpen, let session, panel != nil else { return }
        let recording = session.isRecording
        let sending = session.isSending

        // The answer belongs to one receipt, agent and calm panel; anything else drops it.
        let receipt = currentReceipt(session)
        let checkable = lookupAnswer != nil && receipt != nil && session.selected == receipt?.destination
            && !recording && !sending
        if answerPhase != .none || answerTask != nil || autoRunning {
            let newDraft = !session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            if !checkable || receipt?.dispatchID != answerFor || newDraft { dropAnswer() }
            else if autoRunning && !automaticShown() { dropAnswer() }
        }
        startAutomatic(session, receipt: receipt)
        let answerShown = answerPhase != .none
        let prefs = preferences
        let draftEmpty = session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty

        // Destination.
        if shownDestinations != session.destinations { rebuildMenu(session.destinations) }
        // The first item names the state: still reading, none found, or not chosen yet.
        let noneTitle = !session.destinations.isEmpty ? Self.unselectedTitle
            : session.isLoading ? Self.loadingTitle : Self.noneFoundTitle
        if let firstItem = popup.item(at: 0), firstItem.title != noneTitle { firstItem.title = noneTitle }
        let index = session.selected.flatMap { (shownDestinations ?? []).firstIndex(of: $0) }
        popup.selectItem(at: index.map { $0 + 1 } ?? 0)
        popup.synchronizeTitleAndSelectedItem()
        popup.isEnabled = session.canEdit && !session.destinations.isEmpty
        refreshButton.isEnabled = session.canRefresh
        if let target = session.selected {
            destLine.stringValue = "\(Self.kindName(target.kind)) · 창 \(target.pane) · 세션 \(target.session)"
            projectLine.stringValue = "프로젝트 " + (target.project as NSString).abbreviatingWithTildeInPath
            projectLine.isHidden = false
            destLine.toolTip = target.displayName
            projectLine.toolTip = target.project
            destLine.setAccessibilityLabel("보낼 곳 \(Self.kindName(target.kind)), 창 \(target.pane), 세션 \(target.session)")
            projectLine.setAccessibilityLabel("프로젝트 \(target.project)")
            destLine.isHidden = false
        } else {
            // The menu's first item and the status line already say what is missing.
            destLine.stringValue = ""
            destLine.toolTip = nil
            destLine.isHidden = true
            projectLine.stringValue = ""
            projectLine.isHidden = true
        }
        destLine.textColor = .labelColor

        // Draft: the session's text unless the person is composing it right now.
        if !draftView.hasMarkedText(), draftView.string != session.draft, session.draft != editedDraft {
            draftView.string = session.draft
            editedDraft = session.draft
        }
        draftView.isEditable = session.canEdit
        draftView.textColor = session.canEdit ? .textColor : agentMuted
        // A quick send rechecks everything it was started for on every change; then its countdown is drawn below.
        advanceQuick()
        let counting = quick != nil || tabPending != nil

        // Status in words and a symbol; never a success look (delivery is not task success).
        // "검토" only while a draft is under review: a quick send (preferences only) or a shown
        // reply names its real state instead.
        let chip: (text: String, symbol: String, tone: LiveChipView.Tone)
        if recording { chip = ("듣는 중", "waveform", .accent) }
        else if sending { chip = ("보내는 중", "ellipsis", .accent) }
        else if tabPending != nil { chip = (Self.chipTab, "timer", .accent) }
        else if counting { chip = (Self.chipQuick, "timer", .accent) }
        else if answerShown { chip = Self.answerChip(answerPhase) }
        else { chip = ("검토", "text.magnifyingglass", .neutral) }
        chipView.tone = chip.tone
        chipText.stringValue = chip.text
        chipText.textColor = chipView.ink
        chipIcon.image = symbol(chip.symbol, size: 10, color: chipView.ink)
        chipView.setAccessibilityLabel("상태 " + chip.text)

        // Default agent and quick send: only with preferences, so .11 stays as it was.
        let pinned = prefs?.hasPin == true
        let selectedIsPin = session.selected.map { prefs?.matches($0) == true } == true
        pinRow.isHidden = prefs == nil
        if prefs != nil {
            let listed = session.destinations.contains { prefs?.matches($0) == true }
            let line = !pinned ? "기본 에이전트 없음"
                : selectedIsPin ? "기본 에이전트예요"
                : listed ? "기본은 다른 에이전트"
                : session.isLoading ? "기본 에이전트 찾는 중…" : "기본 에이전트가 목록에 없음"
            pinLine.stringValue = line
            pinLine.toolTip = line
            pinLine.setAccessibilityLabel(line)
            let pickable = session.selected.map { session.destinations.contains($0) } == true
            pinButton.isHidden = !pickable || selectedIsPin
            pinButton.title = pinned ? Self.repinTitle : Self.pinTitle
            pinButton.isEnabled = session.canEdit
            unpinButton.isHidden = !pinned
            unpinButton.isEnabled = session.canEdit
        }
        quickBox.isHidden = !pinned
        quickBox.state = prefs?.quickQuestions == true ? .on : .off
        quickBox.isEnabled = pinned && session.canEdit
        quickSaveBox.isHidden = !(pinned && prefs?.quickQuestions == true)
        quickSaveBox.state = prefs?.quickSave == true ? .on : .off
        quickSaveBox.isEnabled = session.canEdit
        // Quick tasks: their own consent, offered only on top of quick questions with a pin.
        quickTasksBox.isHidden = !(pinned && prefs?.quickQuestions == true)
        quickTasksBox.state = prefs?.quickTasks == true ? .on : .off
        quickTasksBox.isEnabled = session.canEdit

        // Heard words only while recording, in their own marked line.
        partialLine.isHidden = !recording
        partialLine.stringValue = session.partial.isEmpty ? "듣는 중 · 말을 마치면 버튼에서 손을 떼세요"
            : "듣는 중 · “\(session.partial)”"

        // A reply on screen with nothing new written (preferences only): the reply leads, the
        // empty draft stays as a plain follow-up entry next to talk, without its send details.
        let followUp = prefs != nil && answerShown && draftEmpty
        let lead = followUp ? Self.followUpLead : Self.draftLeadText
        if draftLead.stringValue != lead { draftLead.stringValue = lead }
        // A suggestion speaks for the words it came from; with no words it is stale.
        if prefs != nil && draftEmpty { modeSuggested = false }

        // Question by default; a work request is named on the option, the note and the button.
        executeBox.state = session.execute ? .on : .off
        executeBox.isEnabled = session.canEdit
        let autoNote = typedSuggestion ? Self.typedModeNote : Self.modeAutoNote
        executeNote.stringValue = (modeSuggested && !manualMode ? autoNote : "") + (session.execute
            ? "작업 요청으로 보냅니다. 에이전트가 파일을 고치거나 명령을 실행할 수 있어요."
            : "질문으로 보냅니다. 파일 수정이나 명령 실행은 요청하지 않아요.")
        executeNote.textColor = session.execute ? agentWarning : agentMuted
        executeNote.font = .systemFont(ofSize: 11, weight: session.execute ? .semibold : .regular)
        executeNote.isHidden = followUp
        scopeNote.isHidden = followUp

        // Review from Live: the block's checkbox mirrors the text itself; the guide names the existing buttons.
        // While a reply is shown the draft is empty, so its review aids step aside.
        let reference = offeredReference(session.draft)
        windowRefBox.isHidden = reference == nil || answerShown
        if let reference {
            let included = reference.isIncluded(in: session.draft)
            let base = reference.removing(from: session.draft)
            let fits = reference.adding(to: session.draft).unicodeScalars.count <= LiveAgentText.limit
            windowRefBox.state = included ? .on : .off
            windowRefBox.isEnabled = session.canEdit
                && (included || (fits && !base.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
        }
        // With preferences the guide steps aside while a countdown runs or there are no words to guide;
        // a window notice always stays.
        // A handed draft about the screen (no window attached by show(draft:)): one plain note while its
        // words still point there, naming the controls that attach a window. Never with a Live review.
        let handedNote = review == nil && handedScreen && prefs != nil && !answerShown && !counting && !draftEmpty
            && Self.refersToScreen(session.draft)
        reviewGuide.isHidden = !handedNote && (review == nil || answerShown
            || (prefs != nil && windowNotice == nil && (counting || draftEmpty)))
        if review != nil {
            let guide = windowNotice
                ?? Self.reviewGuidance(reference?.removing(from: session.draft) ?? session.draft, execute: session.execute)
            reviewGuide.stringValue = guide
            reviewGuide.setAccessibilityLabel(guide)
        } else if handedNote {
            reviewGuide.stringValue = Self.handedScreenNote
            reviewGuide.setAccessibilityLabel(Self.handedScreenNote)
        }

        // The one send: pointer only, armed for this exact draft and destination.
        let armed = session.approvalID
        sendControl.title = session.execute ? Self.taskTitle : Self.questionTitle
        sendControl.symbolName = session.execute ? "hammer.fill" : "paperplane.fill"
        sendControl.bind(armed)
        sendControl.isEnabled = armed != nil
        sendControl.setAccessibilityValue(armed == nil ? "잠김" : nil)

        holdControl.isEnabled = session.canRecord || recording
        // While sending, stop stands where talk was; nothing can be recorded then.
        holdControl.isHidden = sending && !recording
        holdControl.title = recording ? "떼면 확정" : "누르고 말하기"
        holdControl.symbolName = holdControl.isEnabled ? "mic.fill" : "mic.slash.fill"
        // One coral fill at a time: talk until a send is armed, then the send.
        holdControl.filled = holdControl.isEnabled && (recording || armed == nil)
        stopButton.isHidden = !(recording || sending)

        // While the answer is on screen the delivery notice it was asked from gives way to
        // one line naming the request; the answer line below speaks for its state.
        var named = false
        var status = session.status.isEmpty ? "보낼 곳과 문장을 확인하세요." : session.status
        if answerShown, let notice = answerNotice, session.status == notice, let receipt {
            named = true
            status = Self.sentLine(receipt)
        }
        statusLine.stringValue = status
        statusLine.setAccessibilityLabel("상태 " + status)
        let statusSymbol = recording ? "waveform" : sending ? "ellipsis.circle" : "info.circle"
        statusIcon.image = symbol(statusSymbol, size: 11, color: agentMuted)
        statusLine.textColor = .labelColor
        // With preferences a countdown's own line (recipient, mode, time, cancel) replaces the
        // session's ready-to-send wording, and a reply needs no empty filler above it.
        let statusHidden = prefs != nil && (counting || (session.status.isEmpty && answerShown))
        statusRow.isHidden = statusHidden
        reviewRow.isHidden = !session.canReview
        reviewButton.isEnabled = session.canReview
        if !statusHidden, let panel, panel.isVisible, !named, spokenStatus != status {
            spokenStatus = status
            announce(status, panel)
        }

        // The countdown (recipient, mode, time, cancel) or why a quick send did not go. Spoken once
        // per plan or notice: the second ticking down changes the line, not the announcement.
        let quickText = quickLineText()
        quickRow.isHidden = quickText.isEmpty
        quickLine.stringValue = quickText
        quickLine.toolTip = quickText
        quickLine.setAccessibilityLabel(quickText.isEmpty ? "자동 보내기" : quickText)
        quickStop.isHidden = quick == nil && tabPending == nil
        quickHint.isHidden = quick == nil && tabPending == nil
        let quickSpoken = quickAnnouncement()
        if quickText.isEmpty {
            spokenQuick = nil
        } else if let panel, panel.isVisible, spokenQuick != quickSpoken {
            spokenQuick = quickSpoken
            announce(quickSpoken, panel)
        }

        // On demand only: the button reads this open's last queued request once per press.
        answerRow.isHidden = !checkable
        answerButton.isEnabled = checkable && answerPhase != .checking && answerTask == nil
        let recheck = answerShown && answerPhase != .checking
        let answerTitle = recheck ? Self.recheckTitle : Self.answerTitle
        if answerButton.title != answerTitle {
            answerButton.title = answerTitle
            answerButton.setAccessibilityLabel(recheck ? "보낸 요청의 답변 다시 확인" : "보낸 요청의 답변 확인")
        }
        let answerStatus = autoRunning || autoSpent
            ? Self.automaticStatus(answerPhase, waiting: autoRunning) : Self.answerStatus(answerPhase)
        answerLine.isHidden = !answerShown
        answerLine.stringValue = answerStatus
        // With preferences the reply's state is the panel's headline; .11 keeps its muted line.
        answerLine.font = .systemFont(ofSize: prefs != nil ? 12 : 11, weight: prefs != nil ? .semibold : .medium)
        answerLine.textColor = prefs != nil ? .labelColor : agentMuted
        answerLine.setAccessibilityLabel(answerStatus)
        var replyShown = false
        if case .report(_, let reply) = answerPhase, !reply.isEmpty { replyShown = true }
        answerScroll.isHidden = !replyShown
        draftHeightRule?.constant = replyShown ? Self.draftCompactHeight : Self.draftHeight
        draftView.minSize = NSSize(width: 0, height: replyShown ? Self.draftCompactHeight : Self.draftHeight)
        if replyShown { answerHeight?.constant = answerFitHeight(answerView.string) }
        // The state line only, once per change of wording (an automatic run repeating the
        // same state says nothing new); the reply itself is read when the person moves to it.
        if let panel, automaticShown(), answerShown, spokenAnswer != answerStatus {
            spokenAnswer = answerStatus
            announce(answerStatus, panel)
        }
        placeAnswer(first: prefs != nil && answerShown)

        resize()
    }

    private func symbol(_ name: String, size: CGFloat, color: NSColor) -> NSImage? {
        NSImage(systemSymbolName: name, accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: size, weight: .semibold).applying(.init(paletteColors: [color])))
    }

    /// The chip for a shown reply (preferences only): waiting, arrived, or needs a look. Never success.
    static func answerChip(_ phase: AnswerPhase) -> (text: String, symbol: String, tone: LiveChipView.Tone) {
        switch phase {
        case .checking:
            return (chipWaiting, "hourglass", .neutral)
        case .report(let state, let body):
            if isWaiting(state) { return (chipWaiting, "hourglass", .neutral) }
            if state == "completed" && !body.isEmpty { return (chipArrived, "text.bubble", .neutral) }
            return (chipCheck, "exclamationmark.circle", .warning)
        case .none, .failed, .unavailable:
            return (chipCheck, "exclamationmark.circle", .warning)
        }
    }

    /// With preferences and a reply shown, the reply's line and box stand above the draft;
    /// otherwise (and always without preferences) they stay below the status, as in .11.
    private func placeAnswer(first: Bool) {
        guard let stack = mainStack else { return }
        let views = stack.views(in: .leading)
        guard let lead = views.firstIndex(of: draftLead), let line = views.firstIndex(of: answerLine),
              (line < lead) != first else { return }
        stack.removeView(answerLine)
        stack.removeView(answerScroll)
        let rest = stack.views(in: .leading)
        // Before the draft's lead, or back just above the actions row (always last).
        let at = first ? (rest.firstIndex(of: draftLead) ?? rest.count) : max(0, rest.count - 1)
        stack.insertView(answerLine, at: at, in: .leading)
        stack.insertView(answerScroll, at: at + 1, in: .leading)
        stack.setCustomSpacing(4, after: answerLine)
        stack.setCustomSpacing(first ? 10 : 14, after: answerScroll)
    }

    /// Items keep duplicates (two panes can share a name); the first one means none chosen.
    private func rebuildMenu(_ list: [LiveAgentDestination]) {
        shownDestinations = list
        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.addItem(NSMenuItem(title: list.isEmpty ? Self.loadingTitle : Self.unselectedTitle, action: nil, keyEquivalent: ""))
        for destination in list {
            let item = NSMenuItem(title: destination.displayName, action: nil, keyEquivalent: "")
            item.toolTip = "\(Self.kindName(destination.kind)) · \(destination.project) · 창 \(destination.pane)"
            menu.addItem(item)
        }
        popup.menu = menu
    }

    /// Fits the panel to its content, keeping the top edge where it was. A
    /// shown reply gives up height first so the panel fits the screen.
    private func resize() {
        guard let panel, let content = panel.contentView else { return }
        content.layoutSubtreeIfNeeded()
        if !answerScroll.isHidden, let rule = answerHeight, let limit = maxPanelHeight() {
            let over = ceil(content.fittingSize.height) - limit
            if over > 0 {
                rule.constant = max(Self.answerMinHeight, rule.constant - over)
                content.layoutSubtreeIfNeeded()
            }
        }
        let size = NSSize(width: panelWidth, height: ceil(content.fittingSize.height))
        guard panel.frame.size != size else { return }
        let top = panel.frame.maxY
        panel.setFrame(NSRect(x: panel.frame.minX, y: top - size.height, width: size.width, height: size.height),
                       display: panel.isVisible)
    }

    /// Top-centred on the main screen, narrower on a small one.
    private func place(_ panel: NSWindow) {
        guard let screen = NSScreen.main ?? NSScreen.screens.first else { return }
        let visible = screen.visibleFrame
        if applyWidth(Self.panelWidth(visibleWidth: visible.width)) { render() }
        let size = panel.frame.size
        let margin = LivePanelPlacement.sideMargin
        let x = min(max(visible.midX - size.width / 2, visible.minX + margin), max(visible.minX + margin, visible.maxX - margin - size.width))
        let y = max(visible.minY, visible.maxY - margin - size.height)
        panel.setFrameOrigin(NSPoint(x: x.rounded(), y: y.rounded()))
    }

    /// The usable height of the panel's screen (or the main one), less the side margins.
    private func maxPanelHeight() -> CGFloat? {
        if let maxPanelHeightOverride { return maxPanelHeightOverride }
        guard let screen = panel?.screen ?? NSScreen.main ?? NSScreen.screens.first else { return nil }
        return screen.visibleFrame.height - 2 * LivePanelPlacement.sideMargin
    }

    /// The reply box's height for `text` at the current width, within its bounds.
    private func answerFitHeight(_ text: String) -> CGFloat {
        let padding = 2 * answerView.textContainerInset.width + 2 * (answerView.textContainer?.lineFragmentPadding ?? 5)
        let width = max(40, panelWidth - 2 * Self.edge - padding - 24)
        let rect = (text as NSString).boundingRect(with: NSSize(width: width, height: .greatestFiniteMagnitude),
                                                   options: [.usesLineFragmentOrigin, .usesFontLeading],
                                                   attributes: [.font: Self.answerFont])
        let need = ceil(rect.height) + 2 * answerView.textContainerInset.height + 4
        return min(Self.answerMaxHeight, max(Self.answerMinHeight, need))
    }

    static func panelWidth(visibleWidth: CGFloat) -> CGFloat {
        let room = (visibleWidth - 2 * LivePanelPlacement.sideMargin).rounded(.down)
        return room >= width ? width : max(compactWidth, room)
    }

    private func fit(_ view: NSView, inset: CGFloat) {
        let constraint = view.widthAnchor.constraint(equalToConstant: panelWidth - inset)
        constraint.isActive = true
        (view as? NSTextField)?.preferredMaxLayoutWidth = panelWidth - inset
        widthRules.append((constraint, inset, view))
    }

    @discardableResult private func applyWidth(_ width: CGFloat) -> Bool {
        guard width != panelWidth else { return false }
        panelWidth = width
        for rule in widthRules {
            rule.constraint.constant = width - rule.inset
            (rule.view as? NSTextField)?.preferredMaxLayoutWidth = width - rule.inset
        }
        return true
    }

    // MARK: Actions

    private static func isKeyRepeat(_ event: NSEvent?) -> Bool {
        guard let event, event.type == .keyDown || event.type == .keyUp else { return false }
        return event.isARepeat
    }

    @objc private func closePressed() {
        if Self.isKeyRepeat(NSApp.currentEvent) { return }
        close()
    }

    @objc private func refreshPressed() {
        guard let session, session.canRefresh else { return }
        let stopped = userActivity()
        restartIdle()
        session.refresh()
        // A cancelled countdown is repainted now, whether or not the session reports a change.
        if stopped { render() }
    }

    @objc private func popupChanged() {
        let stopped = userActivity()
        guard let session, session.canEdit, let shown = shownDestinations else { render(); return }
        restartIdle()
        let index = popup.indexOfSelectedItem - 1
        session.select(index >= 0 && index < shown.count ? shown[index] : nil)
        if stopped { render() }
    }

    /// The person's own mode: it stays for this request, whatever later words suggest.
    @objc private func executeToggled() {
        userActivity()
        guard let session, session.canEdit else { render(); return }
        restartIdle()
        manualMode = true
        modeSuggested = false
        afterSend = false
        session.setExecute(executeBox.state == .on)
        render()
    }

    // MARK: Default agent and quick send

    /// Pins exactly the chosen, listed agent (replacing any pin, both quick options off). Sends nothing.
    @objc private func pinPressed() {
        userActivity()
        guard !Self.isKeyRepeat(NSApp.currentEvent), let session, let preferences, session.canEdit,
              let target = session.selected, session.destinations.contains(target) else { render(); return }
        preferences.pin(target)
        settingsChanged()
    }

    /// Forgets the pin, also when its agent is not listed. Sends nothing.
    @objc private func unpinPressed() {
        userActivity()
        guard !Self.isKeyRepeat(NSApp.currentEvent), let preferences, preferences.hasPin else { render(); return }
        preferences.clear()
        settingsChanged()
    }

    @objc private func quickToggled() {
        userActivity()
        guard let preferences, preferences.hasPin, session?.canEdit == true else { render(); return }
        preferences.setQuickQuestions(quickBox.state == .on)
        settingsChanged()
    }

    @objc private func quickSaveToggled() {
        userActivity()
        guard let preferences, preferences.quickQuestions, session?.canEdit == true else { render(); return }
        preferences.setQuickSave(quickSaveBox.state == .on)
        settingsChanged()
    }

    /// Quick tasks: the person's own separate choice, only on top of quick questions with a pin.
    @objc private func quickTasksToggled() {
        userActivity()
        guard let preferences, preferences.hasPin, preferences.quickQuestions, session?.canEdit == true
        else { render(); return }
        preferences.setQuickTasks(quickTasksBox.state == .on)
        settingsChanged()
    }

    /// Any changed setting: nothing under way goes on, the session learns the new pin,
    /// and an open Live home (behind this nonactivating panel) can re-read it.
    private func settingsChanged() {
        restartIdle()
        if let session { installAutomation(session) }
        render()
        preferencesChanged?()
    }

    @objc private func quickStopPressed() {
        if stopTabCheck() { quickNotice = Self.quickTabStopped }
        guard quick != nil else { render(); return }
        restartIdle()
        endQuick(Self.quickStopped)
        render()
    }

    private func focusLeft() {
        guard quick != nil else { return }
        endQuick(Self.quickStopped)
        render()
    }

    /// Any press, choice, edit or new show: a quick send under way stops for good; otherwise an old notice goes.
    /// True when a quick send was stopped, so a caller whose session may stay silent repaints it.
    @discardableResult private func userActivity() -> Bool {
        // A send waiting for the Safari tab check never goes after anything the person does.
        let checking = stopTabCheck()
        liveSwitchNotice = nil
        if quick != nil { endQuick(Self.quickStopped); return true }
        quickNotice = nil
        return checking
    }

    /// Hands the session the pin match (only with a pin) and the two dictation reports, all bound to this open.
    private func installAutomation(_ session: any LiveAgentSessionDriving) {
        guard let preferences else {
            session.installAutomation(pinned: nil, accepted: nil, fresh: nil)
            return
        }
        let current = epoch
        let pinned: ((LiveAgentDestination) -> Bool)? = preferences.hasPin
            ? { [weak preferences] target in preferences?.matches(target) == true } : nil
        session.installAutomation(
            pinned: pinned,
            accepted: { [weak self] draft in
                guard let self, self.isOpen, self.epoch == current else { return }
                self.speechAccepted(draft)
            },
            fresh: { [weak self] draft in
                guard let self, self.isOpen, self.epoch == current else { return }
                self.quickStart(spoken: draft, origin: .direct)
            })
    }

    /// Any accepted dictation: the mode follows the words unless the person chose it for this request.
    /// Speech into an empty draft, or one that replaced the draft, is a new request.
    private func speechAccepted(_ draft: String) {
        let before = draftAtPress ?? ""
        draftAtPress = nil
        afterSend = false
        typedSuggestion = false
        let fresh = before.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !draft.hasPrefix(before)
        suggestMode(review?.reference?.removing(from: draft) ?? draft, newRequest: fresh)
    }

    /// Sets the mode its words suggest: a task only for a clear imperative, otherwise a question,
    /// so a new request never carries a task over. Never with a mode the person chose for this request.
    private func suggestMode(_ words: String, newRequest: Bool) {
        guard preferences != nil, let session, session.canEdit else { return }
        if newRequest { manualMode = false }
        guard !manualMode else { return }
        let task = LiveAgentIntent.plan(words).suggestsTask
        modeSuggested = true
        if session.execute != task { session.setExecute(task) } else { render() }
    }

    /// Starts a quick send for words the person said and released on purpose, only when they
    /// opted in with a pin. A read-only question; or, from Live with its window block intact,
    /// the literal save-button request as a task, with quick save separately on. With quick tasks
    /// separately on, a clear everyday task the intent allows: about the screen only from Live with
    /// its exact window block (and the app's window checks), otherwise as standalone released speech
    /// with no reply it follows up. Nothing else ever starts one; a task that cannot go says why.
    private func quickStart(spoken: String, origin: QuickOrigin) {
        endQuick(nil)
        quickNotice = nil
        let followUp = followUpAtPress
        followUpAtPress = false
        guard isOpen, let session, let preferences, preferences.hasPin, preferences.quickQuestions, !manualMode
        else { return }
        let intent = LiveAgentIntent.plan(spoken)
        var screen = false
        switch intent {
        case .question:
            break
        case .save:
            // Only the exact block for the window Live was pinned to, and only with the app's window check.
            guard origin == .live, preferences.quickSave, windowAvailable != nil, let reference = review?.reference,
                  reference.isIncluded(in: session.draft) else { return }
        case .task:
            // Never without its own consent; without it the task waits for a click as in .12, silently.
            guard preferences.quickTasks else { return }
            guard LiveAgentIntent.quickTaskAllowed(spoken), !followUp else { quickFallback(Self.quickTaskManual); return }
            screen = Self.taskNeedsScreen(spoken)
            guard quickTaskWindowHolds(screen: screen, reference: review?.reference, origin: origin) else {
                quickFallback(screen ? Self.quickTaskScreen : Self.quickTaskManual); return
            }
        case .review:
            return
        }
        guard session.execute == intent.suggestsTask else {
            if intent == .task { quickFallback(Self.quickTaskManual) }
            return
        }
        quickToken &+= 1
        let token = quickToken
        quick = QuickPlan(token: token, intent: intent, draft: session.draft, execute: session.execute,
                          receipt: session.lastQueued?.dispatchID, target: nil, approval: nil,
                          reference: intent == .save || screen ? review?.reference : nil,
                          spoken: intent == .task ? spoken : "", screen: screen)
        // A bounded wait for this open's listing to confirm the pinned agent.
        cancelQuick = after(Self.pinWait) { [weak self] in
            guard let self, self.quick?.token == token, self.quick?.target == nil else { return }
            self.endQuick(Self.quickPinMissing)
            self.render()
        }
        render()
    }

    /// A spoken task quick tasks did not take: nothing starts, the draft and mode stay for a click,
    /// and one line says why.
    private func quickFallback(_ notice: String) {
        quickNotice = notice
        render()
    }

    /// The window side of a quick task at its start. About the screen: only from Live, with the
    /// app's window and foreground checks set and Live's exact window block in the draft. Otherwise:
    /// no window block in the draft at all (it would make the request about the screen).
    private func quickTaskWindowHolds(screen: Bool, reference: LiveAgentWindowReference?, origin: QuickOrigin) -> Bool {
        guard let session else { return false }
        if screen {
            guard origin == .live, windowAvailable != nil, quickWindowInFront != nil, let reference,
                  reference.isIncluded(in: session.draft) else { return false }
            return true
        }
        return review?.reference?.isIncluded(in: session.draft) != true
    }

    /// Everything a quick task was started for, again: its own consent, the intent's allowance for
    /// the same words, the same screen reading, and the same window side (exact block, app checks).
    /// The one place a later window or tab check for quick tasks belongs.
    private func quickTaskHolds(_ plan: QuickPlan) -> Bool {
        guard plan.intent == .task else { return true }
        guard let session, let preferences, preferences.quickTasks, !plan.spoken.isEmpty,
              LiveAgentIntent.plan(plan.spoken) == .task, LiveAgentIntent.quickTaskAllowed(plan.spoken),
              Self.taskNeedsScreen(plan.spoken) == plan.screen else { return false }
        if plan.screen {
            guard windowAvailable != nil, quickWindowInFront != nil, let reference = review?.reference,
                  reference == plan.reference, reference.isIncluded(in: session.draft) else { return false }
            return true
        }
        return plan.reference == nil && review?.reference?.isIncluded(in: session.draft) != true
    }

    /// Why a quick send under way must stop now, or nil while everything still holds.
    private func quickProblem(_ plan: QuickPlan) -> String? {
        guard isOpen, let session, let preferences, preferences.hasPin, preferences.quickQuestions,
              plan.intent != .save || preferences.quickSave, quickTaskHolds(plan),
              !draftView.hasMarkedText(), draftView.string == plan.draft, session.draft == plan.draft,
              session.execute == plan.execute, session.lastQueued?.dispatchID == plan.receipt,
              !session.isRecording, !session.isSending, session.canEdit, !session.canReview,
              automaticShown(), desktopAvailable() else { return Self.quickStopped }
        if plan.intent == .save {
            guard windowAvailable != nil, let reference = review?.reference, reference == plan.reference,
                  reference.isIncluded(in: session.draft) else { return Self.quickStopped }
        }
        if let approval = plan.approval, session.approvalID != approval { return Self.quickStopped }
        guard let selected = session.selected else {
            // Still listing: keep waiting (bounded by pinWait); a finished list without the pin ends it.
            return plan.target == nil && session.isLoading ? nil : Self.quickPinMissing
        }
        guard preferences.matches(selected), session.destinations.contains(selected),
              plan.target == nil || plan.target == selected else { return Self.quickStopped }
        return nil
    }

    /// Rechecks the plan; starts the countdown once the pinned agent is selected; keeps the first armed approval.
    private func advanceQuick() {
        guard var plan = quick else { return }
        if let problem = quickProblem(plan) { endQuick(problem); return }
        if plan.target == nil, let selected = session?.selected {
            plan.target = selected
            cancelQuick?()
            let token = plan.token
            // One extra call at the half that only turns the shown second down, then the end.
            let tick = after(quickDelay / 2) { [weak self] in self?.quickHalfway(token) }
            let fire = after(quickDelay) { [weak self] in self?.fireQuick(token) }
            cancelQuick = { tick(); fire() }
        }
        if plan.target != nil, plan.approval == nil, let id = session?.approvalID { plan.approval = id }
        quick = plan
    }

    /// The countdown's end: everything checked again, then the same checked confirm as a click, once.
    private func fireQuick(_ token: UInt64) {
        guard quick?.token == token, quick?.target != nil else { return }
        advanceQuick()
        guard let plan = quick, plan.token == token else { render(); return }
        guard let session, let id = session.approvalID, plan.approval == id else {
            endQuick(Self.quickStopped); render(); return
        }
        // A quick save goes only for the same window block it started with, with the app's window check.
        if plan.intent == .save {
            guard windowAvailable != nil, let reference = plan.reference, review?.reference == reference,
                  reference.isIncluded(in: session.draft) else { endQuick(Self.quickStopped); render(); return }
        }
        // A quick task goes only while its consent, allowance and window side all still hold.
        guard quickTaskHolds(plan) else { endQuick(Self.quickStopped); render(); return }
        // Last foreground guard: a draft with the window block goes only while that window is still in front.
        if let reference = review?.reference, reference.isIncluded(in: session.draft),
           quickWindowInFront?(reference) != true {
            // A window that is gone takes the old path: block out, nothing sent, its own notice.
            let gone = windowAvailable?(reference) == false && !windowStillShown()
            endQuick(gone ? nil : Self.quickWindowChanged); render(); return
        }
        cancelQuick = nil
        quick = nil
        quickToken &+= 1
        // One attempt only: a refused confirm says so and is never retried; the click path is unchanged.
        // A Safari block first waits for the tab check, which rechecks this plan before it goes.
        confirmingPlan = plan
        if !confirmChecked(id), confirmingPlan != nil, windowNotice != Self.windowGoneNotice { quickNotice = Self.quickFailed }
        confirmingPlan = nil
        render()
    }

    /// The countdown's half: the line turns to its last second. Repaints, announces nothing new.
    private func quickHalfway(_ token: UInt64) {
        guard quick?.token == token, quick?.target != nil, quick?.halfway == false else { return }
        quick?.halfway = true
        render()
    }

    /// Ends any quick send; `notice` says why when one was under way.
    private func endQuick(_ notice: String?) {
        cancelQuick?()
        cancelQuick = nil
        if quick != nil, let notice { quickNotice = notice }
        quick = nil
        quickToken &+= 1
    }

    private func automaticShown() -> Bool {
        automaticVisible?() ?? (panel?.isVisible == true && panel?.isMiniaturized != true)
    }

    /// The countdown line: time, recipient and mode (the 취소 button beside it says how to stop);
    /// or the waiting line; or why one stopped.
    private func quickLineText() -> String {
        if tabPending != nil { return Self.quickTabChecking }
        guard let plan = quick else { return idleQuickLine() }
        return quickText(plan, halfway: plan.halfway)
    }

    /// What VoiceOver hears: the same line with the starting second, so the tick says nothing new.
    private func quickAnnouncement() -> String {
        if tabPending != nil { return Self.quickTabChecking + " " + Self.quickHintText }
        // The same words as the idle line: why the last one did not go, then the Live switch line.
        guard let plan = quick else {
            return [quickNotice ?? "", liveSwitchNotice ?? ""].filter { !$0.isEmpty }.joined(separator: " ")
        }
        guard plan.target != nil else { return quickText(plan, halfway: false) }
        return quickText(plan, halfway: false) + " " + Self.quickHintText
    }

    /// With no quick send under way: why the last one did not go, then the Live switch line, if any.
    private func idleQuickLine() -> String {
        [quickNotice, liveSwitchNotice].compactMap { $0 }.joined(separator: " ")
    }

    private func quickText(_ plan: QuickPlan, halfway: Bool) -> String {
        guard let target = plan.target else { return Self.quickWaiting }
        let seconds = max(1, Int((halfway ? quickDelay / 2 : quickDelay).rounded()))
        return "\(seconds)초 뒤 \(target.displayName)에 \(plan.execute ? "작업 요청" : "질문")으로 보내요."
    }

    /// Adds or removes exactly the window block in the editor, as one undoable
    /// edit, then hands the text to the session like any typed edit.
    @objc private func windowRefToggled() {
        userActivity()
        // Only a window still offered: a spent Safari window is never put back.
        guard let session, session.canEdit, let reference = offeredReference(draftView.string), !draftView.hasMarkedText() else {
            render(); return
        }
        let text = draftView.string
        let next = windowRefBox.state == .on ? (reference.isIncluded(in: text) ? text : reference.adding(to: text))
            : reference.removing(from: text)
        guard next != text, next.unicodeScalars.count <= LiveAgentText.limit || windowRefBox.state == .off else {
            render(); return
        }
        restartIdle()
        let whole = NSRange(location: 0, length: (text as NSString).length)
        if draftView.shouldChangeText(in: whole, replacementString: next) {
            draftView.replaceCharacters(in: whole, with: next)
            draftView.didChangeText()
        }
        if draftView.string != session.draft { pushDraft() } else { render() }
    }

    @objc private func reviewPressed() {
        guard !Self.isKeyRepeat(NSApp.currentEvent), let session, session.canReview else { render(); return }
        let stopped = userActivity()
        restartIdle()
        session.review()
        if stopped { render() }
    }

    @objc private func stopPressed() {
        if Self.isKeyRepeat(NSApp.currentEvent) { return }
        userActivity()
        restartIdle()
        dropAnswer()
        session?.stop()
        render()
    }

    // MARK: Answer

    /// This open's last queued request: one the session reports that was not already its last when the panel opened.
    private func currentReceipt(_ session: any LiveAgentSessionDriving) -> LiveAgentQueuedReceipt? {
        guard let queued = session.lastQueued, queued.dispatchID != openedReceipt else { return nil }
        return queued
    }

    /// One pointer press: reads the current receipt once. No retry, no timer. A press
    /// during an automatic run ends that run; the person's check is the one that counts.
    @objc private func answerPressed() {
        guard !Self.isKeyRepeat(NSApp.currentEvent), isOpen, let session, let lookup = lookupAnswer,
              let receipt = currentReceipt(session), session.selected == receipt.destination,
              !session.isRecording, !session.isSending, answerPhase != .checking, answerTask == nil else { render(); return }
        userActivity()
        restartIdle()
        dropAnswer()
        answerFor = receipt.dispatchID
        answerNotice = session.status
        guard desktopAvailable() else { answerPhase = .unavailable; render(); return }
        answerPhase = .checking
        startLookup(lookup, receipt: receipt, generation: answerGeneration, automatic: false)
        render()
    }

    /// The one place a lookup is made: one task, for one receipt, landing only if its generation still holds.
    private func startLookup(_ lookup: @escaping @MainActor (LiveAgentDestination, UUID) async -> (state: String, body: String)?,
                             receipt: LiveAgentQueuedReceipt, generation: UInt64, automatic: Bool, waited: Bool = false) {
        let destination = receipt.destination
        let dispatchID = receipt.dispatchID
        answerTask = Task { @MainActor [weak self] in
            // Dropped before it ran (close, stop, new send or draft): nothing is read.
            guard !Task.isCancelled, self?.answerGeneration == generation else { return }
            let result = await lookup(destination, dispatchID)
            self?.answerArrived(result, generation: generation, destination: destination, dispatchID: dispatchID,
                                automatic: automatic, waited: waited)
        }
    }

    /// A lookup's result, shown only if nothing changed since the press (or the automatic lookup).
    /// An automatic one shows a reply only with a final state and then stops; otherwise it waits
    /// for the next step of its run.
    private func answerArrived(_ result: (state: String, body: String)?, generation: UInt64,
                               destination: LiveAgentDestination, dispatchID: UUID, automatic: Bool = false,
                               waited: Bool = false) {
        guard generation == answerGeneration, isOpen, let session, automatic || answerPhase == .checking else { return }
        answerTask = nil
        guard let receipt = currentReceipt(session), receipt.dispatchID == dispatchID, receipt.destination == destination,
              session.selected == destination, !session.isRecording, !session.isSending,
              session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !automatic || (autoRunning && automaticShown()) else {
            dropAnswer(); render(); return
        }
        guard desktopAvailable() else { endAutomatic(); answerPhase = .unavailable; render(); return }
        if let result {
            let state = Self.answerState(result.state)
            let reply = automatic && !Self.isFinal(state) ? "" : Self.answerBody(result.body)
            answerPhase = .report(state: state, body: reply)
            answerView.string = reply
            answerView.setSelectedRange(NSRange(location: 0, length: 0))
            answerView.scroll(.zero)
            if automatic {
                autoFailures = 0
                if Self.isWaiting(state) { autoAttached = true; scheduleAutomatic(generation) } else { endAutomatic() }
            }
        } else if automatic && waited {
            // Tend could not hold the wait (an older host, or the read failed): the shown state
            // stays, and this receipt goes back to the sparse peeks for the rest of its run.
            autoWaits = false
            scheduleAutomatic(generation)
        } else if automatic {
            autoFailures += 1
            if autoFailures >= Self.autoFailureLimit {
                endAutomatic()
                answerPhase = .failed
            } else {
                scheduleAutomatic(generation)
            }
        } else {
            answerPhase = .failed
        }
        render()
    }

    // MARK: Automatic answer


    /// Considers a receipt once, the first time render sees it outside a send: a run starts only
    /// for this open's exact receipt to the still-chosen agent, with the panel on screen, calm and
    /// empty, the desktop available and the app's lookup set. Otherwise that receipt stays manual.
    private func startAutomatic(_ session: any LiveAgentSessionDriving, receipt: LiveAgentQueuedReceipt?) {
        guard enableAutomaticAnswers, !opening, isOpen, lookupAnswer != nil, let receipt, autoFor != receipt.dispatchID,
              !session.isSending, answerPhase == .none, answerTask == nil, !autoRunning else { return }
        autoFor = receipt.dispatchID
        guard session.selected == receipt.destination, !session.isRecording,
              session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              automaticShown(), desktopAvailable() else { return }
        answerFor = receipt.dispatchID
        answerNotice = session.status
        answerPhase = .checking
        autoRunning = true
        autoSpent = false
        autoStep = 0
        autoFailures = 0
        autoRequests = 0
        autoWaits = waitForAnswer != nil
        autoAttached = false
        let generation = answerGeneration
        let current = epoch
        autoDeadline = after(Self.autoBudget) { [weak self] in
            guard let self, self.epoch == current else { return }
            self.automaticExpired(generation)
        }
        scheduleAutomatic(generation)
    }

    /// The run's next lookup after its next wait, or its end when the waits or requests are used up.
    /// Once attached with Tend's wait, only the short gap; otherwise the sparse peek schedule.
    private func scheduleAutomatic(_ generation: UInt64) {
        guard autoRunning, generation == answerGeneration, autoNext == nil else { return }
        guard autoRequests < Self.autoRequestLimit else { spendAutomatic(); return }
        let delay: TimeInterval
        if usesWait() {
            delay = Self.autoWaitGap
        } else {
            guard autoStep < Self.autoDelays.count else { spendAutomatic(); return }
            delay = Self.autoDelays[autoStep]
            autoStep += 1
        }
        autoTick &+= 1
        let tick = autoTick
        let current = epoch
        autoNext = after(delay) { [weak self] in
            // Only this run's latest wait, once: an earlier or repeated callback reads nothing.
            guard let self, self.epoch == current, generation == self.answerGeneration, self.autoRunning,
                  self.autoTick == tick, self.autoNext != nil else { return }
            self.autoNext = nil
            self.automaticLookup(generation)
        }
    }

    /// One automatic lookup, under the same guards as a press, plus the panel still on screen.
    private func automaticLookup(_ generation: UInt64) {
        guard autoRunning else { return }
        guard isOpen, let session, let lookup = lookupAnswer, answerTask == nil,
              let receipt = currentReceipt(session), receipt.dispatchID == answerFor,
              session.selected == receipt.destination, !session.isRecording, !session.isSending,
              session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, automaticShown() else {
            dropAnswer(); render(); return
        }
        guard desktopAvailable() else { endAutomatic(); answerPhase = .unavailable; render(); return }
        guard autoRequests < Self.autoRequestLimit else { spendAutomatic(); render(); return }
        // The app took its wait away mid-run: this receipt stays on the sparse peeks.
        if waitForAnswer == nil { autoWaits = false }
        let wait = usesWait() ? waitForAnswer : nil
        autoRequests += 1
        startLookup(wait ?? lookup, receipt: receipt, generation: generation, automatic: true, waited: wait != nil)
        render()
    }

    /// The run's next read is Tend's wait: the app set it, it has not come back unreadable for
    /// this receipt, and a read already saw the request pending or claimed.
    private func usesWait() -> Bool { autoWaits && autoAttached && waitForAnswer != nil }

    /// The budget is over: a lookup still out lands nowhere, and the person may check again by hand.
    private func automaticExpired(_ generation: UInt64) {
        autoDeadline = nil
        guard autoRunning, isOpen, generation == answerGeneration else { return }
        if answerTask != nil {
            answerTask?.cancel()
            answerTask = nil
            answerGeneration &+= 1
        }
        spendAutomatic()
        render()
    }

    /// Ends a run that never saw a final state: the waiting state stays named, or nothing was read.
    private func spendAutomatic() {
        if case .report(let state, _) = answerPhase, Self.isWaiting(state) {
            endAutomatic(spent: true)
        } else {
            endAutomatic()
            answerPhase = .failed
        }
    }

    /// Stops the run's timers; nothing more is read automatically for this receipt.
    private func endAutomatic(spent: Bool = false) {
        autoNext?(); autoNext = nil
        autoDeadline?(); autoDeadline = nil
        autoRunning = false
        autoSpent = spent
    }

    /// Still waiting on the agent: an automatic run goes on.
    static func isWaiting(_ state: String) -> Bool { state == "pending" || state == "claimed" }
    /// The agent's last word on the request: an automatic run shows its reply and stops.
    static func isFinal(_ state: String) -> Bool {
        ["completed", "blocked", "declined", "failed", "expired", "cancelled"].contains(state)
    }

    /// The answer line during and after an automatic run; final states read as on a press.
    static func automaticStatus(_ phase: AnswerPhase, waiting: Bool) -> String {
        switch phase {
        case .checking: return "답변을 기다리고 있어요…"
        case .report(let state, _) where state == "pending":
            return waiting ? "요청을 전달했어요. 답변을 기다리고 있어요…" : "아직 답변이 없어요. ‘다시 확인’으로 다시 볼 수 있어요."
        case .report(let state, _) where state == "claimed":
            return waiting ? "에이전트가 처리 중이에요. 답변을 기다리고 있어요…" : "에이전트가 아직 처리 중이에요. ‘다시 확인’으로 다시 볼 수 있어요."
        default: return answerStatus(phase)
        }
    }

    /// Forgets the shown reply and makes any lookup in flight land nowhere.
    private func dropAnswer() {
        endAutomatic()
        answerTask?.cancel()
        answerTask = nil
        answerGeneration &+= 1
        answerPhase = .none
        answerFor = nil
        answerNotice = nil
        spokenAnswer = nil
        if !answerView.string.isEmpty { answerView.string = "" }
    }

    /// Tend's state word, normalised; unknown words stay unknown.
    static func answerState(_ raw: String) -> String {
        let state = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch state {
        case "pending", "queued", "delivered", "sent": return "pending"
        case "claimed", "accepted", "in_progress", "working", "running": return "claimed"
        case "canceled": return "cancelled"
        default: return state
        }
    }

    /// The status line while an answer is shown: which request it is, nothing about its outcome.
    static func sentLine(_ receipt: LiveAgentQueuedReceipt) -> String {
        // Same short name as the session's queued notice: the dispatch id's first eight lower-case hex digits.
        "\(receipt.destination.displayName)에 보낸 요청 · 접수 \(receipt.dispatchID.uuidString.lowercased().prefix(8))"
    }

    /// What the agent reported, in Korean. Always the agent's word, never a verified result.
    static func answerStatus(_ phase: AnswerPhase) -> String {
        switch phase {
        case .none: return ""
        case .checking: return "답변 확인 중…"
        case .failed: return "답변을 읽지 못했어요. 잠시 뒤 다시 눌러 주세요."
        case .unavailable: return "지금은 답변을 확인할 수 없어요."
        case .report(let state, _):
            switch state {
            case "pending": return "요청을 전달했어요. 아직 답변이 없어요."
            case "claimed": return "에이전트가 처리 중이에요."
            case "completed": return "에이전트가 보낸 답변"
            case "blocked": return "에이전트가 진행하지 못했다고 알렸어요."
            case "declined": return "에이전트가 요청을 거절했어요."
            case "failed": return "에이전트가 실패했다고 알렸어요."
            case "expired": return "처리되지 않은 채 요청이 만료됐어요."
            case "cancelled": return "요청이 취소됐어요."
            default: return "알 수 없는 상태예요. Tend에서 확인해 주세요."
            }
        }
    }

    /// Plain text only: line breaks kept, other control and format characters dropped, long replies cut visibly.
    static func answerBody(_ raw: String) -> String {
        let unified = raw.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        var kept = String.UnicodeScalarView()
        for scalar in unified.unicodeScalars
        where scalar == "\n" || scalar == "\t" || !CharacterSet.controlCharacters.contains(scalar) {
            kept.append(scalar)
        }
        let text = String(kept).trimmingCharacters(in: .whitespacesAndNewlines)
        guard text.unicodeScalars.count > answerLimit else { return text }
        return String(String.UnicodeScalarView(text.unicodeScalars.prefix(answerLimit))) + answerCut
    }

    private func holdPressed() {
        guard let session, isOpen else { return }
        // Words said over a reply or an answer check follow it up: never a quick task.
        followUpAtPress = answerPhase != .none || answerTask != nil || autoRunning
        userActivity()
        restartIdle()
        // Talking again ends an automatic answer run at once.
        if autoRunning { dropAnswer() }
        // Text still being composed joins the draft before speech takes over.
        if draftView.hasMarkedText() { draftView.unmarkText(); pushDraft() }
        // A press on an empty draft starts a new request: a task mode left from the last request
        // (sent, or only suggested) goes back to a question before any word is heard, so the
        // session's speech reports are not cut short by a mode change and a dictated question
        // can still go quickly. A mode the person picked for this new request stays.
        if preferences != nil, session.canRecord, session.canEdit, session.execute,
           session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, afterSend || !manualMode {
            afterSend = false
            manualMode = false
            modeSuggested = false
            session.setExecute(false)
        }
        draftAtPress = session.draft
        session.pressBegan()
        // Repaint now (a stopped countdown, the reset mode) even if the session stays silent.
        render()
    }

    /// Esc: stops a quick send, recording or sending; otherwise closes. The input method keeps its own Esc.
    private func escapePressed() {
        if draftView.hasMarkedText() || Self.isKeyRepeat(NSApp.currentEvent) { return }
        if quick != nil { quickStopPressed(); return }
        if tabPending != nil { quickStopPressed(); return }
        if isBusy { stopPressed() } else { close() }
    }

    /// One real left click on this panel, on the button armed for the current
    /// approvalID, with the draft on screen exactly the session's draft. The click wins
    /// over a countdown, which ends here and never sends after it.
    private func sendClicked() {
        guard let event = NSApp.currentEvent, event.type == .leftMouseUp, event.window === panel,
              isOpen, let session else { return }
        endQuick(nil)
        if draftView.hasMarkedText() { draftView.unmarkText(); pushDraft(); return }
        guard draftView.string == session.draft else { pushDraft(); return }
        guard let id = session.approvalID, sendControl.boundKey == id else { return }
        confirmChecked(id)
    }

    /// The one confirm, shared by a click and a finished countdown: the armed button bound to
    /// this approvalID, the draft on screen exactly the session's, the window block still true.
    /// A Safari window block (Live review, guard required) first passes the one tab check, which
    /// then comes back here once. True when it handed the request to the session.
    @discardableResult private func confirmChecked(_ id: UInt64) -> Bool {
        guard isOpen, let session, !draftView.hasMarkedText(), draftView.string == session.draft,
              session.approvalID == id, sendControl.boundKey == id else { return false }
        guard windowStillShown(), tabCleared(id) else { return false }
        endQuick(nil)
        restartIdle()
        dropAnswer()
        // The mode on screen belonged to this request; the next new one starts as a question.
        afterSend = true
        session.confirm(approvalID: id)
        return true
    }

    /// The automatic window block names a window that is gone or changed:
    /// take out exactly that block (as one ordinary edit, so the approval is
    /// spent), keep every other word, forget the reference so it can never be
    /// put back or retargeted, say so, and send nothing. The person may send
    /// the remaining words with a new click once the send arms again.
    /// True when the send may go on unchanged.
    private func windowStillShown() -> Bool {
        guard let session, let reference = review?.reference, reference.isIncluded(in: session.draft),
              draftView.string == session.draft, let windowAvailable, !windowAvailable(reference) else { return true }
        dropWindowBlock(reference)
        windowNotice = Self.windowGoneNotice
        render()
        if let panel, panel.isVisible { announce(Self.windowGoneNotice, panel) }
        return false
    }

    /// Takes exactly the window block out as one ordinary edit (the approval is spent) and
    /// forgets the reference so it can never be put back. Sends nothing; the caller says why.
    private func dropWindowBlock(_ reference: LiveAgentWindowReference) {
        guard let session else { return }
        restartIdle()
        review = LiveAgentReview(reference: nil)
        let text = draftView.string
        let next = reference.removing(from: text)
        let whole = NSRange(location: 0, length: (text as NSString).length)
        if draftView.shouldChangeText(in: whole, replacementString: next) {
            draftView.replaceCharacters(in: whole, with: next)
            draftView.didChangeText()
        }
        if draftView.string != session.draft { pushDraft() }
    }

    // MARK: Safari tab check

    /// The tab side of the one confirm: true when no check applies or this confirm is the one a
    /// passed check makes. Otherwise nothing goes now: this open's one check starts (never a
    /// second while one waits), or, with none left, the block comes out with the tab notice.
    private func tabCleared(_ id: UInt64) -> Bool {
        guard tabRequired, !tabVerified, let session, let reference = review?.reference,
              reference.isIncluded(in: session.draft) else { return true }
        if tabPending == nil { startTabCheck(id, reference: reference) }
        return false
    }

    /// Starts this open's one tab check for the send of `id`, taking a finished countdown's plan.
    private func startTabCheck(_ id: UInt64, reference: LiveAgentWindowReference) {
        guard let session else { return }
        let plan = confirmingPlan
        confirmingPlan = nil
        tabSerial &+= 1
        let serial = tabSerial
        tabPending = TabPending(serial: serial, epoch: epoch, approval: id, draft: session.draft, execute: session.execute,
                                destination: session.selected, reference: reference, quick: plan, quickToken: quickToken)
        // One try per open: whatever happens next, this window is not offered again once its block is out.
        tabSpent = true
        tabFailure = .late
        tabTimeout = after(Self.tabWait) { [weak self] in self?.tabReplied(false, serial: serial) }
        // Missing, used or stopped: unverifiable.
        guard let check = tabCheck, check.start({ [weak self] ok in
            if self?.tabPending?.serial == serial { self?.tabFailure = .answered }
            self?.tabReplied(ok, serial: serial)
        }) else {
            tabFailure = .unavailable
            tabReplied(false, serial: serial)
            return
        }
        // Still waiting (a synchronous reply has already been handled): the cancel stays on screen.
        if tabPending?.serial == serial { restartIdle(); render() }
    }

    /// The check's one reply (or its timeout): goes only if it passed and everything it was
    /// started for still holds, through the same confirm; otherwise the block comes out.
    private func tabReplied(_ ok: Bool, serial: UInt64) {
        guard let pending = tabPending, pending.serial == serial else { return }
        tabPending = nil
        tabTimeout?(); tabTimeout = nil
        tabCheck?.cancel()
        guard ok, tabStillHolds(pending) else {
            if isOpen, let session, review?.reference == pending.reference, pending.reference.isIncluded(in: session.draft),
               !draftView.hasMarkedText(), draftView.string == session.draft {
                endQuick(nil)
                dropWindowBlock(pending.reference)
                switch tabFailure {
                case .answered: quickNotice = Self.quickTabNotice
                case .late: quickNotice = Self.quickTabLate
                case .unavailable: quickNotice = Self.quickTabUnavailable
                }
            }
            render()
            return
        }
        tabVerified = true
        let sent = confirmChecked(pending.approval)
        tabVerified = false
        if !sent, pending.quick != nil, windowNotice != Self.windowGoneNotice { quickNotice = Self.quickFailed }
        render()
    }

    /// The same open, draft, mode, agent, approval and window block; shown and on an available
    /// desktop; a countdown's plan, consents and foreground window all still holding.
    private func tabStillHolds(_ pending: TabPending) -> Bool {
        guard isOpen, epoch == pending.epoch, let session, automaticShown(), desktopAvailable(),
              !draftView.hasMarkedText(), draftView.string == pending.draft, session.draft == pending.draft,
              session.execute == pending.execute, session.approvalID == pending.approval,
              sendControl.boundKey == pending.approval, session.selected != nil, session.selected == pending.destination,
              !session.isRecording, !session.isSending, session.canEdit, !session.canReview,
              review?.reference == pending.reference, pending.reference.isIncluded(in: session.draft) else { return false }
        if let plan = pending.quick {
            guard quick == nil, quickToken == pending.quickToken, quickProblem(plan) == nil, quickTaskHolds(plan),
                  plan.intent != .save || (windowAvailable != nil && plan.reference == pending.reference),
                  quickWindowInFront?(pending.reference) == true else { return false }
        }
        return true
    }

    /// Ends a waiting check (nothing goes); true when one was waiting. The one-shot stays used.
    @discardableResult private func stopTabCheck() -> Bool {
        guard tabPending != nil else { return false }
        tabPending = nil
        tabTimeout?(); tabTimeout = nil
        tabCheck?.cancel()
        return true
    }

    /// A new open or close: any check stops and this open's one-shot is released.
    private func resetTab() {
        stopTabCheck()
        tabCheck?.cancel()
        tabCheck = nil
        tabRequired = false
        tabVerified = false
        tabSpent = false
        tabFailure = .late
    }

    /// The window the checkbox may name: Live's reference, except a guarded Safari window that can
    /// no longer pass the tab check (none handed over, or this open's one try already started,
    /// e.g. by a queued window-scoped send) once its block is out of the draft. Then re-adding could
    /// only be refused, so the window is not offered to a new draft. While the block is still in,
    /// the box stays so the person can take it out.
    private func offeredReference(_ draft: String) -> LiveAgentWindowReference? {
        guard let reference = review?.reference else { return nil }
        if tabRequired, Self.tabBundles.contains(reference.bundle), !reference.isIncluded(in: draft),
           tabCheck == nil || tabSpent {
            return nil
        }
        return reference
    }

    func textDidChange(_ notification: Notification) {
        guard (notification.object as? NSTextView) === draftView else { return }
        // Composition in progress is pushed once committed; a send refuses until then.
        guard !draftView.hasMarkedText() else { return }
        windowNotice = nil
        let stopped = userActivity()
        pushDraft()
        if stopped { render() }
    }

    private func pushDraft() {
        guard isOpen, let session else { return }
        guard session.canEdit else { render(); return }
        restartIdle()
        // The first words typed after a send are a new request: a task mode left from the sent
        // one goes back to a question (preferences only; a mode picked since then stays).
        if preferences != nil, afterSend, session.execute, editedDraft == session.draft,
           session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
           !draftView.string.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            afterSend = false
            manualMode = false
            modeSuggested = false
            session.setExecute(false)
        }
        editedDraft = draftView.string
        session.edit(draftView.string)
    }

    /// Empties the editor, its composition and its undo history. Sends nothing.
    private func clearDraftView() {
        if draftView.hasMarkedText() { draftView.unmarkText() }
        draftView.undoManager?.removeAllActions(withTarget: draftView)
        draftView.string = ""
        editedDraft = nil
    }

    // MARK: Idle and session watching

    private func restartIdle() {
        cancelIdle?()
        let current = epoch
        cancelIdle = after(Self.idleLimit) { [weak self] in
            guard let self, self.isOpen, self.epoch == current else { return }
            if self.isBusy { self.restartIdle() } else { self.close() }
        }
    }

    /// Lock, sleep or a switched-out console: stop and hide; nothing is sent later.
    private func suspend() {
        guard isOpen else { return }
        close()
    }

    /// Haejo's global stop only ever cancels.
    private func runtimeStop() {
        guard isOpen else { return }
        stopTabCheck()
        endQuick(Self.quickStopped)
        dropAnswer()
        session?.stop()
        render()
    }

    private func installWatchers() {
        guard observers.isEmpty else { return }
        func watch(_ center: NotificationCenter, _ name: Notification.Name, _ body: @escaping @MainActor () -> Void) {
            observers.append((center, center.addObserver(forName: name, object: nil, queue: .main) { _ in
                MainActor.assumeIsolated { body() }
            }))
        }
        let workspace = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.willSleepNotification, NSWorkspace.screensDidSleepNotification,
                     NSWorkspace.sessionDidResignActiveNotification] {
            watch(workspace, name) { [weak self] in self?.suspend() }
        }
        let distributed = DistributedNotificationCenter.default()
        watch(distributed, Notification.Name("com.apple.screenIsLocked")) { [weak self] in self?.suspend() }
        watch(distributed, HaejoRuntimeStatus.stopAll) { [weak self] in self?.runtimeStop() }
        watch(NotificationCenter.default, NSApplication.didChangeScreenParametersNotification) { [weak self] in
            guard let self, self.isOpen, let panel = self.panel, panel.isVisible else { return }
            self.place(panel)
        }
    }

    private func removeWatchers() {
        for observer in observers { observer.center.removeObserver(observer.token) }
        observers.removeAll()
    }
}
