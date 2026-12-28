"""Offscreen checks of the agent panel's Safari tab guard (preview.13, test only).

Builds tests/fixtures/live_agent_tab_panel.swift on top of the general agent panel
harness (tests/fixtures/live_agent_panel.swift, read as text and never edited):
its companion and this one's are appended to a temporary copy of
setup/LiveAgentController.swift; its main (minus the final run call) and this
one's follow the stubs from live_controller_check.swift. The tab check is an
injected LiveAgentTabCheck that only counts and holds replies. Nothing is ordered
on screen, the activation policy is .prohibited, and no Safari, monitor, Apple
Event, speech, Tend, process, connection or event is used.

The source checks pin what the offscreen run cannot reach: in production (the
signed host) the guard is required for every Safari review even without an
offered check, the app hands over only its own claimed monitor, and the
offscreen replicas of the click and the opens match the real entry points.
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
APP = ROOT / 'setup/main.swift'
CONTROLLER = ROOT / 'setup/LiveController.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
HARNESS = ROOT / 'tests/fixtures/live_agent_panel.swift'
TAB = ROOT / 'tests/fixtures/live_agent_tab_panel.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
DEFAULTS = ROOT / 'setup/LiveAgentDefaults.swift'
INTENT = ROOT / 'setup/LiveAgentIntent.swift'
SWIFTC = shutil.which('swiftc')
MAIN_MARK = '\n// @@ main\n'
STUB_END = '@MainActor func run()'
HARNESS_EXIT = '\nexit(MainActor.assumeIsolated { agentRun() })'
TAB_EXIT = '\nexit(MainActor.assumeIsolated { tabRun() })'
UNAVAILABLE = 3
# Two bundles times the per-bundle scenarios, plus the unscoped ones; the run prints its own count.
MIN_SCENARIOS = 80
REQUIRED = 'tabRequired = takeTabCheck != nil || LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)'


def code(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def body(source, signature):
    return source.split(signature, 1)[1].split('\n    }\n', 1)[0]


def in_order(text, parts):
    """Each part found after the previous one; returns the first missing part, or None."""
    at = 0
    for part in parts:
        found = text.find(part, at)
        if found < 0:
            return part
        at = found + len(part)
    return None


def target():
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return f'arm64-apple-macos{found.group(1)}' if found else None


def build(folder):
    companion, main = HARNESS.read_text().split(MAIN_MARK, 1)
    harness_main, rest = main.rsplit(HARNESS_EXIT, 1)
    assert not rest.strip(), 'the general harness must end with its one run call'
    tab_companion, tab_main = TAB.read_text().split(MAIN_MARK, 1)
    stubs = STUBS.read_text().split(STUB_END, 1)[0]
    (folder / 'LiveAgentController.swift').write_text(PANEL.read_text() + '\n' + companion + '\n' + tab_companion)
    (folder / 'LiveController.swift').write_text(CONTROLLER.read_text())
    (folder / 'main.swift').write_text(stubs + '\n' + harness_main + '\n' + tab_main)
    shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
    shutil.copy2(DEFAULTS, folder / 'LiveAgentDefaults.swift')
    shutil.copy2(INTENT, folder / 'LiveAgentIntent.swift')
    flags = ['-swift-version', '6']
    if target():
        flags += ['-target', target()]
    binary = folder / 'agent_tab_panel'
    built = subprocess.run([SWIFTC, *flags, 'RuntimeStatus.swift', 'LiveController.swift', 'LiveAgentDefaults.swift',
                            'LiveAgentIntent.swift', 'LiveAgentController.swift', 'main.swift', '-o', str(binary)],
                           cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


class LiveAgentTabGuardSourceTests(unittest.TestCase):
    """What production does that the offscreen binary (not the signed host) cannot show."""

    def setUp(self):
        self.source = code(PANEL.read_text())
        self.app = code(APP.read_text())

    def test_production_requires_the_check_for_every_safari_review(self):
        self.assertIn('static let tabBundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]',
                      self.source)
        review = body(self.source, 'private func prepareReview(draft: String, target: LiveTarget) -> LivePanelWindow {')
        self.assertIn('if let reference, Self.tabBundles.contains(reference.bundle) {', review)
        # The signed host requires it on its own: a missing or nil check never turns the guard off.
        self.assertIn(REQUIRED, review)
        # Set after prepare's reset, so nothing from an earlier open carries over.
        self.assertLess(review.index('prepare(draft: text'), review.index(REQUIRED))
        # The only writers: this one and the reset to false. Nothing outside the controller may set it.
        self.assertEqual([REQUIRED.split(' = ', 1)[1], 'false'], re.findall(r'^\s+tabRequired = (.+)$', self.source, re.M))
        for name in ('tabRequired', 'tabVerified', 'tabCheck', 'tabPending', 'tabSpent'):
            self.assertRegex(self.source, rf'\n    private var {name}\b', name)
        self.assertIn('tabRequired = false', body(self.source, 'private func resetTab() {'))
        for signature in ('func close() {', 'private func prepare(draft: String, review: LiveAgentReview? = nil) -> LivePanelWindow {'):
            self.assertIn('resetTab()', body(self.source, signature), signature)
        # The one-shot is taken in one place only.
        self.assertEqual(1, self.source.count('takeTabCheck?('))
        self.assertNotIn('takeTabCheck', body(self.source, 'func show(draft: String) {'))

    def test_every_send_passes_the_one_confirm_and_its_tab_side(self):
        checked = body(self.source, '@discardableResult private func confirmChecked(_ id: UInt64) -> Bool {')
        self.assertIn('guard windowStillShown(), tabCleared(id) else { return false }', checked)
        self.assertLess(checked.index('tabCleared(id)'), checked.index('session.confirm(approvalID: id)'))
        self.assertEqual(1, self.source.count('session.confirm(approvalID:'))
        cleared = body(self.source, 'private func tabCleared(_ id: UInt64) -> Bool {')
        for part in ('guard tabRequired, !tabVerified, let session, let reference = review?.reference,',
                     'reference.isIncluded(in: session.draft) else { return true }',
                     'if tabPending == nil { startTabCheck(id, reference: reference) }', 'return false'):
            self.assertIn(part, cleared)
        # Only a passed check's own confirm skips it, and only around that one call.
        self.assertEqual(1, self.source.count('tabVerified = true'))
        replied = body(self.source, 'private func tabReplied(_ ok: Bool, serial: UInt64) {')
        self.assertIsNone(in_order(replied, ('guard let pending = tabPending, pending.serial == serial else { return }',
                                             'tabCheck?.cancel()', 'guard ok, tabStillHolds(pending) else {',
                                             'dropWindowBlock(pending.reference)', 'tabVerified = true',
                                             'confirmChecked(pending.approval)', 'tabVerified = false')))
        holds = body(self.source, 'private func tabStillHolds(_ pending: TabPending) -> Bool {')
        for part in ('epoch == pending.epoch', 'automaticShown()', 'desktopAvailable()', 'draftView.string == pending.draft',
                     'session.draft == pending.draft', 'session.execute == pending.execute',
                     'session.approvalID == pending.approval', 'sendControl.boundKey == pending.approval',
                     'session.selected == pending.destination', '!session.isRecording', '!session.isSending',
                     'session.canEdit', '!session.canReview', 'review?.reference == pending.reference',
                     'quickToken == pending.quickToken', 'quickProblem(plan) == nil', 'quickTaskHolds(plan)',
                     'quickWindowInFront?(pending.reference) == true'):
            self.assertIn(part, holds)
        start = body(self.source, 'private func startTabCheck(_ id: UInt64, reference: LiveAgentWindowReference) {')
        self.assertIn('tabTimeout = after(Self.tabWait)', start)
        self.assertLess(start.index('tabTimeout = after('), start.index('check.start('))
        self.assertIn('static let tabWait: TimeInterval = 3', self.source)
        # The person's activity and the global stop end a waiting check.
        self.assertIn('stopTabCheck()', body(self.source, '@discardableResult private func userActivity() -> Bool {'))
        self.assertIn('stopTabCheck()', body(self.source, 'private func runtimeStop() {'))

    def test_the_one_shot_reads_one_reply_and_cancels_once(self):
        check = self.source.split('@MainActor final class LiveAgentTabCheck {', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('guard let verify = verifyBody, cancelBody != nil else { return false }', check)
        self.assertLess(check.index('verifyBody = nil'), check.index('verify { [weak self] ok in'))
        self.assertIn('guard let self, self.cancelBody != nil, !self.answered else { return }', check)
        cancel = check.split('func cancel() {', 1)[1]
        self.assertIsNone(in_order(cancel, ('verifyBody = nil', 'guard let body = cancelBody else { return }',
                                            'cancelBody = nil', 'body()')))

    def test_the_app_hands_over_only_its_claimed_monitor(self):
        wired = body(self.app, '@MainActor private func wiredAgent(_ agent: LiveAgentController) -> LiveAgentController {')
        self.assertRegex(wired, r'if agent\.takeTabCheck == nil \{\s*agent\.takeTabCheck = tabClaim\s*\}')
        claim = body(self.app, '@MainActor private func claimTabCheck(_ reference: LiveAgentWindowReference) -> LiveAgentTabCheck? {')
        self.assertIn('guard tabClaimOpen, let monitor = tabMonitor, let pending = tabMonitorWindow,', claim)
        self.assertIn('pending == reference else { return nil }', claim)
        self.assertIsNone(in_order(claim, ('tabClaimOpen = false', 'tabMonitor = nil', 'tabMonitorWindow = nil',
                                           'LiveAgentTabCheck(verify:', 'cancel: { monitor.stop() }')))
        review = body(self.app, '@MainActor func reviewWithAgent(draft: String, target: LiveTarget) {')
        self.assertIn('defer { if outerSwitch { tabClaimOpen = false; endTabMonitor() } }', review)
        self.assertLess(review.index('tabClaimOpen = true'), review.index('agent.showReview(draft: draft, target: target)'))
        self.assertEqual(1, self.app.count('tabClaimOpen = true'))
        begin = body(self.app, '@MainActor private func beginTabMonitor(_ target: LiveTarget) {')
        self.assertIn('LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)', begin)
        self.assertIn('LiveSafariMonitor.bundles.contains(target.bundle)', begin)

    def test_tab_lines_name_nothing(self):
        for name in ('quickTabChecking', 'quickTabNotice', 'quickTabLate', 'quickTabUnavailable', 'quickTabStopped'):
            line = re.search(rf'static let {name} = "([^"]*)"', self.source)
            self.assertIsNotNone(line, name)
            self.assertNotIn('\\(', line.group(1), name)
            for claim in ('성공', '검증', '확인됐', '완료됐'):
                self.assertNotIn(claim, line.group(1), name)


class LiveAgentTabHarnessSourceTests(unittest.TestCase):
    """The offscreen replicas match the real entry points; the fixture stays offscreen."""

    def setUp(self):
        self.source = code(PANEL.read_text())
        self.fixture = code(TAB.read_text())

    def replica(self, signature):
        return body(self.fixture, signature)

    def test_click_replica_is_send_clicked_after_its_event_guard(self):
        real = body(self.source, 'private func sendClicked() {')
        self.assertIn('event.type == .leftMouseUp, event.window === panel', real)
        steps = ('endQuick(nil)', 'if draftView.hasMarkedText() { draftView.unmarkText(); pushDraft(); return }',
                 'guard draftView.string == session.draft else { pushDraft(); return }',
                 'guard let id = session.approvalID, sendControl.boundKey == id else { return }', 'confirmChecked(id)')
        self.assertIsNone(in_order(real, steps))
        mine = self.replica('func tabTestClick() {')
        self.assertIsNone(in_order(mine, ('guard isOpen, let session else { return }',) + steps))
        # The real click has exactly these statements after its guard; nothing extra is skipped by the replica.
        after = real.split('else { return }', 1)[1]
        self.assertEqual(len(steps), len([line for line in after.split('\n') if line.strip()]))

    def test_open_replicas_are_the_real_opens_without_guard_or_placing(self):
        review = body(self.source, 'func showReview(draft: String, target: LiveTarget) {')
        steps = ('let released = nextReleasedSpeech', 'nextReleasedSpeech = false', 'userActivity()',
                 'keepsOpen(draft: draft)', 'prepareReview(draft: draft, target: target)', 'render()',
                 'if released { quickStart(spoken: draft, origin: .live) }')
        self.assertIsNone(in_order(review, steps))
        self.assertIsNone(in_order(self.replica('func tabTestShowReview(draft: String, target: LiveTarget) {'), steps))
        show = body(self.source, 'func show(draft: String) {')
        steps = ('nextReleasedSpeech = false', 'userActivity()', 'keepsOpen(draft: draft)', 'prepare(draft: draft)',
                 'suggestHanded(draft)', 'render()')
        self.assertIsNone(in_order(show, steps))
        self.assertIsNone(in_order(self.replica('func tabTestOpenDirect(draft: String) {'), steps))
        self.assertNotIn('quickStart(', show)

    def test_fixture_stays_offscreen_and_fake(self):
        for forbidden in ('orderFront', 'makeKey', '.run()', 'activate(', '.show(', 'NSScreen', 'AVAudio', 'SFSpeech',
                          'addGlobalMonitor', 'addLocalMonitor', 'Process(', 'NSWorkspace', 'URLSession', 'NSEvent',
                          'mouseDown', 'mouseUp', 'performClick', 'sendAction', 'LiveAgentController()', 'LiveSpeech()',
                          'LiveTendTransport()', 'DistributedNotificationCenter', 'LiveSafariMonitor', 'NSAppleScript',
                          'osascript', 'CGEvent', 'UserDefaults.standard', 'LiveAgentDefaults()', 'sendClicked()'):
            self.assertNotIn(forbidden, self.fixture, forbidden)
        for required in ('.prohibited', 'CGSessionCopyCurrentDictionary', 'LiveAgentTabCheck(verify:',
                         'controller.takeTabCheck = {', 'MemoryDefaults()'):
            self.assertIn(required, self.fixture)
        self.assertEqual(1, TAB.read_text().count(MAIN_MARK))
        self.assertTrue(TAB.read_text().rstrip().endswith(TAB_EXIT.strip()))
        # The general harness this builds on: one split mark, one run call at its very end.
        harness = HARNESS.read_text()
        self.assertEqual(1, harness.count(MAIN_MARK))
        self.assertTrue(harness.rstrip().endswith(HARNESS_EXIT.strip()))
        self.assertIn(STUB_END, STUBS.read_text())

    def test_fixture_drives_every_case(self):
        for part in ('com.apple.Safari"', 'com.apple.SafariTechnologyPreview"', 'com.apple.TextEdit"',
                     'spy.answer(true)', 'spy.answer(false)', 'spy.answerAll(', 'spy.replies.first?(true)',
                     'TabRig(offer: false)', 'spy.immediate = ok', 'rig.advance(LiveAgentController.tabWait',
                     '.tabTestClose()', '.tabTestCancel()', '.tabTestEscape()', '.tabTestTalk()', 'tabTestChoose(2)',
                     'tabTestRuntimeStop()', 'tabTestType(edited)', 'tabTestToggleWindowRef(true)',
                     'tabTestToggleWindowRef(false)', 'rig.direct(', 'released: true', 'TabRig(preferences: true)',
                     'rig.prefs.setQuickTasks(true)', 'c.takeTabCheck = nil', '.windowFront = false',
                     'rig.windowShown = false', '$0.prefs.pin(agentDests[1])', '$0.fake.fresh?(tabWords)',
                     'LiveAgentController.quickTabLate', 'LiveAgentController.quickTabUnavailable',
                     'LiveAgentController.quickTabNotice', 'LiveAgentController.quickTabStopped'):
            self.assertIn(part, self.fixture, part)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveAgentTabPanelRunTests(unittest.TestCase):
    def test_tab_guard_offscreen(self):
        with tempfile.TemporaryDirectory() as work:
            binary, built = build(Path(work))
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=180, cwd=work,
                                    stdin=subprocess.DEVNULL)
            if result.returncode == UNAVAILABLE:
                self.skipTest('no GUI session for headless AppKit')
            log = result.stdout + result.stderr
            self.assertEqual(0, result.returncode, log)
            self.assertNotIn('FAIL', log)
            found = re.search(r'live-agent-tab-pass (\d+)', log)
            self.assertIsNotNone(found, log)
            self.assertGreaterEqual(int(found.group(1)), MIN_SCENARIOS, log)


if __name__ == '__main__':
    unittest.main()
