"""Haejo Live panel: session rules compiled with the real source, plus source
guards for the menu hook and the panel's focus and input boundaries.

The Swift fixture replaces the channel, speech and overlay with stubs and
drives LiveSession with a manual clock. Nothing here creates a window, reads
the window server, launches the launcher or opens the microphone.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'setup/LiveController.swift'
MAIN = ROOT / 'setup/main.swift'
FIXTURE = ROOT / 'tests/fixtures/live_controller_check.swift'
SWIFTC = shutil.which('swiftc')


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def live_blocks(text):
    return re.findall(r'#if HAEJO_LIVE\n(.*?)#endif', text, flags=re.S)


class LiveControllerSourceTests(unittest.TestCase):
    def setUp(self):
        self.source = code(SOURCE.read_text())
        self.main = code(MAIN.read_text())

    def test_public_api(self):
        self.assertIn('@MainActor final class LiveController', self.source)
        self.assertIn('init(root: URL) {', self.source)
        self.assertIn('func show() {', self.source)
        self.assertIn('func close() {', self.source)
        for conformance in ('extension LiveChannel: LiveChannelDriving {}', 'extension LiveSpeech: LiveSpeechDriving {}',
                            'extension LiveOverlay: LiveOverlayDriving {}'):
            self.assertIn(conformance, self.source)

    def test_menu_hook_is_flagged_and_lazy(self):
        blocks = live_blocks(self.main)
        self.assertEqual(5, len(blocks), blocks)
        # The fifth block lives in applicationDidBecomeActive and only restores a
        # home that stepped aside for an explicit hand-off: one call, nothing else.
        active = self.main.split('func applicationDidBecomeActive', 1)[1].split('\n    func ', 1)[0]
        active_blocks = live_blocks(active)
        self.assertEqual(1, len(active_blocks), active_blocks)
        self.assertIn(active_blocks[0], blocks)
        code = [line.strip() for line in active_blocks[0].splitlines()
                if line.strip() and not line.strip().startswith('//')]
        self.assertEqual(['returnAsideHome()'], code)
        # The restore hook itself starts nothing on foreground: it bails unless a
        # hand-off stepped the home aside, and never opens Live or the agent panel.
        hook = self.main.split('private func returnAsideHome() {', 1)[1].split('\n    }', 1)[0]
        self.assertEqual('guard homeSteppedAside else { return }', hook.strip().splitlines()[0].strip())
        self.assertIn('liveAvailable: LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)', hook)
        self.assertIn('handoffInFlight: liveHandoffTask != nil', hook)
        for forbidden in ('showLive', 'showAgent', 'LiveController(', 'LiveAgentController(', 'submit',
                          'confirm(', 'NSApp.activate', 'activate(ignoringOtherApps'):
            self.assertNotIn(forbidden, hook)
        joined = '\n'.join(blocks)
        self.assertIn('"Haejo 라이브…"', joined)
        self.assertIn('LiveController(root: root)', joined)
        self.assertIn('liveController?.close()', joined)
        outside = re.sub(r'#if HAEJO_LIVE\n.*?#endif', '', self.main, flags=re.S)
        self.assertNotRegex(outside, r'\bLive(Controller|Channel|Speech|Overlay|AgentController|AgentSession|TendTransport)\b')
        # Only the menu action creates the panel; launch never shows it.
        launch = self.main.split('func applicationDidFinishLaunching', 1)[1].split('\n    func ', 1)[0]
        self.assertNotIn('showLive', launch)
        self.assertNotIn('liveController', launch)
        self.assertNotIn('agentController', launch)

    def test_menu_stop_follows_live_work(self):
        # The menu's stop is usable from preparing on, and its stop-all reaches the session.
        self.assertIn('MainActor.assumeIsolated { live.isBusy }', live_blocks(self.main)[0])
        self.assertIn('var isBusy: Bool { session?.isBusy == true || keyTalking || holdControl.isPressed }',
                      self.source.split('final class LiveController', 1)[1])
        stop = self.main.split('@objc func stopRuntime() {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('HaejoRuntimeStatus.stopAll', stop)

    def test_panel_never_activates_or_steals_focus(self):
        for required in ('.nonactivatingPanel', 'becomesKeyOnlyIfNeeded = true', 'hidesOnDeactivate = false',
                         'orderFrontRegardless()', 'canBecomeMain: Bool { false }'):
            self.assertIn(required, self.source)
        for forbidden in ('NSApp.activate', 'activate(ignoringOtherApps', 'makeKeyAndOrderFront', 'makeKey(',
                          'makeFirstResponder', 'canJoinAllSpaces'):
            self.assertNotIn(forbidden, self.source)
        self.assertNotRegex(self.source, r'(?<!NSLayoutConstraint)\.activate\(')

    def test_no_screen_ax_events_or_processes(self):
        for forbidden in ('CGWindowListCreateImage', 'ScreenCaptureKit', 'SCStream', 'kCGWindowName',
                          'AXUIElement', 'AXIsProcessTrusted', 'CGEventTap', 'CGEvent(', '.post(tap',
                          'Process(', 'posix_spawn', 'NSAppleScript', 'URLSession', 'NSLog', 'print(',
                          'UserDefaults', 'write(to'):
            self.assertNotIn(forbidden, self.source)

    def test_global_monitor_is_passive_and_never_reads_keys(self):
        self.assertEqual(1, self.source.count('addGlobalMonitorForEvents(matching: mask)'))
        self.assertIn('var mask: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .otherMouseDown, .scrollWheel]',
                      self.source)
        # Keys only where listen access already exists; never request it.
        self.assertIn('if CGPreflightListenEventAccess() { mask.insert(.keyDown) }', self.source)
        for forbidden in ('CGRequestListenEventAccess', 'CGRequestPostEventAccess', '.characters',
                          'charactersIgnoringModifiers', 'AXIsProcessTrustedWithOptions', 'kAXTrustedCheckOptionPrompt'):
            self.assertNotIn(forbidden, self.source)
        handler = self.source.split('addGlobalMonitorForEvents(matching: mask)', 1)[1].split('\n        }', 1)[0]
        self.assertNotIn('keyCode', handler)
        self.assertIn('event.type != .keyDown', handler)
        local = re.findall(r'addLocalMonitorForEvents\(matching: \[([^\]]*)\]', self.source)
        self.assertEqual(['.keyDown, .keyUp'], local)
        self.assertIn('event.window === panel', self.source)
        self.assertIn('NSEvent.removeMonitor', self.source)

    def test_confirm_is_pointer_only(self):
        control = self.source.split('class LivePointerControl', 1)[1].split('func liveLabel', 1)[0]
        for required in ('acceptsFirstResponder: Bool { false }', 'performKeyEquivalent(with event: NSEvent) -> Bool { false }',
                         'accessibilityPerformPress() -> Bool { false }', 'event.clickCount == 1',
                         'event.type == .leftMouseUp'):
            self.assertIn(required, control)
        self.assertNotIn('keyEquivalent', control.replace('performKeyEquivalent', ''))
        self.assertIn('session?.confirm(byPointer: true)', self.source)
        self.assertEqual(1, self.source.count('confirm(byPointer: true)'))
        self.assertNotRegex(self.source, r'keyEquivalent\s*=\s*"\\r"')
        self.assertNotIn('keyEquivalent = ', self.source)
        self.assertIn('isARepeat == true { return true }', self.source)
        self.assertIn('hasMarkedText()', self.source)

    def test_stop_and_close_clear_the_draft_without_sending(self):
        controller = self.source.split('final class LiveController', 1)[1]

        def body(name):
            return controller.split(f'func {name}() {{', 1)[1].split('\n    }', 1)[0]
        for name in ('stopPressed', 'close'):
            self.assertIn('clearDraft()', body(name), name)
            self.assertNotIn('submit', body(name), name)
        draft = body('clearDraft')
        # The open editor (and its uncommitted IME text) is emptied too.
        for required in ('field.currentEditor() as? NSTextView', 'unmarkText()', 'editor.string = ""',
                         'field.stringValue = ""'):
            self.assertIn(required, draft)
        for forbidden in ('submit', 'session', 'sendAction', 'insertText', 'endEditing', 'window'):
            self.assertNotIn(forbidden, draft)
        # Esc and the idle "지우기" button both reach stopPressed.
        self.assertIn('stopButton.title = session.phase == .working ? "확인 중단" : busy ? "중단" : "지우기"', self.source)
        self.assertIn('stopButton.isHidden = session.card != nil', self.source)
        self.assertIn('guard session?.card != nil else { return }', body('cardCancelPressed'))
        self.assertIn('stopButtonPressed()', body('cardCancelPressed'))

    def test_panel_moves_off_the_ring_only_when_still(self):
        place = self.source.split('private func place(', 1)[1].split('\n    }', 1)[0]
        guard = 'if panel.isVisible, holdControl.isPressed || keyTalking || confirmControl.isPressed {'
        self.assertIn(guard, place)
        held = place.split(guard, 1)[1].split('return', 1)[0]
        self.assertIn('NSRect(origin: panel.frame.origin, size: size)', held)
        self.assertLess(place.index(guard), place.index('session?.focus'))
        # A scroll area too large to avoid whole: its centre square is the fallback (live_cover_ui).
        self.assertIn('LivePanelPlacement.origin(size: size, visible: screens[index].visibleFrame, avoid: avoid,\n'
                      '                                               essential: essential)', place)
        self.assertIn('session.onFocus = { [weak self] in self?.render() }', self.source)
        # Badge is display only; the row never picks anything.
        self.assertEqual(1, self.source.count('Self.badge(number: reply.number, row: reply.row)'))
        highlight = self.source.split('private func highlight(', 1)[1].split('\n    }', 1)[0]
        self.assertNotIn('target =', highlight)
        # Only the panel moves; no other window or app is touched.
        for forbidden in ('setFrameOrigin', 'kAXPosition', '.hide()', 'setFrame(target'):
            self.assertNotIn(forbidden, self.source)

    def test_approval_refuses_haejo_sourced_events(self):
        source = self.source.split('enum LiveEventSource', 1)[1].split('final class LiveConfirmControl', 1)[0]
        self.assertIn('getIntegerValueField(.eventSourceUnixProcessID)', source)
        self.assertIn('NSRunningApplication(processIdentifier: $0)?.bundleIdentifier', source)
        for bundle in ('open330.haejo.app', 'open330.haejo.app.dev', 'open330.haejo.helper', 'open330.haejo'):
            self.assertIn(f'"{bundle}"', source)
        for forbidden in ('runningApplications', 'addGlobalMonitor', 'addLocalMonitor', 'hasPrefix', 'contains(where'):
            self.assertNotIn(forbidden, source)
        confirm = self.source.split('final class LiveConfirmControl', 1)[1].split('func liveLabel', 1)[0]
        down = confirm.split('func mouseDown(', 1)[1].split('\n    }', 1)[0]
        up = confirm.split('func mouseUp(', 1)[1].split('\n    }', 1)[0]
        self.assertIn('!isHaejoSourced(event)', down)
        self.assertIn('!isHaejoSourced(event)', up)
        self.assertLess(up.index('let fire'), up.index('downInside = false; isPressed = false'))
        hold = self.source.split('final class LiveHoldControl', 1)[1].split('final class LiveConfirmControl', 1)[0]
        self.assertNotIn('isHaejoSourced', hold)
        self.assertEqual(2, self.source.count('isHaejoSourced(event)'))

    def test_runtime_stop_all_only_denies(self):
        observer = self.source.split('forName: HaejoRuntimeStatus.stopAll', 1)[1].split('\n            }', 1)[0]
        self.assertEqual(['runtimeStopAll()'], re.findall(r'runtimeStopAll\(\)', observer))
        body = self.source.split('func runtimeStopAll() {', 1)[1].split('\n    }', 1)[0]
        self.assertNotIn('confirm', body)
        self.assertIn('DistributedNotificationCenter.default().removeObserver', self.source)

    def test_dev_build_never_offers_live(self):
        self.assertIn('nonisolated static let hostIdentifier = "open330.haejo.app"', self.source)
        self.assertIn('guard Self.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }', self.source)
        joined = '\n'.join(live_blocks(self.main))
        self.assertIn('if !LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) {', joined)
        self.assertIn('live.isEnabled = false', joined)
        self.assertIn('guard let root, LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)', joined)

    def test_input_bound_matches_classifier(self):
        classifier = (ROOT / 'haejo/live_intent.py').read_text()
        limit = re.search(r'^MAX_TEXT_CHARS = (\d+)$', classifier, flags=re.M).group(1)
        self.assertIn('static let inputLimit = ' + limit, self.source)
        self.assertIn('unicodeScalars.count <= inputLimit', self.source)

    def test_card_reasons_match_runtime(self):
        runtime = (ROOT / 'haejo/live_runtime.py').read_text()
        for reason in ('awaiting_confirmation', 'awaiting_demo_submit'):
            self.assertIn("'" + reason + "'", runtime)
            self.assertIn('"' + reason + '"', self.source)
        self.assertIn("SUBMIT_BUNDLES = frozenset(('com.apple.Safari',))", runtime)
        self.assertIn('static let submitBundle = "com.apple.Safari"', self.source)

    def test_examples_parse_with_real_classifier(self):
        sys.path.insert(0, str(ROOT))
        try:
            from haejo.live_intent import classify
        finally:
            sys.path.remove(str(ROOT))
        # Every literal example the panel shows (interpolated captions excluded).
        quoted = [q for q in re.findall(r'“([^”]+)”', self.source) if '\\(' not in q]
        field = self.source.split('private func updatePlaceholder()', 1)[1].split('\n    }', 1)[0]
        placeholders = re.findall(r'"예: ([^"]+)"', field)
        self.assertEqual(['저장 버튼 어디야?', '두 번째 버튼 어디야?'], placeholders)
        self.assertTrue(all(classify(q).kind == 'locate' for q in placeholders))
        examples = sorted(set(quoted + placeholders))
        self.assertGreaterEqual(len(examples), 3, examples)
        kinds = set()
        for text in examples:
            intent = classify(text)
            self.assertIn(intent.kind, ('set_amount', 'locate'), text)
            if intent.kind == 'set_amount':
                self.assertEqual((3, 15000), (intent.row, intent.amount), text)
            kinds.add(intent.kind)
        self.assertEqual({'set_amount', 'locate'}, kinds)
        self.assertIn('식비 금액 어디야?', examples)
        # The follow-up offer advises the corrected form, which is refused once
        # the reference is gone instead of pointing beside fresh focus.
        follow = classify('아니, 오른쪽 거')
        self.assertIn('아니, 오른쪽 거', examples)
        self.assertNotIn('오른쪽 거', examples)
        self.assertEqual(('locate', True, True), (follow.kind, follow.relative, follow.corrected))

    def test_voice_check_is_deny_only(self):
        voice = self.source.split('enum LiveVoiceDoubt', 1)[1].split('enum LiveNotice', 1)[0]
        for forbidden in ('channel', 'confirm(', 'submit(', 'final(', 'overlay', 'print(', 'NSLog'):
            self.assertNotIn(forbidden, voice)
        session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]
        # One call site; its only effect is to withhold the card and cancel.
        self.assertEqual(1, session.count('LiveVoiceCheck.doubt('))
        self.assertIn('if let voice, let doubt = LiveVoiceCheck.doubt(voice, kind: offered.kind, amount: offered.amount)\n'
                      '                ?? LiveVoiceCheck.rowDoubt(voice, row: offered.row) {\n'
                      '                return settle(.voiceDoubt(doubt))\n            }\n            cardOffered = true',
                      session)
        # Evidence exists only for a voice press and ends with every directive.
        self.assertEqual(1, session.count('voice = LiveVoiceEvidence()'))
        self.assertEqual(2, session.count('voice = nil'))
        submit = session.split('func submit(_ text: String) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertNotIn('voice', submit.replace('settleAll()', ''))

    def test_locate_reference_is_passive_and_one_use(self):
        channel = code((ROOT / 'setup/LiveChannel.swift').read_text())
        # The real channel implements the exact requirement, so the protocol's
        # silent default never stands in for it.
        self.assertIn('func setLocateReference(_ value: String?) {', channel)
        self.assertIn('var reference: String? = nil', channel)
        self.assertIn('func setLocateReference(_ value: String?)\n}', self.source)
        session = self.source.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]
        # Exactly one call site: right after begin, from the held digest, once.
        self.assertEqual(1, session.count('setLocateReference('))
        begun = session.split('private func ensureBegun()', 1)[1].split('private func forgetReference()', 1)[0]
        self.assertLess(begun.index('environment.channel.begin('), begun.index('setLocateReference(held.value)'))
        # Taken (and forgotten) before begin, so even a failed begin uses it up;
        # attached only while the directive survived a synchronous reply.
        self.assertLess(begun.index('let held = reference\n        forgetReference()'), begun.index('environment.channel.begin('))
        fence = 'guard current == generation, begun else { return false }'
        self.assertLess(begun.index('environment.channel.begin('), begun.index(fence))
        self.assertLess(begun.index(fence), begun.index('if let held, held.target.sameWindow(as: fresh)'))
        self.assertIn('static let referenceLifetime: TimeInterval = 15', session)
        remember = session.split('private func remember(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('reply.state == "located", reply.kind == "locate"', remember)
        # Never near confirmation, never logged or stored.
        confirm = session.split('func confirm(byPointer: Bool) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertNotIn('reference', confirm.lower())
        for forbidden in ('UserDefaults', 'FileManager', 'NSLog', 'print(', 'os_log'):
            self.assertNotIn(forbidden, self.source)
        controller = self.source.split('final class LiveController', 1)[1]
        self.assertEqual(['session.holdsLocateReference'], re.findall(r'[\w.]*[Rr]eference[\w.]*', controller))

    def test_timings_are_passive_and_local(self):
        self.assertIn('notice.toolTip = timing', self.source)
        self.assertIn('notice.setAccessibilityHelp(timing)', self.source)
        timings = self.source.split('struct LiveTimings', 1)[1].split('\n}\n', 1)[0]
        for forbidden in ('Date(', 'FileManager', 'UserDefaults', 'os_log', 'Logger', 'write', 'post'):
            self.assertNotIn(forbidden, timings)
        # Time comes only from the session's injected monotonic clock.
        self.assertIn('now: { ProcessInfo.processInfo.systemUptime }', self.source)
        controller = self.source.split('final class LiveController', 1)[1]
        self.assertEqual(['session.timings.summary'], re.findall(r'[\w.]*timings[\w.]*', controller))

    def test_brand_and_copy(self):
        self.assertIn('srgbRed: 250/255, green: 107/255, blue: 59/255', self.source)
        self.assertIn('srgbRed: 27/255, green: 33/255, blue: 28/255', self.source)
        for text in ('Haejo 라이브', '누르고 말하기', '중단', '대상 다시 지정', '30초'):
            self.assertIn(text, self.source)

    def test_no_idle_polling(self):
        self.assertNotIn('Timer', self.source)
        self.assertNotIn('repeats: true', self.source)


def advised_follow_up():
    """The phrase the 15-second follow-up notice tells the person to say."""
    notice = re.search(r'return followUp \? "([^"]+)"', code(SOURCE.read_text())).group(1)
    return re.search(r'“([^”]+)”', notice).group(1)


from tests import test_live_runtime as runtime_tests  # noqa: E402  (helpers only; its tests run in their own module)


class AdvisedFollowUpRuntimeTests(runtime_tests.SessionHarness):
    """The advised phrase through the real classifier, selector and runtime."""
    def setUp(self):
        super().setUp()
        from haejo.live_intent import classify
        from haejo.live_screen import select
        self.real = dict(classify=classify, select=select)

    run_text = runtime_tests.ReferenceTests.run_text
    located = runtime_tests.ReferenceTests.located
    rebind = runtime_tests.ReferenceTests.rebind

    def test_advised_phrase_is_the_corrected_form(self):
        self.assertEqual('아니, 오른쪽 거', advised_follow_up())

    def test_with_reference_it_finds_the_neighbour(self):
        driver = runtime_tests.FakeDriver(runtime_tests.two_rows())
        reference = self.located(driver)
        self.rebind(driver)
        reply = self.run_text(driver, advised_follow_up(), reference)
        self.assertEqual((reply['state'], reply['label']), ('located', '제출'))
        self.assertEqual(driver.acts(), [])

    def test_without_reference_it_is_refused_even_with_focus(self):
        driver = runtime_tests.FakeDriver(runtime_tests.two_rows())
        driver.items[0]['focused'] = True
        # Why the bare words are no longer advised: they point beside whatever has focus.
        self.assertEqual(self.run_text(driver, '오른쪽 거')['state'], 'located')
        reply = self.run_text(driver, advised_follow_up())
        self.assertEqual((reply['state'], reply['reason'], reply['kind']), ('held', 'no_reference', 'locate'))
        self.assertNotIn('target_frame', reply)
        self.assertEqual(driver.acts(), [])


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveControllerSessionTests(unittest.TestCase):
    def run_fixture(self, *flags):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copy2(SOURCE, folder / 'LiveController.swift')
            shutil.copy2(FIXTURE, folder / 'main.swift')
            shutil.copy2(ROOT / 'RuntimeStatus.swift', folder / 'RuntimeStatus.swift')
            binary = folder / 'check'
            built = subprocess.run([SWIFTC, *flags, 'LiveController.swift', 'RuntimeStatus.swift', 'main.swift',
                                    '-o', str(binary)],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr)
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn('live-controller-pass', result.stdout)

    def test_session_rules_swift6(self):
        self.run_fixture('-swift-version', '6')

    def test_session_rules_swift5(self):
        self.run_fixture('-swift-version', '5')


PROVENANCE = ROOT / 'tests/fixtures/live_controller.swift'
PROVENANCE_MAIN = '\n// @@ main\n'
STUB_END = '@MainActor func run()'


class ReleasedSpeechSourceTests(unittest.TestCase):
    """routingReleasedSpeech is read-only provenance, set only around the hook."""

    def setUp(self):
        self.source = code(SOURCE.read_text())

    def test_flag_is_read_only_and_scoped_to_the_hook(self):
        self.assertIn('private(set) var routingReleasedSpeech = false', self.source)
        self.assertEqual(3, self.source.count('routingReleasedSpeech ='))   # declaration, set, reset
        route = self.source.split('private func routeReview(id: UInt64, text: String, epoch: UInt64) {', 1)[1]
        route = route.split('\n    }\n', 1)[0]
        self.assertLess(route.index('session.takeReview(review)'), route.index('routingReleasedSpeech = session.releasedSpeech(review)'))
        self.assertLess(route.index('defer { routingReleasedSpeech = false }'), route.index('hook(taken.text, taken.target)'))
        for forbidden in ('confirm', 'submit(', 'channel', 'request('):
            self.assertNotIn(forbidden, route)

    def test_only_a_final_after_release_counts(self):
        speech = self.source.split('private func speech(_ event: LiveSpeechEvent, _ current: UInt64) {', 1)[1]
        final = speech[speech.index('case .final(let text):'):speech.index('case .unavailable(let reason):')]
        self.assertIn('finalReleased = phase == .finalizing && timings.released != nil && voice != nil', final)
        self.assertLess(final.index('LiveText.isExactStop(clean)'), final.index('finalReleased ='))
        self.assertLess(final.index('finalReleased ='), final.index('sendFinal(clean)'))
        self.assertEqual(1, self.source.count('finalReleased = phase'))
        local = self.source.split('private func reviewLocally(_ text: String) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('finalReleased = false', local)
        for name in ('private func settleAll() -> Bool {', 'private func finish(_ outcome: LiveNotice, keepHighlight: Bool) {'):
            body = self.source.split(name, 1)[1].split('\n    }\n', 1)[0]
            self.assertIn('finalReleased = false; releasedReview = nil', body, name)


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class ReleasedSpeechRunTests(unittest.TestCase):
    """Offscreen: the real controller and session, stubs, never shown."""

    def build_and_run(self, version):
        companion, main = PROVENANCE.read_text().split(PROVENANCE_MAIN, 1)
        stubs = FIXTURE.read_text()
        self.assertIn(STUB_END, stubs)
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'LiveController.swift').write_text(SOURCE.read_text() + '\n' + companion)
            (folder / 'main.swift').write_text(stubs.split(STUB_END, 1)[0] + '\n' + main)
            shutil.copy2(ROOT / 'RuntimeStatus.swift', folder / 'RuntimeStatus.swift')
            binary = folder / 'check'
            built = subprocess.run([SWIFTC, '-swift-version', version, 'RuntimeStatus.swift', 'LiveController.swift',
                                    'main.swift', '-o', str(binary)], cwd=folder, capture_output=True, text=True,
                                   timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=folder)
        output = result.stdout + result.stderr
        if result.returncode == 3 and 'appkit-unavailable' in output:
            self.skipTest('needs a logged-in GUI session for AppKit views')
        self.assertEqual(0, result.returncode, output)
        self.assertIn('live-provenance-pass', result.stdout)

    def test_released_speech_swift6(self):
        self.build_and_run('6')

    def test_released_speech_swift5(self):
        self.build_and_run('5')


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class LiveControllerIntegrationTypecheck(unittest.TestCase):
    """main.swift with and without HAEJO_LIVE, against the real Live sources."""

    def typecheck(self, *flags, live=True):
        sources = ['setup/main.swift', 'setup/PermissionState.swift', 'setup/ActivityCenter.swift',
                   'setup/ApprovalCenter.swift', 'RuntimeStatus.swift', 'SigningPolicy.swift']
        if live:
            sources += ['setup/LiveSpeech.swift', 'setup/LiveOverlay.swift', 'setup/LiveChannel.swift',
                        'setup/LiveController.swift', 'setup/LiveAgentSession.swift', 'setup/LiveTend.swift',
                        'setup/LiveTendMailbox.swift', 'setup/LiveAgentDefaults.swift',
                        'setup/LiveAgentIntent.swift', 'setup/LiveAgentController.swift']
        self.assertEqual([], [name for name in sources if not (ROOT / name).exists()], 'shipped source missing')
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([SWIFTC, '-typecheck', *flags, *sources], cwd=ROOT, capture_output=True,
                                    text=True, timeout=600, env={'PATH': '/usr/bin:/bin', 'TMPDIR': folder,
                                                                 'HOME': folder})
        self.assertEqual(0, result.returncode, result.stderr[-4000:])
        own = [line for line in result.stderr.splitlines()
               if 'warning:' in line and ('LiveController.swift' in line or 'main.swift' in line)]
        self.assertEqual([], own)

    def test_live_build(self):
        self.typecheck('-D', 'HAEJO_LIVE')

    def test_without_live_flag(self):
        self.typecheck(live=False)


if __name__ == '__main__':
    unittest.main()
