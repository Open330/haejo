"""Haejo Live across the language boundary: the real Swift wire, the real Python runtime.

The unit suites check each side alone and tests/test_live_acceptance.py drives
Python against a Python stand-in. Here the pieces that must agree byte for byte
actually talk:

* menu  — setup/LiveChannel.swift's own LiveChannelWire makes the epoch, the
  launcher argv, every request frame, and parses every reply;
* launcher — launcher/haejo.swift's own sections (vetted(), JSON-line I/O, the
  HaejoLive live section) classify that argv and run HaejoLive.run with private
  pipes, spawning the real `haejo.cli live` (through a test shim that only
  checks argv/env and injects the session-lock preflight verdict);
* helper — helper/LiveDirective.swift's own HaejoLiveConnection admission,
  HaejoLiveSnapshotBuilder, HaejoLiveGuard and HaejoLiveDispatch, with the
  helper's own advertised capability literal, over synthetic Korean element
  facts (tests/fixtures/live_wire_helper.swift mirrors HaejoHelper's glue).

No app, AX tree, screen, microphone, signing, network or user data is used;
everything is built and written under temporary directories.
"""
import json
import os
import platform
import re
import secrets
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

try:
    from tests.fixtures.live_log_check import receipt_payload
    from tests.test_live_flow import flow_json
except ImportError:
    from fixtures.live_log_check import receipt_payload
    from test_live_flow import flow_json

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests/fixtures'
SWIFTC = next((c for c in ('/Library/Developer/CommandLineTools/usr/bin/swiftc', shutil.which('swiftc'))
               if c and os.path.exists(c)), None)
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk'
PYTHON = ROOT / '.venv/bin/python'
BUNDLE, SAFARI = 'com.example.HaejoLiveExpense', 'com.apple.Safari'
PID, WINDOW = 4321, 9876
UTTERANCE = '두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마'
FOOD_AMOUNT, FOOD_SUBMIT = 'haejo-live-food-amount', 'haejo-live-food-submit'
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8'}

SHIM = r'''#!{python} -I
# Stands where the launcher's python would: checks exactly what the launcher
# hands over, then runs the real `haejo.cli live` with only the session-lock
# preflight verdict injected, and the Flow store at the installed-package
# location under the (temporary) HOME instead of this source checkout's flows/.
import os, sys
sys.dont_write_bytecode = True
if (sys.argv[1:6] != ['-I', '-B', '-m', 'haejo.cli', 'live'] or len(sys.argv) != 9
        or 'BW_SESSION' in os.environ or os.environ.get('HAEJO_HELPER_FD') != '3'
        or len(os.environ.get('HAEJO_LIVE_EPOCH', '')) != 32):
    sys.exit(97)
from unittest import mock
import haejo.session, haejo.store
flows = os.path.join(os.environ['HOME'], '.local', 'share', 'haejo', 'flows')
with mock.patch.object(haejo.session, 'preflight', return_value={{'verdict': 'ready'}}), \
        mock.patch.object(haejo.store, 'default_directory', lambda: flows):
    from haejo.cli import main
    sys.exit(main(sys.argv[5:]))
'''


def _between(text, start, end, *, inclusive=False):
    begin = text.index(start)
    stop = text.index(end, begin)
    return text[begin:stop + (len(end) if inclusive else 0)]


def _compile(sources, output):
    target = re.search(r'^HAEJO_MACOS_TARGET=([0-9.]+)$', (ROOT / 'signing.sh').read_text(), re.M).group(1)
    command = [SWIFTC, '-target', f'{platform.machine()}-apple-macos{target}']
    if os.path.isdir(SDK):
        command += ['-sdk', SDK]
    built = subprocess.run(command + [str(s) for s in sources] + ['-o', str(output)],
                           capture_output=True, text=True, timeout=600)
    if built.returncode != 0:
        raise AssertionError('swift build failed:\n' + built.stderr[-4000:])


