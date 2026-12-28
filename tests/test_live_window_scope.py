"""Haejo Live: an approved input passes the helper's real window scope check.

The path from serve to the one AX write is cut from the real sources at test
time (never copied, never edited): serve's switch, the whole ParallelSession
with windowScopeActionProblem, handle's head and its Live routes, the scroll
observation, act's gates and liveScrollAct. Only the AX calls, leases and the
outline are made up (tests/fixtures/live_scope_helper.swift).
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_live_scroll_helper import FIXTURE, HELPER, SDK, SERVE_ENCODE, TARGET, seam_parts, swiftc

SCOPE_FIXTURE = FIXTURE.with_name('live_scope_helper.swift')
EPOCH = 'ab' * 16


def _cut(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def real_source():
    helper = (HELPER / 'HaejoHelper.swift').read_text()
    parallel = (HELPER / 'ParallelWindows.swift').read_text()
    web = (HELPER / 'WebInput.swift').read_text()
    switch, abort, _ = seam_parts()

    def function(name):
        return _cut(helper, f'func {name}(', '\n}\n') + '\n}\n'
    handle = (_cut(helper, 'func handle(_ msg: [String: Any])', '    switch kind {\n    case "ping":')
              + '    switch kind {\n'
              + _cut(helper, '    case "observe":\n        if let context = liveContext', '        if let raw = msg["reveal"]')
              + '        return ["type": "observation", "obs_id": "o1"]\n'
              + _cut(helper, '    case "act":\n        // Any action retires', '        var sensitiveInputAuthorized=false')
              + '        return ["type": "error", "error": "reached_ordinary_act"]\n'
              + '    default: return [:]\n    }\n}\n')
    return '\n'.join([
        _cut(parallel, 'import Foundation', '// Metadata only: discovery'),
        _cut(helper, 'func appControlRefused(', '/// Whether macOS lets this helper')
        # CI may run an older macOS than the one that refuses single apps.
        .replace('    guard #available(macOS 27.3, *) else { return false }\n', ''),
        _cut(helper, '@Sendable func attr(', '// The same budgets the Python driver applies'),
        _cut(web, 'func webAreaAncestor(', "/// A page's text control whose value"),
        abort,
        # The scope check's own native scroll proof reads the area's children with these.
        'struct NativeWindowReadScope { func read(_ node: AXUIElement, _ name: String) throws -> (AXError, CFTypeRef?) { (.failure, nil) } }',
        *(function(name) for name in ('comboBoxAttribute', 'comboBoxChildren', 'documentValidateElement', 'liveWindowFrame', 'liveWindowOnScreen',
                                      'liveWindowFront', 'liveForeground', 'livePageReady', 'liveScrollAct')
          if name != 'liveWindowOnScreen'),
        next(line for line in helper.splitlines() if line.startswith('func liveWindowOnScreen(')),
        _cut(helper, 'enum LiveScrollObservation {', "/// The directive's one scroll:"),
        _cut(helper, 'func liveObserve(', '    // Strict: a depth cutoff')
        + '    return HaejoLive.refusal("only_scroll_here")\n}\n',
        'func liveAct(_ msg: [String: Any], _ connection: HaejoLiveConnection, _ request: HaejoLiveRequest) -> [String: Any] {\n'
        + _cut(helper, '    if case .scrollVertical? = request.action {', '    guard let action = request.action')
        + '    return HaejoLive.refusal("only_scroll_here")\n}\n',
        _cut(helper, 'func act(_ obsID: String,', '    if let origin=credentialOrigin {')
        + '    return ["type": "error", "error": "past_the_live_gate"]\n}\n',
        handle,
        'func serveOne(_ raw: [String: Any], live: HaejoLiveConnection, session: ParallelSession, fd: Int32) -> Data? {',
        '    var msg = raw',
        switch + SERVE_ENCODE.replace('writeAll(fd, out)', 'return out') + '    return nil',
        '}', ''])


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class LiveWindowScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix='haejo-live-scope-') as folder:
            folder = Path(folder)
            shutil.copy(HELPER / 'LiveDirective.swift', folder / 'LiveDirective.swift')
            shutil.copy(SCOPE_FIXTURE, folder / 'main.swift')
            (folder / 'real.swift').write_text(real_source())
            sdk = ['-sdk', SDK] if Path(SDK).exists() else []
            built = subprocess.run([swiftc(), '-target', TARGET, *sdk,
                                    *(str(folder / name) for name in ('LiveDirective.swift', 'real.swift', 'main.swift')),
                                    '-o', str(folder / 'scope')], capture_output=True, text=True, timeout=600)
            if built.returncode:
                raise AssertionError('\n'.join(l for l in built.stderr.splitlines() if 'error:' in l)[-4000:])
            ran = subprocess.run([str(folder / 'scope')], capture_output=True, text=True, timeout=60)
            if ran.returncode:
                raise AssertionError(ran.stderr[-4000:])
            cls.out = json.loads(ran.stdout)

    def test_an_approved_scroll_moves_the_bar_once_and_is_verified(self):
        for name, to in (('native', 520), ('web', 520), ('top', 0)):
            run = self.out[name]
            self.assertEqual('ready', run['status'], name)
            reply = run['reply']
            self.assertEqual({'type': 'acted', 'action': 'scroll_vertical', 'obs_id': reply.get('obs_id'),
                              'unverified': False, 'live': {'epoch': EPOCH, 'outcome': 'verified', 'kind': 'scroll'}},
                             reply, name)
            self.assertEqual([{'id': 9003, 'name': 'AXValue', 'value': to / 1000}], run['writes'], name)

    def test_window_sheet_and_element_checks_still_refuse(self):
        for name, code in (('sheet', 'window_scope_requires_app'), ('modal', 'window_scope_requires_app'),
                           ('old_observation', 'window_scope_requires_ax'), ('bad_index', 'window_scope_requires_ax'),
                           ('other_window', 'window_scope_changed'), ('not_an_area', 'window_scope_requires_app'),
                           ('moved', 'live_target_changed')):
            run = self.out[name]
            with self.subTest(name):
                self.assertEqual('ready', run['status'])
                self.assertEqual((code, 'not_started', []),
                                 (run['reply'].get('error'), run['reply'].get('effect'), run['writes']))
        self.assertEqual('window_scope_changed', self.out['scope']['scroll_foreign_window'])

    def test_an_ordinary_window_request_cannot_use_the_live_scroll(self):
        self.assertEqual({'type': 'error', 'error': 'window_scope_requires_ax', 'effect': 'not_started',
                          'retryable': False}, self.out['ordinary'])
        # Nor a Live request admitted for another input or another area.
        for name in ('scroll_as_amount', 'scroll_other_area'):
            self.assertEqual('window_scope_requires_ax', self.out['scope'][name], name)

    def test_a_refused_app_is_not_reported_as_a_lost_window(self):
        reply = self.out['refused']
        self.assertEqual(('app_control_not_allowed', 'not_started'), (reply['error'], reply['effect']))
        self.assertIn('Haejo Helper', reply['hint'])
        self.assertNotIn('reason', reply)
        self.assertEqual('app_control_not_allowed', self.out['scope']['refused'])

    def test_amount_and_submit_pass_the_same_check(self):
        scope = self.out['scope']
        for name in ('scroll', 'amount_native', 'amount_web', 'submit_native', 'submit_web'):
            self.assertEqual('allowed', scope[name], name)
        for name in ('amount_sheet', 'submit_sheet'):
            self.assertEqual('window_scope_requires_app', scope[name], name)


if __name__ == '__main__':
    unittest.main()
