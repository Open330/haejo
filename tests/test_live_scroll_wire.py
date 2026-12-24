"""Haejo Live vertical scroll across the language boundary, end to end and hermetic.

The pieces that must agree on the approved scroll wire actually talk here:

* menu — setup/LiveChannel.swift's own LiveChannelWire makes the epoch, the
  launcher argv, every request frame, and parses every reply;
* launcher — launcher/haejo.swift's own sections (vetted(), JSON-line I/O, the
  HaejoLive live section with its Gate and Consent) run HaejoLive.run with
  private pipes and spawn the real ``haejo.cli live`` (through a shim that only
  checks argv/env and injects the session-lock preflight verdict), whose real
  HelperDriver speaks to the helper over the inherited socket;
* helper — tests/fixtures/live_scroll_wire_helper.swift: the REAL
  helper/LiveDirective.swift connection admission and the helper's own
  capability literal, with the scroll side of the R3 contract over an
  in-memory bar (integer thousandths). No AX, app, screen, pointer, key,
  wheel, microphone, signing or network is used; everything is built and
  written under temporary directories.

Directions are spoken by finals only; one scroll needs the scroll card, a
confirm with its token, a re-pinned dedicated re-observe, and is written at
most once, never retried.
"""
import json
import os
import secrets
import shutil
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

try:
    from tests.fixtures.live_log_check import receipt_payload
    from tests.test_live_wire import FIXTURES, PYTHON, ROOT, SHIM, SWIFTC, Lines, _between, _compile
except ImportError:
    from fixtures.live_log_check import receipt_payload
    from test_live_wire import FIXTURES, PYTHON, ROOT, SHIM, SWIFTC, Lines, _between, _compile

BUNDLE = 'com.apple.Safari'
PID, WINDOW = 4321, 9876
AREA_INDEX, AREA_FRAME, WINDOW_FRAME = 17, [100, 120, 800, 560], [100, 80, 800, 600]
SAY = {'top': '맨 위로 스크롤해 줘', 'bottom': '맨 아래로 스크롤해 줘',
       'up': '위로 조금 스크롤해 줘', 'down': '아래로 조금 스크롤해 줘'}
CARD_KEYS = ['direction', 'epoch', 'kind', 'reason', 'scroll_from', 'scroll_to', 'state', 'target_frame', 'token',
             'window_frame']
VERIFIED_KEYS = ['direction', 'epoch', 'kind', 'reason', 'scroll_from', 'scroll_to', 'state']
PLAIN_KEYS = ['epoch', 'kind', 'reason', 'state']
ACT_KEYS = ['action', 'live_binding', 'live_epoch', 'live_pid', 'obs_id', 'target', 'type', 'window_scope_id']
AMOUNT_FIELDS = ('label', 'amount', 'previous', 'row', 'number', 'reference')


def build_helper(base, fixture):
    """``fixture`` (tests/fixtures) with the real LiveDirective.swift and the helper's own capability literal."""
    helper_source = (ROOT / 'helper/HaejoHelper.swift').read_text()
    helper_dir = base / 'helper'
    helper_dir.mkdir()
    caps = helper_dir / 'helper_caps.swift'
    caps.write_text('let experimentalForegroundCapabilities: [String] = []\n'
                    + _between(helper_source, 'let helperCapabilities: [String] = [',
                               '] + experimentalForegroundCapabilities', inclusive=True) + '\n')
    shutil.copy(ROOT / 'helper/LiveDirective.swift', helper_dir / 'LiveDirective.swift')
    shutil.copy(FIXTURES / fixture, helper_dir / 'main.swift')
    binary = base / 'wire-helper'
    _compile([helper_dir / 'LiveDirective.swift', caps, helper_dir / 'main.swift'], binary)
    return binary


def build_menu(base):
    """(launcher binary, python shim): the menu wire and the launcher's own live section, as in test_live_wire."""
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
                         ('main.swift', FIXTURES / 'live_scroll_wire_launcher.swift')):
        shutil.copy(source, menu_dir / name)
    binary = base / 'wire-launcher'
    _compile([menu_dir / n for n in ('launcher_live.swift', 'LiveChannel.swift', 'SigningPolicy.swift',
                                      'main.swift')], binary)
    shim = base / 'python-shim'
    python = PYTHON if PYTHON.exists() else Path(sys.executable)
    shim.write_text(SHIM.format(python=python))
    shim.chmod(0o700)
    return binary, shim