class Lines:
    """A JSON-line subprocess: one command in, one object out."""

    def __init__(self, argv, *, pass_fds=(), errors):
        self.proc = subprocess.Popen([str(a) for a in argv], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=errors, pass_fds=pass_fds, env=ENV)
        self.buffer = b''

    def read(self, timeout=60):
        deadline = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            ready, _, _ = select.select([self.proc.stdout], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                raise AssertionError('no answer from the Swift harness')
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            if not chunk:
                raise AssertionError(f'Swift harness ended (status {self.proc.poll()})')
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        return json.loads(line)

    def send(self, **command):
        self.proc.stdin.write((json.dumps(command, ensure_ascii=False) + '\n').encode())
        self.proc.stdin.flush()

    def call(self, **command):
        self.send(**command)
        return self.read()

    def stop(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)
        self.proc.stdout.close()


@unittest.skipUnless(sys.platform == 'darwin', 'Haejo Live is macOS only')
class LiveWire(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if SWIFTC is None:
            raise AssertionError('swiftc is required on macOS')
        cls._tmp = tempfile.TemporaryDirectory(prefix='haejo-live-wire-')
        base = Path(cls._tmp.name)
        try:
            cls._build(base)
        except BaseException:
            cls._tmp.cleanup()
            raise
        cls.home = base / 'home'
        cls.home.mkdir()
        cls.errors = open(base / 'stderr.log', 'wb')

    @classmethod
    def _build(cls, base):
        helper_source = (ROOT / 'helper/HaejoHelper.swift').read_text()
        caps = base / 'helper_caps.swift'
        caps.write_text('let experimentalForegroundCapabilities: [String] = []\n'
                        + _between(helper_source, 'let helperCapabilities: [String] = [',
                                   '] + experimentalForegroundCapabilities', inclusive=True) + '\n')
        helper_dir = base / 'helper'
        helper_dir.mkdir()
        shutil.copy(ROOT / 'helper/LiveDirective.swift', helper_dir / 'LiveDirective.swift')
        shutil.copy(FIXTURES / 'live_wire_helper.swift', helper_dir / 'main.swift')
        cls.helper_bin = base / 'wire-helper'
        _compile([helper_dir / 'LiveDirective.swift', caps, helper_dir / 'main.swift'], cls.helper_bin)

        launcher = (ROOT / 'launcher/haejo.swift').read_text()
        menu_dir = base / 'menu'
        menu_dir.mkdir()
        (menu_dir / 'launcher_live.swift').write_text(
            'import Foundation\nimport Darwin\nimport Security\n'
            'func modelTimeout(_ raw: Any?) -> Double? { 1 }\n'
            + _between(launcher, 'let allowedTypes:', '// MARK: - Socket plumbing')
            + _between(launcher, 'func readJSONLine(', '// MARK: - Environment')
            + _between(launcher, '// MARK: - Live directive', '// MARK: - End of live directive'))
        for name, source in (('LiveChannel.swift', ROOT / 'setup/LiveChannel.swift'),
                             ('SigningPolicy.swift', ROOT / 'SigningPolicy.swift'),
                             ('main.swift', FIXTURES / 'live_wire_launcher.swift')):
            shutil.copy(source, menu_dir / name)
        cls.launcher_bin = base / 'wire-launcher'
        _compile([menu_dir / n for n in ('launcher_live.swift', 'LiveChannel.swift', 'SigningPolicy.swift',
                                          'main.swift')], cls.launcher_bin)

        cls.shim = base / 'python-shim'
        python = PYTHON if PYTHON.exists() else Path(sys.executable)
        cls.shim.write_text(SHIM.format(python=python))
        cls.shim.chmod(0o700)

    @classmethod
    def tearDownClass(cls):
        cls.errors.close()
        cls._tmp.cleanup()

    def setUp(self):
        self.procs = []
        self.sockets = []

    def tearDown(self):
        for proc in self.procs:
            proc.stop()
        for sock in self.sockets:
            sock.close()

    # ------------------------------------------------------------ plumbing
    def lines(self, argv, **kwargs):
        proc = Lines(argv, errors=self.errors, **kwargs)
        self.procs.append(proc)
        return proc

    def helper(self, bundle=BUNDLE, pid=PID):
        ours, theirs = socket.socketpair()
        proc = self.lines([self.helper_bin, theirs.fileno(), bundle, pid, WINDOW], pass_fds=[theirs.fileno()])
        theirs.close()
        return proc, ours

    def directive(self, bundle=BUNDLE):
        """One spoken directive: menu wire -> launcher HaejoLive.run -> haejo.cli live -> helper."""
        helper, ours = self.helper(bundle)
        menu = self.lines([self.launcher_bin, 'menu', self.shim, self.home, ours.fileno(), helper.proc.pid,
                           bundle, PID, WINDOW], pass_fds=[ours.fileno()])
        ours.close()
        head = menu.read()
        self.assertEqual(['live', bundle, str(PID), str(WINDOW), head['epoch']], head['argv'])
        self.assertRegex(head['epoch'], r'^[0-9a-f]{32}$')
        self.assertEqual('ok', head['pipes'], 'the launcher accepts the menu pipes as private')
        return menu, helper, head['epoch']

    def say(self, menu, kind, text, reference=None):
        extra = {'reference': reference} if reference else {}
        self.assertEqual({'sent': True}, menu.call(op='send', type=kind, text=text, **extra))
        return menu.call(op='read')

    def confirm(self, menu, token=None):
        self.assertEqual({'sent': True}, menu.call(op='confirm', **({'token': token} if token else {})))
        return menu.call(op='read')

    def assert_receipts_private(self, *, text, numbers=()):
        """Raw receipts carry no text, label, binding or reference; the payload (only the
        receipt's own clock and pid masked by receipt_payload) carries none of those nor an amount."""
        raw = ''.join(p.read_text(encoding='utf-8') for p in self.home.rglob('*.jsonl'))
        self.assertTrue(raw, 'the live run kept its access receipt')
        payload = receipt_payload(raw)
        for secret in text:
            self.assertNotIn(secret, raw)
        for secret in (*text, *numbers):
            self.assertNotIn(secret, payload)

    def element(self, helper, identifier):
        return next(e for e in helper.call(op='elements')['elements'] if e['identifier'] == identifier)

    def relay(self, bundle=BUNDLE, pid=PID, window=WINDOW):
        """The launcher's relay loop, step by step: Gate.admit, the helper, Gate.replyHolds."""
        gate = self.lines([self.launcher_bin, 'gate', bundle, pid, window])
        return gate, gate.read()['epoch']

    @staticmethod
    def raw(sock, message):
        sock.sendall((json.dumps(message) + '\n').encode())
        data = b''
        while not data.endswith(b'\n'):
            chunk = sock.recv(65536)
            if not chunk:
                raise AssertionError('helper closed the connection')
            data += chunk
        return json.loads(data)

    def through(self, gate, sock, frame):
        decision = gate.call(frame=frame)
        if 'refuse' in decision:
            return {'launcher_refused': decision['refuse']}
        reply = self.raw(sock, decision['forward'])
        reply['holds'] = gate.call(reply_to=frame['type'], reply=reply)['holds']
        return reply

    @staticmethod
    def observe(bundle=BUNDLE):
        return {'type': 'observe', 'target': bundle, 'require_window': True, 'window_scope_id': WINDOW}

    @staticmethod
    def act(obs_id, action, binding, bundle=BUNDLE):
        return {'type': 'act', 'obs_id': obs_id, 'target': bundle, 'action': action, 'live_binding': binding,
                'window_scope_id': WINDOW}

    @staticmethod
    def item(reply, identifier):
        return next(i for i in reply['live']['items'] if i['identifier'] == identifier)

    # ------------------------------------------------------------ capabilities
    def test_helper_advertises_what_the_launcher_and_python_require(self):
        from haejo.helper import REQUIRED_CAPABILITIES
        gate, _ = self.relay()
        helper, sock = self.helper()
        self.sockets.append(sock)
        pong = self.through(gate, sock, {'type': 'ping'})
        self.assertEqual('pong', pong['type'])
        caps = set(pong['capabilities'])
        self.assertEqual(set(), (REQUIRED_CAPABILITIES | {'session.release_targets', 'session.window_scope'}) - caps)
        self.assertIn('live.v1', caps, 'launcher HaejoLive.requiredHelperCapabilities names live.v1; '
                                       'helper/HaejoHelper.swift helperCapabilities does not advertise it')
        self.assertTrue(pong['holds'], 'the launcher refuses this helper before any observe')

    # ------------------------------------------------------------ whole directives
    def test_spoken_amount_correction_card_then_one_verified_write(self):
        menu, helper, epoch = self.directive()
        food = self.element(helper, FOOD_AMOUNT)
        preview = self.say(menu, 'partial', '두 번째 줄')
        self.assertEqual(('preview', 2), (preview.get('state'), preview.get('row')), preview)
        self.assertEqual([float(v) for v in food['frame']], preview.get('target_frame'))
        self.assertEqual([100.0, 80.0, 800.0, 600.0], preview.get('window_frame'))
        after_preview = helper.call(op='state')
        self.assertEqual(['observe', 'release_targets'], [f['type'] for f in after_preview['frames']][-2:],
                         'a preview does not keep the lease while the person is still speaking')
        self.assertFalse(after_preview['snapshot_held'])
        previewed = len(after_preview['frames'])

        card = self.say(menu, 'final', UTTERANCE)
        self.assertEqual(('confirm', 'set_amount', 50000, 18000, 2, True),
                         tuple(card.get(k) for k in ('state', 'kind', 'amount', 'previous', 'row', 'has_token')), card)
        self.assertEqual('식비 금액', card.get('label'))
        before = helper.call(op='state')
        self.assertEqual([], before['writes'])
        self.assertEqual('release_targets', before['frames'][-1]['type'], 'released before the card waits')
        self.assertIn('observe', [f['type'] for f in before['frames'][previewed:]], 'the final re-observes')
        self.assertFalse(before['snapshot_held'], 'release spends the bound observation')

        done = self.confirm(menu)
        self.assertEqual(('verified', 'value_matched', 50000), (done.get('state'), done.get('reason'),
                                                               done.get('amount')), done)
        closed = menu.call(op='close')
        self.assertEqual((0, []), (closed['exit'], closed['rest']))

        state = helper.call(op='state')
        self.assertEqual([['food', '50000']], state['writes'])
        self.assertEqual(['verified'], state['outcomes'])
        self.assertEqual([], state['refusals'])
        frames = state['frames']
        types = [f['type'] for f in frames]
        self.assertEqual('ping', types[0])
        self.assertEqual(1, types.count('act'))
        act_at = types.index('act')
        release_at = max(i for i, t in enumerate(types[:act_at]) if t == 'release_targets')
        self.assertIn('observe', types[release_at:act_at], 'approval re-observes after the release')
        self.assertEqual('release_targets', types[-1])
        for frame in frames:
            if frame['type'] in ('observe', 'act'):
                self.assertEqual(('string', epoch, 'int', PID), (frame['live_epoch'], frame.get('epoch'),
                                                                 frame['live_pid'], frame.get('pid')))
            else:
                self.assertEqual(['type'], frame['keys'])
        act = frames[act_at]
        self.assertEqual({'name': 'set_value', 'element_index': food['index'], 'value': '50000'}, act['action'])
        bound = next(o for o in state['observations'] if o['obs_id'] == act['obs_id'])
        self.assertEqual(bound['bindings'][FOOD_AMOUNT], act['binding'])
        self.assertNotIn(FOOD_SUBMIT, json.dumps([f.get('action') for f in frames]))
        self.assert_receipts_private(text=(UTTERANCE, '식비', act['binding']), numbers=('50000', '18000'))

    def test_saved_flow_card_then_one_verified_write(self):
        store = self.home / '.local/share/haejo/flows'      # only inside the temporary HOME
        store.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = store / '식비수정.json'
        path.write_text(json.dumps(flow_json(value='25000', ident=FOOD_AMOUNT, target=BUNDLE), ensure_ascii=False),
                        encoding='utf-8')
        path.chmod(0o600)
        try:
            menu, helper, _ = self.directive()
            food = self.element(helper, FOOD_AMOUNT)
            card = self.say(menu, 'final', '식비수정 플로우 실행해 줘')
            self.assertEqual(('confirm', 'flow', 25000, 18000, 2, '식비수정 · 식비 금액'),
                             tuple(card.get(k) for k in ('state', 'kind', 'amount', 'previous', 'row', 'label')), card)
            self.assertEqual([float(v) for v in food['frame']], card.get('target_frame'))
            self.assertEqual([], helper.call(op='state')['writes'], 'a saved Flow never runs before the card')
            done = self.confirm(menu)
            self.assertEqual(('verified', 'value_matched', 25000), (done.get('state'), done.get('reason'),
                                                                   done.get('amount')), done)
            self.assertEqual(0, menu.call(op='close')['exit'])
        finally:
            path.unlink()
        state = helper.call(op='state')
        self.assertEqual(([['food', '25000']], ['verified']), (state['writes'], state['outcomes']))
        acts = [f for f in state['frames'] if f['type'] == 'act']
        self.assertEqual([{'name': 'set_value', 'element_index': food['index'], 'value': '25000'}],
                         [a['action'] for a in acts])
        self.assert_receipts_private(text=('식비수정', '식비', acts[0]['binding']), numbers=('25000', '18000'))

    def test_explicit_submit_card_then_one_press_reported_unverified(self):
        menu, helper, _ = self.directive(SAFARI)
        submit = self.element(helper, FOOD_SUBMIT)
        card = self.say(menu, 'final', '두 번째 줄 제출해')
        self.assertEqual(('confirm', 'submit', 18000, 2), tuple(card.get(k) for k in ('state', 'kind', 'amount', 'row')),
                         card)
        self.assertEqual([], helper.call(op='state')['presses'], 'speech alone never submits')
        done = self.confirm(menu)
        self.assertEqual(('dispatched', 'click_delivered_unverified'), (done.get('state'), done.get('reason')), done)
        self.assertEqual(0, menu.call(op='close')['exit'])
        state = helper.call(op='state')
        self.assertEqual((['food'], [], ['dispatched']), (state['presses'], state['writes'], state['outcomes']))
        acts = [f for f in state['frames'] if f['type'] == 'act']
        self.assertEqual([{'name': 'click', 'element_index': submit['index']}], [a['action'] for a in acts])
        self.assertIn('click_deadline_uptime', acts[0]['keys'])

    def test_a_change_after_the_card_or_after_approval_never_writes(self):
        with self.subTest('changed before the approval re-observe'):
            menu, helper, _ = self.directive()
            self.assertEqual('confirm', self.say(menu, 'final', UTTERANCE).get('state'))
            helper.call(op='set', key='food', value='20000')
            done = self.confirm(menu)
            self.assertEqual(('error', 'target_changed'), (done.get('state'), done.get('reason')), done)
            menu.call(op='close')
            state = helper.call(op='state')
            self.assertEqual(([], []), ([f for f in state['frames'] if f['type'] == 'act'], state['writes']))
        with self.subTest('changed between the re-observe and the input'):
            menu, helper, _ = self.directive()
            self.assertEqual('confirm', self.say(menu, 'final', UTTERANCE).get('state'))
            helper.call(op='arm', key='food', value='20000')
            done = self.confirm(menu)
            self.assertEqual(('error', 'dispatch_refused'), (done.get('state'), done.get('reason')), done)
            menu.call(op='close')
            state = helper.call(op='state')
            self.assertEqual(1, [f['type'] for f in state['frames']].count('act'))
            self.assertIn('live_target_changed', state['refusals'])
            self.assertEqual(([], {'transport': '', 'food': '20000', 'books': ''}), (state['writes'], state['values']))

    def test_next_directive_locates_the_neighbor_from_a_reference_and_nothing_else(self):
        def directive(text, reference=None, change=None):
            menu, helper, _ = self.directive()
            if change:
                helper.call(op='set', key='food', value=change)
            done = self.say(menu, 'final', text, reference)
            self.assertEqual(0, menu.call(op='close')['exit'])
            state = helper.call(op='state')
            self.assertEqual(([], [], []), ([f for f in state['frames'] if f['type'] == 'act'], state['writes'],
                                            state['presses']), 'locate is read-only')
            return done, helper, state

        named, helper, _ = directive('식비 금액 어디야?')
        reference = named.get('reference')
        self.assertEqual(('located', 'locate'), (named.get('state'), named.get('kind')), named)
        self.assertEqual([float(v) for v in self.element(helper, FOOD_AMOUNT)['frame']], named.get('target_frame'))
        self.assertRegex(reference or '', r'^[0-9a-f]{64}$')

        neighbor, helper, state = directive('아니, 오른쪽 거', reference)
        self.assertEqual(('located', 'locate'), (neighbor.get('state'), neighbor.get('kind')), neighbor)
        self.assertEqual([float(v) for v in self.element(helper, FOOD_SUBMIT)['frame']], neighbor.get('target_frame'))
        self.assertNotIn('reference', neighbor, 'a relative result hands on nothing')
        self.assertFalse(any(reference in raw or 'reference' in raw for raw in state['raw']),
                         'the reference never reaches the helper')

        unanchored, _, _ = directive('아니, 오른쪽 거')
        self.assertNotEqual('located', unanchored.get('state'), 'no pointer/focus here: the reference did the work')

        stale, _, _ = directive('아니, 오른쪽 거', reference, change='20000')
        self.assertEqual(('held', 'reference_stale'), (stale.get('state'), stale.get('reason')), stale)
        self.assertNotIn('target_frame', stale, 'no highlight from a stale reference')
        self.assert_receipts_private(text=(reference, '식비'), numbers=('18000', '20000'))

    def close_during_held_input(self, menu, helper):
        """Approve, pause the helper at its last binding read before the write, close the
        menu's input, wait for the helper to see its caller gone, then let the guard finish.
        Returns (seconds from closing the input to the helper seeing EOF, close result)."""
        self.assertEqual({'ok': True}, helper.call(op='hold'))
        self.assertEqual('confirm', self.say(menu, 'final', UTTERANCE).get('state'))
        self.assertEqual({'sent': True}, menu.call(op='confirm'))
        self.assertEqual({'held': True}, helper.call(op='wait_held'))
        started = time.monotonic()
        menu.send(op='close')                     # the app closes the directive's input
        gone = helper.call(op='wait_peer_gone')
        seen = time.monotonic() - started
        self.assertTrue(gone['gone'], 'the helper never saw the launcher revoke its connection')
        self.assertEqual({'ok': True}, helper.call(op='release'))
        return seen, menu.read()

    def test_closing_the_menu_during_the_last_recheck_sends_no_input(self):
        menu, helper, _ = self.directive()
        _, closed = self.close_during_held_input(menu, helper)
        self.assertNotEqual(0, closed['exit'])
        self.assertFalse(any(r.get('state') in ('verified', 'dispatched') for r in closed['rest']), closed)
        state = helper.call(op='state')               # waits for the paused act to finish
        self.assertEqual(([], [], ['not_started']), (state['writes'], state['presses'], state['outcomes']))
        self.assertIn('client_disconnected', state['refusals'])
        self.assertEqual(1, [f['type'] for f in state['frames']].count('act'), 'never retried')
        self.assertEqual('act', state['frames'][-1]['type'], 'nothing after the refused input')
        self.assertEqual('18000', state['values']['food'])

    def test_a_forged_token_releases_nothing(self):
        menu, helper, _ = self.directive()
        self.assertEqual('confirm', self.say(menu, 'final', UTTERANCE).get('state'))
        done = self.confirm(menu, secrets.token_hex(16))
        self.assertEqual(('error', 'token_invalid'), (done.get('state'), done.get('reason')), done)
        menu.call(op='close')
        self.assertEqual([], [f for f in helper.call(op='state')['frames'] if f['type'] == 'act'])

    # ------------------------------------------------------------ the relay, frame by frame
    def test_act_needs_menu_consent_and_a_reobserve_started_after_it(self):
        set_50000 = None
        with self.subTest('act on the released observation'):
            gate, epoch = self.relay()
            helper, sock = self.helper()
            self.sockets.append(sock)
            first = self.through(gate, sock, self.observe())
            self.assertTrue(first['holds'], first)
            # The helper's whole live observation reply; the full-wire tests run
            # the real Python driver and runtime on exactly this shape.
            self.assertEqual({'type': 'observation', 'target': BUNDLE},
                             {k: first[k] for k in ('type', 'target')})
            self.assertEqual({'type', 'obs_id', 'target', 'live'}, set(first) - {'holds'})
            self.assertEqual((epoch, PID, WINDOW, True), tuple(first['live'][k] for k in ('epoch', 'pid', 'window_id',
                                                                                          'complete')))
            food = self.item(first, FOOD_AMOUNT)
            set_50000 = {'name': 'set_value', 'element_index': food['index'], 'value': '50000'}
            released = self.through(gate, sock, {'type': 'release_targets'})
            self.assertEqual(('targets_released', True), (released['type'], released['observation_invalidated']))
            self.assertTrue(released['holds'], released)
            stale_act = self.act(first['obs_id'], set_50000, food['binding'])
            self.assertEqual({'launcher_refused': 'live_observation_required'}, self.through(gate, sock, stale_act))
            # Defense in depth: the same act, injected exactly as the launcher
            # would, is refused by the helper on its own.
            injected = dict(stale_act, live_epoch=epoch, live_pid=PID)
            stale = self.raw(sock, injected)
            self.assertEqual(('error', 'live_observation_stale', 'not_started'),
                             (stale['type'], stale['error'], stale['effect']))
            self.assertEqual('live_act_already_used', self.raw(sock, injected)['error'], 'one act, counted when asked')
            self.assertEqual([], helper.call(op='state')['writes'])
        # The launcher's own consent: menu final -> Python card -> menu confirm
        # (same token) -> an observe STARTED after that -> the one act.
        cases = {'no menu approval': dict(menu=False), 'forged confirm token': dict(token='forged'),
                 'observe started before the confirm': dict(early=True), 'approved': {}}
        for name, case in cases.items():
            with self.subTest(name):
                gate, epoch = self.relay()
                helper, sock = self.helper()
                self.sockets.append(sock)
                token = secrets.token_hex(16)
                if case.get('menu', True):
                    self.assertEqual({'forwarded': True}, gate.call(menu='final', text=UTTERANCE))
                first = self.through(gate, sock, self.observe())
                food = self.item(first, FOOD_AMOUNT)
                if case.get('menu', True):
                    card = {'epoch': epoch, 'state': 'confirm', 'reason': 'awaiting_confirmation', 'kind': 'set_amount',
                            'token': token, 'amount': 50000, 'previous': 18000, 'row': 2, 'label': food['label'],
                            'target_frame': food['frame'], 'window_frame': first['live']['window_frame']}
                    self.assertEqual({'forwarded': True, 'withheld': False}, gate.call(python=card))
                self.through(gate, sock, {'type': 'release_targets'})
                if case.get('early'):
                    second = self.through(gate, sock, self.observe())
                if case.get('menu', True):
                    sent = secrets.token_hex(16) if case.get('token') else token
                    self.assertEqual({'forwarded': True, 'valid': not case.get('token')}, gate.call(menu='confirm',
                                                                                                    token=sent))
                if not case.get('early'):
                    second = self.through(gate, sock, self.observe())
                self.assertTrue(second['holds'], second)
                self.assertNotEqual(first['obs_id'], second['obs_id'])
                fresh = self.item(second, FOOD_AMOUNT)
                self.assertEqual(food['binding'], fresh['binding'], 'same UI, same binding')
                acted = self.through(gate, sock, self.act(second['obs_id'], set_50000, fresh['binding']))
                state = helper.call(op='state')
                if name == 'approved':
                    self.assertEqual(('acted', 'verified'), (acted['type'], acted['live']['outcome']), acted)
                    self.assertEqual([['food', '50000']], state['writes'])
                else:
                    self.assertEqual({'launcher_refused': 'live_confirmation_required'}, acted)
                    self.assertEqual(([], []), ([f for f in state['frames'] if f['type'] == 'act'], state['writes']))

    def test_other_scope_stale_epoch_and_downgrade_are_refused(self):
        gate, _ = self.relay()
        helper, sock = self.helper()
        self.sockets.append(sock)
        self.assertTrue(self.through(gate, sock, self.observe())['holds'])
        self.through(gate, sock, {'type': 'release_targets'})
        self.assertEqual({'launcher_refused': 'live_request_refused'},
                         self.through(gate, sock, self.observe('com.example.Other')))
        self.assertEqual({'launcher_refused': 'live_invalidated'}, self.through(gate, sock, {'type': 'ping'}))

        for name, (other_gate, other_pid) in {'stale epoch': (self.relay()[0], PID),
                                              'other pid': (self.relay(pid=PID + 1)[0], PID + 1)}.items():
            with self.subTest(name):
                helper, sock = self.helper()
                self.sockets.append(sock)
                gate, bound_epoch = self.relay()
                self.assertTrue(self.through(gate, sock, self.observe())['holds'])
                forged = other_gate.call(frame=self.observe())['forward']
                self.assertEqual(other_pid, forged['live_pid'])
                if name == 'other pid':
                    forged['live_epoch'] = bound_epoch      # same directive epoch, another process
                refused = self.raw(sock, forged)
                self.assertEqual('live_epoch_stale' if name == 'stale epoch' else 'live_scope_changed', refused['error'])
                self.assertEqual('live_connection_invalidated', self.raw(sock, forged)['error'])
        with self.subTest('unmarked observe on a bound connection'):
            helper, sock = self.helper()
            self.sockets.append(sock)
            gate, _ = self.relay()
            self.through(gate, sock, self.observe())
            self.assertEqual('live_downgrade_refused', self.raw(sock, self.observe())['error'])

    # ------------------------------------------------------------ bounds and scope agreement
    def test_every_frame_the_menu_encodes_is_accepted_downstream(self):
        from haejo.live_runtime import ChannelInvalid, LiveChannel
        gate, epoch = self.relay()
        for name, text in (('korean', '가' * 1365), ('ascii', 'a' * 4096), ('quotes', '"' * 4096)):
            with self.subTest(name):
                encoded = gate.call(menu_text=text, type='final')
                self.assertTrue(encoded['encoded'])
                self.assertTrue(encoded['launcher'], 'launcher HaejoLive.menuRequest refuses an encoded frame')
                read_fd, write_fd = os.pipe()
                try:
                    os.write(write_fd, encoded['line'].encode() + b'\n')
                    try:
                        message = LiveChannel(read_fd, write_fd, epoch).receive(time.monotonic() + 5)
                    except ChannelInvalid as exc:
                        self.fail(f'Python refuses a frame the menu and launcher accept ({exc.reason}, '
                                  f'{len(text)} characters)')
                    self.assertEqual(text, message['text'])
                finally:
                    os.close(read_fd)
                    os.close(write_fd)

    def test_helper_binds_submit_only_for_the_safari_fixture(self):
        helper, sock = self.helper()
        self.sockets.append(sock)
        self.assertIn(f'{FOOD_SUBMIT}:submit', helper.call(op='kinds', bundle=SAFARI)['kinds'])
        self.assertEqual([], [k for k in helper.call(op='kinds', bundle=BUNDLE)['kinds'] if k.endswith(':submit')],
                         'HaejoLiveSnapshotBuilder binds a fixture submit outside Safari')


if __name__ == '__main__':
    unittest.main()
