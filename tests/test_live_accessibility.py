"""Haejo Live: keyboard stops and VoiceOver announcements on the panel.

Only the field, fill-only suggestions, the card's cancel, stop or clear,
repin and close join Tab order, the buttons only while already key.
Approve and talk never do, and approval still refuses keys and
AX press. VoiceOver hears each new card, one urgent countdown mark, results,
stops and failures once, from a visible panel only, in static words.

Source guards read setup/LiveController.swift. The Swift fixture
tests/fixtures/live_accessibility.swift is built like the intervention check:
its companion part is appended to a temporary copy of the controller, its main
part follows the stubs from live_controller_check.swift. The panel is never
ordered on screen, the activation policy is .prohibited, announcements go to
an in-memory recorder, no event is posted and no microphone is opened.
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
FIXTURE = ROOT / 'tests/fixtures/live_accessibility.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
MAIN_MARK = '\n// @@ main\n'
STUB_END = '@MainActor func run()'
UNAVAILABLE = 3


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def body(text, signature):
    """One function body up to its closing brace at four spaces."""
    return text.split(signature, 1)[1].split('\n    }\n', 1)[0]


class AccessibilitySourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(CONTROLLER.read_text())
        self.controller = self.source.split('final class LiveController', 1)[1]

    def test_render_ends_with_one_accessibility_call(self):
        render = body(self.controller, 'private func render() {')
        self.assertEqual(1, self.controller.count('accessibilityRendered(session, panel: panel)'))
        self.assertTrue(render.rstrip().endswith('accessibilityRendered(session, panel: panel)'), render[-200:])
        # Initial (or reopened) warnings are eligible only once visible.
        show = body(self.controller, 'func show() {')
        self.assertLess(show.rindex('panel.orderFrontRegardless()'), show.index('render()'))
        self.assertIn('spokenState = nil', body(self.controller, 'func close() {'))

    def test_announcements_only_from_a_visible_panel(self):
        note = body(self.controller, 'private func noteAccessibilityState(')
        self.assertIn('guard visible, state.key != spokenState else { return }', note)
        self.assertIn('guard let panel, panel.isVisible else { return }', note)
        self.assertEqual(1, self.source.count('NSAccessibility.post('))
        self.assertIn('notification: .announcementRequested', note)
        rendered = body(self.controller, 'private func accessibilityRendered(')
        self.assertIn('visible: panel.isVisible', rendered)
        # Static words only: never the transcript, field, amount or target.
        policy = body(self.controller, 'private static func accessibilityState(')
        for forbidden in ('caption', 'subject', 'spokenChange', 'change', 'amount', 'label', 'bundle', 'windowID',
                          'target', 'token', 'preview', 'timings', 'waited', 'field'):
            self.assertNotRegex(policy, rf'\.{forbidden}\b', forbidden)
        self.assertIn('card.title', policy)
        self.assertIn('LiveCard.urgentSeconds', policy)
        self.assertIn('LiveNotice.noResend', policy)
        # Nothing is logged or stored.
        for forbidden in ('print(', 'NSLog', 'os_log', 'Logger(', 'UserDefaults'):
            self.assertNotIn(forbidden, self.source)

    def test_keyboard_reaches_safe_recovery_but_never_approval_or_talk(self):
        panel = body(self.controller, 'private func makePanel() -> LivePanelWindow {')
        self.assertIn('let traversal: [NSView] = [field] + suggestButtons + [cardCancel, stopButton, repinButton, closeButton]', panel)
        for name in ('confirmControl', 'holdControl'):
            self.assertNotRegex(panel, rf'{name}\.nextKeyView')
            self.assertNotIn(name, panel.split('let traversal', 1)[1].split('\n', 1)[0])
        self.assertIn('repinButton.refusesFirstResponder = true', panel)
        self.assertIn('closeButton.refusesFirstResponder = true', panel)
        sync = body(self.controller, 'private func syncKeyTraversal(panelKey: Bool) {')
        self.assertIn('suggestButtons + [cardCancel, stopButton, repinButton, closeButton]', sync)
        self.assertIn('button.refusesFirstResponder = !panelKey', sync)
        pointer = self.source.split('class LivePointerControl', 1)[1].split('final class LiveHoldControl', 1)[0]
        for required in ('acceptsFirstResponder: Bool { false }', 'accessibilityPerformPress() -> Bool { false }',
                         'performKeyEquivalent(with event: NSEvent) -> Bool { false }'):
            self.assertIn(required, pointer)
        for forbidden in ('makeFirstResponder', 'makeKey(', 'initialFirstResponder', 'autorecalculatesKeyViewLoop',
                          'NSApp.activate', 'keyEquivalent = '):
            self.assertNotIn(forbidden, self.source)

    def test_stop_button_refuses_key_repeats(self):
        self.assertIn('stopButton.action = #selector(stopButtonPressed)', self.controller)
        self.assertIn('@objc private func stopButtonPressed() { handleStopButton(NSApp.currentEvent) }', self.controller)
        pressed = body(self.controller, 'private func handleStopButton(_ event: NSEvent?) {')
        self.assertLess(pressed.index('Self.isKeyRepeat(event)'), pressed.index('stopPressed()'))
        # Like isARepeat, clickCount must only be read for its kind of event.
        self.assertLess(pressed.index('event.type == .leftMouseUp || event.type == .leftMouseDown'),
                        pressed.index('event.clickCount > 1'))
        self.assertIn('if event.clickCount > 1, session?.isBusy != true { return }', pressed)
        repeat = body(self.controller, 'private static func isKeyRepeat(_ event: NSEvent) -> Bool {')
        # isARepeat is read only for key events (it raises for others).
        self.assertLess(repeat.index('event.type == .keyDown || event.type == .keyUp'), repeat.index('event.isARepeat'))
        for name, action in [('closePressed', 'close()'), ('repinPressed', 'session?.pin()')]:
            action_body = body(self.controller, f'@objc private func {name}() {{')
            self.assertLess(action_body.index('Self.isKeyRepeat(event)'), action_body.index(action))
            for forbidden in ('confirm(', 'submit(', 'pressBegan(', 'sendAction', 'performClick'):
                self.assertNotIn(forbidden, action_body)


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


class AccessibilityFixtureTests(unittest.TestCase):
    def test_fixture_stays_offscreen_and_silent(self):
        fixture = code(FIXTURE.read_text())
        for forbidden in ('orderFront', 'makeKey', '.run()', 'activate(', '.show()', 'installWatchers', 'CGWindowList',
                          'NSAccessibility.post', 'AXUIElement', 'CGEvent', 'postEvent', 'sendEvent', 'performClick',
                          'sendAction', 'AVAudio', 'SFSpeech', 'NSSpeechSynthesizer', 'Process(', 'URLSession'):
            self.assertNotIn(forbidden, fixture)
        self.assertIn('.prohibited', fixture)
        self.assertIn('announcementSink = sink', fixture)
        self.assertEqual(1, FIXTURE.read_text().count(MAIN_MARK))


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class AccessibilityRunTests(unittest.TestCase):
    def test_builds_swift5(self):
        with tempfile.TemporaryDirectory() as folder:
            _, built = build(Path(folder), '5')
        self.assertEqual(0, built.returncode, built.stderr[-6000:])

    def test_accessibility(self):
        with tempfile.TemporaryDirectory() as folder:
            binary, built = build(Path(folder), '6')
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            own = [line for line in built.stderr.splitlines()
                   if 'warning:' in line and ('LiveController.swift' in line or 'main.swift' in line)]
            self.assertEqual([], own)
            try:
                result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=folder,
                                        stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired as expired:
                self.fail(f'fixture timed out: {expired}')
        output = result.stdout + result.stderr
        if result.returncode == UNAVAILABLE and 'appkit-unavailable' in output:
            self.skipTest('needs a logged-in GUI session for AppKit views')
        self.assertEqual(0, result.returncode, output)
        self.assertIn('live-accessibility-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
