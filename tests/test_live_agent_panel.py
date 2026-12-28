"""Offscreen checks of the Haejo Live agent request panel (test only).

Builds tests/fixtures/live_agent_panel.swift with a temporary copy of
setup/LiveAgentController.swift, the real setup/LiveController.swift and the
stubs from live_controller_check.swift. The session is an injected fake; the
LiveAgentSession contract, LiveTendTransport and DesktopSession are stubs that
never run. Nothing is ordered on screen, the activation policy is .prohibited,
and no speech, Tend, process, connection or event is used.

Set HAEJO_AGENT_PANEL_RENDER_DIR to a new, empty folder to also write PNGs of the
quick-send layouts (including all three quick consents on and a quick task) as
live-agent-quick-<layout>-<width>-<light|dark>.png; the tests pass without it.
"""
from pathlib import Path
import os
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
HARNESS = ROOT / 'tests/fixtures/live_agent_panel.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
DEFAULTS = ROOT / 'setup/LiveAgentDefaults.swift'
INTENT = ROOT / 'setup/LiveAgentIntent.swift'
SWIFTC = shutil.which('swiftc')
MAIN_MARK = '\n// @@ main\n'
STUB_END = '@MainActor func run()'
SCENES = ('loading', 'no-tend', 'unselected', 'question-arming', 'question-armed', 'task-armed', 'recording',
          'recording-empty', 'sending', 'uncertain', 'held', 'long')
REVIEW_SCENES = ('review-save', 'review-summary', 'review-english', 'review-general', 'review-too-long',
                 'review-bad-target')
ANSWER_SCENES = ('answer-completed', 'answer-long', 'answer-dirty', 'answer-pending', 'answer-claimed', 'answer-blocked',
                 'answer-declined', 'answer-failed', 'answer-expired', 'answer-cancelled', 'answer-unknown',
                 'answer-error')
ANSWER_STATES = {
    'pending': '요청을 전달했어요. 아직 답변이 없어요.',
    'claimed': '에이전트가 처리 중이에요.',
    'completed': '에이전트가 보낸 답변',
    'blocked': '에이전트가 진행하지 못했다고 알렸어요.',
    'declined': '에이전트가 요청을 거절했어요.',
    'failed': '에이전트가 실패했다고 알렸어요.',
    'expired': '처리되지 않은 채 요청이 만료됐어요.',
    'cancelled': '요청이 취소됐어요.',
}
QUICK_LAYOUTS = ('pin-none', 'pin-on', 'pin-other', 'countdown', 'countdown-1s', 'stopped',
                 'tasks-on', 'task-countdown', 'task-manual')
# Set this to a new, empty folder to also write live-agent-quick-<layout>-<width>-<light|dark>.png there.
RENDER_ENV = 'HAEJO_AGENT_PANEL_RENDER_DIR'
QUICK_TASKS_ID = 'haejo.agent.quickTasks'
# Representative everyday tasks the harness drives (allowed), and ones it shows never go by themselves.
QUICK_TASK_WORDS = ('메모 앱 열어 줘', 'Open Notes', '설치 문서의 오타를 고쳐 줘', '이 페이지 새로고침해 줘', 'Go to the next tab')
QUICK_TASK_MANUAL = ('다운로드 폴더 열어 줘', '터미널 열어 줘', '이메일 보내 줘', '결제해 줘', 'Delete all files', 'Open Mail')
AVAILABLE_GUARD = 'guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }'
# The panel's own visibility (the app's probe first when set), in either of the two equivalent spellings.
VISIBILITY = (
    'automaticVisible?() ?? (panel?.isVisible == true && panel?.isMiniaturized != true)',
    'if let automaticVisible { return automaticVisible() } guard let panel else { return false } '
    'return panel.isVisible && !panel.isMiniaturized',
)
OVERCLAIMS = ('성공', '검증', '확인됐', '완료됐')
UNAVAILABLE = 3
SCOPE = '확인한 문장만 보내요. 소리나 화면은 보내지 않아요. Tend와 모델 기록에 남을 수 있어요.'
CONFIRM_CHECKED = '@discardableResult private func confirmChecked(_ id: UInt64) -> Bool {'


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def body(source, signature):
    return source.split(signature, 1)[1].split('\n    }\n', 1)[0]


def visibility(source):
    """automaticShown()'s body, whitespace collapsed and a leading return dropped."""
    shown = ' '.join(body(source, 'private func automaticShown() -> Bool {').split())
    return shown[len('return '):] if shown.startswith('return automaticVisible?()') else shown


def show_opening(source):
    """show(draft:)'s first statements: the Live-off guard and the one-shot provenance reset, in either order.

    Returns the rest of the body after them. The reset must happen on every path the body can take: either
    before the guard, or (guard first) right after it while nothing else has run - Live off never reads it.
    """
    # Blank (or comment-only, once comments are stripped) lines carry no statement; drop just those.
    show = '\n'.join(line for line in body(source, 'func show(draft: String) {').split('\n') if line.strip()).strip()
    for opening in (AVAILABLE_GUARD + '\n        nextReleasedSpeech = false\n',
                    'nextReleasedSpeech = false\n        ' + AVAILABLE_GUARD + '\n'):
        if show.startswith(opening):
            return show[len(opening):]
    return None


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


