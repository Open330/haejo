"""Safari tab check claimed on every Safari review open, so a late window opt-in works (test only).

Preview.13 bug: the optional window block was not always attached when a Live review opened, and
the one Safari tab check was claimed only when it was. A later explicit checkbox opt-in then could
never pass. Now the check is claimed once per Safari review open; a text-only send never starts it,
and once it has been used the window is not offered again to a new draft.

The offscreen harness below is compiled with a temporary copy of setup/LiveAgentController.swift,
the real setup/LiveController.swift, LiveAgentDefaults/LiveAgentIntent and the stubs taken from
tests/fixtures/live_controller_check.swift (everything before its `@MainActor func run()`). The
session is a fake, the tab check an injected probe and the scheduler a recorder: no Safari, no
monitor process, no screen, microphone, Tend, network or event. Nothing is ordered on screen.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / 'setup/LiveAgentController.swift'
CONTROLLER = ROOT / 'setup/LiveController.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
DEFAULTS = ROOT / 'setup/LiveAgentDefaults.swift'
INTENT = ROOT / 'setup/LiveAgentIntent.swift'
SWIFTC = shutil.which('swiftc')
STUB_END = '@MainActor func run()'
UNAVAILABLE = 3


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def body(source, signature):
    return source.split(signature, 1)[1].split('\n    }\n', 1)[0]


COMPANION = r'''
// MARK: Late-attach companion (test only)

extension LiveAgentController {
    func lateMountReview(draft: String, target: LiveTarget) { _ = prepareReview(draft: draft, target: target) }
    /// The one checked confirm a real click reaches (a click cannot be made offscreen).
    @discardableResult func lateConfirm(_ id: UInt64) -> Bool { confirmChecked(id) }
    var lateBox: NSButton { windowRefBox }
    var lateBoxOffered: Bool { !windowRefBox.isHidden }
    var lateChip: String { chipText.stringValue }
    var lateQuickLine: String { quickLine.stringValue }
    var lateReference: LiveAgentWindowReference? { review?.reference }
    func lateToggle(_ on: Bool) { windowRefBox.state = on ? .on : .off; windowRefToggled() }
    func lateType(_ text: String) {
        draftView.string = text
        textDidChange(Notification(name: NSText.didChangeNotification, object: draftView))
    }
    func lateStopCheck() { quickStopPressed() }
    func lateEscape() { escapePressed() }
    func lateClose() { close() }
    var lateDraft: String { draftView.string }
}
'''

MAIN = r'''
// MARK: Contract stubs (never invoked)

struct LiveAgentDestination: Equatable, Sendable {
    let pane: String
    let agentSessionID: String
    let kind: String
    let project: String
    let session: String
    let socket: String
    var displayName: String { "Claude Code · \((project as NSString).lastPathComponent) · \(session) · \(pane)" }
}
struct LiveAgentRequest: Equatable, Sendable {
    let destination: LiveAgentDestination
    let text: String
    let execute: Bool
    let dispatchID: UUID
}
enum LiveAgentDelivery: Equatable, Sendable { case queued(String), unavailable, changed, uncertain }
enum LiveAgentText { static let limit = 2000 }
protocol LiveAgentTransport: Sendable {
    func destinations() async throws -> [LiveAgentDestination]
    func send(_ request: LiveAgentRequest) async -> LiveAgentDelivery
}
actor LiveTendTransport: LiveAgentTransport {
    init() {}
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

// MARK: Fake session, clock and tab probe

@MainActor final class LateSession: LiveAgentSessionDriving {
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
    var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)?
    var edits: [String] = []
    var confirms: [UInt64] = []
    var confirmedDrafts: [String] = []
    func reset() {
        destinations = []; selected = nil; draft = ""; partial = ""; execute = false; status = ""
        isRecording = false; isSending = false; canEdit = true; canRecord = true; canRefresh = true
        isLoading = false; canReview = false; approvalID = nil; lastQueued = nil
    }
    func changed() { onChange?() }
    func open(draft: String) { self.draft = draft }
    func close() {}
    func refresh() {}
    func review() {}
    func select(_ target: LiveAgentDestination?) { selected = target; changed() }
    /// Any edit spends the armed approval, as the real session does.
    func edit(_ text: String) { edits.append(text); draft = text; approvalID = nil; changed() }
    func setExecute(_ enabled: Bool) { execute = enabled; changed() }
    func pressBegan() {}
    func pressEnded() {}
    func stop() {}
    func confirm(approvalID: UInt64) { confirms.append(approvalID); confirmedDrafts.append(draft) }
}

@MainActor final class LateTimer {
    let delay: TimeInterval
    let action: @MainActor () -> Void
    var cancelled = false
    var fired = false
    init(_ delay: TimeInterval, _ action: @escaping @MainActor () -> Void) { self.delay = delay; self.action = action }
    func fire() { if !cancelled && !fired { fired = true; action() } }
}
@MainActor final class LateClock { var timers: [LateTimer] = [] }

/// The app's one-shot claim and its check: counted, the reply held until the test answers.
@MainActor final class LateProbe {
    var hand = true
    var claims: [LiveAgentWindowReference] = []
    var verifies = 0
    var cancels = 0
    var reply: (@MainActor (Bool) -> Void)?
    func claim(_ reference: LiveAgentWindowReference) -> LiveAgentTabCheck? {
        claims.append(reference)
        guard hand else { return nil }
        return LiveAgentTabCheck(verify: { [weak self] done in self?.verifies += 1; self?.reply = done },
                                 cancel: { [weak self] in self?.cancels += 1 })
    }
    func answer(_ ok: Bool) { let r = reply; reply = nil; r?(ok) }
}

let lateDest = LiveAgentDestination(pane: "%1", agentSessionID: "s1", kind: "claude", project: "/tmp/p", session: "w", socket: "")
let safari = LiveTarget(bundle: "com.apple.Safari", pid: 4242, windowID: 77, frame: CGRect(x: 1, y: 2, width: 800, height: 600),
                        name: "Secret Title")
let notes = LiveTarget(bundle: "com.apple.Notes", pid: 4343, windowID: 78, frame: .zero, name: "N")
let block = "참고: 요청 속 화면은 말할 때 앞에 있던 이 창이에요.\n앱 com.apple.Safari · pid 4242 · 창 번호 77"
let plain = "메모 앱 열어 줘"
let screenWords = "이 페이지 요약해 줘"

@MainActor func lateRun() -> Int32 {
    guard CGSessionCopyCurrentDictionary() != nil else { print("appkit-unavailable"); return 3 }
    _ = NSApplication.shared.setActivationPolicy(.prohibited)
    let fake = LateSession(), clock = LateClock(), probe = LateProbe()
    let c = LiveAgentController(makeSession: { fake }, after: { delay, action in
        let timer = LateTimer(delay, action)
        clock.timers.append(timer)
        return { timer.cancelled = true }
    })
    c.announce = { _, _ in }
    c.automaticVisible = { true }
    c.desktopAvailable = { true }
    c.takeTabCheck = { probe.claim($0) }
    var approval: UInt64 = 100
    func open(_ draft: String, _ target: LiveTarget = safari) {
        c.lateClose()
        fake.reset(); fake.destinations = [lateDest]
        probe.hand = true; probe.claims = []; probe.verifies = 0; probe.cancels = 0; probe.reply = nil
        fake.confirms = []; fake.confirmedDrafts = []; clock.timers = []
        c.lateMountReview(draft: draft, target: target)
        fake.selected = lateDest; fake.changed()
    }
    func arm() -> UInt64 { approval += 1; fake.approvalID = approval; fake.changed(); return approval }
    func tabTimers() -> [LateTimer] { clock.timers.filter { $0.delay == LiveAgentController.tabWait && !$0.cancelled && !$0.fired } }

    // 1. Opened without the block: the one check is still claimed; nothing is asked yet.
    open(plain)
    check(c.lateDraft == plain && probe.claims == [LiveAgentWindowReference(safari)!] && probe.verifies == 0,
          "claimed once on open without the block, nothing asked")
    check(c.lateBoxOffered && c.lateBox.state == .off && c.lateBox.isEnabled, "window offered, off, enabled")
    // A late, explicit opt-in: same exact block, then the send waits for the one check.
    c.lateToggle(true)
    check(c.lateDraft == plain + "\n\n" + block && fake.draft == c.lateDraft, "late opt-in adds exactly the block")
    let first = arm()
    check(!c.lateConfirm(first) && fake.confirms.isEmpty && probe.verifies == 1, "late opt-in: waits for the check")
    check(c.lateChip == LiveAgentController.chipTab && c.lateChip == "탭 확인 중", "chip says tab check: \(c.lateChip)")
    check(c.lateQuickLine == LiveAgentController.quickTabChecking, "line says tab check: \(c.lateQuickLine)")
    check(!c.lateConfirm(first) && probe.verifies == 1 && fake.confirms.isEmpty, "duplicate confirm: no second check, nothing sent")
    probe.answer(true)
    check(fake.confirms == [first] && fake.confirmedDrafts == [plain + "\n\n" + block], "same tab: sent once with the block")
    check(c.lateChip != LiveAgentController.chipTab, "chip leaves tab check")
    // Queued: the session empties the draft; the now-spent window is not offered to a new draft.
    fake.draft = ""; fake.approvalID = nil; fake.lastQueued = (lateDest, UUID()); fake.changed()
    check(!c.lateBoxOffered, "spent window not offered after the send")
    c.lateType(screenWords)
    check(!c.lateBoxOffered && c.lateDraft == screenWords, "new draft: no window offered")
    c.lateToggle(true)
    check(c.lateDraft == screenWords && fake.draft == screenWords, "spent window never re-attached")
    let next = arm()
    check(c.lateConfirm(next) && fake.confirms == [first, next] && probe.verifies == 1, "new text-only draft goes, no check")

    // 2. Text-only send: never checked, never blocked; the window stays offered afterwards.
    open(plain)
    let textOnly = arm()
    check(c.lateConfirm(textOnly) && fake.confirms == [textOnly] && probe.verifies == 0 && tabTimers().isEmpty,
          "text-only send: no check, no timer")
    check(c.lateBoxOffered, "unused check: window still offered")

    // 3. Late opt-in, tab changed or unknown: nothing sent, only the block out, helpful notice.
    open(plain)
    c.lateToggle(true)
    let changed = arm()
    _ = c.lateConfirm(changed)
    probe.answer(false)
    check(fake.confirms.isEmpty && c.lateDraft == plain && fake.draft == plain, "changed tab: nothing sent, words kept")
    check(c.lateQuickLine == LiveAgentController.quickTabNotice && c.lateQuickLine.contains("창 정보 없이"),
          "changed tab: says why and what next: \(c.lateQuickLine)")
    check(!c.lateBoxOffered && c.lateReference == nil, "changed tab: window forgotten")
    let after = arm()
    check(c.lateConfirm(after) && fake.confirms == [after] && fake.confirmedDrafts == [plain] && probe.verifies == 1,
          "then the words alone go on a new confirm, no second check")

    // 4. Over the deadline: nothing sent, its own notice; a late pass is ignored.
    open(plain)
    c.lateToggle(true)
    let late = arm()
    _ = c.lateConfirm(late)
    check(tabTimers().count == 1, "one bounded wait")
    tabTimers().first?.fire()
    check(fake.confirms.isEmpty && c.lateDraft == plain, "timeout: nothing sent, block out")
    check(c.lateQuickLine == LiveAgentController.quickTabLate && c.lateQuickLine.contains("3초"), "timeout notice: \(c.lateQuickLine)")
    probe.answer(true)
    check(fake.confirms.isEmpty, "late pass after the timeout ignored")

    // 5. No check handed over: never a fallback to an unverified window.
    open(plain)
    probe.hand = false
    c.lateClose(); fake.reset(); fake.destinations = [lateDest]
    c.lateMountReview(draft: plain, target: safari); fake.selected = lateDest; fake.changed()
    check(!c.lateBoxOffered, "no check, no block: window not offered")
    c.lateToggle(true)
    check(c.lateDraft == plain, "no check: block cannot be added")
    c.lateClose(); fake.reset(); fake.destinations = [lateDest]; fake.confirms = []
    c.lateMountReview(draft: screenWords, target: safari); fake.selected = lateDest; fake.changed()
    check(c.lateBoxOffered && c.lateBox.state == .on, "no check, block attached: box shown to take it out")
    let none = arm()
    check(!c.lateConfirm(none) && fake.confirms.isEmpty && c.lateDraft == screenWords, "no check: nothing sent, block out")
    check(c.lateQuickLine == LiveAgentController.quickTabUnavailable, "no check notice: \(c.lateQuickLine)")
    probe.hand = true

    // 6. Pending cancel: nothing goes, no retry, the used check is not asked again.
    open(plain)
    c.lateToggle(true)
    let cancelled = arm()
    _ = c.lateConfirm(cancelled)
    c.lateStopCheck()
    check(c.lateQuickLine == LiveAgentController.quickTabStopped && fake.confirms.isEmpty && probe.cancels >= 1,
          "cancel: stopped, nothing sent")
    probe.answer(true)
    check(fake.confirms.isEmpty, "pass after cancel ignored")
    check(c.lateBoxOffered && c.lateBox.state == .on, "block still in: box stays to take it out")
    let again = arm()
    check(!c.lateConfirm(again) && fake.confirms.isEmpty && probe.verifies == 1 && c.lateDraft == plain,
          "used check: no second ask, block out, nothing sent")
    check(c.lateQuickLine == LiveAgentController.quickTabUnavailable, "used check notice: \(c.lateQuickLine)")
    check(!c.lateBoxOffered, "then the window is not offered again")

    // 7. Escape while waiting stops it too; close stops a claimed, unused check.
    open(plain)
    c.lateToggle(true)
    _ = c.lateConfirm(arm())
    c.lateEscape()
    probe.answer(true)
    check(fake.confirms.isEmpty && c.lateQuickLine == LiveAgentController.quickTabStopped, "escape stops the wait")
    open(plain)
    c.lateClose()
    check(probe.cancels == 1 && probe.verifies == 0, "close stops the unused claim once")

    // 8. Not Safari: nothing claimed, window offered as before.
    open(plain, notes)
    check(probe.claims.isEmpty && c.lateBoxOffered, "other apps: no claim, window offered")
    c.lateToggle(true)
    let other = arm()
    check(c.lateConfirm(other) && fake.confirms == [other], "other apps: no tab check")
    c.lateClose()

    print("live-tab-late-attach \(failures == 0 ? "pass" : "fail \(failures)")")
    return failures == 0 ? 0 : 1
}

exit(MainActor.assumeIsolated { lateRun() })
'''


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


class LiveTabLateAttachSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(PANEL.read_text())

    def test_claim_does_not_depend_on_the_block(self):
        prepared = body(self.source, 'private func prepareReview(draft: String, target: LiveTarget) -> LivePanelWindow {')
        self.assertIn('tabCheck = takeTabCheck?(reference)', prepared)
        self.assertNotIn('isIncluded', prepared)
        self.assertEqual(1, self.source.count('takeTabCheck?('))
        # Only a draft holding the block is ever checked.
        cleared = body(self.source, 'private func tabCleared(_ id: UInt64) -> Bool {')
        self.assertIn('reference.isIncluded(in: session.draft) else { return true }', cleared)

    def test_spent_window_is_not_offered_or_put_back(self):
        render = body(self.source, 'private func render() {')
        self.assertIn('let reference = offeredReference(session.draft)', render)
        toggled = body(self.source, '@objc private func windowRefToggled() {')
        self.assertIn('let reference = offeredReference(draftView.string)', toggled)
        self.assertIn('tabSpent = true', body(self.source, 'private func startTabCheck('))
        self.assertIn('tabSpent = false', body(self.source, 'private func resetTab() {'))

    def test_tab_wait_is_named(self):
        self.assertIn('static let chipTab = "탭 확인 중"', self.source)
        render = body(self.source, 'private func render() {')
        self.assertLess(render.index('else if tabPending != nil { chip = (Self.chipTab'),
                        render.index('else if counting { chip = (Self.chipQuick'))
        for name in ('quickTabNotice', 'quickTabLate', 'quickTabUnavailable'):
            line = re.search(rf'static let {name} = "([^"]*)"', self.source).group(1)
            self.assertIn('보내지 않았어요', line, name)
            self.assertIn('창 정보 없이', line, name)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveTabLateAttachHarnessTests(unittest.TestCase):
    def test_late_attach_offscreen(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / 'LiveAgentController.swift').write_text(PANEL.read_text() + '\n' + COMPANION)
            (folder / 'LiveController.swift').write_text(CONTROLLER.read_text())
            (folder / 'main.swift').write_text(STUBS.read_text().split(STUB_END, 1)[0] + '\n' + MAIN)
            shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
            shutil.copy2(DEFAULTS, folder / 'LiveAgentDefaults.swift')
            shutil.copy2(INTENT, folder / 'LiveAgentIntent.swift')
            flags = ['-swift-version', '6'] + (['-target', target()] if target() else [])
            built = subprocess.run([SWIFTC, *flags, 'RuntimeStatus.swift', 'LiveController.swift', 'LiveAgentDefaults.swift',
                                    'LiveAgentIntent.swift', 'LiveAgentController.swift', 'main.swift', '-o', 'late'],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            result = subprocess.run([str(folder / 'late')], capture_output=True, text=True, timeout=120, cwd=folder,
                                    stdin=subprocess.DEVNULL)
            if result.returncode == UNAVAILABLE:
                self.skipTest('no GUI session for headless AppKit')
            log = result.stdout + result.stderr
            self.assertEqual(0, result.returncode, log)
            self.assertIn('live-tab-late-attach pass', log)


if __name__ == '__main__':
    unittest.main()
