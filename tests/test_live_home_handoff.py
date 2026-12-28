"""Haejo Live home hand-off ('라이브 시작' on the home page) and its Mac-app wiring.

The pure Swift that decides the hand-off is extracted verbatim from
setup/main.swift (LiveHandoffStep, liveHandoffStep, LiveHandoffFinish,
liveHandoffFinish, liveHandoffTarget) and
setup/LiveController.swift (LiveTarget ... LiveTargetPicker, LiveText.display)
and compiled with tests/fixtures/live_home_handoff.swift in Swift 5 and Swift 6
language modes. The driver feeds synthetic CGWindowList rows and process facts
only: nothing is shown, activated, captured or looked up.

The AppKit shell around it (startLiveFromHome's poll Task, foreground-only
Dock mode, workspace menus and home wiring, startup surface/resume, Live-off
stubs) is pinned by source checks, since running it would need a real
desktop session.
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
CONTROLLER = ROOT/'setup/LiveController.swift'
PERMISSION_STATE = ROOT/'setup/PermissionState.swift'
FIXTURE = ROOT/'tests/fixtures/live_home_handoff.swift'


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


def _between(source, first, last):
    start = source.index(first)
    return source[start:source.index(last, start)]


def extracted_swift():
    main = MAIN.read_text()
    controller = CONTROLLER.read_text()
    target = _between(controller, '// MARK: Target', '// MARK: Text and numbers')
    display = _block(controller, 'static func display(_ text: String, limit: Int) -> String')
    step_enum = re.search(r'enum LiveHandoffStep: Equatable \{[^}]*\}', main).group(0)
    # Only the `nonisolated` modifier is dropped: it is meaningful on the
    # app's @MainActor delegate, redundant on this plain enum.
    step = _block(main, 'nonisolated static func liveHandoffStep(').replace('nonisolated ', '', 1)
    finish_enum = re.search(r'enum LiveHandoffFinish: Equatable \{[^}]*\}', main).group(0)
    finish = _block(main, 'nonisolated static func liveHandoffFinish(').replace('nonisolated ', '', 1)
    handoff = _block(main, 'nonisolated static func liveHandoffTarget(').replace('nonisolated ', '', 1)
    return ('import AppKit\nimport CoreGraphics\n\n' + target +
            '\nenum LiveText {\n    ' + display + '\n}\n\n'
            'enum Handoff {\n    ' + step_enum + '\n\n    ' + step + '\n\n    ' + finish_enum + '\n\n    ' +
            finish + '\n\n    ' + handoff + '\n}\n')


def _function(source, signature):
    return _block(source, signature)


def _code(source):
    """`source` with `//` line comments removed (string literals kept), so
    safeguard checks see only executable Swift, never the prose about it."""
    out = []
    for line in source.split('\n'):
        in_string = False
        cut = len(line)
        i = 0
        while i < len(line):
            ch = line[i]
            if in_string and ch == '\\':
                i += 2
                continue
            if ch == '"':
                in_string = not in_string
            elif not in_string and line.startswith('//', i):
                cut = i
                break
            i += 1
        out.append(line[:cut].rstrip())
    return '\n'.join(out)


@unittest.skipUnless(sys.platform == 'darwin', 'CoreGraphics required')
@unittest.skipUnless(shutil.which('swiftc'), 'swiftc required')
class HandoffLogicTests(unittest.TestCase):
    def _run(self, version):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder/'Extracted.swift').write_text(extracted_swift())
            shutil.copyfile(FIXTURE, folder/'main.swift')
            binary = folder/'check'
            built = subprocess.run(['swiftc', '-swift-version', version, 'Extracted.swift', 'main.swift',
                                    '-o', str(binary)], cwd=folder, capture_output=True, text=True, timeout=300)
            self.assertEqual(0, built.returncode, built.stderr)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-home-handoff-pass', result.stdout)

    def test_handoff_logic_swift5(self):
        self._run('5')

    def test_handoff_logic_swift6(self):
        self._run('6')


class HandoffShellSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = MAIN.read_text()
        cls.start = _function(cls.main, '@MainActor func startLiveFromHome()')
        cls.task = _block(cls.start, 'liveHandoffTask = Task')
        # Comment-free copies: the comments describe "no activation" and must
        # neither satisfy nor trip the checks below.
        cls.start_code = _code(cls.start)
        cls.task_code = _block(cls.start_code, 'liveHandoffTask = Task')

    def test_extraction_is_inside_the_live_only_section(self):
        live = _between(self.main, '#if HAEJO_LIVE\n    @MainActor @objc func showLive()', '#else')
        for name in ('func startLiveFromHome()', 'static func liveHandoffStep(', 'static func liveHandoffTarget(',
                     'static func liveHandoffFinish(', 'private func finishLiveHandoff(',
                     'func cancelLiveHandoff()', 'func workspaceWillShow()', 'func workspaceClosed()'):
            self.assertIn(name, live)

    def test_start_preconditions_never_hand_off_a_hidden_minimized_or_modal_home(self):
        s = self.start
        self.assertIn('guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }', s)
        busy = s.index('liveController?.isBusy == true || agentController?.isBusy == true { showLive(); return }')
        # An idle agent panel holding a draft, answer or countdown keeps the
        # switch from going on, before the home steps aside or anything activates.
        kept = s.index('if agentController?.keepForLiveSwitch() == true { return }')
        single = s.index('guard liveHandoffTask == nil else { return }')
        front = s.index('guard NSApp.isActive, NSApp.modalWindow == nil, let home = activityCenter?.window,')
        self.assertLess(busy, kept)
        self.assertLess(kept, single)
        self.assertLess(kept, s.index('home.orderOut(nil)'))
        self.assertLess(kept, s.index('NSApp.yieldActivation(to: app)'))
        self.assertIn('home.isVisible, !home.isMiniaturized else { showLive(); return }', s)
        rows = s.index('CGWindowListCopyWindowInfo(')
        self.assertLess(busy, single)
        self.assertLess(single, front)
        self.assertLess(front, rows)

    def test_target_is_rechecked_against_the_live_process_before_any_activation(self):
        s = self.start_code
        self.assertIn('[.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID', s)
        self.assertIn('Self.liveHandoffTarget(ownPID: getpid(), windows: rows,', s)
        self.assertIn('app: Self.runningApp', s)
        self.assertIn('let app = NSRunningApplication(processIdentifier: expected.pid), !app.isTerminated,', s)
        self.assertIn('app.bundleIdentifier == expected.bundle else {', s)
        guard_end = s.index('showLive(); return\n        }', s.index('app.bundleIdentifier == expected.bundle'))
        epoch = s.index('liveHandoffEpoch &+= 1')
        self.assertGreater(epoch, guard_end)
        for effect in ('home.orderOut(nil)', 'NSApp.yieldActivation(to: app)',
                       'app.activate(from: NSRunningApplication.current, options: [])'):
            self.assertGreater(s.index(effect), epoch, effect)
            self.assertLess(s.index(effect), s.index('liveHandoffTask = Task'), effect)
        # The home only steps aside: never closed or minimised by the hand-off.
        for forbidden in ('home.close()', 'performClose', 'miniaturize(', 'performMiniaturize'):
            self.assertNotIn(forbidden, s)
        # Exactly one activation (and one yield), both of the app just checked
        # against the live process, both before the poll task starts.
        self.assertEqual(1, len(re.findall(r'\bactivate\(', s)))
        self.assertEqual(1, s.count('yieldActivation('))
        self.assertNotIn('NSApp.activate', s)
        # The poll task never activates, yields to, unhides or raises anything:
        # however it ends, no unexpected app can be brought forward by it.
        for forbidden in ('activate', 'Activation', 'unhide', 'makeKeyAndOrderFront', 'NSRunningApplication('):
            self.assertNotIn(forbidden, self.task_code, forbidden)
        # Its liveness recheck is a pure lookup of the same pid and bundle.
        running = _code(_function(self.main, 'private static func handoffAppRunning(_ expected: LiveTarget) -> Bool'))
        self.assertIn('guard let app = NSRunningApplication(processIdentifier: expected.pid), !app.isTerminated '
                      'else { return false }', running)
        self.assertIn('return app.bundleIdentifier == expected.bundle', running)
        for forbidden in ('activate', 'Activation', 'unhide', 'orderFront', 'showLive'):
            self.assertNotIn(forbidden, running, forbidden)

    def test_runtime_app_lookup_excludes_hidden_and_terminated_processes(self):
        lookup = _function(self.main, 'nonisolated static func runningApp(_ pid: pid_t) -> LiveFrontApp?')
        self.assertIn('!app.isTerminated, !app.isHidden else { return nil }', lookup)
        self.assertIn('regular: app.activationPolicy == .regular', lookup)

    def test_target_reads_no_titles_or_pixels(self):
        handoff = _function(self.main, 'nonisolated static func liveHandoffTarget(')
        for forbidden in ('kCGWindowName', 'kCGWindowOwnerName', 'CGWindowListCreateImage', 'AXUIElement'):
            self.assertNotIn(forbidden, handoff)
            self.assertNotIn(forbidden, self.start)

    def test_poll_task_matches_the_mirrored_loop(self):
        t = self.task_code
        # Bounded wait: 12 polls of 50 ms (about 0.6 s), then a single timeout tail.
        self.assertIn('for _ in 0..<12 {', t)
        self.assertEqual(1, t.count('for _ in'))
        self.assertNotIn('while', t)
        self.assertIn('try? await Task.sleep(for: .milliseconds(50))', t)
        # Every poll and the tail first drop out on cancel or a newer hand-off.
        epoch_guard = 'guard let self, !Task.isCancelled, self.liveHandoffEpoch == epoch else { return }'
        self.assertEqual(2, t.count(epoch_guard))
        loop = _block(t, 'for _ in 0..<12 {')
        self.assertLess(loop.index('Task.sleep'), loop.index(epoch_guard))
        self.assertLess(loop.index(epoch_guard), loop.index('Self.liveHandoffStep('))
        # One look per poll: the step and the finish see the same front and target.
        self.assertIn('let front = NSWorkspace.shared.frontmostApplication?.processIdentifier', loop)
        self.assertIn('let current = LiveController.currentTarget()', loop)
        self.assertIn('switch Self.liveHandoffStep(expected: expected, frontPID: front, ownPID: getpid(), '
                      'current: current) {', loop)
        self.assertIn('case .waiting: continue', loop)

        finish_call = ('self.finishLiveHandoff(Self.liveHandoffFinish(expected: expected, frontPID: front, '
                       'ownPID: getpid(),')
        flat = re.sub(r'\s+', ' ', t)
        # Confirmed and abandoned both end through liveHandoffFinish, with that
        # poll's target and the expected app's liveness; then the task returns.
        ended = loop[loop.index('case .abandoned, .confirmed:'):]
        self.assertIn(finish_call, ended)
        self.assertIn('current: current,', ended)
        self.assertIn('running: Self.handoffAppRunning(expected)),', ended)
        self.assertTrue(ended[:ended.index('}')].rstrip().endswith('return'), ended)
        self.assertIn('expected: expected) return }', re.sub(r'\s+', ' ', ended))

        # Timeout tail: one more look of its own, through the same decision.
        tail = t[t.rindex(epoch_guard):]
        self.assertIn('let front = NSWorkspace.shared.frontmostApplication?.processIdentifier', tail)
        self.assertIn(finish_call, tail)
        self.assertIn('current: LiveController.currentTarget(),', tail)
        self.assertIn('running: Self.handoffAppRunning(expected)),', tail)
        # The task itself never shows, pins, restores or picks a fallback: only
        # finishLiveHandoff does, twice (poll end and tail), with the expected target.
        self.assertEqual(2, flat.count('self.finishLiveHandoff(Self.liveHandoffFinish(expected: expected,'))
        self.assertEqual(2, flat.count('expected: expected) '), flat)
        for forbidden in ('showLive', 'orderFront', 'pinning(', 'liveHandoffTask = nil', 'pin('):
            self.assertNotIn(forbidden, t, forbidden)
        self.assertNotRegex(tail, r'\}\s*else\s*\{')

    def test_finish_pins_only_the_exact_window_and_never_activates(self):
        finish = _function(self.main, '@MainActor private func finishLiveHandoff(')
        code = _code(finish)
        self.assertTrue(code.split('{', 1)[1].lstrip().startswith('liveHandoffTask = nil'))
        self.assertIn('case .none:\n            return', code)
        pin = code[code.index('case .pin:'):code.index('case .prompt(')]
        self.assertIn('LiveController.pinning(.exact(expected)) { showLive() }', pin)
        prompt = code[code.index('case .prompt(let issue, let restoreHome):'):]
        self.assertIn('if restoreHome, NSApp.isActive { activityCenter?.window?.orderFront(nil) }', prompt)
        self.assertIn('LiveController.pinning(.prompt(issue)) { showLive() }', prompt)
        self.assertLess(prompt.index('orderFront'), prompt.index('pinning('))
        # Exactly two shows (exact pin, unpinned prompt), never a plain front pin.
        self.assertEqual(2, code.count('showLive()'))
        self.assertEqual(2, code.count('LiveController.pinning('))
        self.assertNotIn('.front', code)
        self.assertEqual(1, code.count('orderFront('))
        for forbidden in ('activate', 'Activation', 'unhide', 'makeKeyAndOrderFront', 'NSRunningApplication(',
                          'orderFrontRegardless', 'makeKey'):
            self.assertNotIn(forbidden, code, forbidden)
        # The decision: only running + expected pid in front + the same window pins.
        decide = _code(_function(self.main, 'nonisolated static func liveHandoffFinish('))
        self.assertIn('guard running else { return .prompt(.gone, restoreHome: frontPID == ownPID) }', decide)
        self.assertIn('if frontPID == ownPID { return .prompt(.noWindow, restoreHome: true) }', decide)
        self.assertIn('guard let frontPID else { return .prompt(.noWindow, restoreHome: false) }', decide)
        self.assertIn('guard frontPID == expected.pid else { return .none }', decide)
        self.assertIn('if case .success(let now) = current, now.sameWindow(as: expected) { return .pin }', decide)
        self.assertTrue(decide.rstrip()[:-1].rstrip().endswith('return .prompt(.changed, restoreHome: false)'))
        self.assertEqual(1, decide.count('.pin'))

    def test_live_show_pins_only_as_requested(self):
        controller = CONTROLLER.read_text()
        show = _code(_function(controller, 'func show() {'))
        switch = _block(show, 'switch Self.pinRequest {')
        self.assertIn('case .front: session.pin()', switch)
        self.assertIn('case .exact(let expected): session.pin(expecting: expected)', switch)
        self.assertIn('case .prompt(let issue): session.pin(expecting: nil, otherwise: issue)', switch)
        self.assertLess(show.index('Self.keepsWork('), show.index('switch Self.pinRequest'))
        self.assertLess(show.index('switch Self.pinRequest'), show.rindex('panel.orderFrontRegardless()'))
        # The request defaults to the front pin and lasts for exactly one body.
        self.assertIn('enum PinRequest: Equatable { case front, exact(LiveTarget), prompt(LiveTargetIssue) }', controller)
        self.assertIn('private static var pinRequest: PinRequest = .front', controller)
        pinning = _code(_function(controller, 'static func pinning(_ request: PinRequest, _ body: () -> Void)'))
        for line in ('let prior = pinRequest', 'pinRequest = request', 'defer { pinRequest = prior }', 'body()'):
            self.assertIn(line, pinning)
        self.assertLess(pinning.index('defer {'), pinning.index('body()'))
        self.assertEqual(2, controller.count('pinRequest = '))
        # The session pins only the exact expected window; otherwise nothing,
        # with the issue's choose-a-window prompt and no idle timer.
        exact = _code(_function(controller, 'func pin(expecting expected: LiveTarget?, otherwise issue: '
                                            'LiveTargetIssue = .changed)'))
        for line in ('forgetReference()', 'settleAll()', 'target = nil; caption = ""; timings = LiveTimings()',
                     'if let expected, case .success(let fresh) = environment.resolveTarget(), '
                     'fresh.sameWindow(as: expected) {',
                     'target = fresh; targetIssue = nil', 'targetIssue = issue',
                     'notice = unresolved ?? .target(issue)', 'stopIdle()', 'changed()'):
            self.assertIn(line, exact, line)
        self.assertEqual(1, exact.count('target = fresh'))
        self.assertLess(exact.index('target = nil'), exact.index('environment.resolveTarget()'))
        for forbidden in ('activate', 'orderFront', 'onBeginWindowCheck', 'pressBegan', 'submit(', 'confirm('):
            self.assertNotIn(forbidden, exact, forbidden)
        # Nothing outside the home hand-off changes how Live pins.
        self.assertEqual(2, self.main.count('LiveController.pinning('))
        menu = _function(self.main, '@MainActor @objc func showLive()')
        self.assertNotIn('pinning', menu)
        self.assertIn('live.show()', menu)

    def test_every_way_out_ends_a_waiting_handoff(self):
        cancel = _function(self.main, 'func cancelLiveHandoff()')
        for line in ('liveHandoffEpoch &+= 1', 'liveHandoffTask?.cancel()', 'liveHandoffTask = nil'):
            self.assertIn(line, cancel)
        live = _between(self.main, '#if HAEJO_LIVE\n    @MainActor @objc func showLive()', '#else')
        will_show = _function(live, 'func workspaceWillShow()')
        closed = _function(live, 'func workspaceClosed()')
        self.assertTrue(will_show.split('{', 1)[1].lstrip().startswith('cancelLiveHandoff()'))
        self.assertTrue(closed.split('{', 1)[1].lstrip().startswith('cancelLiveHandoff()'))


class MacAppWiringSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = MAIN.read_text()
        cls.live = _between(cls.main, '#if HAEJO_LIVE\n    @MainActor @objc func showLive()', '#else')
        cls.off = _between(cls.main, '#else\n    // Without Live the workspace keeps', '#endif')

    def test_dock_mode_is_foreground_only(self):
        self.assertIn('app.setActivationPolicy(CommandLine.arguments.contains("--snapshot") ? .prohibited : .accessory)',
                      self.main)
        will_show = _function(self.live, 'func workspaceWillShow()')
        self.assertIn('guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier),', will_show)
        self.assertIn('NSApp.activationPolicy() != .regular else { return }', will_show)
        self.assertIn('NSApp.setActivationPolicy(.regular)', will_show)
        closed = _function(self.live, 'func workspaceClosed()')
        self.assertIn('DispatchQueue.main.async', closed)
        for guard in ('NSApp.modalWindow == nil', 'self.activityCenter?.window?.isVisible != true',
                      'self.activityCenter?.window?.isMiniaturized != true', 'NSApp.setActivationPolicy(.accessory)'):
            self.assertIn(guard, closed)
        # .regular is only ever set by workspaceWillShow.
        self.assertEqual(1, self.main.count('setActivationPolicy(.regular)'))
        # Live-off: no Dock switching at all.
        self.assertIn('func workspaceWillShow() {}', self.off)
        self.assertIn('func workspaceClosed() {}', self.off)
        self.assertIn('func homeAfterMinimize() {}', self.off)
        self.assertIn('func wireLiveHome(_ center: ActivityCenter) {}', self.off)

    def test_every_workspace_entry_announces_a_foreground_show(self):
        for signature in ('@objc func showSetup()', '@objc func showAccessLogs()'):
            self.assertIn('workspaceWillShow()', _function(self.main, signature))
        for name in ('showPreferences', 'showFlows', 'showMemory'):
            self.assertRegex(self.main, r'@objc func %s\(\) \{ workspaceWillShow\(\); workspace\(\)\.' % name)
        self.assertIn('workspaceWillShow()', _function(self.live, 'func presentHome(current: Bool)'))
        self.assertIn('workspaceWillShow()', _function(self.live, '@objc func showLiveHome()'))
        reopen = _function(self.main, '@objc func reopen()')
        visible = reopen[reopen.index('if window?.isVisible == true'):reopen.index('} else if connection')]
        self.assertIn('workspaceWillShow()', visible)

    def test_workspace_wires_the_home_and_close(self):
        workspace = _function(self.main, 'func workspace() -> ActivityCenter')
        self.assertIn('center.onClose = { [weak self] in self?.closePermissionGuide(); self?.workspaceClosed() }', workspace)
        self.assertIn('wireLiveHome(center)', workspace)
        wire = _function(self.live, 'func wireLiveHome(_ center: ActivityCenter)')
        self.assertIn('center.onStartLive = { [weak self] in self?.startLiveFromHome() }', wire)

    def test_menus_reach_the_home_only_in_the_installed_live_app(self):
        menus = _between(self.main, '#if HAEJO_LIVE\n        let live = menu.addItem(withTitle: "Haejo 라이브…"', '#endif')
        window_menu = menus[menus.index('// The window menu'):]
        self.assertIn('if LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) {', window_menu)
        self.assertIn('windowMenu.addItem(withTitle: "라이브 홈", action: #selector(showLiveHome)', window_menu)
        self.assertIn('windowMenu.addItem(withTitle: "에이전트에 말하기", action: #selector(showAgent)', window_menu)
        self.assertIn('live.isEnabled = false', menus)
        self.assertIn('agent.isEnabled = false', menus)
        home = _function(self.live, '@objc func showLiveHome()')
        self.assertIn('guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }',
                      home)

    def test_home_falls_back_and_respects_permission_setup(self):
        present = _function(self.live, 'func presentHome(current: Bool)')
        self.assertIn('if current { workspace().presentCurrent() } else { workspace().present() }', present)
        self.assertIn('workspace().presentLive()', present)
        self.assertIn('if current { workspace().presentCurrent() } else { workspace().present() }', self.off)
        after = _function(self.live, 'func homeAfterMinimize()')
        for guard in ('watch == nil', '!center.isShowingPermissions', '!center.showingLivePage'):
            self.assertIn(guard, after)
        reopen = _function(self.main, '@objc func reopen()')
        self.assertTrue(reopen.split('{', 1)[1].lstrip().startswith(
            'if resume.consume(pid: getpid()) { showSetup(); return }'))
        self.assertIn('if minimized { homeAfterMinimize() }', reopen)
        # A home stepped aside by a hand-off (not visible, not minimised) comes back from the Dock.
        self.assertIn('} else if connection == .current && state.granted(.control) {\n            presentHome(current: true)',
                      reopen)
        self.assertIn('reopen(); return true', _function(self.main, 'func applicationShouldHandleReopen('))

    def test_startup_surface_background_resume_and_quit(self):
        surface = _function(PERMISSION_STATE.read_text(), 'func launchSurface(background: Bool, resuming: Bool, connected: Bool)')
        self.assertIn('if background { return .none }', surface)
        self.assertIn('return connected && !resuming ? .workspace : .setup', surface)
        launch = _function(self.main, 'func applicationDidFinishLaunching(')
        self.assertIn('let resuming = !background && resume.consume(pid: getpid())', launch)
        self.assertIn('case .workspace: presentHome(current: false)', launch)
        self.assertIn('case .none: break', launch)
        # Nothing Live starts at launch: controllers are created on first use only.
        self.assertNotIn('LiveController(', launch)
        self.assertNotIn('startLiveFromHome', launch)
        self.assertNotIn('showLive', launch)
        self.assertIn('resume.disarm(pid: getpid())', _function(self.main, '@objc func quit()'))


if __name__ == '__main__':
    unittest.main()