def build(folder):
    companion, main = HARNESS.read_text().split(MAIN_MARK, 1)
    stubs = STUBS.read_text().split(STUB_END, 1)[0]
    (folder / 'LiveAgentController.swift').write_text(PANEL.read_text() + '\n' + companion)
    (folder / 'LiveController.swift').write_text(CONTROLLER.read_text())
    (folder / 'main.swift').write_text(stubs + '\n' + main)
    shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
    # The real preferences (in-memory UserDefaults in the harness) and intent planner.
    shutil.copy2(DEFAULTS, folder / 'LiveAgentDefaults.swift')
    shutil.copy2(INTENT, folder / 'LiveAgentIntent.swift')
    flags = ['-swift-version', '6']
    if target():
        flags += ['-target', target()]
    binary = folder / 'agent_panel'
    built = subprocess.run([SWIFTC, *flags, 'RuntimeStatus.swift', 'LiveController.swift', 'LiveAgentDefaults.swift',
                            'LiveAgentIntent.swift', 'LiveAgentController.swift', 'main.swift', '-o', str(binary)],
                           cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


class LiveAgentPanelSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(PANEL.read_text())

    def test_no_process_network_activation_or_logging(self):
        for forbidden in ('Process(', 'URLSession', 'NSApp.activate', 'activate(ignoringOtherApps', 'activate(options',
                          'NSRunningApplication', 'makeKey', 'makeFirstResponder', 'orderFront(',
                          'NSWorkspace.shared.open', 'print(', 'NSLog', 'os_log', 'Logger(', 'FileHandle', 'write(to',
                          'UserDefaults', 'NSPasteboard.general', 'CGEvent', 'addGlobalMonitor', 'addLocalMonitor',
                          'performClick', 'sendAction', 'keyEquivalent = "'):
            self.assertNotIn(forbidden, self.source, forbidden)
        # Layout constraints are activated; nothing else is (no app or window activation).
        self.assertNotRegex(self.source, r'(?<!NSLayoutConstraint)\.activate\(')

    def test_quick_send_checkbox_help_matches_behavior(self):
        # small(...) sends its fourth argument to VoiceOver help; read each quick box's actual help string.
        self.assertRegex(self.source, r'func small\([^)]*_ help: String\)[^}]*setAccessibilityHelp\(help\)')

        def help_for(box):
            found = re.search(r'small\(' + box + r',\s*#selector\(\w+\),\s*"[^"]*",\s*"([^"]*)"\)', self.source)
            self.assertIsNotNone(found, box)
            return found.group(1)

        save = help_for('quickSaveBox')
        # The save request goes as a task request after 2 seconds, never labelled a question.
        self.assertIn('작업 요청', save)
        self.assertIn('2초', save)
        self.assertNotIn('질문으로', save)
        quick = help_for('quickBox')
        self.assertIn('2초', quick)
        # The save box can send a task request without a click, so quickBox must not say every task request always needs one.
        self.assertNotRegex(quick, r'작업\s*요청[은도]?\s*(늘|항상|언제나|모두|전부)')
        self.assertNotRegex(self.source, r'(?<![\w.])activate\(')

    def test_reshow_keeps_unsent_work(self):
        keeps = body(self.source, 'private func keepsOpen(draft: String) -> Bool {')
        self.assertIn('guard isOpen, panel != nil, session != nil, isBusy || draft.isEmpty else { return false }', keeps)
        for purge in ('session.open(', 'session?.close(', 'clearDraftView(', 'draftView.string ='):
            self.assertNotIn(purge, keeps)
        show = body(self.source, 'func show(draft: String) {')
        self.assertLess(show.index('keepsOpen(draft: draft)'), show.index('prepare(draft: draft)'))
        close = body(self.source, 'func close() {')
        self.assertIn('session?.close()', close)
        self.assertIn('clearDraftView()', close)

    def test_live_switch_keeps_unsent_work(self):
        """.14: a manual switch to Live never silently closes a panel holding words, a countdown or an answer."""
        keep = body(self.source, '@MainActor func keepForLiveSwitch() -> Bool {')
        self.assertIn('guard isOpen, let panel, session != nil, !canAcceptHomeDraft else { return false }', keep)
        # Busy stays as it was: kept, nothing changed before the app's own busy path.
        self.assertLess(keep.index('if isBusy { return true }'), keep.index('liveSwitchNotice = Self.liveSwitchNotice'))
        # A countdown stops only through the existing press path; older notices are not cleared here.
        self.assertIn('if quick != nil { userActivity() }', keep)
        self.assertEqual(1, keep.count('userActivity()'))
        # Only an already visible panel comes forward; never activation, key, dialogs or discarding.
        self.assertIn('if panel.isVisible { panel.orderFrontRegardless() }', keep)
        for forbidden in ('close()', 'clearDraftView(', 'draftView.string =', 'unmarkText', 'dropAnswer(', 'answerTask',
                          'session?.', 'confirm', 'endQuick(nil)', 'quickNotice = nil', 'NSAlert', 'makeKey', 'activate',
                          'preferences', 'NSUserNotification', 'UNUserNotification'):
            self.assertNotIn(forbidden, keep, forbidden)
        notice = re.search(r'static let liveSwitchNotice = "([^"]+)"', self.source).group(1)
        self.assertIn('라이브로 바꾸려면 이 패널을 먼저 닫아 주세요.', notice)
        self.assertLessEqual(len(notice), 60)
        for claim in OVERCLAIMS + ('보냈',):
            self.assertNotIn(claim, notice)
        # Shown in the existing quick line (no new row), after any quick notice, never replacing the status.
        line = body(self.source, 'private func idleQuickLine() -> String {')
        self.assertIn('[quickNotice, liveSwitchNotice].compactMap { $0 }.joined(separator: " ")', line)
        self.assertIn('guard let plan = quick else { return idleQuickLine() }',
                      body(self.source, 'private func quickLineText() -> String {'))
        self.assertIn('[quickNotice ?? "", liveSwitchNotice ?? ""].filter { !$0.isEmpty }.joined(separator: " ")',
                      body(self.source, 'private func quickAnnouncement() -> String {'))
        self.assertNotIn('liveSwitchNotice', body(self.source, 'private func render() {'))
        # Cleared by the next activity, each open and close; it never blocks a home draft by itself.
        self.assertIn('liveSwitchNotice = nil', body(self.source, '@discardableResult private func userActivity() -> Bool {'))
        for signature in ('func close() {', 'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {'):
            self.assertIn('liveSwitchNotice = nil', body(self.source, signature), signature)
        self.assertNotIn('liveSwitchNotice', body(self.source, 'var canAcceptHomeDraft: Bool {'))
        harness = code(HARNESS.read_text())
        self.assertIn('liveSwitchRun(rig, sent: sent)', harness)
        for case in ('blank idle: switch goes on', 'typed words: kept', 'composition: kept', 'countdown: stopped, nothing sent',
                     'answer: kept, check not cancelled', 'explicit close still discards', 'recording: kept as before'):
            self.assertIn(case, harness)

    def test_review_is_pointer_only_and_not_a_send(self):
        review = body(self.source, '@objc private func reviewPressed() {')
        self.assertIn('session.canReview', review)
        self.assertIn('session.review()', review)
        self.assertNotIn('confirm(', review)
        self.assertIn('reviewButton.refusesFirstResponder = true', self.source)
        self.assertIn('static let reviewTitle = "다시 검토"', self.source)
        self.assertNotIn('reviewButton', body(self.source, 'private func syncKeyTraversal(panelKey: Bool) {'))

    def test_real_dependencies_and_guard(self):
        init = body(self.source, 'override init() {')
        self.assertIn('let transport = LiveTendTransport()', init)
        self.assertIn('transport.preferCandidate = { LiveAgentDefaults.prefers($0, $1) }', init)
        self.assertRegex(init, r'LiveAgentSession\(speech: LiveSpeech\(\), transport: transport,\s+'
                               r'available: \{ DesktopSession\.current\(\) == \.available \}\)')
        self.assertLess(init.index('transport.preferCandidate'), init.index('LiveAgentSession('))
        self.assertIn('override init()', self.source)
        conformance = self.source.split('extension LiveAgentSession: LiveAgentSessionDriving {', 1)[1].split('\n}\n', 1)[0]
        self.assertEqual(['pinnedMatch = pinned', 'onAcceptedSpeech = accepted', 'onFreshSpeech = fresh'],
                         re.findall(r'^\s+(\w+ = \w+)$', conformance, re.M))
        # Sessions without the hooks get nothing installed.
        default = self.source.split('extension LiveAgentSessionDriving {', 1)[1].split('\n}\n', 1)[0]
        self.assertRegex(default, r'func installAutomation\([^{]*\) \{\}')
        show = body(self.source, 'func show(draft: String) {')
        # The public Live-off guard comes before anything the open does (only the provenance reset may precede it).
        rest = show_opening(self.source)
        self.assertIsNotNone(rest, show[:300])
        self.assertTrue(rest.strip().startswith('userActivity()'), rest[:200])
        self.assertEqual(1, show.count('LiveController.isAvailable('))
        self.assertIn('panel.orderFrontRegardless()', show)

    def test_send_is_pointer_only_and_bound(self):
        self.assertIn('LiveConfirmControl(title: LiveAgentController.questionTitle', self.source)
        self.assertEqual(1, self.source.count('session.confirm(approvalID:'))
        send = body(self.source, 'private func sendClicked() {')
        self.assertIn('event.type == .leftMouseUp, event.window === panel', send)
        self.assertIn('sendControl.boundKey == id', send)
        self.assertIn('guard draftView.string == session.draft', send)
        self.assertLess(send.index('hasMarkedText'), send.index('confirmChecked(id)'))
        # The click wins over a countdown: it ends first and never sends afterwards.
        self.assertLess(send.index('endQuick(nil)'), send.index('confirmChecked(id)'))
        # The one confirm, shared by a click and a finished countdown, checks the same things.
        checked = body(self.source, CONFIRM_CHECKED)
        for guard in ('isOpen', '!draftView.hasMarkedText()', 'draftView.string == session.draft',
                      'session.approvalID == id', 'sendControl.boundKey == id', 'guard windowStillShown()'):
            self.assertIn(guard, checked)
        self.assertLess(checked.index('guard windowStillShown()'), checked.index('session.confirm(approvalID: id)'))
        # It reports whether it handed the request over: every refusal is false, true only after the confirm.
        self.assertEqual(2, checked.count('else { return false }'))
        self.assertEqual(1, checked.count('return true'))
        self.assertNotIn('return\n', checked)
        self.assertLess(checked.index('session.confirm(approvalID: id)'), checked.index('return true'))
        self.assertEqual(2, len(re.findall(r'confirmChecked\(id\)', self.source)))   # the click and the countdown
        # Nothing synthesizes a click or calls the send action.
        self.assertNotIn('sendClicked()', self.source.replace('private func sendClicked()', '')
                         .replace('self?.sendClicked()', ''))
        render = body(self.source, 'private func render() {')
        self.assertLess(render.index('sendControl.bind(armed)'), render.index('sendControl.isEnabled = armed != nil'))
        self.assertIn('static let questionTitle = "질문 보내기"', self.source)
        self.assertIn('static let taskTitle = "작업 요청"', self.source)

    def test_scope_note_and_unselected_default(self):
        self.assertIn(f'static let scopeText = "{SCOPE}"', self.source)
        self.assertIn('static let unselectedTitle = "에이전트 고르기"', self.source)
        self.assertIn('static let loadingTitle = "에이전트 찾는 중…"', self.source)
        self.assertIn('static let noneFoundTitle = "찾은 에이전트 없음"', self.source)
        self.assertNotIn('찾지 못했어요', self.source)
        for promise in ('문장만', '소리나 화면은 보내지 않아요', 'Tend와 모델'):
            self.assertIn(promise, SCOPE)

    def test_draft_is_plain_text(self):
        plain = body(self.source, 'func configurePlain() {')
        for setting in ('isRichText = false', 'importsGraphics = false', 'isContinuousSpellCheckingEnabled = false',
                        'isGrammarCheckingEnabled = false', 'isAutomaticSpellingCorrectionEnabled = false',
                        'isAutomaticTextReplacementEnabled = false', 'isAutomaticLinkDetectionEnabled = false',
                        'isAutomaticDataDetectionEnabled = false', 'isAutomaticTextCompletionEnabled = false',
                        'enabledTextCheckingTypes = 0', 'inlinePredictionType = .no',
                        'writingToolsBehavior = NSWritingToolsBehavior.none', 'usesFindBar = false'):
            self.assertIn(setting, plain)
        self.assertIn('returnType: NSPasteboard.PasteboardType?) -> Any? { nil }', self.source)

    def test_watchers_and_idle(self):
        self.assertIn('static let idleLimit: TimeInterval = 180', self.source)
        watchers = body(self.source, 'private func installWatchers() {')
        for name in ('willSleepNotification', 'screensDidSleepNotification', 'sessionDidResignActiveNotification',
                     '"com.apple.screenIsLocked"', 'HaejoRuntimeStatus.stopAll'):
            self.assertIn(name, watchers)

    def test_harness_stays_offscreen(self):
        harness = code(HARNESS.read_text())
        for forbidden in ('orderFront', 'makeKey', '.run()', 'activate(', '.show(', 'NSScreen', 'AVAudio', 'SFSpeech',
                          'addGlobalMonitor', 'addLocalMonitor', 'Process(', 'NSWorkspace', 'URLSession', 'NSEvent',
                          'mouseDown', 'mouseUp', 'performClick', 'sendAction', 'LiveAgentController()',
                          'LiveSpeech()', 'LiveTendTransport()', 'DistributedNotificationCenter'):
            self.assertNotIn(forbidden, harness, forbidden)
        for required in ('.prohibited', 'cacheDisplay', 'CGSessionCopyCurrentDictionary', 'isVisible'):
            self.assertIn(required, harness)
        self.assertEqual(1, HARNESS.read_text().count(MAIN_MARK))
        self.assertIn(STUB_END, STUBS.read_text())

    def test_scene_list_matches_harness(self):
        names = re.findall(r'(?<!Review)AgentScene\(name: "([^"]+)"', code(HARNESS.read_text()))
        self.assertEqual(list(SCENES), names)
        reviews = re.findall(r'AgentReviewScene\(name: "([^"]+)"', code(HARNESS.read_text()))
        self.assertEqual(list(REVIEW_SCENES), reviews)
        layouts = code(HARNESS.read_text()).split('let layouts:', 1)[1].split('\n    ]\n', 1)[0]
        self.assertEqual(list(QUICK_LAYOUTS), re.findall(r'\("([\w-]+)", \{', layouts))

    def test_review_entry_reviews_only(self):
        review = body(self.source, 'func showReview(draft: String, target: LiveTarget) {')
        # The one-shot provenance is taken and cleared first, whatever happens next.
        self.assertTrue(review.strip().startswith(
            'let released = nextReleasedSpeech\n        nextReleasedSpeech = false\n'
            '        guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }'))
        self.assertLess(review.index('keepsOpen(draft: draft)'), review.index('prepareReview(draft: draft, target: target)'))
        self.assertIn('panel.orderFrontRegardless()', review)
        # A quick send may only start after a fresh open is on screen, and only for released speech.
        self.assertIn('if released { quickStart(spoken: draft, origin: .live) }', review)
        self.assertLess(review.rindex('panel.orderFrontRegardless()'), review.index('quickStart('))
        self.assertEqual(1, review.count('quickStart('))
        show = body(self.source, 'func show(draft: String) {')
        # The direct path clears the one-shot provenance with its guard and never starts a quick send.
        self.assertIsNotNone(show_opening(self.source), show[:300])
        self.assertEqual(1, show.count('nextReleasedSpeech = false'))
        self.assertNotIn('quickStart(', show)
        prepared = body(self.source, 'private func prepareReview(draft: String, target: LiveTarget) -> LivePanelWindow {')
        self.assertIn('suggestMode(draft, newRequest: true)', prepared)
        toggled = body(self.source, '@objc private func windowRefToggled() {')
        for part in (review, prepared, toggled):
            for forbidden in ('confirm(', 'setExecute(', 'select(', 'review()', 'executeBox.state ='):
                self.assertNotIn(forbidden, part)
        self.assertIn('session.canEdit', toggled)
        self.assertIn('pushDraft()', toggled)
        # Only bundle, pid and window number leave the target; never its name, frame or pixels.
        reference = self.source.split('struct LiveAgentWindowReference: Equatable {', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('LiveTargetPicker.isCanonicalBundle(target.bundle), target.pid > 0, target.windowID > 0', reference)
        for leak in ('target.name', 'target.frame', '.name', '.frame', 'CGWindowListCreateImage', 'kCGWindowName'):
            self.assertNotIn(leak, reference)
        self.assertNotRegex(self.source, r'target\.(name|frame)\b')
        # The draft is extended only within the send limit, never cut.
        drafted = body(self.source, 'static func reviewDraft(_ draft: String, reference: LiveAgentWindowReference?) -> String {')
        self.assertIn('<= LiveAgentText.limit ? joined : draft', drafted)
        for cut in ('prefix(', 'suffix(', 'dropLast', 'dropFirst'):
            self.assertNotIn(cut, drafted)
        # Direct show stays the plain path: no review state carried into it.
        self.assertIn('private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {', self.source)
        self.assertIn('review = nil', body(self.source, 'func close() {'))

    def test_review_guidance_names_existing_controls(self):
        for name in ('guideAction', 'guideReading', 'guideEither', 'guideExecuteOn'):
            line = re.search(rf'static let {name} = "([^"]+)"', self.source)
            self.assertIsNotNone(line, name)
            self.assertTrue('작업 실행 요청' in line.group(1) or '질문 보내기' in line.group(1), name)
        self.assertIn('‘작업 실행 요청’', re.search(r'static let guideAction = "([^"]+)"', self.source).group(1))
        self.assertIn('‘질문 보내기’', re.search(r'static let guideReading = "([^"]+)"', self.source).group(1))

    def test_review_guidance_is_short_and_does_not_repeat_the_mode_warning(self):
        self.assertIn('static let guideAction = "버튼을 누르려면 ‘작업 실행 요청’을 켜세요."', self.source)
        self.assertIn('static let guideReading = "요약이나 설명은 ‘질문 보내기’로 요청할 수 있어요."', self.source)
        for name in ('guideAction', 'guideReading', 'guideEither', 'guideExecuteOn'):
            line = re.search(rf'static let {name} = "([^"]+)"', self.source).group(1)
            self.assertLessEqual(len(line), 45, name)
            # The mode note already says what a work request may do; the guide never repeats it.
            for repeat in ('파일', '명령', '직접 해요', '켜져 있어요'):
                self.assertNotIn(repeat, line, name)
        # The work request warning itself stays on the option note.
        self.assertIn('"작업 요청으로 보냅니다. 에이전트가 파일을 고치거나 명령을 실행할 수 있어요."', self.source)
        # The window block text is not changed here.
        self.assertIn('"참고: 요청 속 화면은 말할 때 앞에 있던 이 창이에요.\\n앱 \\(bundle) · pid \\(pid) · 창 번호 \\(windowID)"',
                      self.source)


class LiveAgentAnswerSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(PANEL.read_text())

    def test_api_and_protocol_receipt(self):
        self.assertIn('var lookupAnswer: (@MainActor (LiveAgentDestination, UUID) async -> (state: String, body: String)?)?',
                      self.source)
        protocol = self.source.split('@MainActor protocol LiveAgentSessionDriving: AnyObject {', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)? { get }', protocol)
        default = self.source.split('extension LiveAgentSessionDriving {', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)? { nil }', default)
        # The fake declares the exact type, so it is the witness rather than the default.
        harness = code(HARNESS.read_text())
        self.assertIn('var lastQueued: (destination: LiveAgentDestination, dispatchID: UUID)?', harness)
        self.assertIn('final class BareAgentSession: LiveAgentSessionDriving', harness)

    def test_lookup_is_one_press_for_this_receipt_only(self):
        self.assertEqual(1, len(re.findall(r'\blookup\(', self.source)))
        uses = re.findall(r'lookupAnswer[^\n]*', self.source)
        # Declaration, render's availability, the press, the automatic start and the automatic lookup.
        self.assertEqual(5, len(uses), uses)
        pressed = body(self.source, '@objc private func answerPressed() {')
        for guard in ('isKeyRepeat(NSApp.currentEvent)', 'let lookup = lookupAnswer', 'let receipt = currentReceipt(session)',
                      'session.selected == receipt.destination', '!session.isRecording', '!session.isSending',
                      'answerPhase != .checking', 'answerTask == nil', 'desktopAvailable()',
                      'startLookup(lookup, receipt: receipt, generation: answerGeneration, automatic: false)'):
            self.assertIn(guard, pressed)
        self.assertLess(pressed.index('desktopAvailable()'), pressed.index('startLookup('))
        self.assertLess(pressed.index('dropAnswer()'), pressed.index('startLookup('))
        for forbidden in ('confirm(', '.edit(', 'draftView', 'after(', 'repeat', 'while'):
            self.assertNotIn(forbidden, pressed)
        # The one lookup call: one task, landing only while its generation holds.
        start = body(self.source, 'private func startLookup(')
        for step in ('answerTask = Task { @MainActor [weak self] in',
                     'guard !Task.isCancelled, self?.answerGeneration == generation', 'await lookup(destination, dispatchID)',
                     'automatic: automatic'):
            self.assertIn(step, start)
        self.assertEqual(3, len(re.findall(r'startLookup\(', self.source)))   # definition, press, automatic lookup
        for forbidden in ('confirm(', '.edit(', 'draftView', 'after('):
            self.assertNotIn(forbidden, start)
        receipt = body(self.source, 'private func currentReceipt(_ session: any LiveAgentSessionDriving) -> LiveAgentQueuedReceipt? {')
        self.assertIn('session.lastQueued, queued.dispatchID != openedReceipt', receipt)
        prepare = body(self.source, 'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {')
        self.assertLess(prepare.index('session.open(draft: draft)'), prepare.index('openedReceipt = session.lastQueued?.dispatchID'))
        self.assertIn('answerButton.refusesFirstResponder = true', self.source)
        self.assertNotIn('answerButton', body(self.source, 'private func syncKeyTraversal(panelKey: Bool) {'))

    def test_polling_is_opt_in_bounded_and_scheduled_only(self):
        for forbidden in ('Timer', 'asyncAfter', 'Task.sleep(for: .seconds(1', 'DispatchQueue'):
            self.assertNotIn(forbidden, self.source)
        # Only the idle close, bounded pin wait, the countdown's end and its one visible tick at half
        # the delay (the end stays at quickDelay in total), plus answer backoff and its deadline.
        self.assertIn('cancelQuick = after(Self.pinWait)', self.source)
        self.assertRegex(self.source, r'after\(quickDelay[^)]*\) \{[^{}]*fireQuick\(token\)')
        self.assertEqual(2, self.source.count('fireQuick('))   # the declaration and the one scheduled end
        scheduled = sorted(re.findall(r'(?<![\w.])after\(([^)]*)\)', self.source))
        quick = [arg for arg in scheduled if arg.startswith('quickDelay')]
        self.assertEqual(['Self.autoBudget', 'Self.idleLimit', 'Self.pinWait', 'Self.tabWait', 'delay'],
                         [arg for arg in scheduled if arg not in quick])
        # The Safari tab check's one timeout: bounded, scheduled only where a check starts, tied to that
        # check's serial (a stale fire does nothing) and cancelled wherever the check ends.
        self.assertIn('static let tabWait: TimeInterval = 3', self.source)
        self.assertEqual(1, self.source.count('after(Self.tabWait)'))
        start_tab = body(self.source, 'private func startTabCheck(')
        self.assertIn('tabTimeout = after(Self.tabWait) { [weak self] in self?.tabReplied(false, serial: serial) }',
                      start_tab)
        self.assertLess(start_tab.index('tabSerial &+= 1'), start_tab.index('after(Self.tabWait)'))
        self.assertEqual(1, self.source.count('tabTimeout = after('))
        replied = body(self.source, 'private func tabReplied(_ ok: Bool, serial: UInt64) {')
        self.assertTrue(replied.strip().startswith(
            'guard let pending = tabPending, pending.serial == serial else { return }'))
        self.assertIn('tabTimeout?(); tabTimeout = nil', replied)
        self.assertIn('tabTimeout?(); tabTimeout = nil', body(self.source, 'private func stopTabCheck() -> Bool {'))
        self.assertIn('quickDelay / 2', quick)
        self.assertLessEqual(len(quick), 2, quick)
        for arg in quick:
            self.assertIn(arg, ('quickDelay', 'quickDelay / 2', 'quickDelay - quickDelay / 2'), quick)
        self.assertIn('cancelIdle = after(Self.idleLimit)', self.source)
        self.assertIn('autoDeadline = after(Self.autoBudget)', self.source)
        self.assertIn('autoNext = after(delay)', self.source)
        self.assertEqual(1, self.source.count('Task.sleep'))
        # Off unless the app turns it on; one place starts a run, gated by that flag.
        self.assertIn('var enableAutomaticAnswers = false', self.source)
        self.assertEqual(1, self.source.count('autoRunning = true'))
        start = body(self.source, 'private func startAutomatic(')
        self.assertTrue(start.split('{', 1)[1].strip().startswith(
            'guard enableAutomaticAnswers, !opening, isOpen, lookupAnswer != nil'))
        # Bounds: fast first wait, then 1 s growing to at most 4 s, all within two minutes.
        self.assertIn('static let autoBudget: TimeInterval = 120', self.source)
        delays = self.source.split('static let autoDelays: [TimeInterval] = {', 1)[1].split('}()', 1)[0]
        for part in ('[0.4]', 'var next: TimeInterval = 1', 'while total + next <= 120', 'next = min(4, next * 1.5)'):
            self.assertIn(part, delays)
        schedule = body(self.source, 'private func scheduleAutomatic(_ generation: UInt64) {')
        for part in ('guard autoRunning, generation == answerGeneration, autoNext == nil',
                     'guard autoRequests < Self.autoRequestLimit else { spendAutomatic(); return }',
                     'guard autoStep < Self.autoDelays.count else { spendAutomatic(); return }',
                     'self.autoTick == tick, self.autoNext != nil'):
            self.assertIn(part, schedule)
        # One callback identity per scheduled wait, bumped only where a wait is scheduled.
        self.assertEqual(1, self.source.count('autoTick &+= 1'))
        self.assertLess(schedule.index('autoTick &+= 1'), schedule.index('autoNext = after(delay)'))
        expired = body(self.source, 'private func automaticExpired(_ generation: UInt64) {')
        for part in ('answerTask?.cancel()', 'answerGeneration &+= 1', 'spendAutomatic()'):
            self.assertIn(part, expired)
        self.assertIn('static let autoFailureLimit = 3', self.source)
        self.assertIn('if autoFailures >= Self.autoFailureLimit {', self.source)
        ended = body(self.source, 'private func endAutomatic(spent: Bool = false) {')
        for part in ('autoNext?(); autoNext = nil', 'autoDeadline?(); autoDeadline = nil', 'autoRunning = false'):
            self.assertIn(part, ended)

    def test_automatic_answers_are_read_only_and_foreground(self):
        self.assertIn(visibility(self.source), VISIBILITY)
        start = body(self.source, 'private func startAutomatic(')
        for guard in ('autoFor != receipt.dispatchID', '!session.isSending', 'answerPhase == .none', 'answerTask == nil',
                      '!autoRunning', 'session.selected == receipt.destination', '!session.isRecording',
                      'session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty', 'automaticShown(), desktopAvailable()'):
            self.assertIn(guard, start)
        # Each receipt is considered once, before the checks that would leave it manual.
        self.assertLess(start.index('autoFor = receipt.dispatchID'), start.index('automaticShown()'))
        lookup = body(self.source, 'private func automaticLookup(_ generation: UInt64) {')
        for guard in ('guard autoRunning else { return }', 'let lookup = lookupAnswer', 'answerTask == nil',
                      'receipt.dispatchID == answerFor', 'session.selected == receipt.destination', '!session.isRecording',
                      '!session.isSending', 'automaticShown()', 'desktopAvailable()'):
            self.assertIn(guard, lookup)
        arrived = body(self.source, 'private func answerArrived(')
        self.assertIn('!automatic || (autoRunning && automaticShown())', arrived)
        # No body before the agent's last word; a final or unknown state ends the run.
        self.assertIn('let reply = automatic && !Self.isFinal(state) ? "" : Self.answerBody(result.body)', arrived)
        self.assertIn('if Self.isWaiting(state) { autoAttached = true; scheduleAutomatic(generation) } else { endAutomatic() }',
                      arrived)
        self.assertIn('static func isWaiting(_ state: String) -> Bool { state == "pending" || state == "claimed" }',
                      self.source)
        # Nothing automatic sends, edits, chooses or speaks the reply.
        for signature in ('private func startAutomatic(', 'private func scheduleAutomatic(_ generation: UInt64) {',
                          'private func automaticLookup(_ generation: UInt64) {',
                          'private func automaticExpired(_ generation: UInt64) {', 'private func spendAutomatic() {',
                          'private func endAutomatic(spent: Bool = false) {'):
            part = body(self.source, signature)
            for forbidden in ('confirm(', '.edit(', 'select(', 'setExecute(', 'draftView', 'announce(', 'answerView'):
                self.assertNotIn(forbidden, part, signature)
        # The person's own actions end a run.
        self.assertIn('endAutomatic()', body(self.source, 'private func dropAnswer() {'))
        self.assertIn('if autoRunning { dropAnswer() }', body(self.source, 'private func holdPressed() {'))
        render = body(self.source, 'private func render() {')
        self.assertIn('else if autoRunning && !automaticShown() { dropAnswer() }', render)
        self.assertLess(render.index('dropAnswer()'), render.index('startAutomatic(session, receipt: receipt)'))
        self.assertIn('answerButton.isEnabled = checkable && answerPhase != .checking && answerTask == nil', render)
        prepare = body(self.source, 'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {')
        self.assertLess(prepare.index('opening = true'), prepare.index('session.open(draft: draft)'))
        self.assertLess(prepare.index('openedReceipt = session.lastQueued?.dispatchID'), prepare.index('opening = false'))
        # Progress lines: short Korean, the agent's state only, never a verified result.
        status = body(self.source, 'static func automaticStatus(_ phase: AnswerPhase, waiting: Bool) -> String {')
        lines = re.findall(r'"([^"]*)"', status.replace('"pending"', '').replace('"claimed"', ''))
        self.assertEqual(5, len(lines), lines)
        for line in lines:
            self.assertLessEqual(len(line), 40, line)
            self.assertNotRegex(line, r'대요|다고 해요|[:;]', line)
            for claim in OVERCLAIMS:
                self.assertNotIn(claim, line)
        self.assertIn('default: return answerStatus(phase)', status)

    def test_tend_wait_is_optional_bounded_and_automatic_only(self):
        self.assertIn('var waitForAnswer: (@MainActor (LiveAgentDestination, UUID) async -> (state: String, body: String)?)?',
                      self.source)
        uses = re.findall(r'waitForAnswer[^\n]*', self.source)
        # Declaration, the run's start, the run's lookup (two) and the one predicate.
        self.assertEqual(5, len(uses), uses)
        self.assertIn('autoWaits = waitForAnswer != nil', body(self.source, 'private func startAutomatic('))
        self.assertIn('private func usesWait() -> Bool { autoWaits && autoAttached && waitForAnswer != nil }', self.source)
        # Never on a press: the press only peeks, and render's availability does not depend on the wait.
        pressed = body(self.source, '@objc private func answerPressed() {')
        self.assertNotIn('waitForAnswer', pressed)
        self.assertNotIn('waited', pressed)
        self.assertNotIn('waitForAnswer', body(self.source, 'private func render() {'))
        # Bounds: a short gap between waits, and a hard cap on every automatic request together.
        self.assertIn('static let autoWaitGap: TimeInterval = 0.15', self.source)
        limit = int(re.search(r'static let autoRequestLimit = (\d+)', self.source).group(1))
        self.assertTrue(55 <= limit <= 60, limit)
        schedule = body(self.source, 'private func scheduleAutomatic(_ generation: UInt64) {')
        self.assertIn('if usesWait() {\n            delay = Self.autoWaitGap', schedule)
        self.assertLess(schedule.index('Self.autoRequestLimit'), schedule.index('after(delay)'))
        # The wait's gap does not use up the sparse schedule: the fallback resumes where the peeks left off.
        self.assertLess(schedule.index('} else {'), schedule.index('autoStep += 1'))
        lookup = body(self.source, 'private func automaticLookup(_ generation: UInt64) {')
        self.assertIn('guard autoRequests < Self.autoRequestLimit else { spendAutomatic(); render(); return }', lookup)
        self.assertIn('if waitForAnswer == nil { autoWaits = false }', lookup)
        self.assertIn('let wait = usesWait() ? waitForAnswer : nil', lookup)
        self.assertIn('startLookup(wait ?? lookup, receipt: receipt, generation: generation, automatic: true, waited: wait != nil)',
                      lookup)
        # Every guard runs before a wait is started, the same as for a peek.
        for guard in ('guard autoRunning else { return }', 'answerTask == nil', 'automaticShown()', 'desktopAvailable()'):
            self.assertLess(lookup.index(guard), lookup.index('startLookup('))
        self.assertEqual(1, self.source.count('autoRequests += 1'))
        self.assertLess(lookup.index('autoRequests += 1'), lookup.index('startLookup('))
        # Unreadable wait: this receipt goes back to peeks for good; nothing is shown from it.
        arrived = body(self.source, 'private func answerArrived(')
        fallback = arrived.split('} else if automatic && waited {', 1)[1].split('} else if automatic {', 1)[0]
        self.assertEqual('autoWaits = false\n            scheduleAutomatic(generation)', code(fallback).strip())
        # One reset to peeks on this path; the stored flag starts off, and only the run's start turns it on.
        self.assertEqual(1, self.source.count('private var autoWaits = false\n'))
        self.assertEqual(1, len(re.findall(r'^\s+autoWaits = false$', self.source, re.M)))
        self.assertEqual(1, len(re.findall(r'autoWaits = (?!false)', self.source)))
        self.assertEqual(1, self.source.count('autoAttached = true'))
        # The wait's result lands through the same generation guard as a peek.
        start = body(self.source, 'private func startLookup(')
        self.assertIn('automatic: automatic, waited: waited', start)
        for forbidden in ('confirm(', '.edit(', 'select(', 'setExecute(', 'draftView', 'announce(', 'answerView'):
            self.assertNotIn(forbidden, lookup)
            self.assertNotIn(forbidden, schedule)

    def test_stale_results_are_dropped(self):
        arrived = body(self.source, 'private func answerArrived(')
        for guard in ('generation == answerGeneration', 'isOpen', 'answerPhase == .checking',
                      'receipt.dispatchID == dispatchID', 'receipt.destination == destination',
                      'session.selected == destination', '!session.isRecording', '!session.isSending',
                      'session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty', 'desktopAvailable()'):
            self.assertIn(guard, arrived)
        drop = body(self.source, 'private func dropAnswer() {')
        for step in ('answerTask?.cancel()', 'answerGeneration &+= 1', 'answerPhase = .none', 'answerFor = nil'):
            self.assertIn(step, drop)
        for signature in ('func close() {', 'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {',
                          '@objc private func stopPressed() {', 'private func runtimeStop() {', CONFIRM_CHECKED):
            self.assertIn('dropAnswer()', body(self.source, signature), signature)
        # Every send (a click or a countdown) goes through the one checked confirm, which drops the answer first.
        send = body(self.source, CONFIRM_CHECKED)
        self.assertLess(send.index('dropAnswer()'), send.index('session.confirm('))
        render = body(self.source, 'private func render() {')
        self.assertIn('if !checkable || receipt?.dispatchID != answerFor || newDraft { dropAnswer() }', render)
        self.assertIn('openedReceipt = nil', body(self.source, 'func close() {'))

    def test_reply_is_plain_text_never_draft_never_announced(self):
        view = self.source.split('final class LiveAgentAnswerView: NSTextView {', 1)[1].split('\n}\n', 1)[0]
        for setting in ('isEditable = false', 'isSelectable = true', 'isRichText = false', 'importsGraphics = false',
                        'isAutomaticLinkDetectionEnabled = false', 'isAutomaticDataDetectionEnabled = false',
                        'displaysLinkToolTips = false', 'enabledTextCheckingTypes = 0', 'allowsUndo = false',
                        'writingToolsBehavior = NSWritingToolsBehavior.none',
                        'returnType: NSPasteboard.PasteboardType?) -> Any? { nil }'):
            self.assertIn(setting, view)
        menu = re.findall(r'addItem\(withTitle: "([^"]+)"', view)
        self.assertEqual(['복사하기', '모두 선택'], menu)
        for forbidden in ('attributedString', 'NSAttributedString(html', 'NSAttributedString(markdown', '.link',
                          'NSDataDetector', 'NSPasteboard', 'writeObjects', 'setString('):
            self.assertNotIn(forbidden, self.source.replace('returnType: NSPasteboard.PasteboardType?', '')
                             .replace('forSendType sendType: NSPasteboard.PasteboardType?', ''))
        # The reply only ever lands in its own view.
        self.assertEqual(['reply', '""'], re.findall(r'answerView\.string = (\S+)', self.source))
        self.assertEqual(1, self.source.count('session.edit('))
        self.assertNotRegex(self.source, r'draftView\.string = [^\n]*(reply|answer|result)')
        self.assertNotRegex(self.source, r'edit\([^\n]*(reply|answer|result)')
        # Announcements: the status line and the answer state line, never the reply.
        self.assertEqual(['status', 'quickSpoken', 'answerStatus'], re.findall(r'announce\((\w+), panel\)', self.source))
        # Every announcement, listed: the three lines above and the fixed window notice; nothing else is spoken.
        self.assertEqual(['status', 'quickSpoken', 'answerStatus', 'Self.windowGoneNotice'],
                         re.findall(r'announce\(([^,()]+), panel\)', self.source))
        self.assertEqual(4, len(re.findall(r'(?<![\w.])announce\(', self.source)))
        # The quick line spoken is built only from the countdown plan or its fixed notices, never the reply.
        self.assertIn('let quickSpoken = quickAnnouncement()', self.source)
        spoken = body(self.source, 'private func quickAnnouncement() -> String {')
        self.assertIn('quickNotice ?? ""', spoken)
        self.assertIn('Self.quickHintText', spoken)
        quick_line = body(self.source, 'private func quickText(_ plan: QuickPlan, halfway: Bool) -> String {')
        for part in (spoken, quick_line):
            for leak in ('answer', 'reply', 'body', 'draft', 'result', 'status'):
                self.assertNotIn(leak, part.lower())
        # A quick notice is only ever one of the fixed quick lines.
        for notice in re.findall(r'quickNotice = ([^\n}]+)', self.source):
            self.assertRegex(notice.strip(), r'^(nil|notice|Self\.quick\w+)$', notice)
        for notice in re.findall(r'endQuick\(([^)]*)\)', self.source):
            self.assertRegex(notice, r'^(nil|_ notice: String\?|problem|Self\.quick\w+|gone \? nil : Self\.quick\w+)$',
                             notice)
        problem = body(self.source, 'private func quickProblem(_ plan: QuickPlan) -> String? {')
        for value in re.findall(r'return ([^\n}]+)', problem):
            self.assertRegex(value.strip(), r'^(nil|Self\.quick\w+|plan\.target == nil && session\.isLoading \? nil : '
                                            r'Self\.quick\w+)$', value)
        body_text = body(self.source, 'static func answerBody(_ raw: String) -> String {')
        for part in ('CharacterSet.controlCharacters', 'answerLimit', 'answerCut'):
            self.assertIn(part, body_text)

    def test_states_are_agent_reports_in_korean(self):
        status = body(self.source, 'static func answerStatus(_ phase: AnswerPhase) -> String {')
        for state, line in ANSWER_STATES.items():
            self.assertIn(f'case "{state}": return "{line}"', status)
        for line in ('답변 확인 중…', '답변을 읽지 못했어요. 잠시 뒤 다시 눌러 주세요.', '지금은 답변을 확인할 수 없어요.',
                     '알 수 없는 상태예요. Tend에서 확인해 주세요.'):
            self.assertIn(line, status)
        for claim in OVERCLAIMS:
            self.assertNotIn(claim, status)
        # Direct Korean: no hearsay endings, no "보고:" prefix, no prose colons or semicolons in a state line.
        for line in re.findall(r'return "([^"]*)"', status):
            self.assertNotRegex(line, r'대요|다고 해요|[:;]', line)
        self.assertIn('static let recheckTitle = "다시 확인"', self.source)
        self.assertIn('let answerTitle = recheck ? Self.recheckTitle : Self.answerTitle', self.source)
        sent = body(self.source, 'static func sentLine(_ receipt: LiveAgentQueuedReceipt) -> String {')
        self.assertIn('uuidString.lowercased().prefix(8)', sent)
        self.assertNotIn('dispatch', sent.replace('dispatchID', ''))
        self.assertNotIn('.success', self.source)
        self.assertIn('case "canceled": return "cancelled"', self.source)

    def test_bounded_height_and_compaction(self):
        self.assertIn('static let answerMaxHeight: CGFloat = 150', self.source)
        self.assertIn('static let answerMinHeight: CGFloat = 48', self.source)
        resize = body(self.source, 'private func resize() {')
        self.assertIn('rule.constant = max(Self.answerMinHeight, rule.constant - over)', resize)
        limit = body(self.source, 'private func maxPanelHeight() -> CGFloat? {')
        self.assertIn('visibleFrame.height', limit)
        render = body(self.source, 'private func render() {')
        # .14: the guide also carries the handed-screen note (no Live review); otherwise hidden as before.
        for step in ('reviewGuide.isHidden = !handedNote && (review == nil || answerShown',
                     'let handedNote = review == nil && handedScreen && prefs != nil && !answerShown',
                     'windowRefBox.isHidden = reference == nil || answerShown',
                     'draftHeightRule?.constant = replyShown ? Self.draftCompactHeight : Self.draftHeight'):
            self.assertIn(step, render)
        # The mode option itself never hides, so a request's mode is always visible and editable.
        self.assertNotIn('executeBox.isHidden', self.source)
        self.assertIn('executeBox.isEnabled = session.canEdit', render)
        self.assertIn('executeBox.state = session.execute ? .on : .off', render)
        # The scope and mode notes hide only in the compact follow-up: a reply to a delivered request is on
        # screen (answerPhase is only ever set for this open's queued receipt) and there is no draft to send.
        self.assertEqual(['executeNote.isHidden = followUp'], re.findall(r'executeNote\.isHidden = [^\n]*', self.source))
        self.assertEqual(['scopeNote.isHidden = followUp'], re.findall(r'scopeNote\.isHidden = [^\n]*', self.source))
        self.assertNotRegex(self.source, r'(scopeNote|executeNote)\.(removeFromSuperview|alphaValue)')
        self.assertIn('let followUp = prefs != nil && answerShown && draftEmpty', render)
        self.assertIn('let answerShown = answerPhase != .none', render)
        self.assertIn('let draftEmpty = session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty', render)
        # .13: quickStart may hold its own local of the same name (the words followed a reply up, read from
        # followUpAtPress); it may only keep a quick task manual. The layout follow-up is counted without it.
        start = body(self.source, 'private func quickStart(spoken: String, origin: QuickOrigin) {')
        for line in re.findall(r'[^\n]*\bfollowUp\b[^\n]*', start):
            self.assertTrue(line.strip() == 'let followUp = followUpAtPress'
                            or re.search(r'!followUp else \{ quickFallback\(Self\.quick\w+\); return \}', line), line)
        if re.search(r'\bfollowUp\b', start):
            self.assertIn('followUpAtPress', start)
        layout = self.source.replace(start, '')
        self.assertEqual(1, len(re.findall(r'let followUp =', layout)))
        # A reply only stays while the draft is empty; any words drop it, so the notes return before anything is sendable.
        self.assertIn('if !checkable || receipt?.dispatchID != answerFor || newDraft { dropAnswer() }', render)
        self.assertLess(render.index('dropAnswer()'), render.index('let answerShown'))
        # The follow-up only changes what is shown: never the session, the mode or the send.
        uses = re.findall(r'[^\n]*\bfollowUp\b[^\n]*', layout)
        self.assertEqual(4, len(uses), uses)
        for use in uses:
            for forbidden in ('session.', 'confirm', 'sendControl', 'setExecute', 'execute', 'approval'):
                self.assertNotIn(forbidden, use.replace('executeNote', ''), use)
        # The notes' wording stays set in every state, hidden or not.
        self.assertLess(render.index('executeNote.stringValue ='), render.index('executeNote.isHidden = followUp'))
        self.assertIn('sendControl.isEnabled = armed != nil', render)

    def test_answer_scene_list_matches_harness(self):
        names = re.findall(r'AgentAnswerScene\(name: "([^"]+)"', code(HARNESS.read_text()))
        self.assertEqual(list(ANSWER_SCENES), names)


class LiveAgentQuickSourceTests(unittest.TestCase):
    """Preview.12: an explicit pin, opt-in quick questions and save, a suggested mode."""

    def setUp(self):
        self.source = code(PANEL.read_text())

    def test_contract_members(self):
        for member in ('var preferences: LiveAgentDefaults?', 'var nextReleasedSpeech = false',
                       'var automaticVisible: (() -> Bool)?', 'var quickDelay: TimeInterval = 2',
                       'static let pinWait: TimeInterval = 5'):
            self.assertIn(member, self.source)
        # Nothing here stores preferences or reads defaults itself; the app injects them.
        self.assertNotIn('LiveAgentDefaults(', self.source)

    def test_quick_start_is_narrow(self):
        start = body(self.source, 'private func quickStart(spoken: String, origin: QuickOrigin) {')
        for guard in ('preferences.hasPin', 'preferences.quickQuestions', '!manualMode',
                      'LiveAgentIntent.plan(spoken)',
                      'origin == .live, preferences.quickSave, windowAvailable != nil, let reference = review?.reference',
                      'reference.isIncluded(in: session.draft)', 'session.execute == intent.suggestsTask',
                      'cancelQuick = after(Self.pinWait)'):
            self.assertIn(guard, start)
        # .12: a task or a review never started one. .13: a review still never does; a task only with
        # its own separate consent (quick tasks off keeps the .12 return, silently, as the first step).
        cases = code(start)
        self.assertTrue(re.search(r'case \.review:\s+return\n', cases) or 'case .task, .review:\n            return' in cases,
                        'a review never starts a quick send')
        if 'case .task, .review:' not in cases:
            task = cases.split('case .task:', 1)[1].split('case .review:', 1)[0]
            self.assertTrue(task.strip().startswith('guard preferences.quickTasks else { return }'), task[:200])
        for forbidden in ('confirm', 'setExecute(', 'select(', '.edit('):
            self.assertNotIn(forbidden, start)
        # A quick save needs the app's window revalidation; without it the save is only suggested.
        save = re.split(r'case \.task(?:, \.review)?:', start.split('case .save:', 1)[1], maxsplit=1)[0]
        problem = body(self.source, 'private func quickProblem(_ plan: QuickPlan) -> String? {')
        self.assertTrue('windowAvailable' in save or 'windowAvailable' in problem.split('plan.intent == .save', 1)[-1],
                        'quick save checks the window revalidation is available')
        # The mode is the intent's: a question goes as a question, the literal save as a task.
        self.assertIn('var suggestsTask: Bool { self == .task || self == .save }', INTENT.read_text())
        # Only two starts: Live's released utterance and the session's fresh, released dictation.
        self.assertEqual(['.live', '.direct'], re.findall(r'quickStart\(spoken: draft, origin: (\.\w+)\)', self.source))
        self.assertEqual(3, self.source.count('quickStart('))   # the two starts and the declaration
        install = body(self.source, 'private func installAutomation(_ session: any LiveAgentSessionDriving) {')
        self.assertIn('preferences.hasPin', install)
        self.assertIn('self.epoch == current', install)
        self.assertIn('session.installAutomation(pinned: nil, accepted: nil, fresh: nil)', install)

    def test_every_check_before_and_at_the_end(self):
        problem = body(self.source, 'private func quickProblem(_ plan: QuickPlan) -> String? {')
        for guard in ('isOpen', 'preferences.hasPin', 'preferences.quickQuestions', 'preferences.quickSave',
                      '!draftView.hasMarkedText()', 'draftView.string == plan.draft', 'session.draft == plan.draft',
                      'session.execute == plan.execute', 'session.lastQueued?.dispatchID == plan.receipt',
                      '!session.isRecording', '!session.isSending', 'session.canEdit', '!session.canReview',
                      'automaticShown()', 'desktopAvailable()', 'reference.isIncluded(in: session.draft)',
                      'session.approvalID != approval', 'preferences.matches(selected)',
                      'session.destinations.contains(selected)', 'plan.target == nil || plan.target == selected',
                      'session.isLoading'):
            self.assertIn(guard, problem)
        fire = body(self.source, 'private func fireQuick(_ token: UInt64) {')
        self.assertLess(fire.index('advanceQuick()'), fire.index('confirmChecked(id)'))
        self.assertIn('plan.approval == id', fire)
        self.assertLess(fire.index('quick = nil'), fire.index('confirmChecked(id)'))
        # On screen and not minimized; no other condition hides in the visibility check.
        self.assertIn(visibility(self.source), VISIBILITY)
        render = body(self.source, 'private func render() {')
        self.assertIn('advanceQuick()', render)

    def test_activity_stops_it(self):
        for signature in ('@objc private func refreshPressed() {', '@objc private func popupChanged() {',
                          '@objc private func executeToggled() {', '@objc private func windowRefToggled() {',
                          '@objc private func reviewPressed() {', '@objc private func stopPressed() {',
                          '@objc private func answerPressed() {', 'private func holdPressed() {',
                          'func textDidChange(_ notification: Notification) {', '@objc private func pinPressed() {',
                          '@objc private func unpinPressed() {', '@objc private func quickToggled() {',
                          '@objc private func quickSaveToggled() {', '@objc private func quickTasksToggled() {',
                          'func show(draft: String) {', 'func showReview(draft: String, target: LiveTarget) {'):
            self.assertIn('userActivity()', body(self.source, signature), signature)
        for signature in ('func close() {', 'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {',
                          'private func runtimeStop() {', 'private func sendClicked() {'):
            self.assertIn('endQuick(', body(self.source, signature), signature)
        self.assertIn('if quick != nil { quickStopPressed(); return }', body(self.source, 'private func escapePressed() {'))
        self.assertIn('if !key { self?.focusLeft() }', self.source)

    def test_mode_suggestion_respects_the_person(self):
        suggest = body(self.source, 'private func suggestMode(_ words: String, newRequest: Bool) {')
        self.assertIn('guard preferences != nil', suggest)
        self.assertIn('if newRequest { manualMode = false }', suggest)
        self.assertIn('guard !manualMode else { return }', suggest)
        self.assertIn('LiveAgentIntent.plan(words).suggestsTask', suggest)
        self.assertNotIn('confirm', suggest)
        toggled = body(self.source, '@objc private func executeToggled() {')
        self.assertIn('manualMode = true', toggled)
        # Declaration, Live handoff, dictation and (.14) the handed typed draft of show(draft:).
        self.assertEqual(4, self.source.count('suggestMode('))
        self.assertEqual(2, len(re.findall(r'(?<!func )suggestMode\(draft, newRequest: true\)', self.source)))
        self.assertIn('suggestMode(draft, newRequest: true)', body(self.source, 'private func suggestHanded(_ draft: String) {'))

    def test_handed_typed_draft_suggests_once(self):
        """.14: a nonblank draft show(draft:) newly accepts gets its words' mode once; never on reshow or edits."""
        show = body(self.source, 'func show(draft: String) {')
        self.assertEqual(1, show.count('suggestHanded(draft)'))
        # Only on the fresh-open path: after the reshow return and prepare, before the panel is ordered on screen.
        self.assertLess(show.index('keepsOpen(draft: draft)'), show.index('prepare(draft: draft)'))
        self.assertLess(show.index('prepare(draft: draft)'), show.index('suggestHanded(draft)'))
        self.assertLess(show.index('suggestHanded(draft)'), show.index('panel.orderFrontRegardless()', show.index('prepare(')))
        self.assertEqual(2, self.source.count('suggestHanded('))   # declaration and show(draft:)
        handed = body(self.source, 'private func suggestHanded(_ draft: String) {')
        self.assertIn('guard preferences != nil, review == nil,', handed)
        self.assertIn('!draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }', handed)
        self.assertIn('handedScreen = Self.refersToScreen(draft)', handed)
        for forbidden in ('confirm', 'quickStart(', 'select(', '.edit(', 'after(', 'setExecute(', 'draftView', 'announce('):
            self.assertNotIn(forbidden, handed)
        # Editor changes, the reshow and the review path never call it.
        for signature in ('func textDidChange(_ notification: Notification) {', 'private func keepsOpen(draft: String) -> Bool {',
                          'func showReview(draft: String, target: LiveTarget) {',
                          'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {'):
            self.assertNotIn('suggestHanded(', body(self.source, signature), signature)
        # Each open and close starts without a typed suggestion or screen note; speech is speech again.
        for signature in ('func close() {', 'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {'):
            part = body(self.source, signature)
            self.assertIn('typedSuggestion = false', part, signature)
            self.assertIn('handedScreen = false', part, signature)
        self.assertIn('typedSuggestion = false', body(self.source, 'private func speechAccepted(_ draft: String) {'))
        # Copy: the sentence, not speech; the screen note names the controls that attach a window.
        self.assertIn('static let typedModeNote = "문장에 맞춰 골랐어요. "', self.source)
        self.assertIn('static let modeAutoNote = "말에 맞춰 골랐어요. "', self.source)
        note = re.search(r'static let handedScreenNote = "([^"]+)"', self.source).group(1)
        for part in ('함께 가지 않아요', '‘라이브 시작’', '‘대상 지정’'):
            self.assertIn(part, note)
        for claim in OVERCLAIMS + ('보냈', '넣었'):
            self.assertNotIn(claim, note)
        render = body(self.source, 'private func render() {')
        self.assertIn('let autoNote = typedSuggestion ? Self.typedModeNote : Self.modeAutoNote', render)
        self.assertIn('Self.refersToScreen(session.draft)', render.split('let handedNote', 1)[1].split('reviewGuide.isHidden', 1)[0])
        # The harness drives it offscreen through the same steps.
        harness = code(HARNESS.read_text())
        self.assertIn('handedDraftRun(rig, sent: sent)', harness)
        self.assertIn('suggestHanded(draft)', harness.split('func testShowDraft(_ draft: String) {', 1)[1].split('\n    }\n', 1)[0])

    def test_quick_send_needs_the_same_window_in_front(self):
        self.assertIn('var quickWindowInFront: (@MainActor (LiveAgentWindowReference) -> Bool)?', self.source)
        self.assertIn('static let quickWindowChanged = "보던 창이 바뀌어 자동으로 보내지 않았어요."', self.source)
        # Only the automatic path asks: a person's click and its window check never depend on the foreground.
        for signature in ('private func sendClicked() {', 'private func windowStillShown() -> Bool {'):
            self.assertNotIn('quickWindowInFront', body(self.source, signature), signature)
        self.assertGreaterEqual(self.source.count('quickWindowInFront'), 2)
        # Nothing here reads the frontmost window itself; the app injects the check.
        self.assertNotIn('currentTarget(', self.source)
        # The app compares the current target's validated reference with the pinned one; a failure is "not in front".
        app = code((ROOT / 'setup/main.swift').read_text())
        wired = body(app, '@MainActor private func wiredAgent(_ agent: LiveAgentController) -> LiveAgentController {')
        self.assertIn('agent.quickWindowInFront = {', wired)
        front = wired.split('agent.quickWindowInFront = {', 1)[1]
        self.assertIn('guard case .success(let current) = LiveController.currentTarget() else { return false }', front)
        self.assertIn('LiveAgentWindowReference(current) == reference', front)
        # The harness drives both an unchanged and a changed foreground.
        harness = code(HARNESS.read_text())
        self.assertIn('controller.quickWindowInFront = {', harness)
        self.assertIn('rig.windowFront = false', harness)
        self.assertIn('c.quickWindowInFront = nil', harness)

    def test_settings_are_explicit_and_quiet(self):
        for signature in ('@objc private func pinPressed() {', '@objc private func unpinPressed() {',
                          '@objc private func quickToggled() {', '@objc private func quickSaveToggled() {',
                          '@objc private func quickTasksToggled() {'):
            part = body(self.source, signature)
            self.assertIn('settingsChanged()', part)
            for forbidden in ('confirm', 'setExecute(', '.select(', '.edit('):
                self.assertNotIn(forbidden, part)
        self.assertIn('session.destinations.contains(target)', body(self.source, '@objc private func pinPressed() {'))
        render = body(self.source, 'private func render() {')
        for step in ('pinRow.isHidden = prefs == nil', 'quickBox.isHidden = !pinned',
                     "quickSaveBox.isHidden = !(pinned && prefs?.quickQuestions == true)",
                     "quickTasksBox.isHidden = !(pinned && prefs?.quickQuestions == true)",
                     'quickTasksBox.state = prefs?.quickTasks == true ? .on : .off'):
            self.assertIn(step, render)
        for title in ('pinTitle = "기본으로 정하기"', 'repinTitle = "기본으로 바꾸기"', 'unpinTitle = "기본 해제"',
                      'quickCancelTitle = "취소"'):
            self.assertIn('static let ' + title, self.source)


class LiveAgentQuickTaskSourceTests(unittest.TestCase):
    """Preview.13: opt-in quick everyday tasks, a separate consent beside quick questions and save."""

    def setUp(self):
        self.source = code(PANEL.read_text())

    def static(self, name):
        found = re.search(rf'static let {name} = "([^"]*)"', self.source)
        self.assertIsNotNone(found, name)
        return found.group(1)

    def test_box_is_distinct_and_after_save(self):
        title = self.static('quickTasksTitle')
        self.assertNotIn(title, (self.static('quickTitle'), self.static('quickSaveTitle')))
        self.assertEqual(QUICK_TASKS_ID, self.static('quickTasksIdentifier'))
        self.assertIn('LiveFirstMouseButton(checkboxWithTitle: LiveAgentController.quickTasksTitle', self.source)
        self.assertIn('quickTasksBox.identifier = NSUserInterfaceItemIdentifier(Self.quickTasksIdentifier)', self.source)
        self.assertIn('quickTasksBox.setAccessibilityIdentifier(Self.quickTasksIdentifier)', self.source)
        self.assertRegex(self.source, r'small\(quickTasksBox, #selector\(quickTasksToggled\),')
        # Right after the save box in the stack, the key loop and the pointer-only buttons.
        self.assertIn('quickBox, quickSaveBox, quickTasksBox', self.source)
        self.assertGreaterEqual(self.source.count('quickBox, quickSaveBox, quickTasksBox'), 3)
        # The .12 save row keeps its compact gap; the tasks row closes the block.
        self.assertIn('stack.setCustomSpacing(2, after: quickSaveBox)', self.source)
        self.assertIn('stack.setCustomSpacing(2, after: quickBox)', self.source)

    def test_help_says_what_it_does(self):
        helped = self.static('quickTasksHelp')
        for promise in ('2초', '작업 요청', '취소', '직접 눌러'):
            self.assertIn(promise, helped)
        # Sensitive work stays manual, and it says so.
        self.assertTrue(any(word in helped for word in ('보내기', '삭제', '결제')), helped)
        tip = self.static('quickTasksTip')
        self.assertIn('취소', tip)
        self.assertIn('quickTasksBox.toolTip = Self.quickTasksTip', self.source)
        # quickBox still says a task request is not sent by it alone.
        self.assertNotRegex(self.source, r'작업\s*요청[은도]?\s*(늘|항상|언제나|모두|전부)\s*바로')
        for name in ('quickTaskManual', 'quickTaskScreen'):
            line = self.static(name)
            self.assertIn('직접 눌러', line)
            for claim in OVERCLAIMS:
                self.assertNotIn(claim, line)

    def test_toggle_needs_pin_questions_and_edit(self):
        toggled = body(self.source, '@objc private func quickTasksToggled() {')
        for part in ('userActivity()', 'preferences.hasPin', 'preferences.quickQuestions', 'session?.canEdit == true',
                     'preferences.setQuickTasks(quickTasksBox.state == .on)', 'settingsChanged()'):
            self.assertIn(part, toggled)
        self.assertLess(toggled.index('userActivity()'), toggled.index('setQuickTasks('))
        for forbidden in ('setQuickSave', 'setQuickQuestions', 'confirm', 'setExecute(', '.select(', '.edit('):
            self.assertNotIn(forbidden, toggled)
        # Exactly one writer of the tasks flag here: the box.
        self.assertEqual(1, self.source.count('setQuickTasks('))

    def test_defaults_keep_the_consents_separate(self):
        defaults = code(DEFAULTS.read_text())
        tasks = body(defaults, 'func setQuickTasks(_ enabled: Bool) {')
        self.assertNotIn('save', tasks)
        save = body(defaults, 'func setQuickSave(_ enabled: Bool) {')
        self.assertNotIn('tasks', save)
        self.assertIn('record.tasks = false', body(defaults, 'func setQuickQuestions(_ enabled: Bool) {'))
        self.assertIn('questions: false, save: false, tasks: false', body(defaults, 'func pin(_ target: LiveAgentDestination) {'))

    def test_task_start_is_narrow(self):
        start = body(self.source, 'private func quickStart(spoken: String, origin: QuickOrigin) {')
        task = start.split('case .task:', 1)[1].split('case .review:', 1)[0]
        steps = ('guard preferences.quickTasks else { return }', 'LiveAgentIntent.quickTaskAllowed(spoken)',
                 'Self.taskNeedsScreen(spoken)', 'quickTaskWindowHolds(')
        for step in steps:
            self.assertIn(step, task)
        self.assertEqual(sorted(task.index(s) for s in steps), [task.index(s) for s in steps])
        # A screen task only from Live with the app's window and foreground checks and the exact block.
        holds = body(self.source, 'private func quickTaskWindowHolds(')
        for part in ('origin == .live', 'windowAvailable != nil', 'quickWindowInFront != nil', 'reference.isIncluded(in: session.draft)'):
            self.assertIn(part, holds)
        # A task that cannot go only says why: no send, no mode change, no edit.
        fallback = body(self.source, 'private func quickFallback(_ notice: String) {')
        self.assertIn('quickNotice = notice', fallback)
        for forbidden in ('confirm', 'setExecute(', 'select(', '.edit(', 'after('):
            self.assertNotIn(forbidden, fallback)

    def test_task_rechecked_at_every_render_and_at_the_end(self):
        holds = body(self.source, 'private func quickTaskHolds(_ plan: QuickPlan) -> Bool {')
        for part in ('preferences.quickTasks', 'LiveAgentIntent.plan(plan.spoken) == .task',
                     'LiveAgentIntent.quickTaskAllowed(plan.spoken)', 'Self.taskNeedsScreen(plan.spoken) == plan.screen',
                     'windowAvailable != nil', 'quickWindowInFront != nil', 'reference == plan.reference',
                     'reference.isIncluded(in: session.draft)'):
            self.assertIn(part, holds)
        self.assertIn('quickTaskHolds(plan)', body(self.source, 'private func quickProblem(_ plan: QuickPlan) -> String? {'))
        fire = body(self.source, 'private func fireQuick(_ token: UInt64) {')
        # The one place a later window or tab check belongs runs before the checked confirm, after the
        # recheck; the foreground probe is asked last before it too.
        self.assertLess(fire.index('advanceQuick()'), fire.index('quickTaskHolds(plan)'))
        self.assertLess(fire.index('quickTaskHolds(plan)'), fire.index('confirmChecked(id)'))
        self.assertLess(fire.index('quickWindowInFront?(reference)'), fire.index('confirmChecked(id)'))
        # Nothing but the countdown's end and a click confirm.
        self.assertEqual(2, len(re.findall(r'confirmChecked\(id\)', self.source)))

    def test_harness_drives_tasks(self):
        harness = code(HARNESS.read_text())
        for part in ('testToggleQuickTasks', 'testQuickTasksBox', 'quickTaskRun(', f'"{QUICK_TASKS_ID}"',
                     'LiveAgentController.quickTaskManual', 'LiveAgentController.quickTaskScreen',
                     'c.quickWindowInFront = nil', 'c.windowAvailable = nil', 'rig.windowFront = false',
                     'optIn(save: true, tasks: true)', 'optIn(save: save, tasks: false)', 'stored["v"] = 1'):
            self.assertIn(part, harness)
        for words in QUICK_TASK_WORDS + QUICK_TASK_MANUAL:
            self.assertIn(f'"{words}"', harness)
        # Every .12 opt-in in the harness that does not name tasks keeps them off.
        self.assertIn('func optIn(save: Bool = false, tasks: Bool = false)', harness)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveAgentPanelRenderTests(unittest.TestCase):
    def test_panel_offscreen(self):
        with tempfile.TemporaryDirectory() as work:
            binary, built = build(Path(work))
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            render = os.environ.get(RENDER_ENV, '')
            if render:
                Path(render).mkdir(parents=True, exist_ok=True)
            result = subprocess.run([str(binary), render], capture_output=True, text=True, timeout=180, cwd=work,
                                    stdin=subprocess.DEVNULL)
            if result.returncode == UNAVAILABLE:
                self.skipTest('no GUI session for headless AppKit drawing')
            log = result.stdout + result.stderr
            self.assertEqual(0, result.returncode, log)
            # Two widths, two appearances, every scene.
            self.assertIn(f'live-agent-panel-pass {2 * 2 * len(SCENES)}', log)
            self.assertIn(f'live-agent-review-pass {2 * 2 * len(REVIEW_SCENES)}', log)
            self.assertIn(f'live-agent-answer-pass {2 * 2 * len(ANSWER_SCENES)}', log)
            self.assertIn(f'live-agent-quick-pass {2 * 2 * len(QUICK_LAYOUTS)}', log)
            if render:
                written = {p.name for p in Path(render).glob('live-agent-quick-*.png')}
                widths = sorted({int(m.group(1)) for m in (re.match(r'live-agent-quick-[\w-]+?-(\d+)-(?:light|dark)\.png$', n)
                                                           for n in written) if m})
                self.assertEqual(2, len(widths), sorted(written))
                for layout in QUICK_LAYOUTS:
                    for width in widths:
                        for look in ('light', 'dark'):
                            name = f'live-agent-quick-{layout}-{width}-{look}.png'
                            self.assertIn(name, written)
                            self.assertEqual(b'\x89PNG\r\n\x1a\n', (Path(render) / name).read_bytes()[:8])


if __name__ == '__main__':
    unittest.main()