@unittest.skipUnless(sys.platform == 'darwin', 'Haejo Live is macOS only')
class LiveScrollWire(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if SWIFTC is None:
            raise AssertionError('swiftc is required on macOS')
        cls._tmp = tempfile.TemporaryDirectory(prefix='haejo-live-scroll-wire-')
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
        cls.helper_bin = build_helper(base, 'live_scroll_wire_helper.swift')
        cls.launcher_bin, cls.shim = build_menu(base)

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

    def helper(self, *, scroll=True, **scene):
        """The real helper code over the synthetic model; ``scroll=False`` only drops live.scroll_v1 from the pong."""
        ours, theirs = socket.socketpair()
        proc = self.lines([self.helper_bin, theirs.fileno(), BUNDLE, PID, WINDOW, '1' if scroll else '0'],
                          pass_fds=[theirs.fileno()])
        theirs.close()
        if scene:
            self.assertEqual({'ok': True}, proc.call(op='set', **scene))
        return proc, ours

    def directive(self, *, scroll=True, **scene):
        """One spoken directive: menu wire -> launcher HaejoLive.run -> haejo.cli live -> helper."""
        helper, ours = self.helper(scroll=scroll, **scene)
        menu = self.lines([self.launcher_bin, 'menu', self.shim, self.home, ours.fileno(), helper.proc.pid,
                           BUNDLE, PID, WINDOW], pass_fds=[ours.fileno()])
        ours.close()
        head = menu.read()
        self.assertEqual(['live', BUNDLE, str(PID), str(WINDOW), head['epoch']], head['argv'])
        self.assertEqual('ok', head['pipes'])
        return menu, helper, head['epoch']

    def say(self, menu, kind, text):
        self.assertEqual({'sent': True}, menu.call(op='send', type=kind, text=text))
        return menu.call(op='read')

    def confirm(self, menu, token=None):
        self.assertEqual({'sent': True}, menu.call(op='confirm', **({'token': token} if token else {})))
        return menu.call(op='read')

    def finish(self, menu):
        closed = menu.call(op='close')
        self.assertNotEqual(-1, closed['exit'], 'the launcher run never ended')
        return closed

    def assert_card(self, card, direction, start, to):
        self.assertEqual(('confirm', 'awaiting_scroll_confirmation', 'scroll', True),
                         tuple(card.get(k) for k in ('state', 'reason', 'kind', 'has_token')), card)
        self.assertEqual(CARD_KEYS, card['wire_keys'], 'the scroll card carries exactly its own keys')
        self.assertEqual((direction, start, to), (card.get('direction'), card.get('scroll_from'), card.get('scroll_to')))
        self.assertEqual([float(v) for v in AREA_FRAME], card.get('target_frame'))
        self.assertEqual([float(v) for v in WINDOW_FRAME], card.get('window_frame'))
        for field in AMOUNT_FIELDS:
            self.assertNotIn(field, card)

    def assert_plain(self, reply, state, reason):
        self.assertEqual((state, reason, 'scroll'), (reply.get('state'), reply.get('reason'), reply.get('kind')), reply)
        self.assertEqual(PLAIN_KEYS, reply['wire_keys'], 'a refusal carries no scroll or amount field')

    def assert_no_effect(self, state):
        self.assertEqual([], [f for f in state['frames'] if f['type'] == 'act'], 'no act reached the helper')
        self.assertEqual(([], 0, '18000'), (state['writes'], state['ordinary_acts'], state['food']))

    def assert_receipts_private(self, *secrets_):
        raw = ''.join(p.read_text(encoding='utf-8') for p in self.home.rglob('*.jsonl'))
        payload = receipt_payload(raw) if raw else ''
        for secret in secrets_:
            self.assertNotIn(secret, raw)
            self.assertNotIn(secret, payload)

    # relay, frame by frame
    def relay(self):
        gate = self.lines([self.launcher_bin, 'gate', BUNDLE, PID, WINDOW])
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
        reply['forwarded'] = decision['forward']
        return reply

    @staticmethod
    def observe(scroll=True, **extra):
        frame = {'type': 'observe', 'target': BUNDLE, 'require_window': True, 'window_scope_id': WINDOW}
        if scroll:
            frame['live_scroll'] = True
        frame.update(extra)
        return frame

    @staticmethod
    def scroll_act(obs_id, to, binding, index=AREA_INDEX, **extra):
        frame = {'type': 'act', 'obs_id': obs_id, 'target': BUNDLE, 'window_scope_id': WINDOW,
                 'action': {'name': 'scroll_vertical', 'element_index': index, 'to': to}, 'live_binding': binding}
        frame.update(extra)
        return frame

    @staticmethod
    def card(epoch, token, direction, start, to):
        return {'epoch': epoch, 'state': 'confirm', 'reason': 'awaiting_scroll_confirmation', 'kind': 'scroll',
                'token': token, 'direction': direction, 'scroll_from': start, 'scroll_to': to,
                'window_frame': WINDOW_FRAME, 'target_frame': AREA_FRAME}

    def connected(self, **scene):
        gate, epoch = self.relay()
        helper, sock = self.helper(**scene)
        self.sockets.append(sock)
        pong = self.through(gate, sock, {'type': 'ping'})
        self.assertTrue(pong['holds'], pong)
        return gate, epoch, helper, sock

    def approved_scroll(self, gate, epoch, sock, *, direction='down', start=420, to=520):
        """final -> dedicated look -> scroll card -> release -> confirm -> dedicated re-observe."""
        self.assertEqual({'forwarded': True}, gate.call(menu='final', text=SAY[direction]))
        first = self.through(gate, sock, self.observe())
        self.assertTrue(first['holds'], first)
        token = secrets.token_hex(16)
        self.assertEqual({'forwarded': True, 'withheld': False},
                         gate.call(python=self.card(epoch, token, direction, start, to)))
        self.assertTrue(self.through(gate, sock, {'type': 'release_targets'})['holds'])
        self.assertEqual({'forwarded': True, 'valid': True}, gate.call(menu='confirm', token=token))
        second = self.through(gate, sock, self.observe())
        self.assertTrue(second['holds'], second)
        return first, second

    # ------------------------------------------------------------ capabilities
    def test_capabilities_only_when_both_ends_serve_scroll(self):
        with self.subTest('scroll helper'):
            gate, _, _, sock = self.connected()
            pong = self.raw(sock, {'type': 'ping'})
            self.assertIn('live.scroll_v1', pong['capabilities'])
            self.assertIn('live.v1', pong['capabilities'], 'R2 capabilities stay')
            caps = gate.call(caps=True)['launcher_capabilities']
            self.assertEqual(['live_launcher_v1', 'live_scroll_v1'], caps)
        with self.subTest('helper without scroll'):
            gate, _, helper, sock = self.connected(scroll=False)
            self.assertEqual(['live_launcher_v1'], gate.call(caps=True)['launcher_capabilities'])
            self.assertEqual({'launcher_refused': 'scroll_not_supported'}, self.through(gate, sock, self.observe()))
            self.assertEqual(['ping'], [f['type'] for f in helper.call(op='state')['frames']])
        with self.subTest('a later pong without it retires scroll for the run'):
            gate, _, helper, sock = self.connected()
            helper.call(op='set', advertise=False)
            self.assertTrue(self.through(gate, sock, {'type': 'ping'})['holds'])
            helper.call(op='set', advertise=True)
            self.assertTrue(self.through(gate, sock, {'type': 'ping'})['holds'])
            self.assertEqual(['live_launcher_v1'], gate.call(caps=True)['launcher_capabilities'])
            self.assertEqual({'launcher_refused': 'scroll_not_supported'}, self.through(gate, sock, self.observe()))

    def test_unsupported_helper_holds_before_any_look(self):
        menu, helper, _ = self.directive(scroll=False)
        done = self.say(menu, 'final', SAY['bottom'])
        self.assert_plain(done, 'held', 'scroll_not_supported')
        self.finish(menu)
        state = helper.call(op='state')
        self.assertEqual([], [f for f in state['frames'] if f['live_scroll'] != 'absent'], 'no flagged look was sent')
        self.assert_no_effect(state)

    # ------------------------------------------------------------ whole directives
    def test_each_direction_card_then_one_verified_scroll(self):
        cases = (('top', 420, 0), ('bottom', 420, 1000), ('up', 420, 320), ('down', 420, 520),
                 ('up', 60, 0), ('down', 950, 1000))
        for direction, start, to in cases:
            with self.subTest(direction=direction, start=start):
                menu, helper, epoch = self.directive(position=start)
                card = self.say(menu, 'final', SAY[direction])
                self.assert_card(card, direction, start, to)
                before = helper.call(op='state')
                self.assertEqual([], before['writes'], 'speech alone never scrolls')
                self.assertEqual('release_targets', before['frames'][-1]['type'], 'released before the card waits')
                self.assertFalse(before['snapshot_held'])
                shown = len(before['frames'])

                done = self.confirm(menu)
                self.assertEqual(('verified', 'scroll_matched', 'scroll'),
                                 (done.get('state'), done.get('reason'), done.get('kind')), done)
                self.assertEqual(VERIFIED_KEYS, done['wire_keys'])
                self.assertEqual((direction, start, to), (done.get('direction'), done.get('scroll_from'),
                                                          done.get('scroll_to')))
                closed = self.finish(menu)
                self.assertEqual((0, []), (closed['exit'], closed['rest']))

                state = helper.call(op='state')
                self.assertEqual(([to], ['verified'], [], to), (state['writes'], state['outcomes'],
                                                                state['refusals'], state['position']))
                frames = state['frames']
                types = [f['type'] for f in frames]
                self.assertEqual('ping', types[0])
                self.assertEqual(1, types.count('act'), 'one act, never retried')
                act_at = types.index('act')
                self.assertGreater(act_at, shown, 'the act comes only after the confirm')
                self.assertIn('observe', types[shown:act_at], 'the confirm re-observes after the release')
                self.assertEqual('observe', types[act_at - 1], 'the act rides on the fresh look')
                for frame in frames:
                    if frame['type'] == 'observe':
                        self.assertEqual(('bool', 'string', epoch, 'int', PID),
                                         (frame['live_scroll'], frame['live_epoch'], frame.get('epoch'),
                                          frame['live_pid'], frame.get('pid')), 'only dedicated looks, all flagged')
                    elif frame['type'] == 'act':
                        self.assertEqual(('absent', 'string', 'int', 'string'),
                                         (frame['live_scroll'], frame['live_epoch'], frame['live_pid'],
                                          frame['live_binding']))
                    else:
                        self.assertEqual(['type'], frame['keys'])
                for raw in state['raw']:
                    message = json.loads(raw)
                    if message['type'] == 'observe':
                        self.assertIs(True, message['live_scroll'])
                act = frames[act_at]
                self.assertEqual(ACT_KEYS, act['keys'], 'no expect, click deadline or other key')
                self.assertEqual({'name': 'scroll_vertical', 'element_index': AREA_INDEX, 'to': to}, act['action'])
                fresh = state['scroll_observations'][-1]
                self.assertEqual((act['obs_id'], act['binding'], start), (fresh['obs_id'], fresh['binding'],
                                                                         fresh['position']))
                acted = state['replies'][act_at]
                self.assertEqual({'type': 'acted', 'action': 'scroll_vertical', 'obs_id': act['obs_id'],
                                  'unverified': False, 'live': {'epoch': epoch, 'outcome': 'verified',
                                                                'kind': 'scroll'}}, acted)
                self.assertEqual([{'name': 'scroll', 'element_index': AREA_INDEX,
                                   'direction': 'down' if to > start else 'up'}], state['projections'],
                                 'only the ordinary gates see the fixed projection')
                self.assertEqual(2, state['rechecks'], 'fresh guard before the gates and again right before the write')
                self.assertEqual([to], state['readbacks'], 'one read back, by the real rule, at the target')
                for reply in state['replies']:
                    if reply.get('type') == 'observation':
                        self.assertEqual(([], False), (reply['live']['items'], reply['live']['complete']),
                                         'a scroll look never claims an item observation')
                self.assert_receipts_private(SAY[direction], act['binding'])

    def test_already_at_the_end_holds_without_a_card(self):
        for direction, start, reason in (('top', 0, 'already_at_top'), ('up', 0, 'already_at_top'),
                                         ('bottom', 1000, 'already_at_bottom'), ('down', 1000, 'already_at_bottom')):
            with self.subTest(direction=direction):
                menu, helper, _ = self.directive(position=start)
                self.assert_plain(self.say(menu, 'final', SAY[direction]), 'held', reason)
                self.finish(menu)
                self.assert_no_effect(helper.call(op='state'))

    # Bar and hit evidence the real HaejoLiveScroll.examine demands (enabled, app hit, then system hit).
    EVIDENCE = {
        'document fits (bar disabled)': (dict(bar_enabled=False), 'scroll_area_none'),
        'bar enabled unreadable': (dict(bar_enabled=None), 'scroll_area_unreadable'),
        'app hit silent while the system says shown': (dict(app_hit='none'), 'scroll_area_unreadable'),
        'no app hit probe': (dict(app_hit='absent'), 'scroll_area_unreadable'),
        'app hit owned elsewhere': (dict(app_hit='other'), 'scroll_area_unreadable'),
        'app hit on a popover': (dict(app_hit='popover'), 'scroll_area_covered'),
        'system hit another app': (dict(system_hit='other'), 'scroll_area_covered'),
        'system hit silent': (dict(system_hit='none'), 'scroll_area_unreadable'),
        'window hidden': (dict(layout='hidden'), 'scroll_area_not_front'),
    }

    def test_bar_and_hit_evidence_hold_without_a_card(self):
        for name, (scene, reason) in self.EVIDENCE.items():
            with self.subTest(name):
                menu, helper, _ = self.directive(**scene)
                self.assert_plain(self.say(menu, 'final', SAY['down']), 'held', reason)
                self.finish(menu)
                state = helper.call(op='state')
                self.assert_no_effect(state)
                self.assertEqual(([], 1), (state['readbacks'], len(state['scroll_observations'])), 'one look, no retry')

    def test_evidence_lost_after_the_card_never_scrolls(self):
        for name, (scene, _) in self.EVIDENCE.items():
            with self.subTest(name):
                menu, helper, _ = self.directive()
                self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
                helper.call(op='set', **scene)
                done = self.confirm(menu)
                self.assertEqual(('error', 'target_changed'), (done.get('state'), done.get('reason')), done)
                self.finish(menu)
                state = helper.call(op='state')
                self.assert_no_effect(state)
                self.assertEqual(2, len(state['scroll_observations']), 'the confirm looked again first')

    def test_evidence_lost_before_or_after_the_fresh_guard_is_refused_once(self):
        before = {'bar disabled': (dict(bar_enabled=False), 'live_target_changed', 1),
                  'bar enabled unreadable': (dict(bar_enabled=None), 'live_target_changed', 1),
                  'app hit silent': (dict(app_hit='none'), 'live_target_changed', 1),
                  'system hit another app': (dict(system_hit='other'), 'live_target_changed', 1),
                  'window hidden': (dict(layout='hidden'), 'live_foreground_changed', 0)}
        for name, (change, code, rechecks) in before.items():
            with self.subTest(before_guard=name):
                self.refused_once('arm', change, code, rechecks)
        after = {'bar disabled': (dict(bar_enabled=False), 'live_target_changed', 2),
                 'app hit silent': (dict(app_hit='none'), 'live_target_changed', 2),
                 'window hidden': (dict(layout='hidden'), 'live_foreground_changed', 1)}
        for name, (change, code, rechecks) in after.items():
            with self.subTest(after_guard=name):
                self.refused_once('arm_after_guard', change, code, rechecks)

    def test_an_illegal_area_list_is_incomplete_before_any_read(self):
        for name in ('duplicate', 'descending', 'past_count', 'negative'):
            with self.subTest(name):
                menu, helper, _ = self.directive(areas=name)
                self.assert_plain(self.say(menu, 'final', SAY['down']), 'held', 'scroll_incomplete')
                self.finish(menu)
                self.assert_no_effect(helper.call(op='state'))

    def test_a_native_area_with_many_children_scrolls(self):
        menu, helper, _ = self.directive(layout='many_children')
        state = helper.call(op='state')
        self.assertGreaterEqual(state['max_children'], 53, 'HaejoLiveScroll.maxChildren still below a native '
                                                           'list view with 50 rows and its bars (approved: 160)')
        self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
        done = self.confirm(menu)
        self.assertEqual(('verified', 'scroll_matched'), (done.get('state'), done.get('reason')), done)
        self.finish(menu)
        state = helper.call(op='state')
        self.assertEqual(([520], ['verified'], [520]), (state['writes'], state['outcomes'], state['readbacks']))

    def test_an_unready_area_holds_without_a_card(self):
        for status in ('none', 'ambiguous', 'nested', 'covered', 'unreadable', 'incomplete', 'not_front'):
            with self.subTest(status=status):
                menu, helper, _ = self.directive(layout=status)
                reason = 'scroll_incomplete' if status == 'incomplete' else f'scroll_area_{status}'
                self.assert_plain(self.say(menu, 'final', SAY['down']), 'held', reason)
                self.finish(menu)
                state = helper.call(op='state')
                self.assert_no_effect(state)
                self.assertEqual([status], [o['status'] for o in state['scroll_observations']], 'one look, no retry')

    def test_a_malformed_look_stops_without_a_card(self):
        for corruption in ('extra_key', 'float_index', 'bool_position', 'short_binding', 'complete_true', 'items',
                           'no_block'):
            with self.subTest(corruption=corruption):
                menu, helper, _ = self.directive()
                helper.call(op='corrupt', kind=corruption)
                done = self.say(menu, 'final', SAY['down'])
                self.assertIn(done.get('state'), ('error', 'held'), done)
                self.assertNotEqual('confirm', done.get('state'))
                self.finish(menu)
                self.assert_no_effect(helper.call(op='state'))

    def test_a_change_after_the_card_never_scrolls(self):
        changes = {'position moved': dict(position=470), 'page changed': dict(page='http://127.0.0.1:8765/other'),
                   'area moved': dict(frame=[100, 140, 800, 540]), 'another area': dict(another_area=True),
                   'covered now': dict(layout='covered'), 'popover now': dict(layout='popover'),
                   'not in front now': dict(layout='not_front'), 'bar gone': dict(layout='none')}
        for name, change in changes.items():
            with self.subTest(name):
                menu, helper, _ = self.directive()
                self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
                helper.call(op='set', **change)
                done = self.confirm(menu)
                self.assertEqual(('error', 'target_changed'), (done.get('state'), done.get('reason')), done)
                self.assertFalse(set(done['wire_keys']) & {'direction', 'scroll_from', 'scroll_to'}, done)
                self.finish(menu)
                state = helper.call(op='state')
                self.assert_no_effect(state)
                self.assertEqual(2, len(state['scroll_observations']), 'the confirm looked again first')

    def refused_once(self, arm_op, change, code, rechecks):
        menu, helper, _ = self.directive()
        self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
        helper.call(op=arm_op, **change)
        done = self.confirm(menu)
        self.assertEqual(('error', 'dispatch_refused', 'scroll'),
                         (done.get('state'), done.get('reason'), done.get('kind')), done)
        self.assertEqual(PLAIN_KEYS, done['wire_keys'])
        self.finish(menu)
        state = helper.call(op='state')
        self.assertEqual(1, [f['type'] for f in state['frames']].count('act'), 'never retried')
        self.assertEqual(([], ['not_started']), (state['writes'], state['outcomes']))
        self.assertEqual([code], state['refusals'])
        self.assertEqual(rechecks, state['rechecks'])

    def test_a_change_between_the_reobserve_and_the_fresh_guard_is_refused_once(self):
        for name, change, code in (('moved by hand', dict(position=470), 'live_target_changed'),
                                   ('page changed', dict(page='http://127.0.0.1:8765/other'), 'live_target_changed'),
                                   ('area moved', dict(frame=[100, 140, 800, 540]), 'live_target_changed'),
                                   ('another area', dict(another_area=True), 'live_target_changed'),
                                   ('covered', dict(layout='covered'), 'live_target_changed'),
                                   ('popover on top', dict(layout='popover'), 'live_target_changed'),
                                   ('bar not settable', dict(layout='unreadable'), 'live_target_changed'),
                                   ('another app in front', dict(layout='not_front'), 'live_foreground_changed')):
            with self.subTest(name):
                self.refused_once('arm', change, code, 0 if code == 'live_foreground_changed' else 1)

    def test_a_change_after_the_fresh_guard_is_caught_by_the_last_recheck(self):
        for name, change, code in (('moved by hand', dict(position=470), 'live_target_changed'),
                                   ('covered', dict(layout='covered'), 'live_target_changed'),
                                   ('another app in front', dict(layout='not_front'), 'live_foreground_changed')):
            with self.subTest(name):
                self.refused_once('arm_after_guard', change, code, 1 if code == 'live_foreground_changed' else 2)

    def test_a_helper_stop_during_the_recheck_writes_nothing(self):
        menu, helper, _ = self.directive()
        self.assertEqual({'ok': True}, helper.call(op='hold', at='recheck'))
        self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
        self.assertEqual({'sent': True}, menu.call(op='confirm'))
        self.assertEqual({'held': True}, helper.call(op='wait_held'))
        self.assertEqual({'ok': True}, helper.call(op='stop'))
        self.assertEqual({'ok': True}, helper.call(op='release'))
        done = menu.call(op='read')
        self.assertEqual(('error', 'dispatch_refused'), (done.get('state'), done.get('reason')), done)
        self.finish(menu)
        state = helper.call(op='state')
        self.assertEqual(([], ['not_started'], ['aborted_by_user'], 420),
                         (state['writes'], state['outcomes'], state['refusals'], state['position']))

    def test_a_readback_that_does_not_match_is_unknown_and_never_retried(self):
        # (scene, helper outcome, what every read back returned: -1 for none)
        cases = {'stuck': (dict(mode='stuck'), 'dispatched', [420]), 'drift': (dict(mode='drift'), 'dispatched', [550]),
                 'moved': (dict(mode='moved'), 'dispatched', [700]), 'fail': (dict(mode='fail'), 'unknown', []),
                 'disabled after the write': (dict(mode='disable'), 'dispatched', [-1]),
                 'value unreadable': (dict(read_fails=True), 'dispatched', [-1])}
        for name, (scene, outcome, readbacks) in cases.items():
            mode = scene.get('mode')
            with self.subTest(name):
                menu, helper, epoch = self.directive(**scene)
                self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
                done = self.confirm(menu)
                self.assert_plain(done, 'unknown', 'dispatch_unknown')
                self.finish(menu)
                state = helper.call(op='state')
                self.assertEqual(([520], [outcome]), (state['writes'], state['outcomes']), 'one write, no retry')
                # Read again within its short wait, never another answer and never another write.
                self.assertEqual(readbacks, sorted(set(state['readbacks'])))
                self.assertEqual(1, [f['type'] for f in state['frames']].count('act'))
                acted = state['replies'][[f['type'] for f in state['frames']].index('act')]
                if mode == 'fail':
                    self.assertEqual(('error', 'live_dispatch_failed', 'unknown'),
                                     (acted['type'], acted['error'], acted['effect']))
                else:
                    self.assertEqual(('acted', True, {'epoch': epoch, 'outcome': 'dispatched', 'kind': 'scroll'}),
                                     (acted['type'], acted['unverified'], acted['live']))

    def test_closing_the_menu_while_the_bar_moves_is_unknown_never_verified(self):
        menu, helper, _ = self.directive()
        self.assertEqual({'ok': True}, helper.call(op='hold', at='write'))
        self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
        self.assertEqual({'sent': True}, menu.call(op='confirm'))
        self.assertEqual({'held': True}, helper.call(op='wait_held'), 'the one write never started')
        menu.send(op='close')
        self.assertTrue(helper.call(op='wait_peer_gone')['gone'], 'the launcher never revoked the helper')
        self.assertEqual({'ok': True}, helper.call(op='release'))
        closed = menu.read()
        self.assertNotEqual(0, closed['exit'])
        self.assertEqual([('unknown', 'dispatch_unknown', 'scroll', PLAIN_KEYS)],
                         [(r.get('state'), r.get('reason'), r.get('kind'), r.get('wire_keys')) for r in closed['rest']],
                         'a stop after the input may have gone out: unknown, never verified or a plain failure')
        state = helper.call(op='state')
        self.assertEqual([520], state['writes'], 'one write, never repeated')
        self.assertEqual(1, [f['type'] for f in state['frames']].count('act'))

    def test_a_forged_token_a_partial_or_a_second_final_never_scrolls(self):
        with self.subTest('forged token'):
            menu, helper, _ = self.directive()
            self.assert_card(self.say(menu, 'final', SAY['bottom']), 'bottom', 420, 1000)
            done = self.confirm(menu, secrets.token_hex(16))
            self.assertEqual(('error', 'token_invalid'), (done.get('state'), done.get('reason')), done)
            self.finish(menu)
            self.assert_no_effect(helper.call(op='state'))
        with self.subTest('partial only'):
            menu, helper, _ = self.directive()
            self.assertEqual({'sent': True}, menu.call(op='send', type='partial', text=SAY['bottom']))
            closed = self.finish(menu)
            self.assertFalse([r for r in closed['rest'] if r.get('state') in ('confirm', 'verified')], closed)
            self.assert_no_effect(helper.call(op='state'))
        with self.subTest('mixed with another command'):
            menu, helper, _ = self.directive()
            done = self.say(menu, 'final', '맨 아래로 스크롤하고 두 번째 줄 금액을 5만 원으로 해 줘')
            self.assertNotEqual('confirm', done.get('state'), done)
            self.finish(menu)
            self.assert_no_effect(helper.call(op='state'))
        with self.subTest('speech after the card'):
            menu, helper, _ = self.directive()
            self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
            self.assertEqual({'sent': True}, menu.call(op='send', type='final', text=SAY['up']))
            self.assertEqual({'sent': True}, menu.call(op='confirm'))
            closed = self.finish(menu)
            self.assertFalse([r for r in closed['rest'] if r.get('state') == 'verified'], closed)
            self.assert_no_effect(helper.call(op='state'))

    def test_closing_the_menu_during_the_last_recheck_sends_no_scroll(self):
        menu, helper, _ = self.directive()
        self.assertEqual({'ok': True}, helper.call(op='hold'))
        self.assert_card(self.say(menu, 'final', SAY['down']), 'down', 420, 520)
        self.assertEqual({'sent': True}, menu.call(op='confirm'))
        self.assertEqual({'held': True}, helper.call(op='wait_held'))
        menu.send(op='close')
        self.assertTrue(helper.call(op='wait_peer_gone')['gone'], 'the launcher never revoked the helper')
        self.assertEqual({'ok': True}, helper.call(op='release'))
        closed = menu.read()
        self.assertNotEqual(0, closed['exit'])
        self.assertFalse([r for r in closed['rest'] if r.get('state') in ('verified', 'dispatched')], closed)
        state = helper.call(op='state')
        self.assertEqual(([], ['not_started'], 420), (state['writes'], state['outcomes'], state['position']))
        self.assertIn('client_disconnected', state['refusals'])
        self.assertEqual('act', state['frames'][-1]['type'], 'nothing after the refused input')

    # ------------------------------------------------------------ the relay, frame by frame
    def test_relay_forwards_the_one_approved_scroll_exactly(self):
        gate, epoch, helper, sock = self.connected()
        first, second = self.approved_scroll(gate, epoch, sock)
        self.assertEqual({'type', 'obs_id', 'target', 'live'}, set(first) - {'holds', 'forwarded'})
        self.assertEqual({'epoch', 'pid', 'window_id', 'window_frame', 'complete', 'items', 'scroll'},
                         set(first['live']))
        self.assertIs(True, first['forwarded']['live_scroll'])
        block = second['live']['scroll']
        self.assertEqual({'status': 'ready', 'index': AREA_INDEX, 'frame': AREA_FRAME, 'position': 420},
                         {k: block[k] for k in ('status', 'index', 'frame', 'position')})
        self.assertRegex(block['binding'], r'^[0-9a-f]{64}$')
        acted = self.through(gate, sock, self.scroll_act(second['obs_id'], 520, block['binding']))
        self.assertTrue(acted['holds'], acted)
        self.assertEqual(ACT_KEYS, sorted(acted['forwarded']))
        self.assertEqual((epoch, PID, block['binding']), (acted['forwarded']['live_epoch'],
                                                          acted['forwarded']['live_pid'],
                                                          acted['forwarded']['live_binding']))
        self.assertEqual(('acted', 'verified'), (acted['type'], acted['live']['outcome']))
        verified = {'epoch': epoch, 'state': 'verified', 'reason': 'scroll_matched', 'kind': 'scroll',
                    'direction': 'down', 'scroll_from': 420, 'scroll_to': 520}
        self.assertEqual({'python_refused': True}, gate.call(python=dict(verified, scroll_to=1000, direction='bottom')),
                         'a verified frame must match the card')
        self.assertEqual({'forwarded': True, 'withheld': False}, gate.call(python=verified))
        self.assertEqual({'launcher_refused': 'live_act_limit'},
                         self.through(gate, sock, self.scroll_act(second['obs_id'], 620, block['binding'])))
        self.assertEqual([520], helper.call(op='state')['writes'])

    def test_relay_refuses_malformed_scroll_requests(self):
        cases = {
            'expect key': (dict(expect={'role': 'AXScrollArea'}), 'live_action_refused'),
            'click deadline': (dict(click_deadline_uptime=12.5), 'live_action_refused'),
            'flag on the act': (dict(live_scroll=True), 'live_action_refused'),
            'illegal target': (dict(to=650), 'live_action_refused'),
            'float target': (dict(to=520.0), 'live_action_refused'),
            'bool index': (dict(index=True), 'live_action_refused'),
            'amount rider': (dict(action_extra={'value': '520'}), 'live_action_refused'),
            'no binding': (dict(no_binding=True), 'live_binding_required'),
        }
        for name, (case, code) in cases.items():
            with self.subTest(name):
                gate, epoch, helper, sock = self.connected()
                _, second = self.approved_scroll(gate, epoch, sock)
                case = dict(case)
                frame = self.scroll_act(second['obs_id'], case.pop('to', 520), second['live']['scroll']['binding'],
                                        index=case.pop('index', AREA_INDEX))
                frame['action'].update(case.pop('action_extra', {}))
                if case.pop('no_binding', False):
                    del frame['live_binding']
                frame.update(case)
                self.assertEqual({'launcher_refused': code}, self.through(gate, sock, frame))
                self.assert_no_effect(helper.call(op='state'))
        for name, flag in (('false', False), ('one', 1), ('text', 'true')):
            with self.subTest(flag=name):
                gate, _, helper, sock = self.connected()
                self.assertEqual({'launcher_refused': 'live_request_refused'},
                                 self.through(gate, sock, self.observe(scroll=False, live_scroll=flag)))
        with self.subTest('flag on a ping'):
            gate, _, _, sock = self.connected()
            self.assertEqual({'launcher_refused': 'live_request_refused'},
                             self.through(gate, sock, {'type': 'ping', 'live_scroll': True}))

    def test_relay_keeps_scroll_and_amount_authority_apart(self):
        with self.subTest('scroll act on an ordinary observation'):
            gate, epoch, helper, sock = self.connected()
            self.approved_scroll(gate, epoch, sock)
            ordinary = self.through(gate, sock, self.observe(scroll=False))
            self.assertTrue(ordinary['holds'], ordinary)
            binding = ordinary['live']['items'][0]['binding']
            self.assertEqual({'launcher_refused': 'live_observation_required'},
                             self.through(gate, sock, self.scroll_act(ordinary['obs_id'], 520, binding, index=0)))
            self.assert_no_effect(helper.call(op='state'))
        with self.subTest('set_value on a scroll observation after a scroll card'):
            gate, epoch, helper, sock = self.connected()
            _, second = self.approved_scroll(gate, epoch, sock)
            act = {'type': 'act', 'obs_id': second['obs_id'], 'target': BUNDLE, 'window_scope_id': WINDOW,
                   'action': {'name': 'set_value', 'element_index': AREA_INDEX, 'value': '520'},
                   'live_binding': second['live']['scroll']['binding']}
            self.assertEqual({'launcher_refused': 'live_observation_required'}, self.through(gate, sock, act))
            self.assert_no_effect(helper.call(op='state'))
        with self.subTest('set_value on a full observation after a scroll card'):
            gate, epoch, helper, sock = self.connected()
            self.approved_scroll(gate, epoch, sock)
            ordinary = self.through(gate, sock, self.observe(scroll=False))
            item = ordinary['live']['items'][0]
            act = {'type': 'act', 'obs_id': ordinary['obs_id'], 'target': BUNDLE, 'window_scope_id': WINDOW,
                   'action': {'name': 'set_value', 'element_index': item['index'], 'value': '520'},
                   'live_binding': item['binding']}
            self.assertEqual({'launcher_refused': 'live_confirmation_required'}, self.through(gate, sock, act))
            self.assert_no_effect(helper.call(op='state'))
        with self.subTest('scroll act after an amount card'):
            gate, epoch, helper, sock = self.connected()
            self.assertEqual({'forwarded': True}, gate.call(menu='final', text='두 번째 줄 금액을 5만 원으로 해 줘'))
            ordinary = self.through(gate, sock, self.observe(scroll=False))
            item = ordinary['live']['items'][0]
            token = secrets.token_hex(16)
            amount_card = {'epoch': epoch, 'state': 'confirm', 'reason': 'awaiting_confirmation', 'kind': 'set_amount',
                           'token': token, 'amount': 50000, 'previous': 18000, 'row': 1, 'label': item['label'],
                           'target_frame': item['frame'], 'window_frame': ordinary['live']['window_frame']}
            self.assertEqual({'forwarded': True, 'withheld': False}, gate.call(python=amount_card))
            self.through(gate, sock, {'type': 'release_targets'})
            self.assertEqual({'forwarded': True, 'valid': True}, gate.call(menu='confirm', token=token))
            look = self.through(gate, sock, self.observe())
            self.assertTrue(look['holds'], look)
            self.assertEqual({'launcher_refused': 'live_confirmation_required'},
                             self.through(gate, sock, self.scroll_act(look['obs_id'], 520,
                                                                      look['live']['scroll']['binding'])))
            self.assert_no_effect(helper.call(op='state'))
        with self.subTest('a scroll card that the look did not show'):
            gate, epoch, helper, sock = self.connected()
            self.assertEqual({'forwarded': True}, gate.call(menu='final', text=SAY['down']))
            self.through(gate, sock, self.observe())
            forged = self.card(epoch, secrets.token_hex(16), 'down', 300, 400)
            self.assertEqual({'forwarded': True, 'withheld': True}, gate.call(python=forged))
        with self.subTest('no approval: card shown, never confirmed'):
            gate, epoch, helper, sock = self.connected()
            self.assertEqual({'forwarded': True}, gate.call(menu='final', text=SAY['down']))
            self.through(gate, sock, self.observe())
            self.assertEqual({'forwarded': True, 'withheld': False},
                             gate.call(python=self.card(epoch, secrets.token_hex(16), 'down', 420, 520)))
            self.through(gate, sock, {'type': 'release_targets'})
            look = self.through(gate, sock, self.observe())
            self.assertEqual({'launcher_refused': 'live_confirmation_required'},
                             self.through(gate, sock, self.scroll_act(look['obs_id'], 520,
                                                                      look['live']['scroll']['binding'])))
            self.assert_no_effect(helper.call(op='state'))

    def test_helper_refuses_on_its_own(self):
        """Frames the launcher never forwards, injected as it would inject them: the real
        HaejoLiveConnection.admit and the scroll act path refuse them by themselves."""
        def bound(scroll=True):
            gate, epoch, helper, sock = self.connected()
            look = self.through(gate, sock, self.observe(scroll=scroll))
            self.assertTrue(look['holds'], look)
            return epoch, helper, sock, look

        def injected(epoch, frame):
            return dict(frame, live_epoch=epoch, live_pid=PID)

        with self.subTest('flag false'):
            epoch, _, sock, _ = bound()
            self.assertEqual('live_request_invalid',
                             self.raw(sock, injected(epoch, self.observe(scroll=False, live_scroll=False)))['error'])
            self.assertEqual('live_connection_invalidated', self.raw(sock, injected(epoch, self.observe()))['error'])
        with self.subTest('flag on an unbound plain observe'):
            _, sock = self.helper()
            self.sockets.append(sock)
            self.assertEqual('live_field_invalid', self.raw(sock, self.observe())['error'])
        cases = {
            'flag on the act': (dict(live_scroll=True), {}, 'live_request_invalid'),
            'expect on the act': (dict(expect={'role': 'AXScrollArea'}), {}, 'live_request_invalid'),
            'click deadline on the act': (dict(click_deadline_uptime=12.5), {}, 'live_request_invalid'),
            'illegal target': ({}, dict(to=650), 'live_scroll_target_invalid'),
            'no-op target': ({}, dict(to=420), 'live_scroll_target_invalid'),
            'other binding': ({}, dict(binding='0' * 64), 'live_binding_mismatch'),
            'other index': ({}, dict(index=16), 'live_binding_mismatch'),
        }
        for name, (extra, act, code) in cases.items():
            with self.subTest(name):
                epoch, helper, sock, look = bound()
                frame = self.scroll_act(look['obs_id'], act.get('to', 520),
                                        act.get('binding', look['live']['scroll']['binding']),
                                        index=act.get('index', AREA_INDEX), **extra)
                reply = self.raw(sock, injected(epoch, frame))
                self.assertEqual(code, reply.get('error'), reply)
                self.assertEqual('not_started', reply['effect'])
                self.assertEqual([], helper.call(op='state')['writes'])
        with self.subTest('scroll act on an ordinary observation'):
            epoch, helper, sock, look = bound(scroll=False)
            reply = self.raw(sock, injected(epoch, self.scroll_act(look['obs_id'], 520, look['live']['items'][0]['binding'],
                                                                   index=0)))
            self.assertEqual(('live_binding_mismatch', 'not_started'), (reply['error'], reply['effect']))
        with self.subTest('one act only'):
            epoch, helper, sock, look = bound()
            frame = injected(epoch, self.scroll_act(look['obs_id'], 520, look['live']['scroll']['binding']))
            self.assertEqual('acted', self.raw(sock, frame)['type'])
            self.assertEqual('live_act_already_used', self.raw(sock, frame)['error'])
            self.assertEqual([520], helper.call(op='state')['writes'])

    def test_relay_refuses_a_malformed_dedicated_reply(self):
        for corruption in ('extra_key', 'float_index', 'bool_position', 'short_binding', 'complete_true', 'items',
                           'no_block'):
            with self.subTest(corruption=corruption):
                gate, _, helper, sock = self.connected()
                helper.call(op='corrupt', kind=corruption)
                self.assertFalse(self.through(gate, sock, self.observe())['holds'])
        with self.subTest('a scroll block on an ordinary observation'):
            gate, epoch, _, sock = self.connected()
            ordinary = self.through(gate, sock, self.observe(scroll=False))
            self.assertTrue(gate.call(frame=self.observe(scroll=False)).get('forward'))
            ordinary.pop('holds'), ordinary.pop('forwarded')
            ordinary['live']['scroll'] = {'status': 'none'}
            self.assertEqual({'holds': False}, gate.call(reply_to='observe', reply=ordinary))


if __name__ == '__main__':
    unittest.main()
