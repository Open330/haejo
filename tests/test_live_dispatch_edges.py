"""Haejo Live: the last moments before the one input, with pure Swift fakes.

tests/fixtures/live_dispatch_edges.swift compiles helper/LiveDirective.swift
with fake reads only (no AX tree, no app, no screen, no input) and prints
what the recheck guard, the dispatch, its quiet focus and the pinned-window
re-read decided. Every read the dispatch makes before its caret, write or
press (each turn of the focus wait included) gets a stop, a caller exit, an
expiry or the act's input deadline injected while it is in progress; none of
them may be followed by a caret, write or press, and the refusal names what
landed. A normal run does each exactly once. The helper's wiring of the same
pieces is checked structurally.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'live_dispatch_edges.swift'
SWIFTC_CANDIDATES = ['/Library/Developer/CommandLineTools/usr/bin/swiftc', 'swiftc']
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
TARGET = 'arm64-apple-macos27.0'
EXPECTED = {'stop': 'aborted_by_user', 'gone': 'client_disconnected', 'expire': 'live_session_expired',
            'deadline': 'input_deadline_expired'}
MUTATIONS = ('CARET', 'WRITE', 'PRESS')


def swiftc():
    for candidate in SWIFTC_CANDIDATES:
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    return None


class _Harness:
    result = None
    error = None

    @classmethod
    def get(cls):
        if cls.result is None and cls.error is None:
            compiler = swiftc()
            with tempfile.TemporaryDirectory(prefix='haejo-live-dispatch-') as folder:
                folder = Path(folder)
                shutil.copy(HELPER / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                shutil.copy(FIXTURE, folder / 'main.swift')
                sdk = ['-sdk', SDK] if Path(SDK).exists() else []
                built = subprocess.run([compiler, '-target', TARGET, *sdk, str(folder / 'LiveDirective.swift'),
                                        str(folder / 'main.swift'), '-o', str(folder / 'edges')],
                                       capture_output=True, text=True, timeout=300)
                if built.returncode != 0:
                    cls.error = built.stderr[-4000:]
                    return None
                ran = subprocess.run([str(folder / 'edges')], capture_output=True, text=True, timeout=60)
                if ran.returncode != 0:
                    cls.error = ran.stderr[-4000:]
                    return None
                cls.result = json.loads(ran.stdout)
        return cls.result


def _refused_without_input(case, run, read, what):
    case.assertEqual('error', run['type'])
    case.assertEqual(EXPECTED[what], run['error'])
    case.assertEqual('not_started', run['effect'])
    case.assertEqual('not_started', run['live']['outcome'])
    case.assertEqual(0, run['writes'] + run['presses'])
    # Nothing is mutated after the read the halt landed in.
    events = run['events']
    case.assertEqual([], [e for e in events[events.index(read) + 1:] if e in MUTATIONS])


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveDispatchEdges(unittest.TestCase):
    def setUp(self):
        self.out = _Harness.get()
        self.assertIsNotNone(self.out, _Harness.error)

    def test_normal_runs_make_exactly_one_input(self):
        normal = self.out['normal']
        for name in ('set_native', 'set_web_unfocused', 'set_web_focused'):
            run = normal[name]
            self.assertEqual('acted', run['type'], name)
            self.assertEqual(1, run['writes'], name)
            self.assertEqual(0, run['presses'], name)
            self.assertEqual('verified', run['live']['outcome'], name)
            self.assertIs(False, run['unverified'], name)
        self.assertEqual(1, normal['set_web_unfocused']['carets'])
        self.assertEqual(0, normal['set_web_focused']['carets'])
        self.assertEqual(0, normal['set_native']['carets'])
        press = normal['press']
        self.assertEqual(('acted', 1, 0, 0), (press['type'], press['presses'], press['writes'], press['carets']))
        # A press is delivered, never verified.
        self.assertEqual('dispatched', press['live']['outcome'])
        self.assertIs(True, press['unverified'])

    def test_every_read_before_the_input_is_exercised(self):
        normal = self.out['normal']
        events = normal['set_web_unfocused']['events']
        caret, write = events.index('CARET'), events.index('WRITE')
        # The whole focus wait (three turns) runs after the caret, before the write.
        for turn in ('focus_wait#1', 'focus_wait#2', 'focus_wait#3'):
            self.assertLess(caret, events.index(turn), turn)
            self.assertLess(events.index(turn), write, turn)
        self.assertNotIn('focus_wait#4', events)
        for read in ('scope#4', 'foreground#4', 'focus_exact#2', 'activated#2', 'is_focused#1'):
            self.assertLess(events.index(read), write, read)
        self.assertLess(normal['press']['events'].index('foreground#2'), normal['press']['events'].index('PRESS'))
        injected = self.out['injected']
        for name, run in normal.items():
            last = max(i for i, e in enumerate(run['events']) if e in ('WRITE', 'PRESS'))
            reads = [e for e in run['events'][:last] if e not in MUTATIONS]
            self.assertTrue(reads, name)
            for read in reads:
                for what in EXPECTED:
                    self.assertIn(f'{name}/{read}/{what}', injected)

    def test_a_halt_during_any_read_wins_before_the_input(self):
        normal = self.out['normal']
        for key, run in self.out['injected'].items():
            name, read, what = key.split('/')
            with self.subTest(key=key):
                _refused_without_input(self, run, read, what)
                events = run['events']
                landed = events.index(read)
                self.assertEqual(events[:landed + 1], normal[name]['events'][:landed + 1], 'same path until the halt')

    def test_a_halt_during_the_focus_wait_leaves_it_at_once(self):
        injected = self.out['injected']
        for turn in (1, 2, 3):
            for what in EXPECTED:
                run = injected[f'set_web_unfocused/focus_wait#{turn}/{what}']
                with self.subTest(turn=turn, what=what):
                    # The reason is the halt, not an unavailable focus.
                    self.assertEqual(EXPECTED[what], run['error'])
                    self.assertEqual(1, run['carets'])
                    self.assertEqual(f'focus_wait#{turn}', [e for e in run['events'] if e.startswith('focus_wait')][-1],
                                     'no further turn after the halt')
                    for later in ('focus_exact#1', 'activated#1', 'WRITE'):
                        self.assertNotIn(later, run['events'])

    def test_the_dispatch_itself_checks_standing_state_before_each_input(self):
        # Independent of the guard: a recheck that answers "safe" while a halt
        # lands during it is still followed by no caret, write or press.
        opaque = self.out['opaque_recheck']
        for name in ('set_native', 'set_web_unfocused', 'set_web_focused', 'press'):
            run = opaque[f'{name}/normal']
            self.assertEqual('acted', run['type'], name)
            self.assertEqual(1, run['writes'] + run['presses'], name)
        expected = {'set_native': 1, 'set_web_unfocused': 2, 'set_web_focused': 1, 'press': 1}
        for name, count in expected.items():
            keys = [k for k in opaque if k.startswith(f'{name}/recheck#')]
            self.assertEqual(count * len(EXPECTED), len(keys), name)
        for key, run in opaque.items():
            if key.endswith('/normal'):
                continue
            name, read, what = key.split('/')
            with self.subTest(key=key):
                _refused_without_input(self, run, read, what)

    def test_quiet_focus_asks_before_the_caret_and_every_turn(self):
        focus = self.out['focus_quietly']
        # One ask before the caret, one per turn, one after the read that saw the focus.
        self.assertEqual({'ok': True, 'asks': 5, 'placed': 1, 'turns': 3, 'pauses': 2}, focus['normal'])
        self.assertEqual({'ok': False, 'asks': 5, 'placed': 1, 'turns': 3, 'pauses': 2}, focus['halt_after_focus'])
        self.assertEqual({'ok': False, 'asks': 1, 'placed': 0, 'turns': 0, 'pauses': 0}, focus['halt_before_caret'])
        self.assertEqual({'ok': False, 'asks': 2, 'placed': 1, 'turns': 0, 'pauses': 0}, focus['halt_first_turn'])
        self.assertEqual({'ok': False, 'asks': 3, 'placed': 1, 'turns': 1, 'pauses': 1}, focus['halt_mid_wait'])
        self.assertEqual({'ok': False, 'asks': 1, 'placed': 1, 'turns': 0, 'pauses': 0}, focus['caret_refused'])
        self.assertEqual({'ok': False, 'asks': 0, 'placed': 0, 'turns': 0, 'pauses': 0}, focus['negative_length'])
        never = focus['never_focused']
        self.assertFalse(never['ok'])
        self.assertEqual(1, never['placed'])
        # Bounded by the 0.3 s wait in 0.02 s steps, one ask per turn.
        self.assertTrue(14 <= never['turns'] <= 17, never)
        self.assertEqual(never['turns'] - 1, never['pauses'])
        self.assertEqual(never['turns'] + 1, never['asks'])

    def test_the_guard_reports_a_halt_during_its_last_read(self):
        self.assertEqual('aborted_by_user', self.out['guard_last_read_stop'])
        self.assertEqual('input_deadline_expired', self.out['guard_last_read_deadline'])
        self.assertEqual('ok', self.out['guard_ok'])
        self.assertEqual('ok', self.out['standing_ok'])
        self.assertEqual('live_epoch_stale', self.out['standing_epoch'])
        self.assertEqual('aborted_by_user', self.out['standing_stop_before_deadline'])
        self.assertEqual('input_deadline_expired', self.out['standing_deadline'])
        self.assertEqual('live_session_expired', self.out['standing_session_expired'])

    def test_input_deadline_follows_the_session_request_deadline(self):
        d = self.out['input_deadline']
        self.assertEqual((False, True), (d['normal_before'], d['normal_at']))
        # A card's actual wait (12 + 8 s) moves the deadline once, as act() does.
        self.assertEqual(30, d['waited_value'])
        self.assertFalse(d['waited_inside'], 'the raw click deadline alone does not refuse after a card wait')
        self.assertTrue(d['waited_at'])
        self.assertTrue(d['lease_cap'])
        self.assertTrue(d['lease_cap_no_click'])
        # Without a session deadline the caller's own finite deadline still holds.
        self.assertEqual((False, True), (d['fallback_before'], d['fallback_at']))
        self.assertFalse(d['none'])
        self.assertTrue(d['unusable_clock'], 'an unusable clock is past the deadline')

    def test_press_honours_the_moved_deadline_until_the_last_check(self):
        p = self.out['press_deadline']
        self.assertEqual(('acted', 1), (p['waited_raw_past']['type'], p['waited_raw_past']['presses']))
        for name in ('waited_passes_in_recheck', 'fallback_passes_in_recheck'):
            self.assertEqual('input_deadline_expired', p[name]['error'], name)
            self.assertEqual('not_started', p[name]['effect'], name)
            self.assertEqual(0, p[name]['presses'], name)
        self.assertEqual('aborted_by_user', p['stop_and_deadline']['error'])
        self.assertEqual(0, p['stop_and_deadline']['presses'])

    def test_pinned_window_is_read_again_within_the_budget(self):
        window = self.out['window']
        self.assertTrue(window['same']['ok'])
        self.assertEqual([100, 50, 800, 600], window['same']['frame'])
        self.assertTrue(window['subpixel']['ok'], 'the same rounded frame')
        for refused in ('moved', 'resized', 'missing', 'empty', 'late', 'stopped_during', 'stopped_before',
                        'no_budget', 'observed_unusable'):
            self.assertFalse(window[refused]['ok'], refused)
        # Nothing is read without budget or after a stop.
        self.assertEqual(0, window['stopped_before']['reads'])
        self.assertEqual(0, window['no_budget']['reads'])
        self.assertEqual(1, window['same']['reads'])
        # One read at most the per-read timeout, at most what is left.
        self.assertTrue(all(0 < t <= 0.25 for t in window['same']['timeouts']))
        self.assertTrue(window['near_deadline']['ok'])
        self.assertTrue(all(0 < t <= 0.1 + 1e-6 for t in window['near_deadline']['timeouts']))

    def test_strict_focus_follows_the_bound_page_evidence(self):
        focus = self.out['needs_focus']
        self.assertEqual({'native': False, 'web': True, 'area_only': True, 'page_only': True,
                          'submit': False, 'unbound': False}, focus)


def _code(path):
    return '\n'.join(line for line in path.read_text().splitlines()
                     if not line.lstrip().startswith(('//', '///')))


class LiveDispatchWiring(unittest.TestCase):
    """The helper hands the same pieces the fakes exercised to the real dispatch."""

    def setUp(self):
        source = _code(HELPER / 'HaejoHelper.swift')
        self.act = source[source.index('func liveAct('):source.index('struct DocumentSelectionProblem')]
        self.focus = source[source.index('func liveFocusQuietly('):source.index('func liveAct(')]
        self.directive = _code(HELPER / 'LiveDirective.swift')

    def test_standing_state_is_asked_directly_before_each_input(self):
        self.assertIn('let halted = { guardrail.standing(epoch: request.epoch) }', self.act)
        self.assertIn('halted: halted,', self.act)
        perform = self.directive[self.directive.index('static func perform('):
                                 self.directive.index('enum HaejoLivePointer')]
        for mutation in ('io.focusQuietly()', 'io.write(digits)', 'io.press()'):
            self.assertEqual(1, perform.count(mutation), mutation)
            # The line directly above the mutation's own line.
            above = perform[:perform.index(mutation)].splitlines()[-2].strip()
            self.assertEqual('if let problem = io.halted() { return refused(problem) }', above, mutation)
        self.assertIn('guard io.focusQuietly() else { return refused(io.halted() ?? "live_focus_unavailable") }',
                      perform)

    def test_quiet_focus_glue_carries_the_halt_and_reads_no_value(self):
        self.assertIn('focusQuietly: { liveFocusQuietly(element, length: caret, halted: halted) }', self.act)
        self.assertIn('let caret = (item.facts.value ?? "").utf16.count', self.act)
        self.assertIn('HaejoLiveFocus.quietly(length: length, halted: halted, place: {', self.focus)
        self.assertIn('focused: { liveFocused(element) }', self.focus)
        self.assertNotIn('kAXValueAttribute', self.focus[:self.focus.index('func liveFocused(')])
        self.assertNotIn('repeat {', self.focus)
        self.assertEqual(1, self.focus.count('kAXSelectedTextRangeAttribute'))

    def test_quiet_focus_wait_lives_apart_from_the_dispatch(self):
        focus_at = self.directive.index('enum HaejoLiveFocus')
        dispatch_at = self.directive.index('enum HaejoLiveDispatch')
        self.assertLess(self.directive.index('struct HaejoLiveIO'), focus_at)
        self.assertLess(focus_at, dispatch_at)
        focus = self.directive[focus_at:dispatch_at]
        # One caret placement; the wait only asks, reads and pauses.
        self.assertEqual(1, focus.count('place('))
        self.assertEqual(1, focus.count('while true {'))
        for banned in ('io.', 'write(', 'press(', 'AXUIElementSet', 'AXUIElementPerform'):
            self.assertNotIn(banned, focus, banned)
        dispatch = self.directive[dispatch_at:self.directive.index('enum HaejoLivePointer')]
        self.assertNotIn('while', dispatch)
        self.assertNotIn('focusQuietly(length', dispatch)

    def test_the_input_deadline_is_a_standing_condition(self):
        self.assertIn('expired: { connection.expired },', self.act)
        self.assertIn('HaejoLiveGuard.inputDeadlinePassed(now: ProcessInfo.processInfo.systemUptime,\n'
                      '                                               request: ParallelWindowState.shared.requestDeadline,'
                      ' click: clickDeadline)', self.act)
        # The card wait is counted once: by the session deadline, never added here.
        self.assertNotIn('takeWaited', self.act)
        self.assertNotIn('NativeApproval.waited', self.act)
        standing = self.directive[self.directive.index('func standing(epoch: String)'):
                                  self.directive.index('func problem(epoch: String')]
        self.assertIn('if inputDeadlinePassed() { return "input_deadline_expired" }', standing)

    def test_page_focus_comes_from_the_bound_evidence(self):
        self.assertIn('needsFocus: HaejoLiveDispatch.needsFocus(item)', self.act)
        self.assertNotIn('webAreaAncestor(', self.act)

    def test_recheck_reads_the_pinned_window_again_in_its_budget(self):
        binding = self.act[self.act.index('freshBinding: {'):self.act.index('func recheck()')]
        start = binding.index('let deadline = ProcessInfo.processInfo.systemUptime + HaejoLive.recheckSeconds')
        window = binding.index('HaejoLiveGuard.window(pinnedWindow')
        self.assertLess(start, window)
        self.assertLess(window, binding.index('liveWindowFront('))
        self.assertIn('observed: snapshot.scope.windowFrame', binding)
        self.assertIn('deadline: deadline, stopped: liveReadStopped) else { return nil }', binding)
        self.assertIn('now.windowFrame = windowNow', binding)

    def test_input_guard_reads_run_under_the_short_timeout(self):
        self.assertIn('HaejoLiveReader.bounded(element, { attr(element, kAXWindowAttribute as String) })', self.act)
        self.assertIn('isFocused: { liveFocused(element) }', self.act)
        self.assertIn('focusIsExact: { liveFocusIsExact(element, app: app) }', self.act)
        self.assertIn('HaejoLiveReader.bounded(element) { attr(element, kAXValueAttribute as String) as? String }',
                      self.act)
        self.assertNotIn('webElementFocused(', self.act)
        self.assertIn('HaejoLiveReader.bounded(element) { webElementFocused(element) }', self.focus)
        self.assertIn('HaejoLiveReader.bounded(app) {', self.focus)
        self.assertIn('HaejoLiveReader.bounded(element) {\n            var caret', self.focus)


if __name__ == '__main__':
    unittest.main()
