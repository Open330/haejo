"""Haejo Live: the person's own interventions on the panel.

One approval press binds to one armed card from down to up. A space held for
talk whose release can no longer arrive is cancelled, never finished. Esc is
promised only while the panel is key, the stop button stays usable, and
choosing the menu again never re-pins or ends work in flight.

Source guards read setup/LiveController.swift. The Swift fixture
tests/fixtures/live_intervention_check.swift is built like the panel render
check: its companion part is appended to a temporary copy of the controller,
its main part follows the stubs from live_controller_check.swift. The panel
is never ordered on screen, the activation policy is .prohibited, no event is
posted, no monitor is installed and no microphone is opened.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / 'setup/LiveController.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
FIXTURE = ROOT / 'tests/fixtures/live_intervention_check.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
MAIN_MARK = '\n// @@ main\n'
STUB_END = '@MainActor func run()'
UNAVAILABLE = 3


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def block(text, start, end):
    return text.split(start, 1)[1].split(end, 1)[0]


def body(text, signature):
    """One function body up to its closing brace at four spaces."""
    return text.split(signature, 1)[1].split('\n    }\n', 1)[0]


class InterventionSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(CONTROLLER.read_text())
        self.confirm = block(self.source, 'final class LiveConfirmControl', 'func liveLabel')
        self.hold = block(self.source, 'final class LiveHoldControl', 'enum LiveEventSource')
        self.controller = self.source.split('final class LiveController', 1)[1]

    def test_confirm_press_binds_to_one_card(self):
        for required in ('private(set) var boundKey: UInt64?', 'func bind(_ key: UInt64?) {', 'func cancelPress() {',
                         'override func viewDidHide()', 'override func viewWillMove(toWindow newWindow: NSWindow?)',
                         'override var isEnabled: Bool { didSet {'):
            self.assertIn(required, self.confirm)
        bind = body(self.confirm, 'func bind(_ key: UInt64?) {')
        self.assertIn('cancelPress()', bind)
        down = body(self.confirm, 'override func mouseDown(with event: NSEvent) {')
        for required in ('isEnabled', 'event.type == .leftMouseDown', 'event.clickCount == 1',
                         '!isHiddenOrHasHiddenAncestor', '!isHaejoSourced(event)'):
            self.assertIn(required, down)
        up = body(self.confirm, 'override func mouseUp(with event: NSEvent) {')
        for required in ('downInside', 'isEnabled', '!isHiddenOrHasHiddenAncestor', 'event.type == .leftMouseUp',
                         '!isHaejoSourced(event)'):
            self.assertIn(required, up.split('downInside = false; isPressed = false', 1)[0])
        # The control never holds a card or its token, only an opaque digest.
        self.assertNotRegex(self.confirm, r'\btoken\b|LiveCard|session')

    def test_controller_arms_and_confirms_only_the_bound_card(self):
        # The identity is the session's own: the card's directive generation,
        # one card per generation, read only, never the token.
        session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]
        self.assertIn('var approvalID: UInt64? { phase == .confirming && card != nil ? generation : nil }', session)
        offer = session.split('case "confirm":', 1)[1].split('cardOffered = true', 1)[0]
        self.assertIn('guard finalSent, !cardOffered, phase == .thinking', offer)
        # cardOffered goes back to false only together with a new generation.
        # Function bodies only; the first part is the class header with the declaration.
        functions = re.split(r'\n    (?:private |@discardableResult\n    private )?func ', session)[1:]
        resets = [part for part in functions if 'cardOffered = false' in part]
        self.assertEqual(2, len(resets))
        for part in resets:
            self.assertLess(part.index('generation &+= 1'), part.index('cardOffered = false'), part[:60])
        self.assertEqual(1, session.count('cardOffered = true'))
        render = body(self.controller, 'private func render() {')
        self.assertIn('confirmControl.bind(armed ? session.approvalID : nil)', render)
        no_card = render.split('} else {\n            cardView.isHidden = true', 1)[1].split('}', 1)[0]
        self.assertIn('confirmControl.bind(nil)', no_card)
        self.assertLess(render.index('confirmControl.bind(armed'), render.index('confirmControl.isEnabled = armed'))
        # No UI-side copy of card facts or digests stands in for identity.
        for gone in ('ShownCard', 'presented', 'presentations', 'Hasher', 'cardKey'):
            self.assertNotIn(gone, self.source)
        self.assertIn('private(set) var boundKey: UInt64?', self.confirm)
        clicked = body(self.controller, 'private func confirmClicked() {')
        bound = 'guard let current = session?.approvalID, confirmControl.boundKey == current else { return }'
        self.assertIn(bound, clicked)
        self.assertLess(clicked.index('event.window === panel'), clicked.index(bound))
        self.assertLess(clicked.index(bound), clicked.index('session?.confirm(byPointer: true)'))
        self.assertIn('confirmControl.isEnabled = false', body(self.controller, 'private func makePanel()'))
        close = body(self.controller, 'func close() {')
        for required in ('confirmControl.bind(nil)', 'confirmControl.isEnabled = false', 'holdControl.cancelPress()',
                         'spaceHeld = false', 'keyTalking = false'):
            self.assertIn(required, close)
        # The controller keeps no card, token or identity of its own.
        self.assertNotRegex(self.controller, r'private var \w*([Cc]ard|[Tt]oken|[Pp]resent)\w*')
        self.assertNotIn('approvalID', self.confirm)
        self.assertNotRegex(self.source, r'approvalID[^\n]*token')

    def test_hold_press_ends_without_release(self):
        for required in ('func cancelPress() { isPressed = false }', 'override func viewDidHide()',
                         'override func viewWillMove(toWindow newWindow: NSWindow?)',
                         'didSet { if !isEnabled { cancelPress() } }', '!isHiddenOrHasHiddenAncestor'):
            self.assertIn(required, self.hold)
        cancel = self.hold.split('func cancelPress()', 1)[1].split('\n', 1)[0]
        self.assertNotIn('onRelease', cancel)

    def test_lost_space_release_cancels(self):
        held = body(self.controller, 'private func heldSpace(up: Bool, repeated: Bool) -> Bool? {')
        up, rest = held.split('if repeated', 1)
        self.assertIn('session?.pressEnded()', up)
        self.assertNotIn('pressEnded', rest)
        self.assertIn('cancelListening()', rest)
        key = body(self.controller, 'private func panelKeyChanged(_ key: Bool) {')
        self.assertIn('cancelListening()', key)
        self.assertNotIn('pressEnded', key)
        cancel = body(self.controller, 'private func cancelListening() {')
        # Not the person's Stop: an earlier unverified result keeps its warning.
        self.assertIn('session.abandonPress()', cancel)
        self.assertNotIn('stop()', cancel)
        for forbidden in ('pressEnded', 'submit', 'confirm', 'final'):
            self.assertNotIn(forbidden, cancel)
        session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]
        abandon = body(session, 'func abandonPress() {')
        self.assertIn('notice = sent ? .uncertain : unresolved ?? .stopped', abandon)
        for forbidden in ('unresolved =', 'settle(', 'channel', 'confirm', 'final', 'submit'):
            self.assertNotIn(forbidden, abandon)
        self.assertIn('object: panel, queue: .main', self.controller)
        self.assertIn('NSWindow.didResignKeyNotification', self.controller)
        render = body(self.controller, 'private func render() {')
        self.assertIn('holdControl.isPressed = false; keyTalking = false', render)
        # Space-to-talk still starts only from Haejo's own focused, empty field.
        swallow = body(self.controller, 'private func swallowKey(_ event: NSEvent) -> Bool {')
        self.assertLess(swallow.index('event.window === panel'), swallow.index('heldSpace('))
        self.assertIn('panel.isKeyWindow', swallow)
        self.assertIn('beginSpaceTalk()', swallow)

    def test_hints_and_stop(self):
        hint = body(self.controller, 'private func updateKeyHint(panelKey: Bool) {')
        # Esc is named only through panelKey; the plain texts never promise it.
        self.assertIn('let esc = panelKey ? " · Esc" : ""', hint)
        working, rest = hint.split('} else if session?.phase == .confirming {', 1)
        card, rest = rest.split('} else if session.map(Self.asksResultCheck) == true {', 1)
        unverified, rest = rest.split('} else if session?.target == nil {', 1)
        missing, idle = rest.split('} else {', 1)
        self.assertIn('session?.phase == .working', working)
        self.assertIn('확인 중단', working)
        self.assertIn('이미 보낸 요청은 되돌릴 수 없어요.', working)
        self.assertIn('(panelKey ? " 또는 Esc" : " 버튼")', working)
        for branch, expected in [(card, '취소'), (unverified, '지우기'), (missing, '대상 지정')]:
            self.assertIn(expected, branch)
            self.assertIn('panelKey ?', branch)
            self.assertIn('Esc', branch)
            self.assertNotIn('중단', branch)
        self.assertIn('안내와 입력만', unverified)
        for branch in (working, card, unverified, missing):
            self.assertNotIn('스페이스', branch)
            self.assertNotIn('Return', branch)
        self.assertIn('let ending = session?.isBusy == true', idle)
        self.assertIn('(panelKey ? "Esc로 중단" : "중단 버튼으로 멈춰요")', idle)
        self.assertIn('(panelKey ? "지우기나 Esc로 비워요" : "지우기로 패널을 비워요")', idle)
        self.assertIn('panelKey ? "빈 입력창에서 스페이스를 길게 눌러 말해요"', idle)
        self.assertIn(': "입력창 클릭 후 스페이스를 길게 눌러 말해요"', idle)
        self.assertIn('keyHint.stringValue = lead + " · " + ending', idle)
        self.assertIn('session?.isBusy == true ? "진행 중인 요청을 멈춥니다." : "표시된 내용과 입력을 지웁니다.', idle)
        self.assertEqual(1, self.controller.count('stopButton.toolTip ='))
        self.assertIn('stopButton.toolTip = help + esc', hint)
        self.assertIn('stopButton.setAccessibilityHelp(help + escHelp)', hint)
        self.assertIn('cardCancel.toolTip = "실행하지 않고 카드를 닫습니다" + esc', hint)
        self.assertIn('updateKeyHint(panelKey: panel.isKeyWindow)', body(self.controller, 'private func render() {'))
        self.assertIn('stopButton.isEnabled = true', self.controller)
        # The accessibility name follows the title; only the card's own cancel replaces it.
        render = body(self.controller, 'private func render() {')
        title = 'stopButton.title = session.phase == .working ? "확인 중단" : busy ? "중단" : "지우기"'
        self.assertEqual(1, self.controller.count('stopButton.title ='))
        self.assertLess(render.index(title), render.index('stopButton.setAccessibilityLabel(stopButton.title)'))
        self.assertNotIn('stopButton.isEnabled = false', self.controller)
        self.assertEqual(1, self.controller.count('stopButton.isHidden ='))
        self.assertIn('stopButton.isHidden = session.card != nil', render)
        self.assertNotIn('cardCancel.isEnabled = false', self.controller)
        self.assertNotIn('cardCancel.isHidden = true', self.controller)

    def test_readback_suspends_only_new_directives(self):
        self.assertIn('private var awaitingResult: Bool { session?.phase == .working }', self.controller)
        render = body(self.controller, 'private func render() {')
        self.assertIn('holdControl.isEnabled = session.target != nil && session.phase != .working', render)
        edited = body(self.controller, 'func controlTextDidChange(_ notification: Notification) {')
        self.assertLess(edited.index('guard !awaitingResult else { return }'), edited.index('session?.textEdited()'))
        command = body(self.controller, 'func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {')
        newline = command.split('case #selector(NSResponder.insertNewline(_:)):', 1)[1].split('case ', 1)[0]
        # IME commit and the held-Return guard first; then a waiting readback
        # keeps the draft in place (no clearing, no submit, no queue).
        order = [newline.index(part) for part in ('textView.hasMarkedText()', 'isARepeat == true',
                                                  'if awaitingResult { return true }', 'let text = field.stringValue',
                                                  'session?.submit(text)')]
        self.assertEqual(sorted(order), order)
        escape = command.split('case #selector(NSResponder.cancelOperation(_:)):', 1)[1].split('default:', 1)[0]
        self.assertIn('return handleEscape(NSApp.currentEvent, editor: textView)', escape)
        self.assertNotIn('awaitingResult', escape)
        talk = body(self.controller, 'private func beginSpaceTalk() {')
        self.assertLess(talk.index('spaceHeld = true'), talk.index('guard !awaitingResult else { return }'))
        self.assertLess(talk.index('guard !awaitingResult else { return }'), talk.index('session?.pressBegan()'))
        # Stop, repin, close and takeover are untouched by the suspension.
        for name in ('stopPressed', 'repinPressed', 'close', 'otherAppInput', 'panelKeyChanged', 'cancelListening'):
            self.assertNotIn('awaitingResult', self.controller.split(f'func {name}(', 1)[1].split('\n    }\n', 1)[0], name)
        self.assertEqual(4, self.controller.count('awaitingResult'))
        session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]
        self.assertNotIn('awaitingResult', session)

    def test_escape_respects_composition_and_holds_in_all_three_paths(self):
        swallow = body(self.controller, 'private func swallowKey(_ event: NSEvent) -> Bool {')
        self.assertIn('return handleEscape(event, editor: panel.firstResponder as? NSTextView)', swallow)
        panel = body(self.controller, 'private func makePanel() -> LivePanelWindow {')
        self.assertIn('self.handleEscape(NSApp.currentEvent, editor: self.field.currentEditor() as? NSTextView)', panel)
        escape = body(self.controller, 'private func handleEscape(_ event: NSEvent?, editor: NSTextView?) -> Bool {')
        self.assertLess(escape.index('if editor?.hasMarkedText() == true { return false }'), escape.index('stopPressed()'))
        self.assertLess(escape.index('if let event, Self.isKeyRepeat(event) { return true }'), escape.index('stopPressed()'))
        for forbidden in ('unmarkText', 'clearDraft()', 'awaitingResult', 'submit(', 'confirm(', 'pressBegan('):
            self.assertNotIn(forbidden, escape)

    def test_menu_reselect_keeps_work(self):
        show = body(self.controller, 'func show() {')
        keep = 'Self.keepsWork(visible: panel.isVisible, busy: session?.isBusy == true)'
        self.assertIn(keep, show)
        self.assertLess(show.index(keep), show.index('session.pin()'))
        early = show.split(keep, 1)[1].split('}', 1)[0]
        self.assertIn('panel.orderFrontRegardless()', early)
        self.assertIn('return', early)
        for forbidden in ('pin', 'stop', 'close', 'render', 'installWatchers'):
            self.assertNotIn(forbidden, early)
        self.assertIn('nonisolated static func keepsWork(visible: Bool, busy: Bool) -> Bool { visible && busy }',
                      self.controller)

    def test_no_new_permissions_activation_or_waits(self):
        for forbidden in ('CGRequestListenEventAccess', 'CGRequestPostEventAccess', 'AXIsProcessTrusted', 'CGEventTap',
                          'NSApp.activate', 'activate(ignoringOtherApps', 'makeKeyAndOrderFront', 'makeKey(',
                          'makeFirstResponder', 'asyncAfter', 'Timer'):
            self.assertNotIn(forbidden, self.source)
        # Interventions are handled where they happen; the controller schedules nothing.
        self.assertNotIn('Task.sleep', self.controller.replace(
            'try? await Task.sleep(for: .milliseconds(Int(delay * 1000)))', ''))
        self.assertEqual(1, self.source.count('addGlobalMonitorForEvents('))
        self.assertEqual(['.keyDown, .keyUp'], re.findall(r'addLocalMonitorForEvents\(matching: \[([^\]]*)\]', self.source))


def sources(folder):
    """Writes LiveController.swift (+ companion) and main.swift into folder."""
    companion, main = FIXTURE.read_text().split(MAIN_MARK, 1)
    stubs = STUBS.read_text()
    if STUB_END not in stubs:
        raise RuntimeError(f'{STUBS.name}: marker {STUB_END!r} not found')
    (folder / 'LiveController.swift').write_text(CONTROLLER.read_text() + '\n' + companion)
    (folder / 'main.swift').write_text(stubs.split(STUB_END, 1)[0] + '\n' + main)
    shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')


def build(folder, version):
    sources(folder)
    binary = folder / 'check'
    built = subprocess.run([SWIFTC, '-swift-version', version, 'RuntimeStatus.swift', 'LiveController.swift',
                            'main.swift', '-o', str(binary)],
                           cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class InterventionBuildTests(unittest.TestCase):
    def check_build(self, version):
        with tempfile.TemporaryDirectory() as folder:
            _, built = build(Path(folder), version)
        self.assertEqual(0, built.returncode, built.stderr[-6000:])
        own = [line for line in built.stderr.splitlines()
               if 'warning:' in line and ('LiveController.swift' in line or 'main.swift' in line)]
        self.assertEqual([], own)

    def test_builds_swift6(self):
        self.check_build('6')

    def test_builds_swift5(self):
        self.check_build('5')


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class InterventionRunTests(unittest.TestCase):
    def test_interventions(self):
        with tempfile.TemporaryDirectory() as folder:
            binary, built = build(Path(folder), '6')
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=folder)
        output = result.stdout + result.stderr
        if result.returncode == UNAVAILABLE and 'appkit-unavailable' in output:
            self.skipTest('needs a logged-in GUI session for AppKit views')
        self.assertEqual(0, result.returncode, output)
        self.assertIn('live-intervention-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
