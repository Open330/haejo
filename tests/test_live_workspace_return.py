"""Cmd-Tab back to a Live home that stepped aside for a hand-off, and manual
opens ending a waiting hand-off.

The two pure decisions (homeAsideAfterResign, shouldReturnAsideHome) are
extracted verbatim from setup/main.swift and compiled with a synthetic driver
in Swift 5 and Swift 6 language modes: only booleans go in, nothing is shown,
activated or looked up. The AppKit shell around them (the delegate methods,
the close observer, showLive/openAgent's cancel) is pinned by source checks,
since running it would need a real desktop session.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT/'setup/main.swift'


def _block(source, signature):
    """The declaration starting at `signature` through its matching brace."""
    start = source.index(signature)
    open_at = source.index('{', start)
    depth = 0
    for i in range(open_at, len(source)):
        if source[i] == '{':
            depth += 1
        elif source[i] == '}':
            depth -= 1
            if depth == 0:
                return source[start:i + 1]
    raise AssertionError(f'unbalanced block for {signature!r}')


def _code(source):
    """`source` without `//` comments, so checks see only what compiles."""
    return re.sub(r'//[^\n]*', '', source)


def _live(main):
    start = main.index('#if HAEJO_LIVE\n    @MainActor @objc func showLive()')
    return main[start:main.index('#else', start)]


RESIGN_SIG = 'nonisolated static func homeAsideAfterResign('
RETURN_SIG = 'nonisolated static func shouldReturnAsideHome('

DRIVER = r'''
import Foundation

// Everything lives in one local do block: no top-level (main-actor) state, so
// the same driver compiles in Swift 5 and Swift 6 modes without @MainActor.
do {
    var failures = 0
    func expect(_ ok: Bool, _ name: String) { if !ok { failures += 1; print("FAIL", name) } }

    // Resign: marks only a home the hand-off ordered out (not visible, not minimised).
    expect(Aside.homeAsideAfterResign(wasAside: false, handoffInFlight: true, homeVisible: false, homeMiniaturized: false),
           "a waiting hand-off with the home ordered out marks it")
    expect(!Aside.homeAsideAfterResign(wasAside: false, handoffInFlight: false, homeVisible: false, homeMiniaturized: false),
           "a closed or never-shown home is not marked without a hand-off")
    expect(!Aside.homeAsideAfterResign(wasAside: false, handoffInFlight: true, homeVisible: true, homeMiniaturized: false),
           "a visible home is never aside")
    expect(!Aside.homeAsideAfterResign(wasAside: true, handoffInFlight: false, homeVisible: false, homeMiniaturized: true),
           "a minimised home is the Dock's, not aside")
    expect(Aside.homeAsideAfterResign(wasAside: true, handoffInFlight: false, homeVisible: false, homeMiniaturized: false),
           "a mark survives a later deactivation while still aside")
    expect(!Aside.homeAsideAfterResign(wasAside: true, handoffInFlight: false, homeVisible: true, homeMiniaturized: false),
           "seen again forgets the mark")

    func ret(steppedAside: Bool = true, liveAvailable: Bool = true, regular: Bool = true, active: Bool = true,
             hidden: Bool = false, handoffInFlight: Bool = false, homeVisible: Bool = false,
             homeMiniaturized: Bool = false, modal: Bool = false, settingUpPermissions: Bool = false,
             panelsBusy: Bool = false) -> Bool {
        Aside.shouldReturnAsideHome(steppedAside: steppedAside, liveAvailable: liveAvailable, regular: regular,
                                    active: active, hidden: hidden, handoffInFlight: handoffInFlight,
                                    homeVisible: homeVisible, homeMiniaturized: homeMiniaturized, modal: modal,
                                    settingUpPermissions: settingUpPermissions, panelsBusy: panelsBusy)
    }
    expect(ret(), "Cmd-Tab back to a regular app with its home aside shows the home")
    expect(!ret(steppedAside: false), "initial launch and any ordinary activation never reopen")
    expect(!ret(liveAvailable: false), "public Live-off never reopens")
    expect(!ret(regular: false), "background and menu-bar-only mode never reopen")
    expect(!ret(active: false), "an app that is not active never shows it")
    expect(!ret(hidden: true), "a hidden app is left hidden")
    expect(!ret(handoffInFlight: true), "a waiting hand-off decides on its own")
    expect(!ret(homeVisible: true), "a visible home is left as it is")
    expect(!ret(homeMiniaturized: true), "a minimised home stays in the Dock")
    expect(!ret(modal: true), "an approval or modal sheet keeps the front")
    expect(!ret(settingUpPermissions: true), "permission setup keeps its page and watch")
    expect(!ret(panelsBusy: true), "recording, sending or reviewing panels keep the front")

    if failures == 0 { print("live-workspace-return-pass") } else { exit(1) }
}
'''


def extracted_swift():
    main = MAIN.read_text()
    resign = _block(main, RESIGN_SIG).replace('nonisolated ', '', 1)
    returning = _block(main, RETURN_SIG).replace('nonisolated ', '', 1)
    return 'import Foundation\n\nenum Aside {\n    ' + resign + '\n\n    ' + returning + '\n}\n'


@unittest.skipUnless(sys.platform == 'darwin', 'swiftc on macOS required')
@unittest.skipUnless(shutil.which('swiftc'), 'swiftc required')
class AsideDecisionTests(unittest.TestCase):
    def _run(self, version):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder/'Extracted.swift').write_text(extracted_swift())
            (folder/'main.swift').write_text(DRIVER)
            binary = folder/'check'
            built = subprocess.run(['swiftc', '-swift-version', version, 'Extracted.swift', 'main.swift',
                                    '-o', str(binary)], cwd=folder, capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-workspace-return-pass', result.stdout)

    def test_decisions_swift5(self):
        self._run('5')

    def test_decisions_swift6(self):
        self._run('6')


class WorkspaceReturnSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = MAIN.read_text()
        cls.live = _live(cls.main)
        cls.active = _block(cls.main, 'func applicationDidBecomeActive(_ notification: Notification)')
        cls.resign = _code(_block(cls.live, 'func applicationDidResignActive(_ notification: Notification)'))
        cls.returning = _code(_block(cls.live, '@MainActor private func returnAsideHome()'))
        cls.clear = _code(_block(cls.live, 'private func clearHomeAside()'))

    def test_return_is_live_only_and_runs_after_the_refresh(self):
        self.assertIn('#if HAEJO_LIVE\n        // After the refresh', self.active)
        refresh = self.active.index('if helper != nil { refreshConnection(); check() }')
        ret = self.active.index('returnAsideHome()')
        self.assertLess(refresh, ret)
        # The call sits inside its own Live-only block.
        self.assertLess(self.active.index('#if HAEJO_LIVE'), ret)
        self.assertLess(ret, self.active.index('#endif'))
        outside = re.sub(r'#if HAEJO_LIVE\n.*?#endif', '', self.main, flags=re.S)
        for name in ('returnAsideHome', 'homeSteppedAside', 'applicationDidResignActive', 'clearHomeAside',
                     'shouldReturnAsideHome', 'homeAsideAfterResign'):
            self.assertNotIn(name, outside, name)
        for name in ('func applicationDidResignActive(', '@MainActor private func returnAsideHome()',
                     'private var homeSteppedAside = false', RESIGN_SIG, RETURN_SIG):
            self.assertEqual(1, self.main.count(name), name)
            self.assertIn(name, self.live, name)

    def test_resign_only_marks_or_forgets(self):
        r = self.resign
        self.assertIn('guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),', r)
        self.assertIn('let home = activityCenter?.window else { clearHomeAside(); return }', r)
        self.assertIn('handoffInFlight: liveHandoffTask != nil', r)
        self.assertIn('homeVisible: home.isVisible, homeMiniaturized: home.isMiniaturized', r)
        self.assertIn('guard aside else { clearHomeAside(); return }', r)
        # One close observer per mark, on that home only.
        mark = r.index('homeSteppedAside = true')
        self.assertLess(r.index('guard !homeSteppedAside else { return }'), mark)
        self.assertIn('name: NSWindow.willCloseNotification, object: home)', r)
        self.assertLess(mark, r.index('addObserver('))
        for forbidden in ('orderFront', 'makeKey', 'activate', 'Activation', 'unhide', 'close()', 'orderOut',
                          'showLive', 'openAgent', 'cancelLiveHandoff', 'setActivationPolicy', 'presentHome',
                          'workspaceWillShow'):
            self.assertNotIn(forbidden, r, forbidden)

    def test_close_forgets_before_any_reactivation(self):
        closed = _code(_block(self.live, '@objc private func homeAsideClosed(_ notification: Notification)'))
        self.assertIn('clearHomeAside()', closed)
        c = self.clear
        self.assertIn('guard homeSteppedAside else { return }', c)
        self.assertIn('homeSteppedAside = false', c)
        self.assertIn('NotificationCenter.default.removeObserver(self, name: NSWindow.willCloseNotification, '
                      'object: nil)', c)
        # Only this code observes window closes on the app delegate.
        self.assertEqual(1, self.main.count('addObserver(self, selector: #selector(homeAsideClosed(_:))'))
        self.assertEqual(2, self.main.count('NSWindow.willCloseNotification'))

    def test_return_is_guarded_one_shot_and_activates_nothing(self):
        r = self.returning
        self.assertTrue(r.split('{', 1)[1].lstrip().startswith('guard homeSteppedAside else { return }'))
        self.assertIn('guard let center = activityCenter, let home = center.window else { clearHomeAside(); return }', r)
        self.assertIn('if home.isVisible || home.isMiniaturized { clearHomeAside(); return }', r)
        for fact in ('liveAvailable: LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)',
                     'regular: NSApp.activationPolicy() == .regular', 'active: NSApp.isActive',
                     'hidden: NSApp.isHidden', 'handoffInFlight: liveHandoffTask != nil',
                     'modal: NSApp.modalWindow != nil',
                     'settingUpPermissions: watch != nil || center.isShowingPermissions',
                     'panelsBusy: liveController?.isBusy == true || agentHolds'):
            self.assertIn(fact, r, fact)
        self.assertIn('let agentHolds = agentController.map { $0.isBusy || !$0.canAcceptHomeDraft } ?? false', r)
        decide = r.index('guard Self.shouldReturnAsideHome(')
        forget = r.index('clearHomeAside()\n        home.makeKeyAndOrderFront(nil)')
        self.assertLess(decide, forget)
        self.assertEqual(1, r.count('makeKeyAndOrderFront('))
        # The app is already active: nothing is activated, unhidden, made,
        # closed, or switched in the Dock; the page is not changed.
        for forbidden in ('activate', 'Activation', 'unhide', 'setActivationPolicy', 'close()', 'orderOut',
                          'presentLive', 'presentHome', 'selectLivePage', 'showLive', 'openAgent', 'workspace()',
                          'LiveController(', 'LiveAgentController(', 'cancelLiveHandoff', 'deminiaturize'):
            self.assertNotIn(forbidden, r, forbidden)

    def test_return_rule_requires_every_condition(self):
        rule = _code(_block(self.main, RETURN_SIG))
        body = rule.split('{', 1)[1]
        self.assertNotIn('||', body)
        for term in ('steppedAside', 'liveAvailable', 'regular', 'active', '!hidden', '!handoffInFlight',
                     '!homeVisible', '!homeMiniaturized', '!modal', '!settingUpPermissions', '!panelsBusy'):
            self.assertIn(term, body, term)
        self.assertEqual(10, body.count('&&'))


class ManualOpenCancelsHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live = _live(MAIN.read_text())
        cls.show = _code(_block(cls.live, '@MainActor @objc func showLive()'))
        cls.open = _code(_block(cls.live, '@MainActor func openAgent(draft: String)'))

    CANCEL = 'if liveHandoffTask != nil { cancelLiveHandoff() }'

    def test_show_live_cancels_a_waiting_handoff_before_anything_opens_or_closes(self):
        s = self.show
        guard = s.index('guard let root, LiveController.isAvailable(')
        cancel = s.index(self.CANCEL)
        self.assertLess(guard, cancel)
        for later in ('agent.close()', 'agent.show(draft: "")', 'agent.keepForLiveSwitch()',
                      'LiveController(root: root)', 'live.show()'):
            self.assertLess(cancel, s.index(later), later)
        self.assertEqual(1, s.count('cancelLiveHandoff()'))

    def test_open_agent_cancels_a_waiting_handoff_before_anything_opens_or_closes(self):
        o = self.open
        guard = o.index('guard LiveController.isAvailable(')
        cancel = o.index(self.CANCEL)
        self.assertLess(guard, cancel)
        for later in ('live.show()', 'live.keepForAgentSwitch()', 'endTabMonitor()', 'LiveAgentController()',
                      'liveController?.close()',
                      'agent.show(draft: handed)'):
            self.assertLess(cancel, o.index(later), later)
        self.assertEqual(1, o.count('cancelLiveHandoff()'))

    def test_handoff_finish_clears_its_task_before_calling_show_live(self):
        # So the guarded cancel never fires for the hand-off's own show (and
        # never disturbs the pin that finish opens Live with).
        finish = _code(_block(self.live, '@MainActor private func finishLiveHandoff('))
        self.assertLess(finish.index('liveHandoffTask = nil'), finish.index('showLive()'))


if __name__ == '__main__':
    unittest.main()
